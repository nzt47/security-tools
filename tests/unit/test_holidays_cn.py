# -*- coding: utf-8 -*-
"""中国法定节假日表单一来源（2026-12-22）：LLM 禁用时段与 UTC 计价共用一张表。"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from agent import holidays_cn as H
from agent import llm_idle_gate as gate
from agent.observability import utc as U

_ROOT = Path(__file__).resolve().parents[2]


def test_内置表覆盖2025到2027且覆盖年份自动派生():
    assert H.COVERED_YEARS == frozenset({2025, 2026, 2027})
    assert H.is_holiday(dt.date(2025, 1, 28)) is True
    assert H.is_holiday(dt.date(2026, 2, 16)) is True
    assert H.is_holiday(dt.date(2027, 10, 7)) is True
    assert H.is_holiday(dt.date(2026, 10, 8)) is False
    assert H.is_holiday(dt.date(2028, 1, 1)) is False   # 未覆盖年份 fail-open


def test_两个消费者复用同一张表且判定一致():
    assert gate.HOLIDAY_RANGES is H.HOLIDAY_RANGES
    assert gate.COVERED_YEARS == H.COVERED_YEARS
    assert U.STATUTORY_HOLIDAY_RANGES is H.HOLIDAY_RANGES
    for day in (dt.date(2026, 1, 1), dt.date(2026, 2, 16), dt.date(2026, 10, 8),
                dt.date(2027, 10, 7), dt.date(2028, 1, 1)):
        assert gate.is_holiday(day) == U.is_statutory_holiday(day) == H.is_holiday(day)


def test_区间展开跳过坏行且年份按区间端点派生():
    bad = [("not-a-date", "x"), ("2028-01-03", "2028-01-01"),
           ("2028-01-01", "2028-01-02")]
    days = H.expand_ranges(bad)
    assert sorted(d.isoformat() for d in days[2028]) == ["2028-01-01", "2028-01-02"]
    assert H.covered_years(bad) == frozenset({2028})
    assert H.day_strings(bad) == frozenset({"2028-01-01", "2028-01-02"})


def test_消费者源文件不再各自硬编码节假日区间():
    """守卫：今后只改 agent/holidays_cn.py，别又复制回两个消费者。"""
    for rel in ("agent/llm_idle_gate.py", "agent/observability/utc.py"):
        text = (_ROOT / rel).read_text(encoding="utf-8")
        assert "2025-01-28" not in text, rel
        assert "2026-02-15" not in text, rel
    src = (_ROOT / "agent/holidays_cn.py").read_text(encoding="utf-8")
    assert "2025-01-28" in src and "2027-10-07" in src


def test_utc计价在节假日按空闲():
    assert U.pricing_period("2026-10-01T10:00:00+08:00")["period"] == "offpeak"
    assert U.pricing_period("2026-10-01T10:00:00+08:00")["holiday"] is True
    assert U.pricing_period("2026-10-08T10:00:00+08:00")["period"] == "peak"
