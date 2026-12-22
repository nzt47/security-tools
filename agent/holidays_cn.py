# -*- coding: utf-8 -*-
"""中国法定节假日表 —— 单一来源（2026-12-22 收敛；原 llm_idle_gate / observability.utc 各存一份）。

数据源：国务院办公厅《关于 2025/2026/2027 年部分节假日安排的通知》；只登记放假日期
（周末本来就是空闲时段，调休补班日不加入，与 DSH dsh-window-cost 同口径）。

维护：新增年份只需在 ``HOLIDAY_RANGES`` 追加闭区间 ``(起, 止)``；
``COVERED_YEARS`` 与展开后的日期集合会自动派生，不用再改第二个常量。
覆盖之外年份沿用既有 fail-open 口径（调用方决定是否每年告警）。
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Dict, FrozenSet, Sequence, Tuple

logger = logging.getLogger(__name__)

#: 中国法定节假日放假区间（含调休连休），闭区间；按 YYYY-MM-DD。
HOLIDAY_RANGES: Tuple[Tuple[str, str], ...] = (
    # ── 2025 ──────────────────────────────────────────────
    ("2025-01-01", "2025-01-01"),   # 元旦
    ("2025-01-28", "2025-02-04"),   # 春节
    ("2025-04-04", "2025-04-06"),   # 清明节
    ("2025-05-01", "2025-05-05"),   # 劳动节
    ("2025-05-31", "2025-06-02"),   # 端午节
    ("2025-10-01", "2025-10-08"),   # 国庆节 + 中秋节
    # ── 2026 ──────────────────────────────────────────────
    ("2026-01-01", "2026-01-03"),   # 元旦
    ("2026-02-15", "2026-02-23"),   # 春节
    ("2026-04-04", "2026-04-06"),   # 清明节
    ("2026-05-01", "2026-05-05"),   # 劳动节
    ("2026-06-19", "2026-06-21"),   # 端午节
    ("2026-09-25", "2026-09-27"),   # 中秋节
    ("2026-10-01", "2026-10-07"),   # 国庆节
    # ── 2027 ──────────────────────────────────────────────
    ("2027-01-01", "2027-01-03"),   # 元旦
    ("2027-02-05", "2027-02-13"),   # 春节
    ("2027-04-03", "2027-04-05"),   # 清明节
    ("2027-05-01", "2027-05-05"),   # 劳动节
    ("2027-06-09", "2027-06-09"),   # 端午节
    ("2027-09-15", "2027-09-15"),   # 中秋节
    ("2027-10-01", "2027-10-07"),   # 国庆节
)


def expand_ranges(ranges: Sequence[Tuple[str, str]] = HOLIDAY_RANGES) -> Dict[int, FrozenSet[dt.date]]:
    """把闭区间表展开为 {年份: frozenset(date)}；坏日期/起止颠倒跳过（不阻断调用方）。"""
    out: Dict[int, set] = {}
    for start_s, end_s in ranges:
        try:
            start = dt.date.fromisoformat(str(start_s))
            end = dt.date.fromisoformat(str(end_s))
        except (TypeError, ValueError):
            logger.error("[holidays_cn] 节假日区间格式非法，已跳过: %s ~ %s", start_s, end_s)
            continue
        if end < start:
            logger.error("[holidays_cn] 节假日区间起止颠倒，已跳过: %s ~ %s", start_s, end_s)
            continue
        day = start
        while day <= end:
            out.setdefault(day.year, set()).add(day)
            day += dt.timedelta(days=1)
    return {year: frozenset(days) for year, days in out.items()}


def covered_years(ranges: Sequence[Tuple[str, str]] = HOLIDAY_RANGES) -> FrozenSet[int]:
    """表覆盖的年份（起止年都算；如跨年区间两端年份都进）。"""
    years = set()
    for start_s, end_s in ranges:
        try:
            start = dt.date.fromisoformat(str(start_s))
            end = dt.date.fromisoformat(str(end_s))
        except (TypeError, ValueError):
            continue
        if end < start:
            continue
        years.update(range(start.year, end.year + 1))
    return frozenset(years)


COVERED_YEARS: FrozenSet[int] = covered_years()
_HOLIDAY_DAYS: Dict[int, FrozenSet[dt.date]] = expand_ranges()


def holiday_days() -> Dict[int, FrozenSet[dt.date]]:
    """展开后的 {年份: frozenset(date)}（只读快照）。"""
    return _HOLIDAY_DAYS


def is_holiday(day: dt.date) -> bool:
    """该日是否在表内（未覆盖年份返回 False；告警由调用方按需打）。"""
    if day.year not in COVERED_YEARS:
        return False
    return day in _HOLIDAY_DAYS.get(day.year, frozenset())


def day_strings(ranges: Sequence[Tuple[str, str]] = HOLIDAY_RANGES) -> FrozenSet[str]:
    """ISO 日期字符串集合（utc.is_statutory_holiday 用）。"""
    days = expand_ranges(ranges)
    return frozenset(d.isoformat() for ds in days.values() for d in ds)


__all__ = ["HOLIDAY_RANGES", "COVERED_YEARS", "expand_ranges", "covered_years",
           "holiday_days", "is_holiday", "day_strings"]
