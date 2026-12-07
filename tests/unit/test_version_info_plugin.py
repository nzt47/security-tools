# -*- coding: utf-8 -*-
"""plugins/version_info.py：只读构建/版本端点注册与封装。"""
from __future__ import annotations

import os
import sys
import types


def test_plugin_registered_and_route_served(monkeypatch):
    # 不导入真实 app_server（重，且会拉起调度器）：注入一个不含 require_token 的假模块，
    # plugin_api._resolve_host_decorator 会回退到 agent.server_auth。
    fake = types.ModuleType("app_server")
    monkeypatch.setitem(sys.modules, "app_server", fake)

    import plugins.version_info as m
    from flask import Flask

    assert m.PLUGIN.name == "version_info"
    assert m.PLUGIN.blueprint is m.bp

    app = Flask(__name__)
    app.register_blueprint(m.bp)
    assert "/api/version" in {str(r) for r in app.url_map.iter_rules()}

    resp = app.test_client().get("/api/version")
    assert resp.status_code == 200
    body = resp.get_json()
    payload = body.get("data", body)
    assert "backend" in payload
    assert "frontend" in payload
    assert payload["process"]["pid"] == os.getpid()
    # 运行身份必须进读面（口径 §18）：SYSTEM 实例的三处一致照样一致，身份只能靠这里看
    assert "user" in payload["process"] and "service_account" in payload["process"]
    # 界面 profile：本仓库没有 data/ui_profile.json ⇒ 按 full（独立分身包里是 clone）
    assert payload["ui"]["profile"] in ("full", "clone")


def test_ui_profile_读包内配置_坏文件退回_full(tmp_path):
    import plugins.version_info as m

    assert m.ui_profile(tmp_path) == "full", "没有配置文件按 full"
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "ui_profile.json").write_text('{"profile": "clone"}',
                                                       encoding="utf-8")
    assert m.ui_profile(tmp_path) == "clone"
    (tmp_path / "data" / "ui_profile.json").write_text("{bad json", encoding="utf-8")
    assert m.ui_profile(tmp_path) == "full", "坏文件不许把导航删一半"
