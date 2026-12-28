#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""存量技能路由元数据回填 CLI（2026-12-28）。

默认只处理 git 跟踪的 data/skills_repo/*/skill.md（避免把本机运行时技能混入提交）；
已有 when_not_to_use / side_effects 的技能不改动；--check 只报告缺字段清单。

用法::
    python scripts/audit/backfill_skill_routing_metadata.py --check
    python scripts/audit/backfill_skill_routing_metadata.py --write
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.skills_mgmt.routing_metadata import backfill_file  # noqa: E402


def tracked_skill_files(root: Path) -> list:
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "data/skills_repo/*/skill.md", "data/skills_repo/*/SKILL.md"],
            cwd=str(root), text=True, encoding="utf-8",
        )
        files = [root / line.strip() for line in out.splitlines() if line.strip()]
        if files:
            return files
    except Exception:  # noqa: BLE001
        pass
    return sorted(root.glob("data/skills_repo/*/skill.md"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="技能路由元数据回填（确定性）")
    parser.add_argument("--write", action="store_true", help="写入缺失字段")
    parser.add_argument("--check", action="store_true", help="缺字段时退出 1")
    parser.add_argument("--root", default="", help="仓库根（默认当前）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else ROOT
    files = tracked_skill_files(root)
    results = []
    changed = 0
    for path in files:
        if not path.is_file():
            continue
        res = backfill_file(path, write=args.write)
        results.append({k: res[k] for k in ("path", "skill_id", "patch", "changed")})
        if res["changed"]:
            changed += 1
    out = {"root": str(root), "total": len(results), "changed": changed,
           "would_change": sum(1 for r in results if r["changed"]),
           "items": results}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"tracked skills={out['total']}，缺失/将回填={out['would_change']}，本次写入={changed}")
        for r in results:
            if r["patch"]:
                print("  -", r["skill_id"], ":", ", ".join(sorted(r["patch"])))
    if args.check and out["would_change"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())