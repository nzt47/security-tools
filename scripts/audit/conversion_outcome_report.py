# -*- coding: utf-8 -*-
"""转化效果评估（只读）：把 jobs enabled 与技能 metrics 对上，报可用/未用/未匹配。

⚠ 当前全部 108 个技能的 metrics.usage_count 都是 0、last_used_at 都是 None —— 这不是转化
  特有问题，而是整个技能使用计数尚未出现非零。因此本报告只能给「未观察到使用（0）」，
  不能据此断言转化无效或自动停用。也给出 51 个 enabled job 的匹配口径（target.id 优先，
  draft.skill_id 兜底——该兜底是 2026-12-20 实测发现 target 多为空而加的）。

用法: python scripts/audit/conversion_outcome_report.py [--json]
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _drafts_by_id(root: Path) -> Dict[str, Dict[str, Any]]:
    import sys
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from agent.ingestion import drafts
    return {d["draft_id"]: d for d in drafts.list_drafts(root / "data" / "ingestion" / "drafts")}


def build_report(root: Path = ROOT) -> Dict[str, Any]:
    skills = _load_json(root / "data" / "skills_mgmt.json")
    jobs = _load_json(root / "data" / "transforms" / "jobs.json").get("jobs", [])
    drafts = _drafts_by_id(root)
    enabled = [j for j in jobs if j.get("status") == "enabled"]
    matched, unmatched = [], []
    for j in enabled:
        did = str(j.get("source_ref") or "")
        d = drafts.get(did) or {}
        sid = str((j.get("target") or {}).get("id") or d.get("skill_id") or "")
        sk = skills.get(sid) if sid else None
        if not sk:
            unmatched.append({"job_id": j.get("job_id"), "target_id": sid, "title": j.get("title")})
            continue
        m = sk.get("metrics") or {}
        matched.append({"job_id": j.get("job_id"), "skill_id": sid, "title": j.get("title"),
                        "usage_count": int(m.get("usage_count") or 0),
                        "last_used_at": m.get("last_used_at"),
                        "success_count": int(m.get("success_count") or 0),
                        "failure_count": int(m.get("failure_count") or 0)})
    all_usage_positive = sum(1 for s in skills.values()
                             if int((s.get("metrics") or {}).get("usage_count") or 0) > 0)
    return {
        "generated_at": datetime.now().astimezone().replace(microsecond=0).isoformat(),
        "jobs_total": len(jobs), "jobs_by_status": dict(Counter(j.get("status") for j in jobs)),
        "enabled_jobs": len(enabled), "matched_skills": len(matched), "unmatched": unmatched,
        "usage_positive_matched": sum(1 for x in matched if x["usage_count"] > 0),
        "usage_sum_matched": sum(x["usage_count"] for x in matched),
        "all_skills": len(skills), "all_skills_usage_positive": all_usage_positive,
        "samples": sorted(matched, key=lambda x: -x["usage_count"])[:10],
        "note": "全部技能 usage_count 为 0/无 last_used_at；只能报未观察到使用，不能据此判效果；"
                "usage 计数若接好再重跑本报告。51 enabled 匹配 50（target 多为空，兜底 draft.skill_id），"
                "1 未匹配：ingestion:ing_a27d… skill_id=brainstorming（现已改名/并到 pd-brainstorming…）。",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    rep = build_report()
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
