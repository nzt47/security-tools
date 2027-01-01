# -*- coding: utf-8 -*-
"""会话任务台账 Phase 0 补充测试（覆盖边界/错误分支与辅助函数）。"""
from __future__ import annotations

import json
import os

import pytest

from agent.tasks import model, recovery
from agent.tasks.service import (
    TaskService, bind_task, current_task_id, current_trace_id, enabled, get_service,
    reset_for_tests, reset_service_for_tests, reset_task, truthy,
)
from agent.tasks.store import (
    StoreUnavailable, TaskStore, fetch_events, fetch_step, fetch_steps, fetch_task,
    next_event_seq, rows_to_dicts,
)


def make(svc, **kw):
    payload = {"session_id": "sess-1", "prompt": "do the thing", "turn_id": "turn-1"}
    payload.update(kw)
    res = svc.create(**payload)
    assert res["ok"], res
    return res["task_id"]


@pytest.fixture
def svc(tmp_path):
    return TaskService(str(tmp_path / "tasks.db"))


def test_context_bind_and_reset():
    token = bind_task("t-1", "trace-1")
    assert current_task_id() == "t-1" and current_trace_id() == "trace-1"
    reset_task(token)
    assert current_task_id() == "" and current_trace_id() == ""
    reset_task(None)


def test_truthy_and_enabled(monkeypatch):
    assert truthy(True) and truthy("yes") and truthy(1) and not truthy("off") and not truthy(None)
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    assert enabled() is True
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "0")
    assert enabled() is False


def test_default_service_singleton_and_reset(monkeypatch, tmp_path):
    reset_for_tests()
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "default.db"))
    s1 = get_service()
    s2 = get_service()
    assert s1 is s2
    reset_service_for_tests()
    s3 = get_service()
    assert s3 is not s1
    reset_for_tests()


def test_session_serialization_rejects_second_start(tmp_path):
    svc = TaskService(str(tmp_path / "tasks.db"), serialize_sessions=True)
    a = make(svc, task_id="t-a", turn_id="turn-a")
    b = make(svc, task_id="t-b", turn_id="turn-b")
    assert svc.start(a)["ok"]
    res = svc.start(b)
    assert res["ok"] is False and res["code"] == "session_busy"
    assert svc.get_task(b)["status"] == "queued"
    assert svc.complete(a, delivered=True)["ok"]
    assert svc.start(b)["ok"]


def test_concurrent_conflict_observed_without_blocking(tmp_path, monkeypatch):
    """默认不强制串行：同会话第二个 start 仍成功，但要审计 task.concurrent_conflict（只观测）。"""
    seen = []
    monkeypatch.setattr(
        "agent.tasks.service._audit",
        lambda action, payload, status="ok": seen.append((action, payload, status)),
    )
    svc = TaskService(str(tmp_path / "tasks-conflict.db"))
    a = make(svc, task_id="t-a", turn_id="turn-a")
    b = make(svc, task_id="t-b", turn_id="turn-b")
    assert svc.start(a)["ok"]
    res = svc.start(b)
    assert res["ok"] is True, "serialize_sessions 默认关闭时不拦截"
    assert res.get("concurrent_conflict") == "t-a"
    assert svc.get_task(b)["status"] == "running"
    conflicts = [p for act, p, _ in seen if act == "task.concurrent_conflict"]
    assert len(conflicts) == 1
    assert conflicts[0]["task_id"] == "t-b" and conflicts[0]["other_task_id"] == "t-a"
    assert conflicts[0]["serialize_sessions"] is False
    c = make(svc, task_id="t-c", turn_id="turn-c", session_id="sess-2")
    assert svc.start(c)["ok"]
    assert len([p for act, p, _ in seen if act == "task.concurrent_conflict"]) == 1, "不同会话不算冲突"
    # 子代理子任务与父任务同 session 并发是常态：不计入冲突观测
    sub = make(svc, task_id="t-sub", turn_id="turn-sub", session_id="sess-2", kind="subagent")
    sub_res = svc.start(sub)
    assert sub_res["ok"] and "concurrent_conflict" not in sub_res
    assert len([p for act, p, _ in seen if act == "task.concurrent_conflict"]) == 1, "子代理并发不算同会话冲突"


