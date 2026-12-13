#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""上次停机是「主动」还是「非预期」——读 Windows 事件日志判定（2026-12-12）

【为什么要这个】Owner 有时是自己关电脑。对云枢/对 agent 来说，机器不在就是不在：
如果不区分"人去关机了"和"崩了/被杀了"，第二天看到的每个"数据没更新"都会被当成故障，
而真正的事故反而淹没在同一种噪声里。

【为什么不用 Owner 手工声明（虽然也支持）】Windows 已经把原因记下来了：
  · 1074 = 有进程主动发起关机/重启（用户点开始菜单、安装程序、shutdown.exe），
    消息里带是谁发起的与原因；
  · 6006 = 事件日志服务停止（= 正常停机）；
  · 6005/6013 = 开机（日志服务启动 / 系统运行时长）；
  · 6008 = 上次关机是非预期的；41 = Kernel-Power 未正常关机（断电/硬断）。
判据：1074 紧挨在 6006 之前（默认 300s 内）⇒ 主动；有 6008/41 而没 6006 ⇒ 非预期。

【也支持显式声明】scripts/mark_shutdown.py --hours 8 写一个「计划内停机」标记，
本脚本会把标记也算进判定（kind=marked）。标记的价值：跨进程/跨天都读得到，
不依赖事件日志是否被清理。

用法：
    python scripts/boot_report.py            # 人读一行摘要（并落 data/maintenance/last_boot.json）
    python scripts/boot_report.py --json     # 机器可读
    python scripts/boot_report.py --quiet    # 只落盘（自检/定时任务用）
    python scripts/boot_report.py --offline  # 不查事件日志，只看标记（非 Windows / CI 用）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "data" / "maintenance" / "last_boot.json"
MARKER_PATH = ROOT / "data" / "maintenance" / "intentional_shutdown.json"

# 【单一实现】标记的解析在 agent/maintenance/intentional_downtime（报警采集也读它）。
# 脚本直跑时 sys.path[0] 是 scripts/ ⇒ 必须显式补仓库根，否则 import 失败而
# 「计划内停机」会静默失效（与 §35 离线快照同一个坑）。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agent.maintenance.intentional_downtime import read_marker as _shared_read_marker  # noqa: E402

#: 1074 与 6006 的时间差上限（秒）：超过就不认为是"那条 1074 引发的这次停机"
CLEAN_PAIR_SEC = 300.0

#: 关心的事件 ID。**不含 6013**：那是"系统运行时长"日报（每天 12:00 一条），
#: 不是开机事件 —— 把它当开机点会得出"今天 12:00 开机"这种假读数（实测踩过）。
EVENT_IDS = (1074, 6005, 6006, 6008, 41)


