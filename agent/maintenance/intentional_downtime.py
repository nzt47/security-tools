# -*- coding: utf-8 -*-
"""计划内停机窗口（2026-12-13）：Owner 显式声明的「这段时间算停机」——**唯一解析实现**。

【为什么单独立这个模块】标记文件原本只有一个读者（scripts/boot_report.py 回答"上次为什么停"）。
2026-12-13 起多了第二个读者：报警采集（agent/alarms/collector.py）要在窗口内把
「采集已停摆 / 自检已停摆 / CI 状态已过期」这类读数标成「计划内停机」而不是异常
（否则 Owner 关一夜电脑，早上看到的是一屏"数据没更新"，真事故被淹没）。
两个读者读同一份文件 ⇒ **解析只写一次**（口径 §36：提醒/计数必须与它指向的对象同一解析）。

【写方】scripts/mark_shutdown.py（--hours / --until / --clear / --status）。

【判据：Fail-closed】文件不存在 / 不是 JSON 对象 / until 缺失或解析不出 / 已过期 ⇒ 一律 None。
  写坏一个标记**不能**换来无限期"计划内停机"：那会把所有真故障都染成正常，比不标更糟。
  （boot_report 原先对"坏 until"是宽容的 —— 2026-12-13 统一改成 fail-closed。）
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

#: 仓库根：本文件在 agent/maintenance/ 下 ⇒ 上溯两层
ROOT = Path(__file__).resolve().parents[2]
#: 标记文件（与 scripts/mark_shutdown.py 写的同一份）
MARKER_PATH = ROOT / "data" / "maintenance" / "intentional_shutdown.json"


def read_marker(path: Optional[Path] = None,
                now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """读标记；**只在有效期内**返回（不存在 / 坏文件 / 已过期 ⇒ None）。"""
    target = Path(path) if path is not None else MARKER_PATH
    now = now or datetime.now()
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    until = str(doc.get("until") or "").strip()
    if not until:
        return None                     # 没有截止时间 = 无限期 ⇒ 不接受
    try:
        deadline = datetime.fromisoformat(until)
    except ValueError:
        return None                     # 坏时间 ⇒ 不接受（fail-closed）
    if deadline < now:
        return None                     # 已过期 ⇒ 自动失效，不需要人来清
    return doc


def active_window(now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """当期窗口（读仓库内那一份）；给报警采集每轮调用。"""
    return read_marker(now=now)


def remaining_hours(doc: Dict[str, Any], now: Optional[datetime] = None) -> Optional[float]:
    """距截止还有多少小时；时间解析不出 ⇒ None（不猜）。"""
    try:
        deadline = datetime.fromisoformat(str(doc.get("until") or ""))
    except ValueError:
        return None
    return max(0.0, (deadline - (now or datetime.now())).total_seconds() / 3600.0)


def label(doc: Dict[str, Any], now: Optional[datetime] = None) -> str:
    """人话标签：窗口内的读数/告警用它标「计划内停机」。"""
    until = str(doc.get("until") or "?")
    reason = str(doc.get("reason") or "未注明")
    left = remaining_hours(doc, now)
    tail = "" if left is None else "，剩余 %.1f 小时" % left
    return "计划内停机（至 %s，原因：%s%s）" % (until, reason, tail)