def test_resume_dependency_blocked_is_rejected(svc):
    a = make(svc, task_id="t-a", turn_id="turn-a")
    b = make(svc, task_id="t-b", turn_id="turn-b", depends_on=[a])
    res = svc.resume(b)
    assert res["ok"] is False and res["code"] == "illegal_transition"
    assert svc.start(b)["code"] == "illegal_transition"
    assert svc.get_task(b)["status"] == "blocked"


def test_finish_cancel_and_expire_wrong_state(svc):
    tid = make(svc)
    start = svc.start(tid)
    assert start["ok"]
    assert svc.finish_cancel(tid)["code"] == "illegal_transition"
    assert svc.expire(tid, "x")["code"] == "illegal_transition"
    assert svc.get_task(tid)["status"] == "running"


def test_step_begin_not_running_and_cancelling(svc):
    tid = make(svc)
    res = svc.step_begin(tid, step_id="s1", name="x")
    assert res["ok"] is False and res["code"] == "not_running"
    svc.start(tid)
    svc.cancel(tid)
    res = svc.step_begin(tid, step_id="s1", name="x")
    assert res["ok"] is False and res["code"] == "cancel_in_progress"


def test_heartbeat_states(svc):
    tid = make(svc)
    assert svc.heartbeat(tid) is False
    assert svc.heartbeat("nope") is False
    svc.start(tid)
    assert svc.heartbeat(tid) is True
    assert svc.complete(tid, delivered=True)["ok"]
    assert svc.heartbeat(tid) is False


def test_sweep_does_not_expire_fresh(svc):
    tid = make(svc)
    task = svc.get_task(tid)
    r = svc.sweep(now=model.parse_iso(task["created_at"]))
    assert r["expired"] == [] and svc.get_task(tid)["status"] == "queued"


def test_list_filters_children_and_note(svc):
    p = make(svc, task_id="t-p", turn_id="turn-p")
    c = make(svc, task_id="t-c", turn_id="turn-c", parent_task_id=p, kind="subagent")
    assert [x["task_id"] for x in svc.children(p)] == [c]
    assert svc.children("nope") == []
    assert svc.list_tasks(kind="subagent")["total"] == 1
    out = svc.list_tasks(limit=1, offset=0)
    assert out["count"] == 1 and out["total"] == 2
    assert "任务库" in svc.system_prompt_note()


def test_blocked_detail_ttl_and_stale(tmp_path):
    svc = TaskService(str(tmp_path / "tasks.db"), lease_seconds=0)
    tid = make(svc)
    svc.start(tid)
    d = svc.detail(tid)
    assert d["stale"] is True and d["blocked"] is None
    svc.block(tid, "approval", detail="need approval", waiting_on=["approval:1"])
    d = svc.detail(tid)
    assert d["blocked"]["reason"] == "approval" and d["blocked"]["ttl_at"]
    assert svc.heartbeat(tid) is False


def test_store_helpers_and_error_paths(tmp_path, monkeypatch):
    path = str(tmp_path / "tasks.db")
    svc = TaskService(path)
    tid = make(svc)
    store = TaskStore(path)
    assert store._schema_ready is False
    with store.read() as conn:
        assert store._schema_ready is True
        assert rows_to_dicts(conn.execute("SELECT task_id FROM tasks").fetchall())[0]["task_id"] == tid
        assert fetch_task(conn, tid)["task_id"] == tid
        assert fetch_steps(conn, tid) == []
        assert fetch_step(conn, tid, "nope") is None
        events0 = fetch_events(conn, tid)
        assert len(events0) == 1 and events0[0]["type"] == "task.created"
        assert next_event_seq(conn, tid) == 2
    assert store.integrity_ok() is True
    store2 = TaskStore(path)
    store2.init_schema()
    store2.init_schema()
    with pytest.raises(StoreUnavailable):
        with store.write_tx() as conn:
            conn.execute("INSERT INTO no_such_table(x) VALUES(1)")
    with pytest.raises(KeyboardInterrupt):
        with store.write_tx() as conn:
            raise KeyboardInterrupt()
    def boom(*a, **k):
        raise OSError("no perms")
    monkeypatch.setattr("agent.tasks.store.os.makedirs", boom)
    with pytest.raises(StoreUnavailable):
        TaskStore(str(tmp_path / "x" / "y.db"))._connect()