def read_marker(path: Path = MARKER_PATH, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """读「计划内停机」标记；不存在 / 已过期 / 坏文件 ⇒ None。

    【单一实现】解析在 agent/maintenance/intentional_downtime.read_marker：报警采集也要读这份
    文件（窗口内给"数据没更新"类读数打「计划内停机」），两处各写一套必然分叉（口径 §36）。
    语义在 2026-12-13 统一为 fail-closed：until 缺失/解析不出 ⇒ 不算标记（原先会一直算）。
    """
    return _shared_read_marker(path=path, now=now)


def _iso(dt: Optional[datetime]) -> str:
    return dt.isoformat(timespec="seconds") if isinstance(dt, datetime) else ""


def classify(events: List[Dict[str, Any]], marker: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """由事件列表判定上次停机性质（纯函数，便于单测）。

    events: [{"id": 1074, "time": datetime, "message": "..."}]（顺序不限）
    返回: {"kind": intentional|unexpected|unknown|marked, "reason": 人话, ...}
    """
    ordered = sorted(events, key=lambda e: e.get("time") or datetime.min, reverse=True)

    def _first(ids, before=None):
        for ev in ordered:
            if ev.get("id") not in ids:
                continue
            t = ev.get("time")
            if before is not None and t is not None and t > before:
                continue
            return ev
        return None

    boot = _first((6005,))
    before = boot.get("time") if boot else None
    shutdown = _first((6006,), before=before)
    clean = _first((1074,), before=before)
    # 6008/41 的 TimeCreated 落在**开机那一刻**（描述的是上一次非预期关机）⇒ 不按 before 过滤
    dirty = _first((6008, 41))

    out: Dict[str, Any] = {
        "kind": "unknown",
        "reason": "没有可用的事件证据（事件日志被清理 / 非 Windows / 首次运行）",
        "boot_at": _iso(boot.get("time")) if boot else "",
        "shutdown_at": _iso(shutdown.get("time")) if shutdown else (_iso(clean.get("time")) if clean else ""),
        "evidence": {
            "boot_id": boot.get("id") if boot else None,
            "clean_id": clean.get("id") if clean else None,
            "dirty_id": dirty.get("id") if dirty else None,
            "clean_message": str(clean.get("message") or "")[:160] if clean else "",
            "dirty_message": str(dirty.get("message") or "")[:160] if dirty else "",
        },
        "marker": dict(marker) if marker else None,
    }

    paired = bool(
        clean and shutdown and clean.get("time") and shutdown.get("time")
        and abs((shutdown["time"] - clean["time"]).total_seconds()) <= CLEAN_PAIR_SEC
    )
    if paired:
        first_line = str(clean.get("message") or "").splitlines()[0][:80] if clean.get("message") else "无附加说明"
        out["kind"] = "intentional"
        out["reason"] = "1074 主动发起关机/重启（%s）" % first_line
    elif marker and marker.get("until"):
        out["kind"] = "marked"
        out["reason"] = "计划内停机标记：%s（至 %s）" % (marker.get("reason") or "未写原因", marker.get("until"))
    elif dirty:
        rid = dirty.get("id")
        out["kind"] = "unexpected"
        out["reason"] = ("6008 = 上次关机非预期" if rid == 6008 else "41 Kernel-Power = 未正常关机（断电/硬断）")
    elif shutdown:
        out["kind"] = "intentional"
        out["reason"] = "6006 正常停机（无 6008/41）"
    return out


def _parse_ps_time(value: Any) -> Optional[datetime]:
    """PowerShell ConvertTo-Json 的日期：/Date(ms)/ 或 ISO 串。"""
    s = str(value or "").strip()
    if not s:
        return None
    if s.startswith("/Date(") and s.endswith(")/"):
        try:
            return datetime.fromtimestamp(int(s[6:-2]) / 1000.0)
        except (ValueError, OSError):
            return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def read_windows_events(limit: int = 40) -> List[Dict[str, Any]]:
    """读 System 日志里关心的事件（PowerShell Get-WinEvent）。失败返回空列表。"""
    if os.name != "nt":
        return []
    ids = ",".join(str(i) for i in EVENT_IDS)
    ps = (
        "Get-WinEvent -FilterHashtable @{LogName='System'; Id=%s} -MaxEvents %d -ErrorAction Stop | "
        "Select-Object Id,TimeCreated,@{n='Msg';e={($_.Message -split [Environment]::NewLine)[0]}} | "
        "ConvertTo-Json -Compress"
    ) % (ids, int(limit))
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    try:
        doc = json.loads(raw)
    except ValueError:
        return []
    rows = doc if isinstance(doc, list) else [doc]
    out: List[Dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        t = _parse_ps_time(r.get("TimeCreated"))
        try:
            eid = int(r.get("Id"))
        except (TypeError, ValueError):
            continue
        out.append({"id": eid, "time": t, "message": str(r.get("Msg") or "")})
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="判定上次停机是主动还是非预期")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--quiet", action="store_true", help="只落盘，不打印")
    ap.add_argument("--offline", action="store_true", help="不查事件日志（只读标记）")
    args = ap.parse_args(argv)

    events = [] if args.offline else read_windows_events()
    result = classify(events, read_marker())
    result["checked_at"] = datetime.now().isoformat(timespec="seconds")
    result["events_seen"] = len(events)
    try:
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        io.open(OUT_PATH, "w", encoding="utf-8", newline="\n").write(
            json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    except OSError as exc:
        print("[warn] 写 %s 失败: %s" % (OUT_PATH, exc), file=sys.stderr)

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif not args.quiet:
        label = {"intentional": "主动", "marked": "计划内", "unexpected": "非预期", "unknown": "未知"}
        print("上次停机：%s —— %s" % (label.get(result["kind"], result["kind"]), result["reason"]))
        if result["boot_at"]:
            print("  开机：%s" % result["boot_at"])
        if result["shutdown_at"]:
            print("  停机：%s" % result["shutdown_at"])
        print("  已写入 %s" % OUT_PATH.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
