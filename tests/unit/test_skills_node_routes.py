# -*- coding: utf-8 -*-
"""技能 Node 资产试运行路由（2026-12-22 接出）：白名单/确认/错误卫生。"""
from __future__ import annotations

import pytest
from flask import Flask

from agent import server_auth
from agent.server_routes import routes_skills_mgmt as routes
from agent.skills_mgmt import node_sandbox


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(server_auth, "authorize_request", lambda: (True, "t", "t"))
    app = Flask(__name__)
    routes.register_routes(app, state=None)
    return app.test_client()


def test_node_assets_lists_whitelist(client, monkeypatch):
    monkeypatch.setattr(node_sandbox, "list_node_assets",
                        lambda sid: [{"path": "scripts/a.mjs", "name": "a.mjs", "bytes": 12}])
    r = client.get("/api/skills-mgmt/s1/node-assets")
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] is True and data["total"] == 1
    assert data["assets"][0]["path"] == "scripts/a.mjs"


def test_node_run_requires_confirm_and_does_not_call(client, monkeypatch):
    called = []
    monkeypatch.setattr(node_sandbox, "run_node_asset", lambda *a, **k: called.append(1) or {})
    r = client.post("/api/skills-mgmt/s1/node-run", json={"path": "scripts/a.mjs"})
    assert r.status_code == 400
    assert r.get_json()["ok"] is False
    assert "confirm" in r.get_json()["error"]
    assert called == []


def test_node_run_confirm_passes_args_and_timeout(client, monkeypatch):
    seen = {}

    def fake_run(skill_id, rel, *, args=None, timeout_sec=20, file_store=None):
        seen.update(skill_id=skill_id, rel=rel, args=args, timeout=timeout_sec)
        return {"ok": True, "exit_code": 0, "timed_out": False, "stdout": "hello",
                "stderr": "", "script": rel, "args": args, "timeout_sec": timeout_sec,
                "duration_ms": 1.0, "sandbox": "node --permission"}

    monkeypatch.setattr(node_sandbox, "run_node_asset", fake_run)
    r = client.post("/api/skills-mgmt/s1/node-run",
                    json={"path": "scripts/a.mjs", "args": ["--x", "1"], "timeout": 15,
                          "confirm": True})
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] is True and data["stdout"] == "hello"
    assert seen == {"skill_id": "s1", "rel": "scripts/a.mjs",
                    "args": ["--x", "1"], "timeout": 15}


def test_node_run_rejects_bad_args_and_timeout(client, monkeypatch):
    called = []
    monkeypatch.setattr(node_sandbox, "run_node_asset", lambda *a, **k: called.append(1) or {})
    r = client.post("/api/skills-mgmt/s1/node-run",
                    json={"path": "scripts/a.mjs", "args": "not-a-list", "confirm": True})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    r = client.post("/api/skills-mgmt/s1/node-run",
                    json={"path": "scripts/a.mjs", "timeout": "abc", "confirm": True})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    r = client.post("/api/skills-mgmt/s1/node-run", json={"confirm": True})
    assert r.status_code == 400 and "path" in r.get_json()["error"]
    assert called == []


def test_node_run_whitelist_error_no_leak(client, monkeypatch):
    def deny(*a, **k):
        raise node_sandbox.NodeSandboxError("SECRET_INTERNAL_PATH 不在该技能的 assets 白名单里")
    monkeypatch.setattr(node_sandbox, "run_node_asset", deny)
    r = client.post("/api/skills-mgmt/s1/node-run",
                    json={"path": "../secret.mjs", "confirm": True})
    assert r.status_code == 400
    body = r.get_data(as_text=True)
    assert "SECRET_INTERNAL_PATH" not in body
    assert "NodeSandboxError" not in body
    assert r.get_json()["ok"] is False
