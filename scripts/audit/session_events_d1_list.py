#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P5 D1 灰度名单生成器（只读）：eligible + 已解释的 order_same_ts

Owner 2026-12-01 拍板（选项 B）：6 个会话的 `order_same_ts` **写明可解释**，D1 名单取全部可比会话
（演练的 `eligible_sessions` + 通过复核的 `order_same_ts`），但两类**必须分标注**、不混在一起。

## 为什么不是手写一份名单

D1 名单是「**某一次演练**的事实」：延迟到 30 天时间锁满时再取，eligible 会变（新会话进来、
老会话被压缩/搬迁）。手写一份名单一定过期。所以这里只做**生成器**：给一份演练报告，
复核其中每个 `order_same_ts` 会话，产出带动因的名单；时间锁满时重跑一次即可。

## 「可解释」的判据（比演练的整会话多重集更细）

演练的 `compare_rows` 用**整会话**语义多重集区分「顺序」与「内容」。这里再收紧一层：
把原副本与事件派生结果**按 timestamp 分组**，逐组比 `(role, content)` 多重集。
任意一组不等 ⇒ 这个会话**不解释**（说明同一秒里真的少了/多了一行，不是顺序问题）。

## 拒绝输出的情况（宁可不出名单，不出半份）

- 报告里没有可比会话（演练证明不了任何东西）；
- 有 `content` / `count` / `fields` 类差异的会话（未解释，不能进名单）；
- `order_same_ts` 会话的逐 timestamp 复核不过；
- 名单超过 `CP_SESSION_EVENTS_READ_SESSIONS` 的硬上限（`MAX_READ_WHITELIST`，超出会被静默截断）。

用法::

    python scripts/audit/session_events_d1_list.py                    # 用最近一次演练报告，给人看
    python scripts/audit/session_events_d1_list.py --json             # 机器可读（含 env 行）
    python scripts/audit/session_events_d1_list.py --json-out data/x.json
    python scripts/audit/session_events_d1_list.py --json-out data/x.json \
        --write-whitelist-file data/session_events/_read_whitelist.txt
    python scripts/audit/session_events_d1_list.py --report <path>     # 指定某次演练报告

白名单承接（2027-01-02）：名单 >200 后旧上限已不够；运行期新增「白名单文件」承载
（agent.session_events：默认 <EVENTS_DIR>/_read_whitelist.txt，与 env 合并、上限
MAX_READ_WHITELIST=5000）。--write-whitelist-file 只在名单可出（verdict.ready）时
原子写入该文件（每行一个 id），运行期按文件 mtime/size 热生效，不需要重启。

退出码：0 = 名单可出（并只在这时打印 env 行 / 写白名单文件）；1 = 拒绝出名单；2 = 环境错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:  # 允许从任意目录直接运行
    sys.path.insert(0, ROOT)

from agent import session_events as se  # noqa: E402
from scripts.audit.session_events_rebuild_drill import (  # noqa: E402
    KIND_ORDER,
    REPORT_NAME,
    read_jsonl,
)

REASON_CLEAN = "clean"
REASON_EXPLAINED = "order_same_ts_explained"
D1_JSON_VERSION = 1
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_ENV = 2


