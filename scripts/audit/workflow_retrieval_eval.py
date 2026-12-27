#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""工作流语义检索离线评测（Phase 3）：命中率 / 误匹配率。只读。

读 config/workflow_retrieval_eval.json 与 data/learned_workflows.json，调用 retrieval.retrieve_workflows；
命中 = expected id 出现在 top-k；负例 top1 若 exact 或 trigger_score>0 或 lexical≥0.35 计误匹配。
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

EVAL = Path(ROOT) / "config" / "workflow_retrieval_eval.json"
WORKFLOWS = Path(ROOT) / "data" / "learned_workflows.json"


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


def evaluate(top_k: int = 3) -> dict:
    from agent.workflow_learning.retrieval import retrieve_workflows
    cases = (json.loads(EVAL.read_text(encoding="utf-8")) or {}).get("cases") or []
    wfs = _load_workflows()
    details = []
    hits = 0
    positives = 0
    negatives = 0
    false_matches = 0
    for c in cases:
        q = str(c.get("query") or "")
        expected = set(c.get("expected") or [])
        rows = retrieve_workflows(q, wfs, top_k=top_k)
        top = rows[0] if rows else None
        if expected:
            positives += 1
            ok = any(r["workflow_id"] in expected for r in rows)
            hits += 1 if ok else 0
            details.append({"query": q, "expected": sorted(expected), "hit": bool(ok),
                            "top": [r["workflow_id"] for r in rows]})
        else:
            negatives += 1
            fm = bool(top and (top.get("exact") or top.get("trigger_score")
                               or float(top.get("lexical") or 0) >= 0.35))
            false_matches += 1 if fm else 0
            details.append({"query": q, "expected": [], "false_match": bool(fm),
                            "top": [r["workflow_id"] for r in rows]})
    return {"cases": len(cases), "positives": positives, "hits": hits,
            "hit_rate": round(hits / positives, 4) if positives else None,
            "negatives": negatives, "false_matches": false_matches,
            "false_match_rate": round(false_matches / negatives, 4) if negatives else None,
            "top_k": top_k, "details": details}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="workflow retrieval eval (read-only)")
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    rep = evaluate(top_k=args.top_k)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    print("== 检索评测 ==")
    print("正例 %d · 命中 %d · 命中率 %s · 负例 %d · 误匹配 %d · 误匹配率 %s" % (
        rep["positives"], rep["hits"], rep["hit_rate"],
        rep["negatives"], rep["false_matches"], rep["false_match_rate"]))
    for d in rep["details"]:
        if d.get("expected") and not d.get("hit"):
            print("  MISS", d["query"], "expected", d["expected"], "top", d["top"])
        if d.get("false_match"):
            print("  FALSE_MATCH", d["query"], "top", d["top"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())