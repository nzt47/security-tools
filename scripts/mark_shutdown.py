#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""显式声明「我要主动关机/停机」（2026-12-12）——让云枢与 agent 知道这段空窗是计划内的

【什么时候需要它】Windows 的事件日志已经能区分"用户主动关机（1074）"与"非预期（6008/41）"，
所以**日常关机不需要做任何事**。需要显式标记的是这几种：
  · 要关很久（比如出差三天），希望这段空窗在报表/看板里算"计划内停机"而不是异常；
  · 打算**硬断/断电**（拉闸、拔电），事件日志大概率不会有 1074；
  · 想让 agent 下次开工时第一眼就看到"这是 Owner 自己关的，别排查"。

【写到哪】data/maintenance/intentional_shutdown.json（单份当前标记）+ 同名 history.jsonl（追加留档）。
  过期时间一到，boot_report 自动忽略它 —— 不需要记得来清除。

用法：
    python scripts/mark_shutdown.py --hours 8 --reason "夜间主动关机"
    python scripts/mark_shutdown.py --until 2026-12-15T09:00 --reason "出差"
    python scripts/mark_shutdown.py --status     # 看当前标记 + 上次停机判定
    python scripts/mark_shutdown.py --clear      # 取消标记
"""
from __future__ import annotations

import argparse
import io
import json
import os
import socket
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
MARKER_PATH = ROOT / "data" / "maintenance" / "intentional_shutdown.json"
HISTORY_PATH = ROOT / "data" / "maintenance" / "intentional_shutdown_history.jsonl"
LAST_BOOT_PATH = ROOT / "data" / "maintenance" / "last_boot.json"


def write_marker(until: datetime, reason: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now()
    doc = {
        "marked_at": now.isoformat(timespec="seconds"),
        "until": until.isoformat(timespec="seconds"),
        "reason": str(reason or "")[:200],
        "by": os.environ.get("USERNAME") or "unknown",
        "host": socket.gethostname(),
    }
    MARKER_PATH.parent.mkdir(parents=True, exist_ok=True)
    io.open(MARKER_PATH, "w", encoding="utf-8", newline="\n").write(
        json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    try:
        with io.open(HISTORY_PATH, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(dict(doc, action="mark"), ensure_ascii=False) + "\n")
    except OSError:
        pass
    return doc


def clear_marker() -> bool:
    existed = MARKER_PATH.exists()
    try:
        MARKER_PATH.unlink()
    except OSError:
        return False
    try:
        with io.open(HISTORY_PATH, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"action": "clear", "at": datetime.now().isoformat(timespec="seconds")},
                                ensure_ascii=False) + "\n")
    except OSError:
        pass
    return existed


def read_marker() -> Optional[Dict[str, Any]]:
    try:
        doc = json.loads(MARKER_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _last_boot() -> Optional[Dict[str, Any]]:
    try:
        doc = json.loads(LAST_BOOT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="声明/查看「主动关机」标记")
    ap.add_argument("--hours", type=float, default=None, help="从现在起多少小时内算计划内停机（默认 8）")
    ap.add_argument("--until", default="", help="显式截止时间（ISO，优先于 --hours）")
    ap.add_argument("--reason", default="", help="原因（会写进标记与历史）")
    ap.add_argument("--status", action="store_true", help="只看当前标记与上次停机判定")
    ap.add_argument("--clear", action="store_true", help="清除标记")
    args = ap.parse_args(argv)

    if args.clear:
        print("已清除标记" if clear_marker() else "没有标记可清除")
        return 0

    if args.status or (not args.hours and not args.until):
        doc = read_marker()
        if doc:
            print("当前标记：至 %s（原因：%s，由 %s@%s 标记于 %s）" % (
                doc.get("until"), doc.get("reason") or "—", doc.get("by"), doc.get("host"), doc.get("marked_at")))
            try:
                left = datetime.fromisoformat(str(doc.get("until"))) - datetime.now()
                print("  剩余：%.1f 小时" % (left.total_seconds() / 3600.0))
            except ValueError:
                pass
        else:
            print("当前没有标记（日常主动关机不需要标记：Windows 的 1074 事件已能区分）")
        lb = _last_boot()
        if lb:
            label = {"intentional": "主动", "marked": "计划内", "unexpected": "非预期", "unknown": "未知"}
            stale = "（标记已过期/已取消，重新跑 scripts/boot_report.py 可刷新判定）" if (
                not doc and str(lb.get("kind")) == "marked") else ""
            print("上次停机：%s —— %s%s" % (label.get(str(lb.get("kind")), lb.get("kind")), lb.get("reason"), stale))
        else:
            print("上次停机：未记录（跑一次 python scripts/boot_report.py）")
        return 0

    if args.until:
        try:
            until = datetime.fromisoformat(args.until)
        except ValueError:
            print("[错误] --until 不是合法时间：%s" % args.until, file=sys.stderr)
            return 2
    else:
        until = datetime.now() + timedelta(hours=float(args.hours or 8))
    doc = write_marker(until, args.reason or "主动关机")
    print("已标记：现在起到 %s 算计划内停机（原因：%s）" % (doc["until"], doc["reason"]))
    print("开机后会自动过期；也可 python scripts/mark_shutdown.py --clear 提前取消")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
