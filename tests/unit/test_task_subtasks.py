# -*- coding: utf-8 -*-
"""Phase 3：委派结果 → 当前任务子任务（fail-soft）单测。"""
from __future__ import annotations

import pytest

from agent.tasks import hooks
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


class _Ctx:
    def __init__(self, goal="", task_id="", delegation_id=""):
        self.goal = goal
        self.task_id = task_id
        self.delegation_id = delegation_id


class _Outcome:
    def __init__(self, ok, delegation_id="", trace_id="", error_code="", error="", summary=""):
        self.ok = ok
        self.delegation_id = delegation_id
        self.trace_id = trace_id
        self.error_code = error_code
        self.error = error
        self.summary = summary


def _bind(svc):
    tid = svc.create(session_id="sess-1", prompt="parent job", turn_id="turn-1")["task_id"]
    assert svc.start(tid)["ok"]
    return tid, tasks.bind_task(tid, "")


def test_record_subagent_success_creates_child(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        ok = hooks.record_subagent_outcome(
            _Ctx("research topic", "board-t1", "d1"),
            _Outcome(True, "d1", "tr-1", summary="done research"), "researcher", "tool")
        assert ok is True
        children = svc.children(tid)
        assert len(children) == 1
        c = children[0]
        assert c["parent_task_id"] == tid and c["kind"] == "subagent"
        assert c["status"] == "succeeded" and c["result_summary"] == "done research"
        assert c["trace_id"] == "tr-1"
        res = svc.complete(tid, delivered=True, summary="parent done")
        assert res["status"] == "succeeded"
    finally:
        tasks.reset_task(token)


def test_failed_subagent_makes_parent_partial(ledger):
    svc = ledger
    tid, token = _bind(svc)
    try:
        ok = hooks.record_subagent_outcome(
            _Ctx("bad task", "board-t2", "d2"),
            _Outcome(False, "d2", error_code="E_SUBAGENT_TIMEOUT", error="timeout"), "worker", "fan_out")
        assert ok is True
        children = svc.children(tid)
        assert children[0]["status"] == "failed" and children[0]["error_code"] == "E_SUBAGENT_TIMEOUT"
        res = svc.complete(tid, delivered=True, summary="parent done")
        assert res["status"] == "partial" and res["unresolved_failures"] == 1
        assert svc.get_task(tid)["error_code"] == "failed_children"
    finally:
        tasks.reset_task(token)


def test_subagent_start_bypasses_session_serialization(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
    tasks.reset_for_tests()
    svc = TaskService(str(tmp_path / "tasks.db"), serialize_sessions=True)
    parent = svc.create(session_id="s", prompt="p", turn_id="t")["task_id"]
    assert svc.start(parent)["ok"]
    child = svc.create(session_id="s", prompt="child", turn_id="t", kind="subagent",
                       parent_task_id=parent)["task_id"]
    assert svc.start(child)["ok"]
    other = svc.create(session_id="s", prompt="other", turn_id="t2")["task_id"]
    assert svc.start(other)["code"] == "session_busy"
    tasks.reset_for_tests()


def test_record_subagent_no_task_or_disabled_is_noop(ledger, monkeypatch, tmp_path):
    svc = ledger
    # 无当前任务绑定：不写任何任务
    assert hooks.record_subagent_outcome(_Ctx("g"), _Outcome(True), "w") is False
    assert svc.list_tasks()["total"] == 0
    tid, token = _bind(svc)
    try:
        monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
        assert hooks.record_subagent_outcome(_Ctx("g"), _Outcome(True), "w") is False
        assert svc.children(tid) == []
    finally:
        tasks.reset_task(token)