def test_recovery_wrappers_and_payload(monkeypatch):
    class Bad:
        def recover_startup(self, force_all=True):
            raise RuntimeError("boom")
        def watchdog(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(recovery, "get_service", lambda: Bad())
    assert recovery.startup_scan()["ok"] is False
    assert recovery.watchdog_tick()["ok"] is False

    class Good:
        def recover_startup(self, force_all=True):
            return {"ok": True, "blocked": [], "cancelled": []}
        def watchdog(self):
            return {"ok": True, "blocked": [], "cancelled": []}

    monkeypatch.setattr(recovery, "get_service", lambda: Good())
    assert recovery.startup_scan()["ok"] is True
    assert recovery.watchdog_tick()["ok"] is True
    assert recovery._payload({"payload": "not-json"}) == {}
    assert recovery._payload({"payload": json.dumps({"a": 1})}) == {"a": 1}
    assert recovery._payload({"payload": "[]"}) == {}


def test_derive_task_state_all_events():
    events = [
        {"type": "task.created", "at": "t1", "to_status": "blocked",
         "payload": json.dumps({"block_reason": "dependency", "waiting_on": ["d1"]})},
        {"type": "task.dependency_satisfied", "at": "t2", "payload": "{}"},
        {"type": "task.started", "at": "t3", "payload": "{}"},
        {"type": "task.blocked", "at": "t4", "payload": json.dumps({"reason": "approval", "detail": "d", "waiting_on": ["a1"]})},
        {"type": "task.resumed", "at": "t5", "payload": "{}"},
        {"type": "task.cancel_requested", "at": "t6", "payload": "{}"},
        {"type": "task.cancelled", "at": "t7", "payload": json.dumps({"reason": "user", "summary": "partial"})},
        {"type": "task.completed", "at": "t8", "payload": json.dumps({"status": "partial", "unresolved_failures": 2, "warnings": 1, "summary": "s", "error_code": "unresolved_step_failures", "error_message": "m"})},
        {"type": "task.failed", "at": "t9", "payload": json.dumps({"code": "boom", "message": "bad"})},
    ]
    state = recovery.derive_task_state(events)
    assert state["status"] == "failed" and state["error_code"] == "boom"
    assert state["ended_at"] == "t9"
    s2 = recovery.derive_task_state(events[:7])
    assert s2["status"] == "cancelled" and s2["result_summary"] == "partial"
    s3 = recovery.derive_task_state(events[:5])
    assert s3["status"] == "running" and s3["resume_count"] == 1
    s4 = recovery.derive_task_state(events[:1])
    assert s4["status"] == "blocked" and s4["block_reason"] == "dependency"


def test_model_helper_functions():
    assert model.parse_iso("2027-01-01T00:00:00Z") is not None
    assert model.parse_iso("2027-01-01T00:00:00") is not None
    assert model.parse_iso("bad") is None and model.parse_iso("") is None
    assert model.preview({"a": 1}) == '{"a": 1}'
    assert model.preview("x" * 50, 10) == "x" * 10
    assert model.waiting_on_list('["a","b"]') == ["a", "b"]
    assert model.waiting_on_list("not-json") == ["not-json"]
    assert model.waiting_on_list(123) == []
    assert model.waiting_on_list("   ") == []
    assert model.step_key_for("web_fetch", {"url": "https://x/y"}).startswith("web_fetch:")
    assert model.step_key_for("run_command", {"command": "dir"}).startswith("run_command:")
    assert model.step_key_for("search", {"q": "abc"}).startswith("search:")
    assert model.step_key_for("custom", {"b": 2, "a": 1}).startswith("custom:")
    assert model.step_key_for("custom", {}) .startswith("custom:")
    assert model.classify_error_code("warning") == "warning"
    assert model.classify_error_code("timeout") == "retryable"
    assert model.classify_error_code("tool_timeout") == "retryable"
    assert model.classify_error_code("") == "fatal"
    assert model.classify_error_code("x", "timed out") == "fatal"
    assert model.classify_exception(ConnectionError("x"))["error_class"] == "retryable"
    assert model.classify_exception(RuntimeError("timed out"))["error_code"] == "timeout"
    assert model.classify_exception(RuntimeError("connection reset"))["error_class"] == "retryable"
    assert model.classify_exception(RuntimeError("429"))["error_class"] == "retryable"


def test_model_decide_error_branches():
    now = model.now_iso()
    base = {"status": "queued", "version": 1}
    with pytest.raises(model.TaskError) as e:
        model.decide(base, "start", {}, {"now": now, "deps_satisfied": False})
    assert e.value.code == "dependency_not_done"
    with pytest.raises(model.TaskError) as e:
        model.decide(base, "start", {}, {"now": now, "deps_satisfied": True, "session_busy": True})
    assert e.value.code == "session_busy"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "running"}, "dependency_settled", {}, {"now": now})
    assert e.value.code == "illegal_transition"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "blocked", "block_reason": "dependency"}, "dependency_settled", {}, {"now": now, "deps_settled": False})
    assert e.value.code == "dependency_not_done"
    with pytest.raises(model.TaskError) as e:
        model.decide(base, "resume", {}, {"now": now})
    assert e.value.code == "illegal_transition"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "blocked", "block_reason": "dependency"}, "resume", {}, {"now": now})
    assert e.value.code == "illegal_transition"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "running"}, "complete", {"delivered": False}, {"now": now})
    assert e.value.code == "no_deliverable"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "running"}, "finish_cancel", {}, {"now": now})
    assert e.value.code == "illegal_transition"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "running"}, "expire", {}, {"now": now})
    assert e.value.code == "illegal_transition"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "running"}, "nope", {}, {"now": now})
    assert e.value.code == "illegal_transition"
    with pytest.raises(model.TaskError) as e:
        model.decide({"status": "running"}, "complete", {}, {"now": now, "running_steps": 1})
    assert e.value.code == "steps_running"


