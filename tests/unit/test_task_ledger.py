# -*- coding: utf-8 -*-
"""会话任务台账 Phase 0 单测（agent/tasks）。

覆盖：创建校验、状态机合法/非法迁移、步骤与失败聚合、回收/解除、
依赖传播、取消/完成幂等与竞态、恢复扫描/崩溃循环、TTL、查询与重建。
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import timedelta

import pytest

from agent.tasks import model, recovery
from agent.tasks.service import TaskService, enabled
from agent.tasks.store import StoreUnavailable


@pytest.fixture
def svc(tmp_path):
    return TaskService(str(tmp_path / "tasks.db"))


def make(svc, **kw):
    payload = {"session_id": "sess-1", "prompt": "do the thing", "turn_id": "turn-1"}
    payload.update(kw)
    res = svc.create(**payload)
    assert res["ok"], res
    return res["task_id"]


def start(svc, tid, **kw):
    res = svc.start(tid, **kw)
    assert res["ok"], res
    return res


def ev_types(svc, tid):
    return [e["type"] for e in svc.events(tid)]


# ── 创建校验 ────────────────────────────────────────────────

def test_enabled_flag_default_off(monkeypatch):
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    assert enabled() is False


def test_create_rejects_empty_prompt(svc):
    res = svc.create(session_id="s", prompt="   ", turn_id="t")
    assert res["ok"] is False and res["code"] == "empty_input"
    assert svc.list_tasks()["total"] == 0


def test_create_rejects_too_long_prompt(svc):
    res = svc.create(session_id="s", prompt="x" * (model.HARD_MAX_PROMPT_CHARS + 1), turn_id="t")
    assert res["ok"] is False and res["code"] == "input_too_long"


def test_create_requires_session(svc):
    res = svc.create(session_id="", prompt="x", turn_id="t")
    assert res["ok"] is False and res["code"] == "invalid_session"


def test_create_preview_hash_and_title(svc):
    prompt = "第一行\n" + "x" * 600
    tid = make(svc, prompt=prompt)
    task = svc.get_task(tid)
    assert task["prompt_preview"] == prompt[:model.MAX_PROMPT_PREVIEW]
    assert task["input_hash"] == model.hash_text(prompt)
    assert task["title"] == "第一行"
    assert task["status"] == "queued"


def test_create_reports_missing_dependency(svc):
    res = svc.create(session_id="s", prompt="x", turn_id="t", depends_on=["nope"])
    assert res["ok"] is False and res["code"] == "dependency_unknown"


def test_create_rejects_self_cycle(svc):
    res = svc.create(session_id="s", prompt="x", turn_id="t", task_id="t-self", depends_on=["t-self"])
    assert res["ok"] is False and res["code"] == "dependency_cycle"


# ── 正常路径与非法迁移 ───────────────────────────────────────

def test_happy_path_succeeds(svc):
    tid = make(svc)
    start(svc, tid)
    assert svc.step_begin(tid, step_id="st1", kind="tool", name="read_file",
                          step_key="read_file:abc", input_hash="h", input_preview="p")["ok"]
    assert svc.step_finish(tid, "st1", status="succeeded", output_preview="ok", duration_ms=12)["ok"]
    res = svc.complete(tid, delivered=True, summary="done")
    assert res["ok"] and res["status"] == "succeeded"
    task = svc.get_task(tid)
    assert task["status"] == "succeeded" and task["unresolved_failures"] == 0
    types = ev_types(svc, tid)
    assert types == ["task.created", "task.started", "step.started", "step.succeeded", "task.completed"]
    detail = svc.detail(tid)
    assert detail["task"]["status"] == "succeeded" and len(detail["steps"]) == 1


def test_illegal_transitions_do_not_mutate(svc):
    tid = make(svc)
    assert svc.complete(tid, delivered=True)["code"] == "illegal_transition"
    assert svc.block(tid, "need_user", waiting_on=["user"])["code"] == "illegal_transition"
    start(svc, tid)
    v = svc.get_task(tid)["version"]
    assert svc.start(tid)["code"] == "illegal_transition"
    assert svc.get_task(tid)["version"] == v
    assert svc.complete(tid, delivered=True)["ok"]
    assert svc.fail(tid, code="x")["code"] == "already_terminal"
    assert svc.complete(tid, delivered=True)["code"] == "already_terminal"
    assert svc.get_task(tid)["status"] == "succeeded"


def test_complete_without_deliverable_fails(svc):
    tid = make(svc)
    start(svc, tid)
    res = svc.complete(tid, delivered=False)
    assert res["ok"] and res["status"] == "failed"
    assert svc.get_task(tid)["error_code"] == "no_deliverable"


def test_complete_requires_no_running_steps(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="st1", name="x")
    res = svc.complete(tid, delivered=True)
    assert res["ok"] is False and res["code"] == "steps_running"
    svc.step_finish(tid, "st1", status="succeeded")
    assert svc.complete(tid, delivered=True)["status"] == "succeeded"


# ── 失败聚合 / 解除 ─────────────────────────────────────────

def test_unresolved_step_failure_makes_partial(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="st1", name="write_file", step_key="write_file:/a.py")
    svc.step_finish(tid, "st1", status="failed", error_code="timeout_uncertain",
                    error_class="fatal", error_message="timed out")
    res = svc.complete(tid, delivered=True, summary="delivered with warning")
    assert res["status"] == "partial" and res["unresolved_failures"] == 1
    task = svc.get_task(tid)
    assert task["error_code"] == "unresolved_step_failures"
    detail = svc.detail(tid)
    assert [s["step_id"] for s in detail["failed_steps"]] == ["st1"]


def test_warning_failure_does_not_block_success(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="st1", name="memory_write", kind="tool")
    svc.step_finish(tid, "st1", status="failed", error_code="warning", error_class="warning")
    res = svc.complete(tid, delivered=True)
    assert res["status"] == "succeeded" and res["warnings"] == 1
    assert svc.get_task(tid)["unresolved_failures"] == 0


def test_later_success_same_step_key_resolves_failure(svc):
    tid = make(svc)
    start(svc, tid)
    key = model.step_key_for("edit_file", {"path": "src/a.py"})
    svc.step_begin(tid, step_id="s1", name="edit_file", step_key=key)
    svc.step_finish(tid, "s1", status="failed", error_code="not_found", error_class="fatal")
    svc.step_begin(tid, step_id="s2", name="edit_file", step_key=key)
    svc.step_finish(tid, "s2", status="succeeded")
    detail = svc.detail(tid)
    by_id = {s["step_id"]: s for s in detail["steps"]}
    assert by_id["s1"]["resolved_by"] == "s2"
    res = svc.complete(tid, delivered=True)
    assert res["status"] == "succeeded" and res["unresolved_failures"] == 0


def test_different_step_key_does_not_resolve(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", name="edit_file", step_key="edit_file:a")
    svc.step_finish(tid, "s1", status="failed", error_code="boom", error_class="fatal")
    svc.step_begin(tid, step_id="s2", name="edit_file", step_key="edit_file:b")
    svc.step_finish(tid, "s2", status="succeeded")
    res = svc.complete(tid, delivered=True)
    assert res["status"] == "partial"


def test_reconcile_only_uncertain_steps(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", name="x")
    svc.step_finish(tid, "s1", status="failed", error_code="boom", error_class="fatal")
    res = svc.reconcile(tid, "s1", "succeeded")
    assert res["ok"] is False and res["code"] == "step_not_reconcilable"
    assert svc.reconcile(tid, "s1", "bad")["code"] == "invalid_resolution"


# ── 步骤边界 ────────────────────────────────────────────────

def test_step_retry_uses_same_step_and_increments_attempt(svc):
    tid = make(svc)
    start(svc, tid)
    assert svc.step_begin(tid, step_id="s1", name="read_file", attempt=1)["ok"]
    assert svc.step_begin(tid, step_id="s1", name="read_file", attempt=1)["code"] == "step_already_started"
    assert svc.step_begin(tid, step_id="s1", name="read_file", attempt=2)["ok"]
    assert svc.step_finish(tid, "s1", status="failed", error_code="timeout", error_class="retryable")["ok"]
    assert svc.step_begin(tid, step_id="s1", name="read_file", attempt=3)["ok"]
    assert svc.step_finish(tid, "s1", status="succeeded")["ok"]
    detail = svc.detail(tid)
    assert detail["steps"][0]["attempt"] == 3 and detail["steps"][0]["status"] == "succeeded"
    assert "step.retried" in ev_types(svc, tid)
    assert svc.complete(tid, delivered=True)["status"] == "succeeded"


def test_step_finish_twice_rejected(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", name="x")
    assert svc.step_finish(tid, "s1", status="succeeded")["ok"]
    res = svc.step_finish(tid, "s1", status="succeeded")
    assert res["ok"] is False and res["code"] == "step_not_running"


def test_max_steps_guard(svc, monkeypatch):
    tid = make(svc)
    start(svc, tid)
    monkeypatch.setattr("agent.tasks.service.MAX_STEPS_PER_TASK", 2)
    assert svc.step_begin(tid, step_id="s1", name="x")["ok"]
    assert svc.step_begin(tid, step_id="s2", name="x")["ok"]
    res = svc.step_begin(tid, step_id="s3", name="x")
    assert res["ok"] is False and res["code"] == "max_steps"


# ── 取消 / 完成 / 幂等 / 竞态 ────────────────────────────────

def test_cancel_queued_is_idempotent(svc):
    tid = make(svc)
    res = svc.cancel(tid, cmd_id="cancel-1", reason="user")
    assert res["ok"] and res["status"] == "cancelled"
    again = svc.cancel(tid, cmd_id="cancel-1", reason="user")
    assert again["replayed"] is True and again["status"] == "cancelled"
    other = svc.cancel(tid, cmd_id="cancel-2")
    assert other["ok"] is False and other["code"] == "already_terminal"
    assert svc.get_task(tid)["status"] == "cancelled"
    assert ev_types(svc, tid).count("task.cancelled") == 1


def test_cancel_running_and_finish_cancel(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", name="x")
    res = svc.cancel(tid, cmd_id="cancel-1")
    assert res["status"] == "cancelling"
    assert svc.cancel(tid, cmd_id="cancel-2")["already"] is True
    assert svc.complete(tid, delivered=True)["code"] == "cancel_in_progress"
    assert svc.fail(tid, code="boom")["code"] == "cancel_in_progress"
    fin = svc.finish_cancel(tid, summary="partial result", cmd_id="finish-1")
    assert fin["ok"] and fin["status"] == "cancelled"
    detail = svc.detail(tid)
    assert detail["task"]["status"] == "cancelled"
    assert detail["task"]["result_summary"] == "partial result"
    assert detail["steps"][0]["status"] == "cancelled"
    assert svc.cancel(tid, cmd_id="cancel-3")["code"] == "already_terminal"


def test_cancel_blocked_direct(svc):
    tid = make(svc)
    start(svc, tid)
    assert svc.block(tid, "need_user", waiting_on=["user"])["status"] == "blocked"
    res = svc.cancel(tid)
    assert res["ok"] and res["status"] == "cancelled"


def test_complete_then_cancel_is_rejected(svc):
    tid = make(svc)
    start(svc, tid)
    assert svc.complete(tid, delivered=True)["status"] == "succeeded"
    res = svc.cancel(tid)
    assert res["ok"] is False and res["code"] == "already_terminal"
    assert res["current_status"] == "succeeded"
    assert svc.get_task(tid)["status"] == "succeeded"


def test_cancel_then_complete_is_rejected(svc):
    tid = make(svc)
    start(svc, tid)
    assert svc.cancel(tid)["status"] == "cancelling"
    res = svc.complete(tid, delivered=True)
    assert res["ok"] is False and res["code"] == "cancel_in_progress"
    assert svc.finish_cancel(tid)["status"] == "cancelled"


def test_same_cmd_id_replay_does_not_duplicate_events(svc):
    tid = make(svc)
    r1 = svc.start(tid, cmd_id="start-1")
    n1 = len(svc.events(tid))
    r2 = svc.start(tid, cmd_id="start-1")
    assert r1["ok"] and r2["replayed"] is True and r2["version"] == r1["version"]
    assert len(svc.events(tid)) == n1


def test_rejected_command_is_replayed_as_rejection(svc):
    tid = make(svc)
    r1 = svc.start(tid, cmd_id="start-1")
    r2 = svc.start(tid, cmd_id="start-2")
    assert r1["ok"] and r2["ok"] is False and r2["code"] == "illegal_transition"
    r3 = svc.start(tid, cmd_id="start-2")
    assert r3["replayed"] is True and r3["code"] == "illegal_transition"


def test_expected_version_conflict(svc):
    tid = make(svc)
    res = svc.start(tid, expected_version=0)
    assert res["ok"] is False and res["code"] == "version_conflict"
    assert svc.get_task(tid)["status"] == "queued"
    assert svc.start(tid, expected_version=1)["ok"]


def test_concurrent_complete_and_cancel_have_one_terminal_event(svc):
    for i in range(4):
        tid = make(svc, turn_id="turn-race-%d" % i)
        start(svc, tid)
        results = {}

        def do_complete():
            results["complete"] = svc.complete(tid, delivered=True, summary="ok",
                                               cmd_id="race-complete-%d" % i)

        def do_cancel():
            results["cancel"] = svc.cancel(tid, reason="user", cmd_id="race-cancel-%d" % i,
                                           cascade=False)

        threads = [threading.Thread(target=do_complete), threading.Thread(target=do_cancel)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        task = svc.get_task(tid)
        if task["status"] == "cancelling":
            svc.finish_cancel(tid, cmd_id="race-finish-%d" % i)
        assert svc.get_task(tid)["status"] in ("succeeded", "cancelled")
        terminals = [e for e in svc.events(tid) if e["type"] in ("task.completed", "task.cancelled")]
        assert len(terminals) == 1


# ── 恢复 / 崩溃循环 ─────────────────────────────────────────

def test_recovery_marks_running_blocked_and_requires_confirm_after_two_crashes(svc):
    tid = make(svc)
    start(svc, tid)
    r = svc.recover_startup(force_all=True)
    assert tid in r["blocked"]
    task = svc.get_task(tid)
    assert task["status"] == "blocked" and task["block_reason"] == "process_lost"
    assert svc.resume(tid, cmd_id="resume-1")["ok"]
    assert svc.get_task(tid)["resume_count"] == 1
    svc.recover_startup(force_all=True)
    res = svc.resume(tid, cmd_id="resume-2")
    assert res["ok"] is False and res["code"] == "crash_loop_confirm_required"
    assert svc.resume(tid, cmd_id="resume-3", confirm_crash_loop=True)["ok"]


def test_recovery_uncertain_step_requires_reconcile_before_resume(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", kind="tool", name="write_file")
    r = svc.recover_startup(force_all=True)
    assert tid in r["blocked"]
    task = svc.get_task(tid)
    assert task["status"] == "blocked" and task["block_reason"] == "needs_reconcile"
    detail = svc.detail(tid)
    assert detail["steps"][0]["status"] == "uncertain"
    res = svc.resume(tid)
    assert res["ok"] is False and res["code"] == "needs_reconcile"
    assert svc.reconcile(tid, "s1", "succeeded", cmd_id="rec-1")["ok"]
    assert svc.resume(tid, cmd_id="resume-1")["ok"]
    assert svc.get_task(tid)["status"] == "running"


def test_recovery_llm_step_interrupted_does_not_require_reconcile(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", kind="llm", name="llm")
    svc.recover_startup(force_all=True)
    task = svc.get_task(tid)
    assert task["block_reason"] == "process_lost"
    assert svc.detail(tid)["steps"][0]["status"] == "interrupted"
    assert svc.resume(tid)["ok"]


def test_recovery_finishes_cancelling_tasks(svc):
    tid = make(svc)
    start(svc, tid)
    svc.cancel(tid)
    r = svc.recover_startup(force_all=True)
    assert tid in r["cancelled"]
    assert svc.get_task(tid)["status"] == "cancelled"


def test_watchdog_respects_fresh_heartbeat_and_blocks_stale(tmp_path):
    svc = TaskService(str(tmp_path / "tasks.db"), lease_seconds=30)
    tid = make(svc)
    start(svc, tid)
    r = svc.watchdog()
    assert r["blocked"] == [] and r["skipped"] == 1
    svc_stale = TaskService(str(tmp_path / "tasks.db"), lease_seconds=0)
    r = svc_stale.watchdog()
    assert tid in r["blocked"]
    assert svc_stale.get_task(tid)["status"] == "blocked"


# ── 依赖传播 ────────────────────────────────────────────────

def test_dependency_failure_propagates_to_parent(svc):
    a = make(svc, task_id="t-a", turn_id="turn-a")
    b = make(svc, task_id="t-b", turn_id="turn-b", depends_on=[a])
    assert svc.get_task(b)["status"] == "blocked" and svc.get_task(b)["block_reason"] == "dependency"
    start(svc, a)
    assert svc.fail(a, code="boom")["ok"]
    task_b = svc.get_task(b)
    assert task_b["status"] == "failed" and task_b["error_code"] == "dependency_failed"


def test_dependency_success_unblocks_parent(svc):
    a = make(svc, task_id="t-a", turn_id="turn-a")
    b = make(svc, task_id="t-b", turn_id="turn-b", depends_on=[a])
    start(svc, a)
    assert svc.complete(a, delivered=True)["status"] == "succeeded"
    task_b = svc.get_task(b)
    assert task_b["status"] == "queued" and task_b["block_reason"] == ""
    assert svc.start(b)["ok"]


def test_dependency_continue_policy_allows_partial_only(svc):
    a = make(svc, task_id="t-a", turn_id="turn-a")
    start(svc, a)
    assert svc.fail(a, code="boom")["ok"]
    b = make(svc, task_id="t-b", turn_id="turn-b", depends_on=[a], on_failure="continue")
    assert svc.get_task(b)["status"] == "queued"
    start(svc, b)
    res = svc.complete(b, delivered=True)
    assert res["status"] == "partial" and res["unresolved_failures"] == 1


def test_pending_children_block_complete_and_failed_child_makes_partial(svc):
    p = make(svc, task_id="t-p", turn_id="turn-p")
    start(svc, p)
    c = make(svc, task_id="t-c", turn_id="turn-c", parent_task_id=p)
    res = svc.complete(p, delivered=True)
    assert res["ok"] is False and res["code"] == "children_pending"
    start(svc, c)
    svc.fail(c, code="boom")
    res = svc.complete(p, delivered=True)
    assert res["status"] == "partial"
    assert svc.get_task(p)["error_code"] == "failed_children"


def test_parent_failure_cascades_cancel_to_children(svc):
    p = make(svc, task_id="t-p", turn_id="turn-p")
    start(svc, p)
    c = make(svc, task_id="t-c", turn_id="turn-c", parent_task_id=p)
    start(svc, c)
    svc.fail(p, code="boom")
    task_c = svc.get_task(c)
    assert task_c["status"] in ("cancelling", "cancelled")
    assert svc.complete(c, delivered=True)["code"] in ("cancel_in_progress", "illegal_transition")


# ── 阻塞 / TTL ──────────────────────────────────────────────

def test_block_requires_waiting_on(svc):
    tid = make(svc)
    start(svc, tid)
    res = svc.block(tid, "need_user", waiting_on=[])
    assert res["ok"] is False and res["code"] == "invalid_waiting_on"
    assert svc.block(tid, "dependency", waiting_on=["x"])["code"] == "invalid_block_reason"


def test_sweep_expires_queue_ttl(tmp_path):
    svc = TaskService(str(tmp_path / "tasks.db"), queue_ttl_seconds=10)
    tid = make(svc)
    task = svc.get_task(tid)
    due = model.parse_iso(task["created_at"]) + timedelta(seconds=11)
    r = svc.sweep(now=due)
    assert tid in r["expired"]
    task = svc.get_task(tid)
    assert task["status"] == "failed" and task["error_code"] == "queue_timeout"


def test_sweep_expires_blocked_ttl_but_not_need_user(tmp_path):
    svc = TaskService(str(tmp_path / "tasks.db"), blocked_ttl_seconds=10)
    tid = make(svc, task_id="t-approval", turn_id="turn-a")
    start(svc, tid)
    svc.block(tid, "approval", waiting_on=["approval:1"])
    due = model.parse_iso(svc.get_task(tid)["updated_at"]) + timedelta(seconds=11)
    assert tid in svc.sweep(now=due)["expired"]
    assert svc.get_task(tid)["error_code"] == "blocked_timeout"

    tid2 = make(svc, task_id="t-user", turn_id="turn-u", session_id="sess-2")
    start(svc, tid2)
    svc.block(tid2, "need_user", waiting_on=["user"])
    far = model.parse_iso(svc.get_task(tid2)["updated_at"]) + timedelta(days=7)
    svc.sweep(now=far)
    assert svc.get_task(tid2)["status"] == "blocked"


def test_need_user_block_can_resume(svc):
    tid = make(svc)
    start(svc, tid)
    assert svc.block(tid, "need_user", waiting_on=["user"])["status"] == "blocked"
    res = svc.resume(tid)
    assert res["ok"] and res["status"] == "running"


# ── 查询 / 摘要 / 重建 / 存储不可用 ─────────────────────────

def test_list_summary_detail(svc):
    t1 = make(svc, task_id="t-1", turn_id="turn-1")
    t2 = make(svc, task_id="t-2", turn_id="turn-2")
    start(svc, t1)
    summary = svc.summary()
    assert summary["counts"]["queued"] == 1 and summary["counts"]["running"] == 1
    assert summary["open_tasks"] == 2
    listing = svc.list_tasks(statuses=["running"])
    assert listing["total"] == 1 and listing["tasks"][0]["task_id"] == t1
    assert svc.list_tasks(session_id="sess-1")["total"] == 2
    detail = svc.detail(t1)
    assert detail["task"]["status"] == "running" and detail["steps"] == []
    assert svc.detail("nope") is None


def test_projection_rebuild_from_events(svc):
    tid = make(svc)
    start(svc, tid)
    svc.step_begin(tid, step_id="s1", name="x")
    svc.step_finish(tid, "s1", status="failed", error_code="boom", error_class="fatal")
    assert svc.complete(tid, delivered=True)["status"] == "partial"
    path = svc.store.path
    conn = sqlite3.connect(path)
    conn.execute("UPDATE tasks SET status='queued', error_code='', ended_at='' WHERE task_id=?", (tid,))
    conn.commit()
    conn.close()
    check = recovery.check_projection(path)
    assert check["ok"] is False and check["diff_count"] >= 1
    assert recovery.rebuild_projection(path)["ok"]
    assert svc.get_task(tid)["status"] == "partial"
    assert svc.get_task(tid)["error_code"] == "unresolved_step_failures"
    assert recovery.check_projection(path)["ok"] is True


def test_store_unavailable_raises(tmp_path):
    with pytest.raises(StoreUnavailable):
        TaskService(str(tmp_path))


def test_classify_and_step_key():
    assert model.classify_exception(TimeoutError("x"))["error_class"] == "retryable"
    assert model.classify_exception(ValueError("bad"))["error_class"] == "fatal"
    assert model.classify_error_code("rate_limited") == "retryable"
    assert model.classify_error_code("invalid_input") == "fatal"
    k1 = model.step_key_for("read_file", {"path": "src/a.py"})
    k2 = model.step_key_for("read_file", {"path": "src/a.py"})
    k3 = model.step_key_for("read_file", {"path": "src/b.py"})
    k4 = model.step_key_for("read_file", {"path": "src\\a.py"})
    assert k1 == k2 and k1 != k3 and k1 == k4
    assert model.step_key_for("read_file", {"path": "a.py"}).startswith("read_file:")
