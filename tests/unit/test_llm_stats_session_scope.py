# -*- coding: utf-8 -*-
"""LLM 统计的**会话维度**（2026-11-29）。

Owner 报：面板「会话统计 / Token 用量 / 上下文已用」显示的不是当前选中会话的数值。
上下文那两块本来就走 /api/context/status?session_id=（已修），但「Token 用量 / 输出速度」
读的是 /api/llm-monitor/stats —— 那个端点此前**只有全局统计**。

本用例钉两件事：
  1. get_stats(session_id) 只算该会话（记录本身带 session_id，不过滤就等于把别的会话算进来）；
  2. 不传 session_id 时保持全局（旧行为，LLM 通信监控页仍在用）。
"""
from __future__ import annotations

from agent.llm_monitor import LLMInteraction, LLMMonitor


def _rec(session_id: str, req: int, res: int, dur: float = 100.0,
         hit: int = 0, miss: int = 0, reported: bool = False) -> LLMInteraction:
    return LLMInteraction(
        session_id=session_id, source="chat", model="m", provider="p",
        request_tokens=req, response_tokens=res,
        total_tokens=req + res, duration_ms=dur,
        prompt_cache_hit_tokens=hit, prompt_cache_miss_tokens=miss,
        cache_reported=reported,
    )


def _monitor(*records: LLMInteraction) -> LLMMonitor:
    m = LLMMonitor(max_records=50)
    m._records = list(records)
    return m


def test_按会话过滤():
    m = _monitor(
        _rec("A", 100, 10, dur=100.0, hit=60, miss=40, reported=True),
        _rec("B", 300, 30, dur=300.0),
        _rec("A", 200, 20, dur=200.0, hit=20, miss=80, reported=True),
    )
    a = m.get_stats("A")
    assert a["total"] == 2
    assert a["total_request_tokens"] == 300
    assert a["total_response_tokens"] == 30
    assert a["total_tokens"] == 330
    # tok/s = 30 out / 0.3s
    assert a["tok_per_s"] == 100.0
    # 缓存比例只按该会话上报过的调用算：80 / (60+40+20+80) = 0.4
    assert a["cache_hit_ratio"] == 0.4

    b = m.get_stats("B")
    assert b["total"] == 1 and b["total_request_tokens"] == 300


def test_不传会话保持全局():
    m = _monitor(_rec("A", 100, 10), _rec("B", 300, 30))
    g = m.get_stats()
    assert g["total"] == 2
    assert g["total_request_tokens"] == 400


def test_没有该会话的记录时返回零值而不报错():
    m = _monitor(_rec("A", 100, 10))
    other = m.get_stats("nobody")
    assert other["total"] == 0
    assert other["total_tokens"] == 0
    assert other["cache_hit_ratio"] is None


def test_记录保留会话字段():
    """create_from_api_call 必须把 session_id 落进记录（统计按会话过滤就靠它）。"""
    rec = LLMMonitor.create_from_api_call(model="m", provider="p", session_id="S-1")
    assert rec.session_id == "S-1"
    rec2 = LLMMonitor.create_from_api_call(model="m", provider="p")
    assert rec2.session_id == ""



def test_请求级上下文兜底():
    """编排链路的 LLM 实例拿不到属性 ⇒ 靠请求级 ContextVar（入口 set / teardown clear）。"""
    from agent.llm_monitor import clear_session_context, set_session_context

    set_session_context("ctx-1")
    try:
        rec = LLMMonitor.create_from_api_call(model="m", provider="p")
        assert rec.session_id == "ctx-1", "没有显式 session_id 时应取请求级上下文"
        rec2 = LLMMonitor.create_from_api_call(model="m", provider="p", session_id="explicit")
        assert rec2.session_id == "explicit", "显式参数必须优先于上下文"
    finally:
        clear_session_context()
    assert LLMMonitor.create_from_api_call(model="m", provider="p").session_id == ""
