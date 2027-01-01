# -*- coding: utf-8 -*-
"""会话收件箱（agent/session_inbox.py）测试：B3 this_session 投递底座（2026-12-25）"""
from __future__ import annotations

import threading
import time

import pytest

from agent import session_inbox as si


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    monkeypatch.delenv("CP_TASK_LEDGER_ENABLED", raising=False)
    monkeypatch.setattr(si, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.setattr(si, "_active", {})
    monkeypatch.setattr(si, "_draining", set())
    monkeypatch.setattr(si, "_results", {})
    monkeypatch.setattr(si, "_events", {})
    monkeypatch.setattr(si, "_runner", None)
    monkeypatch.setattr(si, "_worker", None)
    # 测试里不启全局 worker（enqueue 会调 ensure_worker）；需要 drain 时直接调 _drain_session
    monkeypatch.setattr(si, "ensure_worker", lambda: False)
    return si


def test_enqueue_pop_fifo_and_persist(inbox):
    a = inbox.enqueue("sess-a", {"prompt": "第一条", "task_id": "t1"})
    b = inbox.enqueue("sess-a", {"prompt": "第二条", "task_id": "t2"})
    assert [x["prompt"] for x in inbox.pending("sess-a")] == ["第一条", "第二条"]
    assert inbox.count("sess-a") == 2
    # 落盘：新读一次仍在（模块内 _load）
    assert len(inbox._load("sess-a")) == 2
    first = inbox.pop("sess-a")
    assert first["id"] == a["id"] and first["prompt"] == "第一条"
    assert inbox.cancel("sess-a", b["id"]) is True
    assert inbox.pending("sess-a") == []
    # 非法会话 id / 空 prompt 拒绝
    with pytest.raises(ValueError):
        inbox.enqueue("../evil", {"prompt": "x"})
    with pytest.raises(ValueError):
        inbox.enqueue("sess-a", {"prompt": "  "})


def test_drain_session_runs_items_in_order_and_returns_results(inbox):
    calls = []
    done = []
    def runner(item):
        calls.append(item["prompt"])
        done.append(item["id"])
        return {"ok": True, "session_id": item["session_id"], "answer": "ok:" + item["prompt"]}
    inbox.register_runner(runner)
    # 不启动全局 worker：直接调 _drain_session（避免测试间 daemon 线程串目录）
    a = inbox.enqueue("sess-b", {"prompt": "p1"})
    b = inbox.enqueue("sess-b", {"prompt": "p2"})
    th = threading.Thread(target=inbox._drain_session, args=("sess-b",), daemon=True)
    th.start()
    th.join(timeout=5)
    assert calls == ["p1", "p2"]
    assert done == [a["id"], b["id"]]
    assert inbox.pop("sess-b") is None


def test_drainer_waits_for_active_turn_then_runs(inbox):
    calls = []
    inbox.register_runner(lambda item: (calls.append(item["prompt"]) or {"ok": True, "session_id": "sess-c"}))
    inbox.begin_turn("sess-c")
    item = inbox.enqueue("sess-c", {"prompt": "忙完后跑"})
    th = threading.Thread(target=inbox._drain_session, args=("sess-c",), daemon=True)
    th.start()
    time.sleep(0.6)
    assert calls == [], "会话忙时不应抢跑"
    inbox.end_turn("sess-c")
    th.join(timeout=5)
    assert calls == ["忙完后跑"]
    res = inbox.wait_result(item["id"], 1)
    assert res and res["ok"] is True


def test_wait_result_timeout_and_cancel_marker(inbox):
    item = inbox.enqueue("sess-d", {"prompt": "没人跑"})
    assert inbox.wait_result(item["id"], 0.1) is None
    assert inbox.cancel("sess-d", item["id"]) is True
    res = inbox.wait_result(item["id"], 0.2)
    assert res and res["error"] == "inbox_cancelled"


def test_activity_counter_is_reentrant(inbox):
    assert inbox.is_active("s") is False
    inbox.begin_turn("s")
    inbox.begin_turn("s")
    assert inbox.is_active("s") is True
    inbox.end_turn("s")
    assert inbox.is_active("s") is True
    inbox.end_turn("s")
    assert inbox.is_active("s") is False
    inbox.end_turn("s")  # 多减不炸
    assert inbox.is_active("s") is False


def test_pending_sessions_only_lists_nonempty(inbox):
    inbox.enqueue("s1", {"prompt": "x"})
    inbox.enqueue("s2", {"prompt": "y"})
    inbox.pop("s2")
    assert inbox.pending_sessions() == ["s1"]
