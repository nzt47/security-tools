#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""审批台账合并迁移：把 agent/data/approval_records.jsonl 并入 data/approval_records.jsonl（2026-12-12）

【为什么需要】审批台账一度有两个真源：
  · .env 的 APPROVAL_RECORDS_PATH 指向 agent/data/approval_records.jsonl（服务端/收件箱读写它）；
  · 代码默认、报警采集、审计镜像、带走包分类都指 data/approval_records.jsonl。
后果（真机）：消息中心报「有 1 条待审批」，审批收件箱里看不到 —— 提醒与收件箱不是同一个文件。

【为什么选"并到 data/"而不是"把默认改成 agent/data/"】
  多数消费方（代码默认 / alarm 源 / audit 迁移 / observability 事件 / 带走包清单）都已按
  data/ 写死；把默认改成 agent/data 要同时动这五处，且把运行期台账塞进包目录。并表只动
  **一份数据**，之后删掉 .env 那行覆盖即可回到单一默认路径。

【做法（可回滚）】
  1. 读两份台账，按 record_id 去重合并、按 created_at 排序；
  2. data/approval_records.jsonl 先备份为 .bak-<ts>，再原子写入合并结果；
  3. agent/data/approval_records.jsonl 改名 .migrated-<ts>（**不删除**，回滚用）；
  4. 把合并前遗留的 pending_review 按各自 TTL 判超时（走 ApprovalFlow.expire_pending
     的正规漏斗：状态机 + 审计 + 埋点），否则并表后会变成收件箱里的幽灵待办；
  5. 打印读数（前后条数/状态分布/超时清单）。

用法：
    python scripts/migrate_approval_ledger.py            # 干跑（只报告，不写）
    python scripts/migrate_approval_ledger.py --apply    # 真正执行（含备份）
    python scripts/migrate_approval_ledger.py --apply --target <path> --source <path>
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGET = ROOT / "data" / "approval_records.jsonl"
DEFAULT_SOURCE = ROOT / "agent" / "data" / "approval_records.jsonl"

#: tool_call 的待办时效（与 CP_TOOL_APPROVAL_TTL_SEC 同口径，默认 900s）
TOOL_TTL_SEC = 900.0
#: 其它对象类型的待办时效（技能/提示词提案可挂一天）
OTHER_TTL_SEC = 24 * 3600.0


def read_ledger(path: Path) -> List[Dict[str, Any]]:
    """逐行读台账（坏行跳过并计数，不因一行脏数据丢整份）。"""
    rows: List[Dict[str, Any]] = []
    if not path.exists():
        return rows
    for line in io.open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("record_id"):
            rows.append(rec)
    return rows


def merge_records(primary: List[Dict[str, Any]],
                  secondary: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """按 record_id 合并两份台账（primary 优先），返回 (按 created_at 升序的记录, 重名条数)。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for rec in secondary:
        merged[str(rec["record_id"])] = rec
    dup = 0
    for rec in primary:
        rid = str(rec["record_id"])
        if rid in merged:
            dup += 1
        merged[rid] = rec
    rows = sorted(merged.values(), key=lambda r: str(r.get("created_at") or ""))
    return rows, dup


def state_counts(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in rows:
        st = str(r.get("state") or "?")
        out[st] = out.get(st, 0) + 1
    return out


def _write_atomic(path: Path, rows: List[Dict[str, Any]]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(str(tmp), str(path))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="审批台账合并迁移（默认干跑）")
    ap.add_argument("--apply", action="store_true", help="真正执行（含备份与改名）")
    ap.add_argument("--target", default=str(DEFAULT_TARGET), help="目标台账（唯一真源）")
    ap.add_argument("--source", default=str(DEFAULT_SOURCE), help="待并入的旧台账")
    ap.add_argument("--tool-ttl", type=float, default=TOOL_TTL_SEC, help="tool_call 待办时效（秒）")
    ap.add_argument("--other-ttl", type=float, default=OTHER_TTL_SEC, help="其它对象待办时效（秒）")
    args = ap.parse_args(argv)

    target = Path(args.target)
    source = Path(args.source)
    t_rows = read_ledger(target)
    s_rows = read_ledger(source)
    print("目标 %s: %d 条 %s" % (target, len(t_rows), state_counts(t_rows)))
    print("来源 %s: %d 条 %s" % (source, len(s_rows), state_counts(s_rows)))
    if not source.exists():
        print("[skip] 旧台账不存在，无需迁移")
        return 0

    merged, dup = merge_records(t_rows, s_rows)
    print("合并后: %d 条（重名 %d 条，按 created_at 升序）%s" % (len(merged), dup, state_counts(merged)))
    stale = [r for r in merged if str(r.get("state")) == "pending_review"]
    print("遗留待办: %d 条 %s" % (len(stale), [r["record_id"] for r in stale]))
    if not args.apply:
        print("[dry-run] 未写任何文件；确认无误后加 --apply")
        return 0

    stamp = time.strftime("%Y%m%dT%H%M%S")
    if target.exists():
        backup = target.with_name(target.name + ".bak-" + stamp)
        shutil.copy2(target, backup)
        print("已备份目标:", backup.name)
    _write_atomic(target, merged)
    moved = source.with_name(source.name + ".migrated-" + stamp)
    source.rename(moved)
    print("旧台账已改名:", moved.name)

    # 遗留待办按 TTL 判超时（走审批流正规漏斗；失败只告警，不改迁移结果）
    expired: List[str] = []
    try:
        sys.path.insert(0, str(ROOT))
        from agent.skills_mgmt.approval import ApprovalFlow
        flow = ApprovalFlow(records_path=str(target))
        for ot, ttl in (("tool_call", float(args.tool_ttl)), ("", float(args.other_ttl))):
            for rec in flow.expire_pending(older_than_seconds=ttl, actor="system",
                                           note="审批台账合并迁移：遗留待办按 TTL 判超时",
                                           object_type=ot):
                expired.append(rec.record_id)
    except Exception as exc:  # noqa: BLE001 迁移不因超时清理失败而回滚
        print("[warn] 遗留待办超时清理失败（需人工处理）:", type(exc).__name__, exc)
    print("超时拒绝:", len(expired), expired)

    final_rows = read_ledger(target)
    print("迁移后: %d 条 %s" % (len(final_rows), state_counts(final_rows)))
    pending = [r["record_id"] for r in final_rows if str(r.get("state")) == "pending_review"]
    print("剩余待办:", len(pending), pending)
    print("请重启服务后复核审批收件箱（并确认 .env 不再覆盖 APPROVAL_RECORDS_PATH）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
