#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""工作流代理指标合报（Phase 3 看板数据源，只读）。

汇总：Phase 0 基线（重复请求/工作流/调度/设置）+ 模板治理（健康分/归档候选/未认领）
+ 编译器开关与评测集规模。复用 phase0_baseline.build 与 governance.report，不新建 HTTP 路由。
用法：python scripts/audit/workflow_metrics_report.py [--json] [--api]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

EVAL_SET = Path(ROOT) / "config" / "workflow_eval_set.json"
WORKFLOWS = Path(ROOT) / "data" / "learned_workflows.json"


def _workflows():
    from agent.workflow_learning.models import LearnedWorkflow
    if not WORKFLOWS.is_file():
        return []
    try:
        raw = json.loads(WORKFLOWS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    items = raw if isinstance(raw, list) else [v for v in (raw or {}).values()]
    out = []
    for it in items:
        if isinstance(it, dict):
            try:
                out.append(LearnedWorkflow(**it))
            except Exception:  # noqa: BLE001
                pass
    return out


def build(*, with_api: bool = False) -> dict:
    from scripts.audit.phase0_baseline import build as base_build
    from agent.workflow_learning.governance import report as gov_report
    base = base_build(with_api=with_api)
    gov = gov_report(_workflows())
    eval_count = 0
    try:
        eval_count = len((json.loads(EVAL_SET.read_text(encoding="utf-8")) or {}).get("items") or [])
    except Exception:  # noqa: BLE001
        pass
    budget = None
    try:
        bp = Path(ROOT) / "data" / "logs" / "workflow_compiler_budget.json"
        if bp.is_file():
            budget = json.loads(bp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return {
        "baseline": base,
        "governance_summary": {
            "total": gov["total"], "active": gov["active"],
            "archive_candidates": gov["archive_candidates"],
            "owner_unassigned_count": len(gov["owner_unassigned"]),
            "low_health": gov["low_health"],
            "duplicates": gov.get("duplicates") or [],
            "conflicts": gov.get("conflicts") or [],
        },
        "governance_items": gov["items"],
        "compiler": {
            "switch": "CP_WORKFLOW_COMPILER_ENABLED",
            "enabled": os.environ.get("CP_WORKFLOW_COMPILER_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"},
            "eval_set_items": eval_count,
            "budget": budget,
        },
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="workflow proxy metrics report (read-only)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--api", action="store_true")
    args = ap.parse_args(argv)
    rep = build(with_api=args.api)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    b = rep["baseline"]; g = rep["governance_summary"]; c = rep["compiler"]
    sr = b.get("sessions_repeat") or {}
    print("== 工作流代理指标合报（只读）==")
    print("重复请求（合并）: %s / %s = %s" % (sr.get("user_messages"), sr.get("distinct_normalized"), sr.get("duplicate_rate_all")))
    wf = b.get("workflows") or {}
    print("工作流: total=%s status=%s" % (wf.get("total"), wf.get("status")))
    print("治理: total=%s active=%s owner_unassigned=%s archive_candidates=%s low_health=%s duplicates=%s conflicts=%s" % (
        g["total"], g["active"], g["owner_unassigned_count"], len(g["archive_candidates"]), len(g["low_health"]),
        len(g.get("duplicates") or []), len(g.get("conflicts") or [])))
    print("编译器: switch=%s enabled=%s eval_set=%s" % (c["switch"], c["enabled"], c["eval_set_items"]))
    if b.get("scheduler"):
        print("调度:", json.dumps(b["scheduler"], ensure_ascii=False))
    if b.get("settings"):
        print("设置:", json.dumps(b["settings"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())