# -*- coding: utf-8 -*-
"""任务台账 Phase 2 单测：检查点 / resume / reconcile / 工作台取消收口 / watchdog / 路由动作。"""
from __future__ import annotations

import threading
import time

import pytest
from flask import Flask

from agent.tasks import hooks, model, recovery
from agent.tasks import service as tasks
from agent.tasks.service import TaskService


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
    tasks.reset_for_tests()
    tasks.register_resume_runner(None)
    monkeypatch.setattr(hooks, "_start_trace", lambda task_id, session_id: "")
    svc = TaskService(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "get_service", lambda: svc)
    yield svc
    tasks.register_resume_runner(None)
    tasks.reset_for_tests()


def _bind(svc, **kw):
    payload = {"session_id": "sess-1", "prompt": "do it", "turn_id": "turn-1"}
    payload.update(kw)
    res = svc.create(**payload)
    assert res["ok"], res
    tid = res["task_id"]
    assert svc.start(tid)["ok"]
    token = tasks.bind_task(tid, "")
    return tid, token


def test_checkpoint_roundtrip_and_sanitize(ledger, tmp_path):
    svc = ledger
    tid = "t-ckpt-1"
    assert svc.create(session_id="s", prompt="checkpoint", turn_id="t1", task_id=tid)["ok"]
    assert svc.write_checkpoint(tid, {"round_idx": 2, "messages": [{"role": "user", "content": "hi"}]})
    ck = svc.read_checkpoint(tid)
    assert ck["round_idx"] == 2 and ck["messages"][0]["content"] == "hi"
    assert str(tmp_path) in svc.checkpoint_path(tid)
    # 路径穿越类 task_id 不进入路径：文件名取数据库 rowid，未知任务用固定占位名
    p = svc.checkpoint_path("../../evil")
    assert p.startswith(svc.checkpoint_dir()) and ".." not in p[len(svc.checkpoint_dir()):]
    svc.delete_checkpoint(tid)
    assert svc.read_checkpoint(tid) is None


def test_checkpoint_oversize_marker(ledger):
    svc = ledger
    tid = "t-ckpt-2"
    assert svc.create(session_id="s", prompt="checkpoint oversize", turn_id="t1", task_id=tid)["ok"]
    assert svc.write_checkpoint(tid, {"round_idx": 1, "messages": ["x" * (5 * 1024 * 1024)]})
    ck = svc.read_checkpoint(tid)
    assert ck.get("oversize") is True and ck["round_idx"] == 1


def test_resume_prompt_contains_steps(ledger):
    svc = ledger
    res = svc.create(session_id="s", prompt="build the thing", turn_id="t1", task_id="t-rp")
    assert res["ok"]
    svc.start("t-rp")
    svc.step_begin("t-rp", step_id="s1", name="read_file", step_key="read_file:a")
    svc.step_finish("t-rp", "s1", status="succeeded", output_preview="content-ok")
    svc.step_begin("t-rp", step_id="s2", name="write_file", step_key="write_file:a")
    svc.step_finish("t-rp", "s2", status="failed", error_code="boom", error_class="fatal")
    svc.recover_startup(force_all=True)
    assert svc.get_task("t-rp")["block_reason"] == "process_lost"
    prompt = svc.resume_prompt("t-rp")
    assert "任务恢复" in prompt and "已成功步骤" in prompt and "read_file" in prompt
    assert "未完成/失败步骤" in prompt and "write_file" in prompt


def test_resume_runner_registry_and_launch(ledger):
    calls = []
    done = threading.Event()

    def fake_runner(task_id, session_id, prompt, turn_id):
        calls.append((task_id, session_id, prompt, turn_id))
        done.set()

    assert tasks.register_resume_runner(fake_runner) is True
    assert tasks.resume_runner_available() is True
    res = tasks.launch_task_resume("t-1", "s-1", "resume prompt", "turn-9")
    assert res["started"] is True
    assert done.wait(3.0)
    assert calls == [("t-1", "s-1", "resume prompt", "turn-9")]
    assert tasks.launch_task_resume("t-1", "s-1", "", "turn-9")["code"] == "no_prompt"
    tasks.register_resume_runner(None)
    assert tasks.resume_runner_available() is False
    assert tasks.launch_task_resume("t-1", "s-1", "x", "")["code"] == "runner_unavailable"


