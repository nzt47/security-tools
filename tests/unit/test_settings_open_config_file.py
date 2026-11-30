"""「打开配置文件」端点（POST /api/cp/config-file/open）单元测试

守四条（都是"要么守不住、要么白做"的那种）：
  1. **白名单**：只认常量键 → 常量路径里的 .env，别的一律 400；
  2. **只本机**：非回环来源 403 —— 远程触发只会在服务器上弹一个没人看得见的窗口；
  3. **只打开、不回读**：响应里只有 ok + 文件名，一个字节的内容都不能出现；
  4. **失败回固定文案**：异常原文绝不进响应体（口径 §4.1）。
"""
from __future__ import annotations

import sys

import pytest
from flask import Flask

SECRET = "SECRET_TOKEN=should-never-leak"


@pytest.fixture()
def routes(monkeypatch, tmp_path):
    from agent.server_routes import routes_settings as RS

    app = Flask(__name__)
    RS.register_routes(app, None)
    app.config["TESTING"] = True
    env_file = tmp_path / ".env"
    env_file.write_text(SECRET + "\n", encoding="utf-8")
    # 白名单换到临时文件：**绝不碰真的 .env**
    monkeypatch.setitem(RS.CONFIG_FILE_PATHS, ".env", env_file)
    opened: list[str] = []
    monkeypatch.setattr(RS, "_open_with_system_editor", lambda path: opened.append(str(path)))
    # 「有没有桌面」是平台相关的判定，路由用例里固定成"有"，另由 TestDesktopPredicate 专测判定本身
    monkeypatch.setattr(RS, "_interactive_desktop", lambda: True)
    return app.test_client(), RS, env_file, opened


def _post(client, remote="127.0.0.1", **body):
    return client.post("/api/cp/config-file/open", json=body or None,
                       environ_base={"REMOTE_ADDR": remote})


class TestOpenConfigFile:
    def test_本机打开_env_且响应不含内容(self, routes):
        client, _RS, env_file, opened = routes
        resp = _post(client)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body == {"ok": True, "file": ".env"}
        assert opened == [str(env_file)]
        # 只打开、不回读：响应体里连一行内容都不许有
        assert SECRET not in resp.get_data(as_text=True)
        assert resp.headers.get("Cache-Control") == "no-store"

    def test_ipv6_回环也允许(self, routes):
        client, _RS, _env_file, opened = routes
        resp = _post(client, remote="::1")
        assert resp.status_code == 200 and opened

    def test_非回环来源一律拒绝(self, routes):
        client, _RS, _env_file, opened = routes
        resp = _post(client, remote="10.1.2.3")
        assert resp.status_code == 403
        assert resp.get_json()["code"] == "not_local"
        assert opened == [], "被拒时绝不能真的打开文件"

    def test_只支持白名单里的文件(self, routes):
        client, _RS, _env_file, opened = routes
        resp = _post(client, file="config.yaml")
        assert resp.status_code == 400
        assert resp.get_json()["code"] == "unsupported_file"
        assert opened == []

    def test_文件不存在回404(self, routes, monkeypatch, tmp_path):
        client, RS, _env_file, opened = routes
        monkeypatch.setitem(RS.CONFIG_FILE_PATHS, ".env", tmp_path / "missing.env")
        resp = _post(client)
        assert resp.status_code == 404
        assert resp.get_json()["code"] == "config_file_missing"
        assert opened == []

    def test_SYSTEM_托管时如实报没有桌面(self, routes, monkeypatch):
        # 计划任务以 SYSTEM 托管后端起时没有交互桌面：与其"点了没反应"，不如回可操作的错。
        client, RS, _env_file, opened = routes
        monkeypatch.setattr(RS, "_interactive_desktop", lambda: False)
        resp = _post(client)
        assert resp.status_code == 409
        assert resp.get_json()["code"] == "no_desktop"
        assert opened == []

    def test_打开失败回固定文案不带异常原文(self, routes, monkeypatch):
        client, RS, _env_file, opened = routes

        def boom(_path):
            raise OSError("BOOM-INTERNAL-PATH-DETAIL")

        monkeypatch.setattr(RS, "_open_with_system_editor", boom)
        resp = _post(client)
        assert resp.status_code == 500
        body = resp.get_json()
        assert body["code"] == "open_failed"
        text = resp.get_data(as_text=True)
        assert "BOOM-INTERNAL-PATH-DETAIL" not in text
        assert SECRET not in text

class TestDesktopPredicate:
    """「有没有交互桌面」这个判定本身要被测到（不只是被 monkeypatch 掉）。

    平台相关：Windows 看域/profile/用户名（LocalSystem 的 USERNAME 常是"机器名$"），
    Linux 看 DISPLAY（无头服务器 xdg-open 同样弹不出窗口）。
    """

    @pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows 专属信号")
    def test_普通用户被视为有桌面(self, monkeypatch):
        from agent.server_routes import routes_settings as RS

        monkeypatch.setenv("USERDOMAIN", "DESKTOP-ABC")
        monkeypatch.setenv("USERPROFILE", r"C:\Users\Administrator")
        monkeypatch.setattr(RS.getpass, "getuser", lambda: "Administrator")
        assert RS._interactive_desktop() is True

    @pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows 专属信号")
    def test_NT_AUTHORITY_视为没有桌面(self, monkeypatch):
        from agent.server_routes import routes_settings as RS

        monkeypatch.setenv("USERDOMAIN", "NT AUTHORITY")
        monkeypatch.setattr(RS.getpass, "getuser", lambda: "DESKTOP-ABC$")
        assert RS._interactive_desktop() is False

    @pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows 专属信号")
    def test_SYSTEM_profile_视为没有桌面(self, monkeypatch):
        from agent.server_routes import routes_settings as RS

        monkeypatch.setenv("USERDOMAIN", "DESKTOP-ABC")
        monkeypatch.setenv("USERPROFILE", r"C:\Windows\system32\config\systemprofile")
        monkeypatch.setattr(RS.getpass, "getuser", lambda: "DESKTOP-ABC$")
        assert RS._interactive_desktop() is False

    @pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux 专属信号")
    def test_无DISPLAY视为没有桌面(self, monkeypatch):
        from agent.server_routes import routes_settings as RS

        monkeypatch.delenv("DISPLAY", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        assert RS._interactive_desktop() is False

    @pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux 专属信号")
    def test_有DISPLAY视为有桌面(self, monkeypatch):
        from agent.server_routes import routes_settings as RS

        monkeypatch.setenv("DISPLAY", ":0")
        assert RS._interactive_desktop() is True
