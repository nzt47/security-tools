# -*- coding: utf-8 -*-
"""「本窗口花了多少钱」的后端判据（2026-12-13）。

钉三件：
  1. get_stats(since_ts=…) 只算该时刻之后的调用（窗口 = 自上次压缩以来）；
  2. 窗口费用 ≤ 会话累计费用（同一套价目与算法，只是记录集更小）；
  3. 窗口起点只认**成功**的压缩；没有记录（含重启后事件环清空）⇒ 0.0，调用方退回会话口径。
"""
from __future__ import annotations

from agent import llm_monitor as M
from agent.context import compaction_log


def _rec(sid: str, ts: float, *, pin: int = 100, pout: int = 50, model: str = "deepseek-chat"):
    return M.LLMInteraction(
        id=f"r-{sid}-{int(ts)}", timestamp=ts, session_id=sid, model=model,
        request_tokens=pin, response_tokens=pout,
        usage_available=True, usage_prompt_tokens=pin, usage_completion_tokens=pout,
    )


def _monitor() -> M.LLMMonitor:
    mon = M.LLMMonitor(max_records=50)
    for ts in (100.0, 200.0, 300.0):
        mon.record(_rec("s1", ts))
    mon.record(_rec("s2", 250.0))
    return mon


def test_会话口径与窗口口径():
    mon = _monitor()
    session = mon.get_stats("s1")
    assert session["total"] == 3
    window = mon.get_stats("s1", since_ts=200.0)
    assert window["total"] == 2                      # 200 与 300 两条（含边界）
    assert window["total_tokens"] == 2 * 150
    # 同一套算法：窗口费用不可能比会话累计还大
    assert window["cost_cents"] <= session["cost_cents"] + 1e-9


def test_since_ts为0时等于会话口径():
    mon = _monitor()
    assert mon.get_stats("s1", since_ts=0.0)["total"] == mon.get_stats("s1")["total"]


def test_窗口起点只认成功压缩():
    compaction_log.reset()
    assert M.last_compaction_ts("s1") == 0.0
    compaction_log.record("s1", ok=False, reason="empty_summary")
    assert M.last_compaction_ts("s1") == 0.0          # 失败的不算窗口起点
    compaction_log.record("s1", ok=True, reason="ok")
    first = M.last_compaction_ts("s1")
    assert first > 0
    compaction_log.record("s1", ok=True, reason="ok")
    assert M.last_compaction_ts("s1") >= first        # 取最近一次
    compaction_log.record("s2", ok=True, reason="ok")
    assert M.last_compaction_ts("s1") <= M.last_compaction_ts("s2")  # 会话隔离
    compaction_log.reset()


def test_空会话返回0不抛():
    assert M.last_compaction_ts("") == 0.0
    assert M.last_compaction_ts("never-seen") == 0.0
