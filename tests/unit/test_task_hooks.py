# -*- coding: utf-8 -*-
"""任务台账挂接助手 Phase 1 单测（fail-soft / 步骤记录 / abort / 工作台起止）。"""
from __future__ import annotations

import pytest

from agent.tasks import hooks, model
from agent.tasks import service as tasks
from agent.tasks.service import TaskService


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
    tasks.reset_for_tests()
    monkeypatch.setattr(hooks, "_start_trace", lambda task_id, session_id: "")
    svc = TaskService(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "get_service", lambda: svc)
    yield svc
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


def _unbind(token):
    tasks.reset_task(token)


def test_tool_step_records_success(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        out = hooks.tool_step_wrapper(lambda *a, **k: {"ok": True, "content": "hi"},
                                      ("read_file",), {"path": "a.py"})
        assert out["ok"] is True
        steps = svc.detail(tid)["steps"]
        assert len(steps) == 1
        s = steps[0]
        assert s["kind"] == "tool" and s["name"] == "read_file"
        assert s["status"] == "succeeded" and s["step_key"].startswith("read_file:")
        assert s["input_preview"] and s["duration_ms"] >= 0
    finally:
        _unbind(token)


def test_tool_step_failure_classified_and_partial(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        out = hooks.tool_step_wrapper(
            lambda *a, **k: {"ok": False, "code": "rate_limited", "error": "429"},
            ("web_search",), {"query": "x"})
        assert out["ok"] is False
        step = svc.detail(tid)["steps"][0]
        assert step["status"] == "failed" and step["error_code"] == "rate_limited"
        assert step["error_class"] == "retryable"
        res = svc.complete(tid, delivered=True, summary="partial")
        assert res["status"] == "partial"
    finally:
        _unbind(token)


def test_tool_exception_propagates_and_records(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        def boom(*a, **k):
            raise TimeoutError("slow")
        with pytest.raises(TimeoutError):
            hooks.tool_step_wrapper(boom, ("run_command",), {"command": "dir"})
        step = svc.detail(tid)["steps"][0]
        assert step["status"] == "failed" and step["error_class"] == "retryable"
    finally:
        _unbind(token)


def test_tool_step_noop_when_disabled_or_unbound(tmp_path, monkeypatch):
    tasks.reset_for_tests()
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    out = hooks.tool_step_wrapper(lambda *a, **k: {"ok": True}, ("x",), {})
    assert out == {"ok": True}
    assert hooks.llm_step_begin(0, 1, "m") == ""
    assert hooks.register_run_abort(lambda: None) is None
    # 开启但未绑定任务：仍直通且不创建任务库
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "none.db"))
    out = hooks.tool_step_wrapper(lambda *a, **k: {"ok": True}, ("x",), {})
    assert out == {"ok": True}
    assert not (tmp_path / "none.db").exists()


def test_tool_wrapper_ledger_failure_soft(ledger, monkeypatch):
    svc = ledger
    tid, token = _bind(svc)
    try:
        monkeypatch.setattr(svc, "step_begin", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
        out = hooks.tool_step_wrapper(lambda *a, **k: {"ok": True, "v": 1}, ("x",), {})
        assert out == {"ok": True, "v": 1}
        # 恢复 begin、让 finish 失败也不影响返回值
        monkeypatch.undo()
        monkeypatch.setattr(hooks, "_start_trace", lambda task_id, session_id: "")
        monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
        monkeypatch.setattr(tasks, "get_service", lambda: svc)
        monkeypatch.setattr(svc, "step_finish", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
        out2 = hooks.tool_step_wrapper(lambda *a, **k: {"ok": True, "v": 2}, ("y",), {})
        assert out2 == {"ok": True, "v": 2}
    finally:
        _unbind(token)


def test_llm_step_helpers_retry_attempt(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        sid = hooks.llm_step_begin(0, 1, "model-x")
        assert sid == "llm-r0"
        hooks.llm_step_finish(sid, ok=False, error_code="timeout", error_message="slow",
                              error_class="retryable")
        assert hooks.llm_step_begin(0, 1, "model-x") == ""  # 同 attempt 重复拒绝
        assert hooks.llm_step_begin(0, 2, "model-x") == "llm-r0"
        hooks.llm_step_finish(sid, ok=True)
        steps = svc.detail(tid)["steps"]
        assert len(steps) == 1 and steps[0]["attempt"] == 2 and steps[0]["status"] == "succeeded"
        assert "step.retried" in [e["type"] for e in svc.events(tid)]
    finally:
        _unbind(token)


def test_abort_registry_triggered_on_cancel(ledger):
    svc = ledger
    tid, token = _bind(svc)
    called = []
    hook = hooks.register_run_abort(lambda: called.append(1))
    assert hook is not None
    try:
        res = svc.cancel(tid)
        assert res["ok"] and res["status"] == "cancelling"
        assert called == [1]
        hooks.unregister_run_abort(hook)
        svc.finish_cancel(tid)
    finally:
        _unbind(token)


def test_begin_and_end_workbench_task_success(ledger):
    svc = ledger
    ctx = hooks.begin_workbench_task("sess-1", "turn-9", "hello")
    assert ctx["ok"] and ctx["task_id"]
    assert tasks.current_task_id() == ctx["task_id"]
    task = svc.get_task(ctx["task_id"])
    assert task["status"] == "running" and task["kind"] == "user"
    hooks.end_workbench_task(ctx, completed=True, answer="done")
    task2 = svc.get_task(ctx["task_id"])
    assert task2["status"] == "succeeded" and task2["result_summary"] == "done"
    assert tasks.current_task_id() == ""




def test_result_outcome_variants():
    assert hooks._result_outcome("x") == (True, "", "", "")
    assert hooks._result_outcome(None)[0] is True
    ok, code, msg, ecls = hooks._result_outcome(
        {"ok": False, "blocked": True, "error_code": "PERMISSION_DENIED", "error": "denied"})
    assert not ok and code == "PERMISSION_DENIED" and ecls == "fatal"
    ok, code, msg, ecls = hooks._result_outcome({"ok": "false", "code": "warning", "message": "m"})
    assert not ok and ecls == "warning"
    ok, code, msg, ecls = hooks._result_outcome({"ok": False, "error": "boom", "error_class": "retryable"})
    assert ecls == "retryable"
    assert hooks._result_outcome({"ok": True})[0] is True
    ok, code, msg, ecls = hooks._result_outcome({"ok": False})
    assert not ok and code == "tool_error"


def test_trace_llm_stream_generator_exit_and_call_failure(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        gen = hooks.trace_llm_stream(lambda: iter(["p1", "p2", "p3"]), 0, "m")
        assert next(gen) == "p1"
        gen.close()
        step = [s for s in svc.detail(tid)["steps"] if s["step_id"] == "llm-r0"][0]
        assert step["status"] == "succeeded"

        def bad_factory():
            raise RuntimeError("connect failed")

        it = hooks.trace_llm_stream(bad_factory, 1, "m")
        with pytest.raises(RuntimeError):
            next(it)
        step2 = [s for s in svc.detail(tid)["steps"] if s["step_id"] == "llm-r1"][0]
        assert step2["status"] == "failed"
    finally:
        tasks.reset_task(token)


def test_write_checkpoint_and_abort_noops(tmp_path, monkeypatch):
    tasks.reset_for_tests()
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    assert hooks.write_llm_checkpoint(0, []) is False
    assert hooks.register_run_abort(lambda: None) is None
    hooks.unregister_run_abort(None)
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "x.db"))
    assert hooks.write_llm_checkpoint(0, []) is False


def test_begin_task_session_busy_start_error_soft(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
    tasks.reset_for_tests()
    monkeypatch.setattr(hooks, "_start_trace", lambda task_id, session_id: "")
    svc = TaskService(str(tmp_path / "tasks.db"), serialize_sessions=True)
    monkeypatch.setattr(tasks, "get_service", lambda: svc)
    try:
        c1 = hooks.begin_workbench_task("s", "t1", "first")
        assert c1["ok"] and not c1.get("start_error")
        hooks.end_workbench_task(c1, completed=True, answer="done")
        assert svc.get_task(c1["task_id"])["status"] == "succeeded"
        hold = svc.create(session_id="s", prompt="hold", turn_id="hold")["task_id"]
        assert svc.start(hold)["ok"]
        c2 = hooks.begin_workbench_task("s", "t2", "second")
        assert c2["ok"] and c2.get("start_error") == "session_busy"
        hooks.end_workbench_task(c2, completed=True, answer="x")
        assert svc.get_task(c2["task_id"])["status"] == "cancelled"
    finally:
        tasks.reset_for_tests()


def test_begin_task_store_failure_soft(ledger, monkeypatch):
    monkeypatch.setattr(tasks, "get_service", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    ctx = hooks.begin_workbench_task("s", "t-z", "hi")
    assert ctx["ok"] is False and ctx["task_id"] == ""



def test_end_workbench_task_failed_and_cancelled(ledger):
    svc = ledger
    ctx = hooks.begin_workbench_task("sess-1", "turn-10", "hello")
    hooks.end_workbench_task(ctx, completed=False, error="exception:ValueError", answer="")
    assert svc.get_task(ctx["task_id"])["status"] == "failed"

    ctx2 = hooks.begin_workbench_task("sess-1", "turn-11", "hello2")
    hooks.end_workbench_task(ctx2, completed=False, error="client_disconnected", answer="part")
    t2 = svc.get_task(ctx2["task_id"])
    assert t2["status"] == "cancelled" and t2["result_summary"] == "part"

    ctx3 = hooks.begin_workbench_task("sess-1", "turn-12", "hello3")
    hooks.end_workbench_task(ctx3, completed=False, error="", answer="")
    assert svc.get_task(ctx3["task_id"])["status"] == "cancelled"


def test_begin_workbench_task_empty_prompt_soft(ledger):
    svc = ledger
    ctx = hooks.begin_workbench_task("sess-1", "turn-13", "   ")
    assert ctx == {"ok": False, "task_id": "", "trace_id": "", "token": None,
                   "service": None, "kind": "user"}
    assert svc.list_tasks()["total"] == 0


def test_begin_workbench_task_disabled_noop(ledger, monkeypatch):
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    ctx = hooks.begin_workbench_task("sess-1", "turn-14", "hi")
    assert ctx["ok"] is False and ctx["task_id"] == ""


def test_chat_stream_session_busy_precheck(tmp_path, monkeypatch):
    """CP_TASK_SESSION_SERIAL 开启时直接输入预检返回 409 载荷；默认关不拦（设计 §4.4）。"""
    from plugins import chat as C
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks-serial.db"))
    tasks.reset_for_tests()
    svc = TaskService(str(tmp_path / "tasks-serial.db"), serialize_sessions=True)
    monkeypatch.setattr(tasks, "get_service", lambda: svc)
    try:
        a = svc.create(session_id="sess-busy", prompt="long task", turn_id="t1")
        assert a["ok"]
        assert svc.start(a["task_id"])["ok"]
        assert svc.active_task_id("sess-busy") == a["task_id"]
        payload = C._chat_session_busy_response("sess-busy")
        assert payload and payload["code"] == "session_busy"
        assert payload["task_id"] == a["task_id"] and payload["current_task_id"] == a["task_id"]
        assert C._chat_session_busy_response("sess-idle") is None
        svc.complete(a["task_id"], delivered=True, summary="done")
        assert C._chat_session_busy_response("sess-busy") is None
        # 子代理子任务不算同会话冲突
        sub = svc.create(session_id="sess-sub", prompt="child", turn_id="t-sub", kind="subagent")
        assert sub["ok"] and svc.start(sub["task_id"])["ok"]
        assert C._chat_session_busy_response("sess-sub") is None
        # serialize_sessions 默认关闭：即使有运行中任务也不拦
        svc2 = TaskService(str(tmp_path / "tasks-serial2.db"))
        monkeypatch.setattr(tasks, "get_service", lambda: svc2)
        b = svc2.create(session_id="sess-off", prompt="x", turn_id="t2")
        assert b["ok"] and svc2.start(b["task_id"])["ok"]
        assert C._chat_session_busy_response("sess-off") is None
        # 台账关闭：不拦
        monkeypatch.setattr(tasks, "get_service", lambda: svc)
        c = svc.create(session_id="sess-busy2", prompt="x", turn_id="t3")
        assert c["ok"] and svc.start(c["task_id"])["ok"]
        monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "0")
        assert C._chat_session_busy_response("sess-busy2") is None
    finally:
        tasks.reset_for_tests()
