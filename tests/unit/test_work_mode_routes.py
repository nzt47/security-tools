"""工作模式路由 /api/work-mode/* 单元测试（2026-12-27 #149）。"""
from __future__ import annotations

import pytest

from agent.context import plan_mode as PM
from agent.context import work_mode as W

SID = "wm-route-1"


@pytest.fixture(autouse=True)
def _roots(tmp_path):
    W.set_root(str(tmp_path / "work_mode"))
    PM.set_root(str(tmp_path / "plan_mode"))
    yield
    W.set_root(None)
    PM.set_root(None)


@pytest.fixture()
def client(monkeypatch):
    from flask import Flask
    import agent.server_auth as server_auth
    from agent.server_routes.routes_plan_mode import register_routes as reg_plan
    from agent.server_routes.routes_work_mode import register_routes as reg_wm

    monkeypatch.setattr(server_auth, "authorize_request", lambda: (True, "tester", "test"))
    app = Flask("work_mode_routes")
    app.config.update(TESTING=True)
    reg_wm(app)
    reg_plan(app)
    return app.test_client()


def test_默认读取返回_manual(client):
    r = client.get("/api/work-mode/state?session_id=%s" % SID)
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True and d["mode"] == "manual" and d["is_auto"] is False
    assert d["max_rounds"] == W.MAX_AUTO_ROUNDS and d["round"] == 0


def test_缺少_session_400(client):
    assert client.get("/api/work-mode/state").status_code == 400
    assert client.post("/api/work-mode/mode", json={"mode": "auto"}).status_code == 400


def test_切换自动与关闭(client):
    r = client.post("/api/work-mode/mode", json={"session_id": SID, "mode": "auto"})
    assert r.status_code == 200 and r.get_json()["mode"] == "auto"
    assert r.get_json()["is_auto"] is True
    r = client.post("/api/work-mode/mode", json={"session_id": SID, "mode": "manual"})
    assert r.status_code == 200 and r.get_json()["mode"] == "manual"


def test_非法_mode_400(client):
    r = client.post("/api/work-mode/mode", json={"session_id": SID, "mode": "fast"})
    assert r.status_code == 400


def test_计划模式开启时自动_409(client):
    PM.enter(SID)
    r = client.post("/api/work-mode/mode", json={"session_id": SID, "mode": "auto"})
    assert r.status_code == 409
    assert r.get_json()["code"] == "plan_mode_active"
    assert W.is_auto(SID) is False


def test_进入计划模式时自动关闭自动模式(client):
    assert client.post("/api/work-mode/mode", json={"session_id": SID, "mode": "auto"}).status_code == 200
    assert W.is_auto(SID) is True
    r = client.post("/api/plan-mode/mode", json={"session_id": SID, "enabled": True})
    assert r.status_code == 200
    assert W.is_auto(SID) is False
    assert PM.get_state(SID)["plan_mode"] is True
