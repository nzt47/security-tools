# -*- coding: utf-8 -*-
"""RRULE + IANA 时区排程解析（B3，2026-12-24）

只做校验与时刻判定，不读写文件、不调度。
支持子集：FREQ=DAILY/WEEKLY/MONTHLY/YEARLY，可选 INTERVAL/BYHOUR/BYMINUTE/BYDAY/BYMONTHDAY/BYMONTH；
不支持 FREQ=HOURLY/MINUTELY/SECONDLY 与 BYSECOND（调度 tick 10s、分钟级判定）。
固定锚点 dtstart=2000-01-01T00:00（任务时区本地），保证同一 rrule 的时刻可复现。
now / last_run 可以是服务器本地 naive（datetime.now()）或 aware；判定按任务时区（空=服务器本地）换算。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

MAX_RRULE_LEN = 300
_ALLOWED_FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
_ANCHOR = datetime(2000, 1, 1, 0, 0)
_LOOKBACK_DAYS = 3660


def normalize_rrule(value) -> str:
    text = str(value or "").strip()
    if text.upper().startswith("RRULE:"):
        text = text[6:].strip()
    if not text:
        raise ValueError("rrule 不能为空")
    if len(text) > MAX_RRULE_LEN:
        raise ValueError("rrule 超过 %d 字符上限" % MAX_RRULE_LEN)
    up = text.upper()
    if "FREQ=" not in up:
        raise ValueError("rrule 必须包含 FREQ=")
    if "BYSECOND" in up:
        raise ValueError("rrule 不支持 BYSECOND（分钟级调度）")
    freq = ""
    for part in up.replace(" ", "").split(";"):
        if part.startswith("FREQ="):
            freq = part[5:]
            break
    if freq not in _ALLOWED_FREQS:
        raise ValueError("rrule 的 FREQ 仅支持 %s" % "/".join(_ALLOWED_FREQS))
    try:
        from dateutil.rrule import rrulestr
        rrulestr(text, dtstart=_ANCHOR)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("rrule 无法解析（%s）" % type(exc).__name__)
    return text


def normalize_timezone(value) -> str:
    tz = str(value or "").strip()
    if not tz:
        return ""
    try:
        return ZoneInfo(tz).key
    except Exception:  # noqa: BLE001
        raise ValueError("timezone 必须是合法的 IANA 时区名（如 Asia/Shanghai）")


def to_task_local(dt: datetime, timezone: str = "") -> datetime:
    """把时间换算成任务时区的 naive 本地时间（naive 输入按服务器本地时间解释）。"""
    if dt is None:
        return None
    if not timezone:
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo is not None else dt
    tz = ZoneInfo(timezone)
    if dt.tzinfo is None:
        dt = dt.astimezone()  # 服务器本地时区
    return dt.astimezone(tz).replace(tzinfo=None)


def _occurrences(rrule: str, local_now: datetime):
    from dateutil.rrule import rrulestr
    rule = rrulestr(str(rrule), dtstart=_ANCHOR)
    return rule.between(local_now - timedelta(days=_LOOKBACK_DAYS), local_now, inc=True)


def most_recent_due(rrule: str, timezone: str = "", now: Optional[datetime] = None) -> Optional[datetime]:
    now = now or datetime.now()
    local_now = to_task_local(now, timezone)
    try:
        occ = _occurrences(rrule, local_now)
    except Exception:  # noqa: BLE001
        return None
    return occ[-1] if occ else None


def is_due_now(rrule: str, timezone: str = "", now: Optional[datetime] = None) -> Optional[datetime]:
    """当前分钟是否命中排程；命中返回该 occurrence（任务时区 naive），否则 None。"""
    now = now or datetime.now()
    due = most_recent_due(rrule, timezone, now)
    if due is None:
        return None
    local_now = to_task_local(now, timezone)
    if due.replace(second=0, microsecond=0) == local_now.replace(second=0, microsecond=0):
        return due
    return None


def missed_since(rrule: str, timezone: str, last_dt: Optional[datetime], now: Optional[datetime] = None) -> bool:
    """停机补投判定：最近一个排程时刻是否严格晚于 last_dt。"""
    now = now or datetime.now()
    if last_dt is None:
        return False
    due = most_recent_due(rrule, timezone, now)
    if due is None:
        return False
    return due > to_task_local(last_dt, timezone)


__all__ = ["MAX_RRULE_LEN", "normalize_rrule", "normalize_timezone", "to_task_local",
           "most_recent_due", "is_due_now", "missed_since"]
