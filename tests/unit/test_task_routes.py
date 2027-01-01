# -*- coding: utf-8 -*-
"""任务台账只读路由 Phase 1 单测（默认关 404 / 鉴权 / 字段 / 分页 / 503）。"""
from __future__ import annotations

import pytest
from flask import Flask

from agent.tasks import service as TS
from agent.tasks.service import TaskService


@pytest.fixture
def make_client(monkeypatch, tmp_path):
    def _make(token=None, enabled=True):
        import agent.server_auth as SA
        monkeypatch.setenv("CP_UI_TOKENS", "")
        monkeypatch.setenv("CP_UI_TOKENS_FILE", "")
        if token:
            monkeypatch.setenv("FLASK_API_TOKEN", token)
            monkeypatch.setattr(SA, "_AUTH_DISABLED_FOR_TEST", False)
        else:
            monkeypatch.delenv("FLASK_API_TOKEN", raising=False)
            monkeypatch.setattr(SA, "_AUTH_DISABLED_FOR_TEST", True)
        if enabled:
            monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
        else:
            monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
        monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
        TS.reset_for_tests()
        svc = TaskService(str(tmp_path / "tasks.db"))
        monkeypatch.setattr(TS, "get_service", lambda: svc)
        app = Flask(__name__)
        app.config.update(TESTING=True)
        from agent.server_routes.routes_tasks import register_routes
        register_routes(app)
        return app.test_client(), svc
    return _make


def _seed(svc):
    res = svc.create(session_id="sess-1", prompt="do it", turn_id="turn-1")
    tid = res["task_id"]
    svc.start(tid)
    svc.step_begin(tid, step_id="s1", kind="tool", name="write_file", step_key="write_file:a")
    svc.step_finish(tid, "s1", status="failed", error_code="timeout_uncertain",
                    error_class="fatal", error_message="timed out")
    return tid


def test_disabled_endpoints_404(make_client):
    client, svc = make_client(enabled=False)
    tid = _seed(svc)
    for path in ("/api/session-tasks/summary", "/api/session-tasks", "/api/session-tasks/" + tid,
                 "/api/session-tasks/" + tid + "/events"):
        r = client.get(path)
        assert r.status_code == 404, (path, r.status_code)
        assert r.get_json()["code"] == "disabled"


def test_summary_list_detail_events(make_client):
    client, svc = make_client()
    tid = _seed(svc)
    r = client.get("/api/session-tasks/summary")
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] and body["counts"]["running"] == 1 and body["open_tasks"] == 1

    r = client.get("/api/session-tasks?status=running")
    assert r.status_code == 200
    body = r.get_json()
    assert body["total"] == 1 and body["tasks"][0]["task_id"] == tid

    r = client.get("/api/session-tasks/" + tid)
    assert r.status_code == 200
    body = r.get_json()
    assert body["task"]["task_id"] == tid and body["task"]["status"] == "running"
    assert len(body["steps"]) == 1 and len(body["failed_steps"]) == 1
    assert body["links"]["trace_id"] == ""

    r = client.get("/api/session-tasks/" + tid + "/events?after_seq=0&limit=10")
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] and body["events"][0]["type"] == "task.created"
    assert "payload" in body["events"][0] and isinstance(body["events"][0]["payload"], dict)


def test_not_found_and_invalid_args(make_client):
    client, svc = make_client()
    r = client.get("/api/session-tasks/nope")
    assert r.status_code == 404 and r.get_json()["code"] == "not_found"
    r = client.get("/api/session-tasks/nope/events")
    assert r.status_code == 404
    r = client.get("/api/session-tasks?status=bogus")
    assert r.status_code == 400 and r.get_json()["code"] == "invalid_status"
    r = client.get("/api/session-tasks?limit=abc")
    assert r.status_code == 400 and r.get_json()["code"] == "invalid_paging"
    tid = _seed(svc)
    r = client.get("/api/session-tasks/" + tid + "/events?limit=abc")
    assert r.status_code == 400


def test_token_required(make_client):
    client, svc = make_client(token="unit-token-abc")
    tid = _seed(svc)
    assert client.get("/api/session-tasks/summary").status_code == 401
    r = client.get("/api/session-tasks/summary", headers={"Authorization": "Bearer unit-token-abc"})
    assert r.status_code == 200
    assert client.get("/api/session-tasks/" + tid).status_code == 401


def test_store_errors_503(make_client, monkeypatch):
    client, svc = make_client()
    tid = _seed(svc)
    monkeypatch.setattr(svc, "summary", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    r = client.get("/api/session-tasks/summary")
    assert r.status_code == 503 and r.get_json()["code"] == "store_unavailable"
    monkeypatch.setattr(svc, "list_tasks", lambda **k: (_ for _ in ()).throw(RuntimeError("db down")))
    r = client.get("/api/session-tasks")
    assert r.status_code == 503
    monkeypatch.setattr(svc, "detail", lambda task_id: (_ for _ in ()).throw(RuntimeError("db down")))
    r = client.get("/api/session-tasks/" + tid)
    assert r.status_code == 503
    monkeypatch.setattr(svc, "events", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    r = client.get("/api/session-tasks/" + tid + "/events")
    assert r.status_code == 503