def test_create_idempotent_and_duplicate_task(svc):
    r1 = svc.create(session_id="s", prompt="x", turn_id="t", task_id="t-x", cmd_id="c-x")
    assert r1["ok"]
    r2 = svc.create(session_id="s", prompt="x", turn_id="t", task_id="t-x", cmd_id="c-x")
    assert r2["replayed"] is True
    r3 = svc.create(session_id="s", prompt="x", turn_id="t", task_id="t-x", cmd_id="c-y")
    assert r3["ok"] is False and r3["code"] == "duplicate_task"


def test_parent_not_found(svc):
    res = svc.create(session_id="s", prompt="x", turn_id="t", parent_task_id="missing")
    assert res["ok"] is False and res["code"] == "parent_not_found"


def test_parent_failure_cascades_to_grandchild(svc):
    p = make(svc, task_id="t-p", turn_id="turn-p")
    svc.start(p)
    c = make(svc, task_id="t-c", turn_id="turn-c", parent_task_id=p)
    g = make(svc, task_id="t-g", turn_id="turn-g", parent_task_id=c)
    svc.fail(p, code="boom")
    assert svc.get_task(c)["status"] in ("cancelling", "cancelled")
    assert svc.get_task(g)["status"] == "cancelled"

def test_store_write_tx_initializes_and_integrity_failure(tmp_path, monkeypatch):
    path = str(tmp_path / "auto.db")
    store = TaskStore(path)
    with store.write_tx() as conn:
        conn.execute("SELECT 1")
    assert store._schema_ready is True
    def boom():
        raise RuntimeError("boom")
    monkeypatch.setattr(store, "read", boom)
    assert store.integrity_ok() is False
