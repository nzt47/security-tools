#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Phase 2 编译器离线评测（默认关；本脚本进程内临时开 CP_WORKFLOW_COMPILER_ENABLED=1，真正 LLM 只在编译期）。

读 config/workflow_eval_set.json，调用 compiler.compile_intent（真实默认后端，2 次尝试），
汇总：可编译率、拒答正确率、工具选择一致率、校验失败原因；不执行任何编译出的 IR。
用法：python scripts/audit/workflow_compiler_eval.py [--limit N] [--json PATH]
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Phase 2 workflow compiler evaluation")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv)
    from agent.workflow_learning import compiler
    from agent.workflow_learning.validator import _resolve_effect
    os.environ[compiler.SWITCH_ENV] = "1"
    data = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    items = list(data.get("items") or [])
    if args.limit > 0:
        items = items[:args.limit]
    try:
        from agent.lines.models import load_tool_meta
        known = set(load_tool_meta().keys())
    except Exception as exc:  # noqa: BLE001
        print("load_tool_meta failed:", exc)
        return 2
    effects = {n: _resolve_effect(n, None) for n in known}
    rows = []
    for it in items:
        r = compiler.compile_intent(it["intent"], known_tools=known,
                                    tool_effects=effects, max_attempts=2)
        ok = bool(r.get("ok"))
        used = []
        if ok:
            used = [str(s.get("tool_name") or "") for s in (r.get("ir") or {}).get("steps") or []]
        expected_tools = set(it.get("expected_tools") or [])
        acceptable = it.get("acceptable_tool_sets") or []
        if not ok:
            tool_ok = None
        elif acceptable:
            tool_ok = any(set(s) <= set(used) for s in acceptable)
        elif expected_tools:
            tool_ok = expected_tools.issubset(set(used))
        else:
            tool_ok = True
        expect_valid = bool(it.get("expect_valid", True))
        if it.get("expect_valid_any"):
            # 意图本身存在“编译检索”或“fail-closed 拒答”两种合理路径时，两者都接受
            verdict_ok = (tool_ok if (ok and (expected_tools or acceptable)) else True)
        else:
            verdict_ok = (ok == expect_valid) and (tool_ok if (ok and (expected_tools or acceptable)) else True)
        rows.append({"id": it.get("id"), "expect_valid": expect_valid, "ok": ok,
                     "code": r.get("code", ""), "attempts": r.get("attempts"),
                     "used_tools": used, "expected_tools": sorted(expected_tools),
                     "tool_ok": tool_ok, "pass": bool(verdict_ok),
                     "errors": (r.get("errors") or [])[:3],
                     "missing_capabilities": r.get("missing_capabilities") or []})
    total = len(rows)
    passed = sum(1 for x in rows if x["pass"])
    compilable = sum(1 for x in rows if x["ok"])
    summary = {"total": total, "pass": passed, "pass_rate": round(passed / total, 4) if total else None,
               "compilable": compilable, "uncompilable": sum(1 for x in rows if x["code"] == "UNCOMPILABLE"),
               "validation_failed": sum(1 for x in rows if x["code"] == "VALIDATION_FAILED"),
               "backend_error": sum(1 for x in rows if x["code"] in {"COMPILER_BACKEND_ERROR", "COMPILER_BACKEND_UNAVAILABLE"}),
               "tool_consistent": sum(1 for x in rows if x["tool_ok"] is True)}
    out = {"summary": summary, "rows": rows}
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    for x in rows:
        print(" %s %s ok=%s code=%s tools=%s fail=%s" % (
            x["id"], "PASS" if x["pass"] else "FAIL", x["ok"], x["code"], x["used_tools"],
            (x["errors"] or x["missing_capabilities"])[:1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())