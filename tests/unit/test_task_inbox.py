# -*- coding: utf-8 -*-
"""收件箱排队可见（任务台账 Phase 3）：enqueue 建 queued 任务 / cancel 同步 / 先 start 后 pop。"""
from __future__ import annotations

import threading
import time

import pytest

from agent import session_inbox as si
from agent.tasks import service as tasks
from agent.tasks.service import TaskService


def _patch_inbox(monkeypatch, tmp_path):
    monkeypatch.setattr(si, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.setattr(si, "_active", {})
    monkeypatch.setattr(si, "_draining", set())
    monkeypatch.setattr(si, "_results", {})
    monkeypatch.setattr(si, "_events", {})
    monkeypatch.setattr(si, "_runner", None)
    monkeypatch.setattr(si, "_worker", None)
    monkeypatch.setattr(si, "ensure_worker", lambda: False)


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
    tasks.reset_for_tests()
    svc = TaskService(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "get_service", lambda: svc)
    _patch_inbox(monkeypatch, tmp_path)
    yield svc
    tasks.reset_for_tests()


def _drain_in_thread(session_id="sess-a"):
    th = threading.Thread(target=si._drain_session, args=(session_id,), daemon=True)
    th.start()
    return th


def test_enqueue_creates_visible_queued_task(inbox):
    svc = inbox
    item = si.enqueue("sess-a", {"prompt": "今晚总结", "task_name": "日报"})
    tid = item["ledger_task_id"]
    assert tid and item["task_id"] == "", "台账任务 id 与计划任务 id 分开存，互不覆盖"
    task = svc.get_task(tid)
    assert task["status"] == "queued" and task["kind"] == "inbox"
    assert task["session_id"] == "sess-a" and task["title"] == "日报"
    assert si.pending("sess-a")[0]["ledger_task_id"] == tid
    listed = svc.list_tasks(statuses=["queued"])
    assert [t["task_id"] for t in listed["tasks"]] == [tid]
    assert svc.summary()["counts"].get("queued") == 1


def test_drainer_starts_task_before_pop(inbox):
    svc = inbox
    seen = {}

    def runner(item):
        seen["prompt"] = item["prompt"]
        seen["ledger"] = item["ledger_task_id"]
        seen["task_status"] = (svc.get_task(item["ledger_task_id"]) or {}).get("status")
        seen["pending"] = si.pending("sess-a")
        return {"ok": True, "session_id": "sess-a", "answer": "done"}

    si.register_runner(runner)
    item = si.enqueue("sess-a", {"prompt": "p1"})
    th = _drain_in_thread("sess-a")
    th.join(timeout=5)
    assert seen["prompt"] == "p1"
    assert seen["ledger"] == item["ledger_task_id"]
    assert seen["task_status"] == "running", "runner 开始时任务已 start（先 start 后 pop）"
    assert seen["pending"] == [], "runner 开始时条目已出队"
    assert svc.get_task(item["ledger_task_id"])["status"] == "running"
    # 真实 runner 由工作台收口；假 runner 直接调用服务收口，验证队列结果映射仍正常
    assert svc.complete(item["ledger_task_id"], delivered=True, summary="done")["status"] == "succeeded"
    res = si.wait_result(item["id"], 1)
    assert res and res["ok"] is True and res["answer"] == "done"


def test_cancel_item_cancels_queued_task(inbox):
    svc = inbox
    item = si.enqueue("sess-a", {"prompt": "p"})
    tid = item["ledger_task_id"]
    assert si.cancel("sess-a", item["id"]) is True
    assert si.pending("sess-a") == []
    assert svc.get_task(tid)["status"] == "cancelled"
    res = si.wait_result(item["id"], 1)
    assert res and res["error"] == "inbox_cancelled"


def test_task_cancel_removes_queued_inbox_item(inbox):
    svc = inbox
    item = si.enqueue("sess-a", {"prompt": "p"})
    tid = item["ledger_task_id"]
    res = svc.cancel(tid, reason="user_cancel")
    assert res["ok"] and res["status"] == "cancelled"
    assert si.pending("sess-a") == [], "任务取消后条目不应再被投递"
    wait = si.wait_result(item["id"], 1)
    assert wait and wait["error"] == "inbox_cancelled"


def test_drainer_skips_item_whose_task_already_failed(inbox):
    svc = inbox
    called = []
    si.register_runner(lambda item: called.append(item["prompt"]) or {"ok": True})
    item = si.enqueue("sess-a", {"prompt": "p"})
    assert svc.fail(item["ledger_task_id"], code="queue_timeout", message="ttl")["ok"]
    th = _drain_in_thread("sess-a")
    th.join(timeout=5)
    assert called == []
    assert si.pending("sess-a") == []
    res = si.wait_result(item["id"], 1)
    assert res and res["ok"] is False and res["error"] == "inbox_task_failed"


def test_serial_session_busy_keeps_item_queued_until_free(inbox, tmp_path, monkeypatch):
    svc2 = TaskService(str(tmp_path / "tasks2.db"), serialize_sessions=True)
    monkeypatch.setattr(tasks, "get_service", lambda: svc2)
    busy = svc2.create(session_id="sess-a", prompt="manual running", kind="user")
    assert svc2.start(busy["task_id"])["ok"]
    called = []
    si.register_runner(lambda item: called.append(item["prompt"]) or {"ok": True, "session_id": "sess-a"})
    item = si.enqueue("sess-a", {"prompt": "p"})
    tid = item["ledger_task_id"]
    assert svc2.get_task(tid)["status"] == "queued"
    th = _drain_in_thread("sess-a")
    time.sleep(0.7)
    assert called == [] and si.pending("sess-a")
    assert svc2.get_task(tid)["status"] == "queued", "同会话忙时任务留队，条目不出队"
    assert svc2.complete(busy["task_id"], delivered=True, summary="ok")["status"] == "succeeded"
    th.join(timeout=5)
    assert called == ["p"]
    assert svc2.get_task(tid)["status"] == "running"
    assert svc2.complete(tid, delivered=True, summary="ok")["status"] == "succeeded"


def test_ledger_disabled_enqueue_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    _patch_inbox(monkeypatch, tmp_path)
    item = si.enqueue("sess-a", {"prompt": "p"})
    assert item["ledger_task_id"] == ""
    called = []
    si.register_runner(lambda item: called.append(item["prompt"]) or {"ok": True})
    th = _drain_in_thread("sess-a")
    th.join(timeout=5)
    assert called == ["p"] and si.pending("sess-a") == []


def test_enqueue_fail_soft_when_ledger_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_TASK_LEDGER_ENABLED", "1")
    monkeypatch.setenv("CP_TASKS_DB", str(tmp_path / "tasks.db"))
    tasks.reset_for_tests()
    monkeypatch.setattr(tasks, "get_service", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    _patch_inbox(monkeypatch, tmp_path)
    try:
        item = si.enqueue("sess-a", {"prompt": "p"})
        assert item["ledger_task_id"] == ""
        called = []
        si.register_runner(lambda item: called.append(item["prompt"]) or {"ok": True})
        th = _drain_in_thread("sess-a")
        th.join(timeout=5)
        assert called == ["p"], "台账故障不影响投递"
    finally:
        tasks.reset_for_tests()


def test_inbox_runner_binds_existing_ledger_task(monkeypatch):
    from plugins import chat as C
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    seen = {}

    def fake_turn(*a, **k):
        seen.update(k)
        return {"ok": True, "session_id": k.get("session_id"), "answer": "ok"}

    monkeypatch.setattr(C, "run_workbench_turn", fake_turn)
    res = C._run_session_inbox_item({"prompt": "p", "session_id": "s-inbox", "mode": "auto",
                                     "raw_perm": "", "timeout_sec": 60,
                                     "ledger_task_id": "t_abc"})
    assert res["ok"] is True
    assert seen.get("resume_task_id") == "t_abc", "runner 应绑定预建任务，而不是新建"
