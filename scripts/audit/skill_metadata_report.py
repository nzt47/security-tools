#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""技能元数据表生成器（2026-12-28）。

读 data/skills_repo/<id>/skill.md 的 front matter + 正文「何时使用」小节，
输出全量技能卡片元数据表（MD/JSON）：
  id / name / description（token 估算）/ 触发条件 / when_not_to_use / side_effects。

用法::
    python scripts/audit/skill_metadata_report.py --markdown-out reports/skill_metadata_20261228.md --json-out reports/skill_metadata_20261228.json
    python scripts/audit/skill_metadata_report.py --check
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SKILLS_DIR = ROOT / "data" / "skills_repo"
TRIGGER_SECTIONS = ("何时使用", "使用场景", "使用时机", "适用场景", "适用条件",
                    "触发条件", "使用说明", "when to use", "usage")


def _count_tokens(text: str) -> int:
    if not text:
        return 0
    try:
        from memory.token_counter import TokenCounter
        return int(TokenCounter().count(text))
    except Exception:  # noqa: BLE001
        return (len(text) + 3) // 4


def _split_body(text: str) -> str:
    """返回 front matter 之后的正文（异常时返回原文）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[i + 1:])
    return text


def extract_trigger(body: str) -> str:
    """从正文「何时使用/触发条件/…」小节提取触发条件文本。"""
    lines = body.splitlines()
    out: List[str] = []
    capturing = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip().lower()
            capturing = any(k.lower() in heading for k in TRIGGER_SECTIONS)
            continue
        if capturing and stripped:
            out.append(stripped.lstrip("-* 0123456789.、）)").strip())
    text = "；".join([x for x in out if x])
    return text[:300]


def _tracked_skill_ids(root: Path) -> set:
    """git 跟踪的 skill.md 所属目录名集合（干净口径）。"""
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "data/skills_repo/*/skill.md", "data/skills_repo/*/SKILL.md"],
            cwd=str(root), text=True, encoding="utf-8",
        )
        return {Path(line.strip()).parent.name for line in out.splitlines() if line.strip()}
    except Exception:  # noqa: BLE001
        return set()


def collect_metadata(skills_dir: Path = SKILLS_DIR, tracked_only: bool = False) -> Dict[str, Any]:
    from agent.skills_mgmt.file_store import SkillFileStore
    index = SkillFileStore(repo_path=str(skills_dir)).load_metadata_index(refresh=True) or {}
    if tracked_only:
        tracked = _tracked_skill_ids(ROOT)
        index = {k: v for k, v in index.items() if k in tracked}
    rows: List[Dict[str, Any]] = []
    for sid in sorted(index):
        meta = index.get(sid) or {}
        md_path = None
        for name in ("skill.md", "SKILL.md"):
            p = skills_dir / sid / name
            if p.is_file():
                md_path = p
                break
        body = ""
        if md_path is not None:
            try:
                body = _split_body(md_path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                body = ""
        desc = str(meta.get("description") or "")
        desc_zh = str(meta.get("description_zh") or "")
        wntu = str(meta.get("when_not_to_use") or "").strip()
        side = str(meta.get("side_effects") or "").strip()
        rows.append({
            "id": sid,
            "name": str(meta.get("name") or sid),
            "description": desc,
            "description_zh": desc_zh,
            "description_tokens": _count_tokens(desc),
            "description_chars": len(desc),
            "trigger": extract_trigger(body),
            "when_not_to_use": wntu,
            "side_effects": side,
            "enabled": bool(meta.get("enabled", True)),
            "status": str(meta.get("status") or ""),
            "has_when_not_to_use": bool(wntu),
            "has_side_effects": bool(side),
        })
    enabled = [r for r in rows if r["enabled"]]
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root": str(skills_dir),
        "total": len(rows),
        "enabled": len(enabled),
        "with_when_not_to_use": sum(1 for r in rows if r["has_when_not_to_use"]),
        "with_side_effects": sum(1 for r in rows if r["has_side_effects"]),
        "with_trigger": sum(1 for r in rows if r["trigger"]),
        "skills": rows,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# 技能元数据表（自动生成）",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 技能总数：{report['total']}（启用 {report['enabled']}）",
        f"- 已声明 when_not_to_use：{report['with_when_not_to_use']}/{report['total']}",
        f"- 已声明 side_effects：{report['with_side_effects']}/{report['total']}",
        f"- 有触发条件小节：{report['with_trigger']}/{report['total']}",
        "",
        "> 存量技能缺失 when_not_to_use / side_effects 的如实标「未声明」，不编造；",
        "> 新技能（status-audit / solution-eval）已按 40–100 token 名片口径补齐。",
        "",
        "| id | name | description (tokens) | 触发条件 | 何时不该用 | 副作用 | status |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["skills"]:
        desc = (r["description"] or "").replace("|", "\\|").replace("\n", " ")[:260]
        trig = (r["trigger"] or "未声明").replace("|", "\\|").replace("\n", " ")[:180]
        wntu = (r["when_not_to_use"] or "未声明").replace("|", "\\|").replace("\n", " ")[:180]
        side = (r["side_effects"] or "未声明").replace("|", "\\|").replace("\n", " ")[:180]
        lines.append(
            f"| {r['id']} | {r['name']} | {desc} ({r['description_tokens']}) | {trig} | {wntu} | {side} | {r['status']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="技能元数据表生成/校验")
    parser.add_argument("--markdown-out", default="")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--tracked-only", action="store_true",
                        help="只统计 git 跟踪的 skill.md（干净口径，避免本机运行时技能）")
    parser.add_argument("--require-complete", default="",
                        help="逗号分隔的 skill id：必须声明 when_not_to_use 与 side_effects")
    args = parser.parse_args(argv)
    report = collect_metadata(tracked_only=args.tracked_only)
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[OK] JSON 已写出: {p}")
    if args.markdown_out:
        p = Path(args.markdown_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_markdown(report), encoding="utf-8")
        print(f"[OK] Markdown 已写出: {p}")
    print(f"技能 {report['total']}（启用 {report['enabled']}）· when_not_to_use {report['with_when_not_to_use']} · side_effects {report['with_side_effects']} · trigger {report['with_trigger']}")
    if args.check:
        problems = []
        from agent.skills_mgmt import skill_md_schema as schema
        scan = schema.scan_root(SKILLS_DIR)
        bad = [(i["skill_id"], i["errors"]) for i in scan["items"] if not i["ok"]]
        for sid, errs in bad:
            problems.append(f"{sid}: {errs}")
        by_id = {r["id"]: r for r in report["skills"]}
        for sid in [x.strip() for x in args.require_complete.split(",") if x.strip()]:
            row = by_id.get(sid)
            if not row:
                problems.append(f"缺少技能: {sid}")
            elif not (row["has_when_not_to_use"] and row["has_side_effects"]):
                problems.append(f"{sid} 缺少路由元数据（when_not_to_use/side_effects）")
        if problems:
            print("[FAIL] skill metadata check:")
            for p in problems:
                print("  - " + p)
            return 1
        print("[OK] skill metadata check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
