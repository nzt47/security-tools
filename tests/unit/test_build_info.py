# -*- coding: utf-8 -*-
"""agent/build_info.py 单测（部署漂移可视化的数据面）。"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import agent.build_info as bi


@pytest.fixture(autouse=True)
def _clear_cache():
    bi._BACKEND_CACHE = None
    yield
    bi._BACKEND_CACHE = None


class TestPorcelainPath:
    """`git status --porcelain` 行的路径解析（2026-10-26 线上首字符丢失的回归点）。

    porcelain 是 `XY<space>PATH`，路径从下标 3 开始；但 `_run()` 对整体 stdout 做了
    `.strip()`，首行的前导空格会被削掉。两种形态都必须取到完整路径。
    """

    @pytest.mark.parametrize("line,expected", [
        (" M data/x.json", "data/x.json"),   # 未 strip 的正常形态
        ("M data/x.json", "data/x.json"),    # 被 _run().strip() 削掉前导空格后的首行
        ("?? .ciart/", ".ciart/"),
        ("?? data/_shots/", "data/_shots/"),
        ("R  old.py -> new.py", "old.py -> new.py"),
        ("", ""),
    ])
    def test_path_parsing(self, line, expected):
        assert bi._porcelain_path(line) == expected


class TestBackendInfo:
    def test_real_git_repo_first_dirty_path_keeps_first_char(self, tmp_path):
        """真实 git 链路：首行 " M data/x.json" 经 _run().strip() 后仍须是 data/x.json。

        修复前 `ln[3:]` 会得到 "ata/x.json"（线上 /api/version 的实际症状）。
        """
        git = shutil.which("git")
        if not git:
            pytest.skip("git 不在 PATH")
        (tmp_path / "data").mkdir()
        target = tmp_path / "data" / "x.json"
        target.write_text("{}", encoding="utf-8")

        def git_run(*args):
            subprocess.run([git, *args], cwd=str(tmp_path), check=True,
                           capture_output=True)

        git_run("init", "-q")
        git_run("config", "user.email", "test@example.com")
        git_run("config", "user.name", "test")
        git_run("add", ".")
        git_run("commit", "-q", "-m", "init")
        target.write_text('{"a": 1}', encoding="utf-8")

        info = bi.backend_info(tmp_path, refresh=True)
        assert info["dirty"] is True
        assert info["dirty_files"] == ["data/x.json"]

    def test_parses_git_outputs(self, monkeypatch):
        def fake_run(cmd, cwd, timeout=10.0):
            if "rev-parse" in cmd:
                return "a" * 40, ""
            if "--format=%s" in cmd:
                return "feat: x", ""
            if "--format=%cI" in cmd:
                return "2026-10-16T08:00:00+08:00", ""
            if "status" in cmd:
                return " M data/x.json", ""
            return "", ""

        monkeypatch.setattr(bi, "_run", fake_run)
        info = bi.backend_info(Path("."))
        assert info["commit"] == "a" * 40
        assert info["commit_subject"] == "feat: x"
        assert info["committed_at"] == "2026-10-16T08:00:00+08:00"
        assert info["dirty"] is True
        assert info["dirty_files"] == ["data/x.json"]

    def test_missing_git_reports_error_not_raise(self, monkeypatch):
        monkeypatch.setattr(bi, "_run", lambda *a, **k: (None, "not a git repo"))
        info = bi.backend_info(Path("."))
        assert info["commit"] is None
        assert info["error"]

    def test_cache_returns_loaded_commit(self, monkeypatch):
        calls = {"n": 0}

        def fake_run(cmd, cwd, timeout=10.0):
            calls["n"] += 1
            return ("b" * 40, "") if "rev-parse" in cmd else ("", "")

        monkeypatch.setattr(bi, "_run", fake_run)
        first = bi.backend_info(Path("."))
        n_after_first = calls["n"]
        second = bi.backend_info(Path("."))
        assert second["commit"] == first["commit"]
        assert calls["n"] == n_after_first, "缓存命中后不应再调 git"


class TestFrontendInfo:
    def test_parses_main_bundle(self, tmp_path):
        html = tmp_path / "templates" / "yunshu.html"
        html.parent.mkdir(parents=True)
        html.write_text(
            '<script type="module" crossorigin src="/static/assets/index-BjKvrIBE.js"></script>',
            encoding="utf-8",
        )
        info = bi.frontend_info(tmp_path)
        assert info["index_html_present"] is True
        assert info["bundle"] == "index-BjKvrIBE.js"
        assert info["built_at"]

    def test_missing_html_is_reported(self, tmp_path):
        info = bi.frontend_info(tmp_path)
        assert info["index_html_present"] is False
        assert info["bundle"] is None
        assert info["error"] is None


class TestCollect:
    def test_shape_and_process_pid(self, tmp_path):
        data = bi.collect(tmp_path)
        assert set(data) == {"backend", "frontend", "process"}
        assert data["process"]["pid"] == os.getpid()
        assert "python" in data["process"]
        assert "started_at" in data["process"]

    def test_real_repo_does_not_raise(self):
        data = bi.collect(bi.REPO_ROOT)
        commit = data["backend"]["commit"]
        assert commit is None or (isinstance(commit, str) and len(commit) >= 7)


class TestFrontendBuildStamp:
    def test_stamp_supplies_build_commit_and_time(self, tmp_path):
        html = tmp_path / "templates" / "yunshu.html"
        html.parent.mkdir(parents=True)
        html.write_text('x', encoding="utf-8")
        stamp = tmp_path / "static" / "assets" / ".build-stamp.json"
        stamp.parent.mkdir(parents=True)
        stamp.write_text(
            '{"commit": "' + "a" * 40 + '", "built_at": "2026-10-16T12:00:00+08:00"}',
            encoding="utf-8",
        )
        info = bi.frontend_info(tmp_path)
        assert info["build_commit"] == "a" * 40
        assert info["built_at"] == "2026-10-16T12:00:00+08:00"
        assert info["built_at_source"] == "build-stamp"

    def test_no_stamp_falls_back_to_mtime(self, tmp_path):
        html = tmp_path / "templates" / "yunshu.html"
        html.parent.mkdir(parents=True)
        html.write_text("x", encoding="utf-8")
        info = bi.frontend_info(tmp_path)
        assert info["build_commit"] is None
        assert info["built_at"]
        assert info["built_at_source"] == "mtime"


class TestProcessIdentity:
    """运行身份必须进读面（口径 §18）。

    2026-12-07 实伤：机器睡眠唤醒后看护以 SYSTEM 拉起后端，commit/bundle 三处仍然一致
    （同一份文件），身份错了却看不出来 —— 只能靠 /api/version 的 process.user 暴露。
    """

    @pytest.mark.parametrize("user,expected_account,service", [
        ("DESKTOP-CN00D5I\\AdminWT", "ADMINWT", False),
        ("NT AUTHORITY\\SYSTEM", "SYSTEM", True),
        ("SYSTEM", "SYSTEM", True),
        ("NT AUTHORITY\\NETWORK SERVICE", "NETWORK SERVICE", True),
        ("", "", False),
    ])
    def test_身份判定(self, user, expected_account, service):
        out = bi.identity_from_username(user)
        assert out["account"] == expected_account
        assert out["service_account"] is service
        assert bool(out["note"]) is service, "服务账号必须带一句原因，交互用户不带"

    def test_process_info_带身份字段(self, monkeypatch):
        monkeypatch.setattr(bi, "_IDENTITY_CACHE", None)
        monkeypatch.setattr(bi, "process_identity",
                            lambda: bi.identity_from_username("DESKTOP-CN00D5I\\AdminWT"))
        info = bi.process_info()
        assert info["user"].endswith("AdminWT")
        assert info["service_account"] is False
        assert info["identity_error"] == ""
        for key in ("pid", "python", "started_at", "cwd"):
            assert key in info

    def test_读不到身份不抛且如实给_error(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def _fake_import(name, *args, **kwargs):
            if name == "psutil":
                raise ImportError("no psutil")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(bi, "_IDENTITY_CACHE", None)
        monkeypatch.setattr(builtins, "__import__", _fake_import)
        out = bi.process_identity()
        assert out["user"] == "" and out["service_account"] is False
        assert "ImportError" in out["error"]
        monkeypatch.setattr(bi, "_IDENTITY_CACHE", None)


class TestBootIdentityGuard:
    """启动身份守卫（口径 §18 的运行期一半）：台账必写、服务账号必告警、交互用户必自愈。

    事故原型：2026-12-13 22:11 的 AdminWT 实例 22:21:49 无 traceback 消失，看护以 SYSTEM
    拉起，22:10 才发现 —— 读面（process.user）一直有，缺的是"错了会叫"。
    """

    def _alert_path(self, root):
        return root.joinpath(*bi.IDENTITY_ALERT_REL)

    def _ledger_lines(self, root):
        import json

        path = root.joinpath(*bi.BOOT_IDENTITY_REL)
        assert path.exists(), "台账必须写出来"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_交互用户写台账且自愈清除历史告警(self, tmp_path):
        alert = self._alert_path(tmp_path)
        alert.parent.mkdir(parents=True)
        alert.write_text('{"stale": true}', encoding="utf-8")

        out = bi.record_boot_identity(
            tmp_path, identity=bi.identity_from_username("DESKTOP-CN00D5I\\AdminWT"),
            pid=4321, now="2026-12-14T12:00:00+08:00")

        assert out["service_account"] is False
        assert out["alert_written"] is False
        assert out["alert_cleared"] is True
        assert not alert.exists(), "AdminWT 实例启动必须清掉历史告警（否则狼来了）"
        rows = self._ledger_lines(tmp_path)
        assert len(rows) == 1
        assert rows[0]["pid"] == 4321 and rows[0]["account"] == "ADMINWT"
        assert rows[0]["at"] == "2026-12-14T12:00:00+08:00"
        assert rows[0]["service_account"] is False and rows[0]["error"] == ""
        assert rows[0]["alert_cleared"] is True, "台账要如实记「这次启动清了标记」"

    def test_服务账号落告警标记且带严重级(self, tmp_path):
        import json

        out = bi.record_boot_identity(
            tmp_path, identity=bi.identity_from_username("NT AUTHORITY\\SYSTEM"), pid=99)

        assert out["service_account"] is True and out["alert_written"] is True
        alert = self._alert_path(tmp_path)
        assert alert.exists(), "服务账号启动必须留下告警标记"
        body = json.loads(alert.read_text(encoding="utf-8"))
        assert body["account"] == "SYSTEM" and body["severity"] == "critical"
        assert body["pid"] == 99 and "AdminWT" in body["detail"]
        row = self._ledger_lines(tmp_path)[0]
        assert row["service_account"] is True
        assert row["alert_written"] is True, "台账要如实记「这次启动落了告警」"

    def test_台账是追加不是覆盖(self, tmp_path):
        ident = bi.identity_from_username("DESKTOP-CN00D5I\\AdminWT")
        bi.record_boot_identity(tmp_path, identity=ident, pid=1, now="t1")
        bi.record_boot_identity(tmp_path, identity=ident, pid=2, now="t2")
        rows = self._ledger_lines(tmp_path)
        assert [r["pid"] for r in rows] == [1, 2], "每次启动一行，不能覆盖上一行"

    def test_写盘失败不抛只记_error(self, tmp_path):
        broken = tmp_path.joinpath(*bi.BOOT_IDENTITY_REL)
        broken.mkdir(parents=True)  # 目录占位 ⇒ open(...,"a") 必失败
        out = bi.record_boot_identity(
            tmp_path, identity=bi.identity_from_username("DESKTOP-CN00D5I\\AdminWT"), pid=7)
        assert out["error"], "失败必须如实带 error"
        assert out["service_account"] is False

    def test_消息中心动作_服务账号raise交互用户resolve(self):
        """落盘标记之外还要进消息中心：服务账号 raise(critical)，交互用户 resolve(自愈)。"""
        sa = bi.identity_alarm_decision({"pid": 5, "user": "NT AUTHORITY\\SYSTEM",
                                         "service_account": True})
        assert sa["action"] == "raise" and sa["key"] == bi.IDENTITY_ALARM_KEY
        assert sa["severity"] == "critical" and "pid=5" in sa["detail"]
        ok = bi.identity_alarm_decision({"pid": 6, "user": "DESKTOP-CN00D5I\\AdminWT",
                                         "service_account": False})
        assert ok["action"] == "resolve" and ok["key"] == bi.IDENTITY_ALARM_KEY
        assert "AdminWT" in ok["detail"] and "pid=6" in ok["detail"]
