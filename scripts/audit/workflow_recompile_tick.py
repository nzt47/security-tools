#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""工作流漂移/重编译队列每日 tick（零 token；只读模板 + 写运行期队列文件）。

读取 data/learned_workflows.json，计算治理报告与重编译计划（每日上限 10 / SLA 24h），
把结果写入 data/logs/workflow_recompile_queue.json；不调用 LLM、不改模板、不执行工作流。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

WORKFLOWS = Path(ROOT) / "data" / "learned_workflows.json"
OUT = Path(ROOT) / "data" / "logs" / "workflow_recompile_queue.json"


def _load_workflows():
    from agent.workflow_learning.models import LearnedWorkflow
    if not WORKFLOWS.is_file():
        return []
    raw = json.loads(WORKFLOWS.read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else [v for v in (raw or {}).values()]
    out = []
    for it in items:
        if isinstance(it, dict):
            try:
                out.append(LearnedWorkflow(**it))
            except Exception:  # noqa: BLE001
                pass
    return out


def tick() -> dict:
    from agent.workflow_learning.governance import report as gov_report
    rep = gov_report(_load_workflows())
    queue = rep.get("recompile_queue") or {}
    out = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "drift": rep.get("drift") or [],
           "drift_details": rep.get("drift_details") or [],
           "recompile_queue": queue,
           "active": rep.get("active"), "total": rep.get("total"),
           "owner_unassigned": len(rep.get("owner_unassigned") or []),
           "duplicates": rep.get("duplicates") or [],
           "conflicts": rep.get("conflicts") or []}
    try:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        tmp = OUT.with_name(OUT.name + ".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, OUT)
    except Exception:  # noqa: BLE001
        pass
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="workflow drift/recompile queue tick (zero-token)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    out = tick()
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        q = out.get("recompile_queue") or {}
        print("drift=%d scheduled=%d deferred=%d active=%s" % (
            len(out.get("drift") or []), len(q.get("scheduled") or []),
            len(q.get("deferred") or []), out.get("active")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())