def test_trace_llm_stream_success_and_failure(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        def factory_ok():
            yield "a"
            yield "b"
        out = list(hooks.trace_llm_stream(factory_ok, 0, "model"))
        assert out == ["a", "b"]
        steps = svc.detail(tid)["steps"]
        assert steps[0]["kind"] == "llm" and steps[0]["status"] == "succeeded"

        def factory_bad():
            yield "a"
            raise RuntimeError("llm down")
        it = hooks.trace_llm_stream(factory_bad, 1, "model")
        assert next(it) == "a"
        with pytest.raises(RuntimeError):
            next(it)
        bad = [s for s in svc.detail(tid)["steps"] if s["step_id"] == "llm-r1"][0]
        assert bad["status"] == "failed" and bad["error_class"] == "fatal"
    finally:
        tasks.reset_task(token)


def test_trace_llm_stream_disabled_passthrough(ledger, monkeypatch):
    def factory():
        yield "x"
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    assert list(hooks.trace_llm_stream(factory, 0, "m")) == ["x"]


def test_write_llm_checkpoint_via_hooks(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        assert hooks.write_llm_checkpoint(3, [{"role": "tool", "content": "ok"}]) is True
        ck = svc.read_checkpoint(tid)
        assert ck["round_idx"] == 3 and ck["messages"][0]["role"] == "tool"
    finally:
        tasks.reset_task(token)


def test_end_workbench_task_on_cancel_finishes_and_clears_checkpoint(ledger):
    svc = ledger
    ctx = hooks.begin_workbench_task("sess-1", "turn-c", "hello")
    tid = ctx["task_id"]
    assert hooks.write_llm_checkpoint(0, [{"role": "user", "content": "hello"}])
    assert svc.cancel(tid, reason="user")["status"] == "cancelling"
    hooks.end_workbench_task(ctx, completed=True, answer="partial answer")
    task = svc.get_task(tid)
    assert task["status"] == "cancelled" and task["result_summary"] == "partial answer"
    assert svc.read_checkpoint(tid) is None


def test_attach_workbench_task(ledger):
    svc = ledger
    res = svc.create(session_id="sess-1", prompt="resume me", turn_id="turn-1")
    tid = res["task_id"]
    svc.start(tid)
    ctx = hooks.attach_workbench_task(tid, "sess-1")
    assert ctx["ok"] and tasks.current_task_id() == tid
    hooks.end_workbench_task(ctx, completed=True, answer="finished")
    assert svc.get_task(tid)["status"] == "succeeded"
    ctx2 = hooks.attach_workbench_task(tid, "sess-1")
    assert ctx2["ok"] is False and ctx2.get("start_error") == "not_running"


def test_start_watchdog_idempotent_and_stops(monkeypatch):
    calls = []
    monkeypatch.setattr(recovery, "watchdog_tick", lambda: calls.append(1) or {"ok": True})
    recovery.reset_watchdog_for_tests()
    try:
        assert recovery.start_watchdog(1.0) is True
        assert recovery.start_watchdog(1.0) is False
    finally:
        recovery.reset_watchdog_for_tests()


@pytest.fixture
def make_client(monkeypatch, tmp_path):
    def _make():
        import agent.server_auth as SA
        monkeypatch.setenv("CP_UI_TOKENS", "")
        monkeypatch.setenv("CP_UI_TOKENS_FILE", "")
        monkeypatch.delenv("FLASK_API_TOKEN", raising=False)
        monkeypatch.setattr(SA, "_AUTH_DISABLED_FOR_TEST", True)
        monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
        monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
        tasks.reset_for_tests()
        tasks.register_resume_runner(None)
        svc = TaskService(str(tmp_path / "tasks.db"))
        monkeypatch.setattr(tasks, "get_service", lambda: svc)
        app = Flask(__name__)
        app.config.update(TESTING=True)
        from agent.server_routes.routes_tasks import register_routes
        register_routes(app)
        return app.test_client(), svc
    yield _make
    tasks.register_resume_runner(None)
    tasks.reset_for_tests()


def test_routes_cancel_action(make_client):
    client, svc = make_client()
    tid = svc.create(session_id="s", prompt="x", turn_id="t")["task_id"]
    svc.start(tid)
    r = client.post("/api/session-tasks/" + tid + "/cancel", json={"cmd_id": "api-cancel-1"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] and body["status"] == "cancelling"
    r2 = client.post("/api/session-tasks/" + tid + "/cancel", json={"cmd_id": "api-cancel-1"})
    assert r2.status_code == 200 and r2.get_json()["replayed"] is True
    r3 = client.post("/api/session-tasks/" + tid + "/cancel", json={"cmd_id": "api-cancel-2"})
    assert r3.status_code == 200 and r3.get_json().get("already") is True
    assert client.post("/api/session-tasks/nope/cancel", json={}).status_code == 404


def test_routes_reconcile_action(make_client):
    client, svc = make_client()
    tid = svc.create(session_id="s", prompt="x", turn_id="t")["task_id"]
    svc.start(tid)
    svc.step_begin(tid, step_id="s1", kind="tool", name="write_file")
    svc.recover_startup(force_all=True)
    assert svc.get_task(tid)["block_reason"] == "needs_reconcile"
    r = client.post("/api/session-tasks/" + tid + "/steps/s1/reconcile",
                    json={"resolution": "succeeded", "cmd_id": "rec-1", "note": "manual check"})
    assert r.status_code == 200
    assert r.get_json()["ok"] and r.get_json()["status"] == "succeeded"
    r2 = client.post("/api/session-tasks/" + tid + "/steps/s1/reconcile",
                     json={"resolution": "failed"})
    assert r2.status_code == 409 and r2.get_json()["code"] == "step_not_reconcilable"
    r3 = client.post("/api/session-tasks/" + tid + "/steps/s1/reconcile", json={"resolution": "bad"})
    assert r3.status_code == 400 and r3.get_json()["code"] == "invalid_resolution"


def test_routes_resume_action_and_unavailable(make_client):
    client, svc = make_client()
    tid = svc.create(session_id="s", prompt="x", turn_id="t")["task_id"]
    svc.start(tid)
    svc.recover_startup(force_all=True)
    # 无 runner：409 resume_unavailable
    r = client.post("/api/session-tasks/" + tid + "/resume", json={})
    assert r.status_code == 409 and r.get_json()["code"] == "resume_unavailable"
    calls = []
    done = threading.Event()

    def fake_runner(task_id, session_id, prompt, turn_id):
        calls.append((task_id, session_id, prompt, turn_id))
        done.set()

    tasks.register_resume_runner(fake_runner)
    r = client.post("/api/session-tasks/" + tid + "/resume", json={"cmd_id": "resume-api-1"})
    assert r.status_code == 202, r.get_data(as_text=True)
    body = r.get_json()
    assert body["ok"] and body["started"] is True and body["status"] == "running"
    assert done.wait(3.0)
    assert calls[0][0] == tid and calls[0][1] == "s" and "任务恢复" in calls[0][2]
    assert calls[0][3] == "t"
    assert svc.get_task(tid)["status"] == "running"


def test_routes_actions_disabled_404(make_client, monkeypatch):
    client, svc = make_client()
    tid = svc.create(session_id="s", prompt="x", turn_id="t")["task_id"]
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    for path in ("/api/session-tasks/" + tid + "/cancel", "/api/session-tasks/" + tid + "/resume",
                 "/api/session-tasks/" + tid + "/steps/s1/reconcile"):
        r = client.post(path, json={})
        assert r.status_code == 404 and r.get_json()["code"] == "disabled"
