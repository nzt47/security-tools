#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""提示词五块消融评测 CLI（2026-12-28）。

用法::

    # 结构模式（默认；零网络；CI/日常守卫用）
    python scripts/audit/prompt_ablation.py --check
    python scripts/audit/prompt_ablation.py --print-md

    # 真实 LLM 消融（读 .env 的 LLM_BASE_URL / LLM_API_KEY；不打印密钥）
    python scripts/audit/prompt_ablation.py --mode llm --model deepseek-flash \
        --json-out reports/prompt_ablation_20261228.json \
        --markdown-out reports/prompt_ablation_20261228.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.eval import prompt_ablation as PA  # noqa: E402

BANNED_IN_OUTPUT_CONTRACT = ("【工具】", "提供的工具", "首条回复必须是", "直接发起函数调用")


def _load_config(path: str) -> dict | None:
    if not path:
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _check(report: dict) -> list[str]:
    """返回失败项列表；空列表 = 通过。"""
    problems: list[str] = []
    dup = report.get("duplication") or {}
    if not dup.get("ok"):
        bad = [r["phrase"] for r in dup.get("phrases", []) if not r.get("ok")]
        problems.append("跨节重复词超限: " + ", ".join(bad))
    variants = {v["name"]: v for v in report.get("variants", [])}
    if "baseline" not in variants:
        problems.append("缺少 baseline 变体")
    if not report.get("baseline_only") and len(variants) != 6:
        problems.append(f"变体数量应为 6（基线 + 5 块），实际 {len(variants)}")
    if not report.get("baseline_only"):
        for block in ("identity_boundary", "hard_gates", "task_flow", "output_contract", "reference"):
            if f"ablate:{block}" not in variants:
                problems.append(f"缺少消融变体 ablate:{block}")
    base = variants.get("baseline") or {}
    prompt = PA.render_system_prompt()
    if "## 输出契约" not in prompt:
        problems.append("基线缺少 输出契约 节")
    else:
        pos = prompt.find("## 输出契约")
        cur = prompt.find("## 当前状态")
        if cur >= 0 and pos > cur:
            problems.append("输出契约应位于易变尾簇之前")
    for banned in BANNED_IN_OUTPUT_CONTRACT:
        if banned in prompt:
            problems.append(f"默认提示词含 tools 守卫宣传标记: {banned}")
    if not base.get("tokens"):
        problems.append("基线 tokens 为 0")
    if report.get("mode") == "structural" and report.get("baseline_pass_rate") is not None:
        problems.append("结构模式不得给出任务成功率")
    try:
        cases = PA.load_cases()
        reg = PA.audit_rule_registry(case_ids=[c["id"] for c in cases["cases"]])
        if not reg.get("ok"):
            bad = [r["id"] + ("(缺用例:" + ",".join(r["missing_cases"]) + ")" if r["missing_cases"] else "") 
                   for r in reg.get("rules", []) if not r.get("ok")]
            problems.append("规则登记表校验失败: " + ", ".join(bad))
    except Exception as exc:  # noqa: BLE001
        problems.append(f"规则登记表读取失败: {exc}")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="提示词五块消融评测")
    parser.add_argument("--mode", choices=("structural", "llm"), default="structural")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--cases", default="", help="黄金用例集路径")
    parser.add_argument("--config", default="", help="提示词配置 JSON（缺省用代码默认配置）")
    parser.add_argument("--max-cases", type=int, default=0)
    parser.add_argument("--tier", choices=("", "planning", "fast"), default="",
                        help="应用到所有变体的分档脚手架（planning=精简基线 / fast=追加脚手架）")
    parser.add_argument("--only-baseline", action="store_true",
                        help="只跑基线变体（用于分档快速对照）")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--markdown-out", default="")
    parser.add_argument("--print-md", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    cfg = _load_config(args.config)
    kwargs = {"config": cfg, "cases_path": args.cases or None,
              "model": args.model, "max_cases": args.max_cases or None,
              "tier": args.tier or None, "only_baseline": args.only_baseline}
    if args.mode == "llm":
        kwargs["llm_callable"] = PA.call_llm
    report = PA.run_ablation(**kwargs)

    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[OK] JSON 报告已写出: {target}")
    md = PA.render_markdown(report)
    if args.markdown_out:
        target = Path(args.markdown_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(md, encoding="utf-8")
        print(f"[OK] Markdown 报告已写出: {target}")
    if args.print_md or (not args.json_out and not args.markdown_out and not args.check):
        print(md)

    if args.check:
        problems = _check(report)
        if problems:
            print("[FAIL] prompt_ablation check:")
            for p in problems:
                print("  - " + p)
            return 1
        print("[OK] prompt_ablation check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
