# -*- coding: utf-8 -*-
"""压缩事件环（agent/context/compaction_log.py）的契约（2026-11-29 建）。

为什么要钉：这张表是"压缩为什么没成功"在界面上唯一的来源。一旦它把失败记成成功、
把别的会话的事件混进来、或者没有记录时伪造历史，用户看到的就是假象，
比"面板只有一个次数"更糟。
"""
from __future__ import annotations

import importlib

import pytest

from agent.context import compaction_log as clog


@pytest.fixture(autouse=True)
def _clean():
    clog.reset()
    yield
    clog.reset()


def test_记录是新到旧():
    clog.record("s1", ok=True, reason="ok", version_before=1, version_after=2, messages=10)
    clog.record("s1", ok=False, reason="empty_summary", version_before=2, messages=5)
    rows = clog.recent("s1")
    assert [r["reason"] for r in rows] == ["empty_summary", "ok"]
    assert rows[1]["version_after"] == 2


def test_未记录时返回空表不伪造():
    assert clog.recent("nobody") == []


def test_按会话隔离():
    clog.record("a", ok=True)
    clog.record("b", ok=False, reason="error")
    assert len(clog.recent("a")) == 1
    assert clog.recent("a")[0]["ok"] is True
    assert clog.recent("b")[0]["reason"] == "error"


def test_上界裁剪():
    for i in range(clog.MAX_PER_SESSION + 5):
        clog.record("s", ok=True, messages=i)
    rows = clog.recent("s", limit=clog.MAX_PER_SESSION)
    assert len(rows) == clog.MAX_PER_SESSION
    # 留的是最近的那批（最后一条 messages 最大）
    assert rows[0]["messages"] == clog.MAX_PER_SESSION + 4


def test_未知原因归为_error():
    event = clog.record("s", ok=False, reason="什么鬼")
    assert event["reason"] == "error"


def test_limit_下限为1且不超过上界():
    for _ in range(3):
        clog.record("s", ok=True)
    assert len(clog.recent("s", limit=0)) == 1
    assert len(clog.recent("s", limit=999)) == 3


def test_trigger_只认_manual_其余按自动():
    assert clog.record("s", ok=True, trigger="manual")["trigger"] == "manual"
    assert clog.record("s", ok=True, trigger="wat")["trigger"] == "auto"


def test_全局失败_每会话只留最新一条(monkeypatch):
    import types

    clock = types.SimpleNamespace(time=lambda: 1000.0)
    monkeypatch.setattr(clog, "time", clock)
    clog.record("s1", ok=False, reason="empty_summary")
    clog.record("s1", ok=False, reason="error")
    clog.record("s1", ok=True)
    clog.record("s2", ok=False, reason="merge_empty")
    rows = clog.recent_failures(within_sec=60)
    by_session = {r["session_id"]: r for r in rows}
    assert set(by_session) == {"s1", "s2"}
    assert by_session["s1"]["reason"] == "error", "s1 只报最近一次失败，且不被后续成功覆盖"
    assert all(not r["ok"] for r in rows)


def test_全局失败_窗口外的历史不再报(monkeypatch):
    import types

    clock = types.SimpleNamespace(time=lambda: 1000.0)
    monkeypatch.setattr(clog, "time", clock)
    clog.record("s1", ok=False, reason="error")
    clock.time = lambda: 2000.0
    assert clog.recent_failures(within_sec=60) == [], "事件型告警只看窗口内的失败"


def test_全局失败_上限(monkeypatch):
    import types

    clock = types.SimpleNamespace(time=lambda: 1000.0)
    monkeypatch.setattr(clog, "time", clock)
    for i in range(5):
        clog.record("s%d" % i, ok=False, reason="error")
    assert len(clog.recent_failures(within_sec=60, limit=2)) == 2


def test_used_prefix_三态():
    assert clog.record("s", ok=True, used_prefix=True)["used_prefix"] is True
    assert clog.record("s", ok=True, used_prefix=False)["used_prefix"] is False
    assert clog.record("s", ok=True)["used_prefix"] is None
