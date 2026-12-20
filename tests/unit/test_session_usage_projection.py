# -*- coding: utf-8 -*-
"""会话 usage 持久日志 + 投影（2026-12-21；对齐 DSH session projection 思路）。

钉住：
  1. LLMMonitor.record() 把每次交互的 usage 追加到 data/sessions/<sid>/llm_usage.jsonl；
  2. get_stats(session_id) 从完整日志折叠取数：环形缓冲轮转/新实例重启后仍能重算；
  3. 旧快照回填的交互会补写日志（幂等）；损坏行跳过；删/清监控不删日志；
  4. 窗口口径（since_ts）与旧口径一致；窗口起点在重启后可读持久压缩事件。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from agent import llm_monitor as lm
from agent import session_usage as su

BJ = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(lm, "PERSIST_FILE", str(tmp_path / "llm_monitor_last.json"))
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    monkeypatch.setattr(su, "DEFAULT_SESSIONS_DIR", sessions)
    su._EVENT_CACHE.clear()
    lm.reset_llm_monitor()
    yield sessions
    lm.reset_llm_monitor()
    su._EVENT_CACHE.clear()


def _sess(sessions, sid="sess-a"):
    d = sessions / sid
    d.mkdir(parents=True, exist_ok=True)
    return d


def _interaction(ts, *, sid="sess-a", **kw):
    base = dict(
        id=f"i-{int(ts)}", timestamp=ts, session_id=sid, model="deepseek-flash",
        provider="deepseek", source="tool_calling", duration_ms=1000.0,
        usage_available=True, usage_prompt_tokens=1000, usage_completion_tokens=100,
        prompt_cache_hit_tokens=800, prompt_cache_miss_tokens=200,
        cache_reported=True, request_tokens=1100, response_tokens=120,
    )
    base.update(kw)
    return lm.LLMInteraction(**base)


def _epoch(text):
    return datetime.fromisoformat(text).timestamp()


def test_持久日志折叠_环形轮转与重启后仍可重算(_isolated):
    sessions = _isolated
    _sess(sessions)
    mon = lm.LLMMonitor(max_records=1)      # 环形缓冲只留 1 条
    ts_peak = _epoch("2026-12-14T10:00:00+08:00")
    ts_off = _epoch("2026-12-14T20:00:00+08:00")
    ts_holiday = _epoch("2026-10-01T10:00:00+08:00")
    for ts in (ts_peak, ts_off, ts_holiday):
        mon.record(_interaction(ts))
    assert mon.record_count == 1            # 内存环已轮转掉前两条
    log = sessions / "sess-a" / su.USAGE_FILE_NAME
    assert log.exists()
    assert len([line for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]) == 3

    stats = mon.get_stats("sess-a")
    assert stats["stats_source"] == "session_usage_log"
    assert stats["log_events"] == 3
    assert stats["total"] == 3
    assert stats["total_request_tokens"] == 3000
    assert stats["total_response_tokens"] == 300
    assert stats["total_tokens"] == 3300
    assert stats["tok_per_s"] == pytest.approx(100.0)
    assert stats["cache_hit_tokens"] == 2400
    assert stats["cache_miss_tokens"] == 600
    assert stats["cache_hit_ratio"] == pytest.approx(0.8)
    assert stats["cache_reported_calls"] == 3
    # 费用用当前口径（含节假日表）从日志重算：高峰 + 空闲 + 节假日空闲
    from agent.observability import utc as U
    expected = 0.0
    for ts in (ts_peak, ts_off, ts_holiday):
        expected += U.bill_cost(
            "deepseek-flash", tokens_in=1000, tokens_out=100,
            prompt_cache_hit_tokens=800, prompt_cache_miss_tokens=200,
            ts=ts)["cost_cents"]
    assert stats["cost_cents"] == pytest.approx(expected)
    assert stats["cost_currency"] == "CNY"
    assert stats["cost_basis"] == "usage"

    # 模拟服务重启：删掉最近通信快照，新实例没有内存记录 ⇒ 仍从日志折叠出同一结果
    from pathlib import Path
    Path(lm.PERSIST_FILE).unlink(missing_ok=True)
    mon2 = lm.LLMMonitor(max_records=1)
    assert mon2.record_count == 0
    stats2 = mon2.get_stats("sess-a")
    assert stats2["total"] == 3
    assert stats2["total_tokens"] == 3300
    assert stats2["cost_cents"] == pytest.approx(expected)

    # 窗口口径：since_ts 过滤在日志折叠上同样生效（含边界）
    window = mon2.get_stats("sess-a", since_ts=ts_peak)   # 2026-12-14 10:00 起（含边界）
    assert window["total"] == 2                           # 10:00 与 20:00；10-01 节假日更早不计
    assert window["total_tokens"] == 2200


def test_会话目录不存在不写孤儿日志_回退内存(_isolated):
    sessions = _isolated
    mon = lm.LLMMonitor(max_records=10)
    mon.record(_interaction(_epoch("2026-12-14T10:00:00+08:00"), sid="missing-sess"))
    assert not (sessions / "missing-sess").exists()
    stats = mon.get_stats("missing-sess")   # 无日志 ⇒ 内存环旧路径
    assert stats["total"] == 1
    assert stats.get("stats_source") != "session_usage_log"


def test_回填历史交互到日志_幂等(_isolated):
    sessions = _isolated
    _sess(sessions)
    items = [_interaction(_epoch("2026-12-14T10:00:00+08:00")),
             _interaction(_epoch("2026-12-14T10:01:00+08:00"))]
    assert su.import_interactions(items) == 2
    assert su.import_interactions(items) == 0           # 已存在 → 不重复追加
    records = su.load_records("sess-a")
    assert len(records) == 2
    assert su.session_stats("sess-a")["total"] == 2


def test_同一交互重复追加只计一次(_isolated):
    sessions = _isolated
    _sess(sessions)
    data = su.record_from_interaction(_interaction(_epoch("2026-12-14T10:00:00+08:00")))
    assert su.append_record("sess-a", data) is True
    assert su.append_record("sess-a", data) is True
    assert len(su.load_records("sess-a")) == 1
    assert su.session_stats("sess-a")["total"] == 1


def test_损坏行跳过_不影响其余事件(_isolated):
    sessions = _isolated
    d = _sess(sessions)
    data = su.record_from_interaction(_interaction(_epoch("2026-12-14T10:00:00+08:00")))
    good = json.dumps({"v": 1, "type": su.EVENT_TYPE, "time": data["timestamp"],
                       "data": data}, ensure_ascii=False)
    (d / su.USAGE_FILE_NAME).write_text("{坏行\n" + good + "\nnot-json\n",
                                        encoding="utf-8")
    assert len(su.load_records("sess-a")) == 1
    assert su.session_stats("sess-a")["total"] == 1


def test_窗口起点重启后读持久压缩事件(_isolated, monkeypatch):
    from agent.context import compaction_log, compaction_metrics
    compaction_log.reset()
    monkeypatch.setattr(compaction_metrics, "read_events", lambda *a, **k: [
        {"session_id": "s1", "ok": True, "at": 100.0},
        {"session_id": "s1", "ok": True, "at": 300.0},
        {"session_id": "s1", "ok": False, "at": 500.0},   # 失败不算
        {"session_id": "s2", "ok": True, "at": 900.0},    # 别的会话
    ])
    assert lm.last_compaction_ts("s1") == 300.0
    assert lm.last_compaction_ts("never") == 0.0
    assert lm.last_compaction_ts("") == 0.0

def test_重启回填快照时补写usage日志_升级旧会话可用(_isolated):
    sessions = _isolated
    _sess(sessions)
    # 旧版本只写 llm_monitor_last.json（没有会话 usage 日志）：先造一份最近通信快照
    mon = lm.LLMMonitor(max_records=5)
    ts = _epoch("2026-12-14T10:00:00+08:00")
    mon.record(_interaction(ts, id="old-1", timestamp=ts))
    mon.record(_interaction(ts + 1, id="old-2", timestamp=ts + 1))
    assert mon.persist_last() is True   # 关闭/退出时把最近 N 条快照落盘（record 节流内不会写全）
    log = sessions / "sess-a" / su.USAGE_FILE_NAME
    assert log.exists()
    log.unlink()                      # 模拟升级前：只有快照、没有 usage 日志
    su._EVENT_CACHE.clear()
    assert not log.exists()
    lm.reset_llm_monitor()
    mon2 = lm.LLMMonitor(max_records=5)   # 构造时回填快照并补写 usage 日志
    assert mon2.record_count == 2
    assert log.exists()
    assert len(su.load_records("sess-a")) == 2
    assert su.session_stats("sess-a")["total"] == 2
