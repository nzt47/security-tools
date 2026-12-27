#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""模板治理只读报告（Phase 3）：健康分 / 归档候选 / 未认领 Owner / 代理指标。

只读：读 data/learned_workflows.json（不存在则空），不改文件、不发 HTTP。
用法：python scripts/audit/workflow_governance_report.py [--json]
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

WORKFLOWS = Path(ROOT) / "data" / "learned_workflows.json"


def _load():
    from agent.workflow_learning.models import LearnedWorkflow
    if not WORKFLOWS.is_file():
        return []
    try:
        raw = json.loads(WORKFLOWS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    items = raw if isinstance(raw, list) else [v for v in (raw or {}).values()]
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            out.append(LearnedWorkflow(**item))
        except Exception:  # noqa: BLE001
            continue
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="workflow governance report (read-only)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        from agent.workflow_learning.governance import report
    except Exception as exc:  # noqa: BLE001
        print("governance import failed:", exc)
        return 2
    rep = report(_load())
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    print("== 工作流模板治理报告（只读）==")
    print("总数 %d · active %d · 归档候选 %d · 未认领 %d · 低健康 %d" % (
        rep["total"], rep["active"], len(rep["archive_candidates"]),
        len(rep["owner_unassigned"]), len(rep["low_health"])))
    print("归档候选:", ", ".join(rep["archive_candidates"]) or "（无）")
    print("未认领 Owner:", ", ".join(rep["owner_unassigned"][:15]) or "（无）")
    print("低健康:", ", ".join(rep["low_health"]) or "（无）")
    print("重复组:", "; ".join("%s→%s" % (d["task_signature"], ",".join(d["workflow_ids"])) for d in rep.get("duplicates") or []) or "（无）")
    print("活跃冲突:", "; ".join("%s→%s" % (c["task_signature"], ",".join(c["active_ids"])) for c in rep.get("conflicts") or []) or "（无）")
    print("漂移模板:", ", ".join(rep.get("drift") or []) or "（无）")
    q = rep.get("recompile_queue") or {}
    print("重编译队列: scheduled=%s deferred=%s（SLA %sh，每日上限 %s）" % (
        len(q.get("scheduled") or []), len(q.get("deferred") or []),
        q.get("sla_hours"), q.get("max_per_day")))
    for it in sorted(rep["items"], key=lambda x: (x["health"], x["runs"]))[:10]:
        print(" - %s health=%.2f runs=%d idle=%s warnings=%s" % (
            it["workflow_id"], it["health"], it["runs"], it["idle_days"],
            ",".join(it["warnings"]) or "-"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())