def latest_report(events_dir: Path) -> Optional[Path]:
    """最近一次演练报告（按 mtime；找不到返回 None）"""
    hits = sorted(events_dir.glob("**/" + REPORT_NAME), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else None


def _group_by_ts(rows: List[Dict[str, Any]]) -> Dict[str, Counter]:
    groups: Dict[str, Counter] = {}
    for rec in rows:
        ts = str(rec.get("timestamp") or "")
        groups.setdefault(ts, Counter())[(
            str(rec.get("role") or ""), str(rec.get("content") or ""))] += 1
    return groups


def verify_same_ts(session_id: str, events_dir: Path, sessions_dir: Path) -> Dict[str, Any]:
    """逐 timestamp 复核 `(role, content)` 多重集是否相等（只读）"""
    original = read_jsonl(sessions_dir / session_id / "messages.jsonl")
    derived = se.messages_from_events(session_id, events_dir)
    go, gd = _group_by_ts(original), _group_by_ts(derived)
    bad: List[Dict[str, Any]] = []
    for ts in sorted(set(go) | set(gd)):
        a, b = go.get(ts) or Counter(), gd.get(ts) or Counter()
        if a != b:
            bad.append({"ts": ts, "missing": sum((a - b).values()),
                        "extra": sum((b - a).values())})
    return {
        "ok": not bad and set(go) == set(gd),
        "rows_original": len(original),
        "rows_derived": len(derived),
        "ts_groups": len(go),
        "bad_groups": bad[:5],
        "bad_count": len(bad),
    }


def build_list(report: Dict[str, Any], events_dir: Path, sessions_dir: Path,
               report_path: Optional[Path] = None) -> Dict[str, Any]:
    """从演练报告生成 D1 名单（不做任何写入）"""
    totals = report.get("totals") or {}
    comparable = int(totals.get("comparable") or 0)
    clean = [str(s) for s in (report.get("eligible_sessions") or [])]
    sessions: List[Dict[str, Any]] = [{"sid": sid, "reason": REASON_CLEAN} for sid in clean]
    explained: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    reasons: List[str] = []

    if comparable <= 0:
        reasons.append("演练报告里没有可比会话（证明不了任何东西）")

    for row in report.get("diff") or []:
        sid = str(row.get("sid") or "")
        status = str(row.get("status") or "")
        if status != KIND_ORDER:
            rejected.append({"sid": sid, "status": status,
                             "why": "不是同秒对顺序差异，未解释"})
            continue
        proof = verify_same_ts(sid, events_dir, sessions_dir)
        if not proof["ok"]:
            rejected.append({"sid": sid, "status": status,
                             "why": "逐时间戳多重集不等：%d 组" % proof["bad_count"],
                             "bad_groups": proof["bad_groups"]})
            continue
        entry = {"sid": sid, "reason": REASON_EXPLAINED,
                 "mismatched": int(row.get("mismatched") or 0),
                 "rows": proof["rows_original"], "ts_groups": proof["ts_groups"]}
        explained.append(entry)
        sessions.append(entry)

    # 【报告自洽性】ineligible 里点名却没进 diff 的会话 = 报告本身不完整（或新版报告换了字段），
    #   不校验就会静默漏掉一个会话 —— 名单看起来"可出"，实际少了一个，审计查不出来。
    named = {str(s) for s in (report.get("ineligible_sessions") or [])}
    covered = {str(row.get("sid") or "") for row in report.get("diff") or []}
    missing = sorted(named - covered)
    if missing:
        reasons.append("报告不自洽：%d 个 ineligible 会话不在 diff 明细里（%s）"
                       % (len(missing), "、".join(missing[:3])))

    if rejected:
        reasons.append("有 %d 个会话未解释，不能进名单" % len(rejected))
    if not sessions:
        reasons.append("名单为空（不生成空白名单）")
    limit = int(getattr(se, "MAX_READ_WHITELIST", 200) or 200)
    if len(sessions) > limit:
        reasons.append("名单 %d 个超过读取白名单上限 %d（会被静默截断）" % (len(sessions), limit))

    seen = set()
    ids: List[str] = []
    for entry in sessions:
        if entry["sid"] not in seen:
            seen.add(entry["sid"])
            ids.append(entry["sid"])

    ready = not reasons
    return {
        "version": D1_JSON_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "drill": {
            "report": str(report_path) if report_path else "",
            "generated_at": report.get("generated_at"),
            "comparable": comparable,
            "clean": int(totals.get("clean") or 0),
            "diff_sessions": int(totals.get("diff_sessions") or 0),
            "diff_rows": int(totals.get("diff_rows") or 0),
        },
        "counts": {
            "clean": len(clean),
            "explained": len(explained),
            "total": len(ids),
            "comparable": comparable,
            "limit": limit,
        },
        "sessions": sessions,
        "rejected": rejected,
        "env": ({"CP_SESSION_EVENTS_READ_SESSIONS": ",".join(ids)} if ready else {}),
        "verdict": {"ready": ready, "reasons": reasons},
    }


def print_human(plan: Dict[str, Any]) -> None:
    counts, drill = plan["counts"], plan["drill"]
    print("== P5 D1 灰度名单（events 档读取白名单）==")
    print("演练报告        : %s（%s）" % (drill["report"] or "(未指定)", drill.get("generated_at")))
    print("覆盖面          : 可比 %d · 逐行相等 %d · 有差异 %d 个 / %d 行"
          % (counts["comparable"], counts["clean"], drill["diff_sessions"], drill["diff_rows"]))
    print("名单            : %d 个（逐行相等 %d + 同秒对已解释 %d）"
          % (counts["total"], counts["clean"], counts["explained"]))
    for entry in plan["sessions"]:
        if entry["reason"] == REASON_EXPLAINED:
            print("  可解释        : %-34s 差异 %d 行 / %d 组"
                  % (entry["sid"], entry["mismatched"], entry["ts_groups"]))
    for row in plan["rejected"]:
        print("  未解释        : %-34s %-14s %s" % (row["sid"], row["status"], row["why"]))
    verdict = plan["verdict"]
    conclusion = "名单可出" if verdict["ready"] else "拒绝出名单 —— " + "；".join(verdict["reasons"])
    print("结论            : %s" % conclusion)
    if verdict["ready"]:
        print("env（.env 里配，不要贴到命令/日志）:")
        print("  CP_SESSION_EVENTS_READ_SESSIONS=%s" % plan["env"]["CP_SESSION_EVENTS_READ_SESSIONS"])


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="P5 D1 灰度名单生成器：eligible + 已复核的 order_same_ts（只读）")
    parser.add_argument("--report", default="", help="演练报告路径（默认取最近一次）")
    parser.add_argument("--events-dir", default="", help="事件根目录（默认 data/session_events）")
    parser.add_argument("--sessions-dir", default="", help="会话根目录（默认 data/sessions）")
    parser.add_argument("--json", action="store_true", help="只输出机器可读计划")
    parser.add_argument("--json-out", default="", help="把计划写到指定文件（可选）")
    parser.add_argument("--write-whitelist-file", default="",
                        help="名单可出时把会话 id 原子写入该文件（每行一个，运行期白名单文件）")
    args = parser.parse_args(argv)

    root = Path(ROOT)
    events_dir = Path(args.events_dir) if args.events_dir else root / "data" / "session_events"
    sessions_dir = Path(args.sessions_dir) if args.sessions_dir else root / "data" / "sessions"
    if not events_dir.is_dir():
        print("事件目录不存在：%s" % events_dir, file=sys.stderr)
        return EXIT_ENV
    if not sessions_dir.is_dir():
        print("会话目录不存在：%s" % sessions_dir, file=sys.stderr)
        return EXIT_ENV
    report_path = Path(args.report) if args.report else latest_report(events_dir)
    if report_path is None or not report_path.is_file():
        print("演练报告不存在（先跑 scripts/audit/session_events_rebuild_drill.py）：%s"
              % (report_path or events_dir), file=sys.stderr)
        return EXIT_ENV
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("演练报告读不出来：%s" % type(exc).__name__, file=sys.stderr)
        return EXIT_ENV

    plan = build_list(report, events_dir, sessions_dir, report_path=report_path)
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + chr(10), encoding="utf-8")
    written = ""
    if args.write_whitelist_file and plan["verdict"]["ready"]:
        ids = [s["sid"] for s in plan["sessions"]]
        out = Path(args.write_whitelist_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text("\n".join(ids) + "\n", encoding="utf-8")
        os.replace(tmp, out)
        written = str(out)
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=1))
    else:
        print_human(plan)
        if args.json_out:
            print("计划            : %s" % args.json_out)
        if written:
            print("白名单文件      : %s（%d 条）" % (written, len(ids)))
    return EXIT_OK if plan["verdict"]["ready"] else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
