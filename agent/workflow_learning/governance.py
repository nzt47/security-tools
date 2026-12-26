# -*- coding: utf-8 -*-
"""模板治理（Phase 3，2026-12-26）：Owner / semver / 健康分 / 归档候选（纯函数，无 I/O）。

口径：健康分 = 成功次数 ÷ 总运行次数（无运行 = 0.5 未验证）；
归档候选 = 活跃模板且距最近使用/创建 ≥ idle_days（默认 60 天）；
低健康 = 运行 ≥5 且健康分 <0.5；未认领 = owner 为空。只读，不改仓库。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional


def success_rate(wf: Any) -> Optional[float]:
    s = int(getattr(wf, "success_count", 0) or 0)
    f = int(getattr(wf, "failure_count", 0) or 0)
    t = s + f
    return round(s / t, 4) if t else None


def health_score(wf: Any) -> float:
    rate = success_rate(wf)
    return 0.5 if rate is None else float(rate)


def _parse_dt(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value))
    except Exception:  # noqa: BLE001
        return None


def assessment(wf: Any, *, now: Optional[datetime] = None, idle_days: int = 60) -> Dict[str, Any]:
    now = now or datetime.now()
    s = int(getattr(wf, "success_count", 0) or 0)
    f = int(getattr(wf, "failure_count", 0) or 0)
    runs = s + f
    last = _parse_dt(getattr(wf, "last_used_at", None))
    created = _parse_dt(getattr(wf, "created_at", None))
    ref = last or created
    idle = (now - ref) if ref else None
    idle_d = idle.days if idle is not None else None
    health = health_score(wf)
    owner = str(getattr(wf, "owner", "") or "").strip()
    status = str(getattr(wf, "status", "") or "")
    warnings: List[str] = []
    if not owner:
        warnings.append("owner_unassigned")
    if idle_d is not None and idle_d >= idle_days:
        warnings.append("idle_archive_candidate")
    if runs >= 5 and health < 0.5:
        warnings.append("low_health")
    return {
        "workflow_id": str(getattr(wf, "id", "") or ""),
        "owner": owner,
        "template_version": str(getattr(wf, "template_version", "") or ""),
        "status": status,
        "runs": runs,
        "success_count": s,
        "failure_count": f,
        "success_rate": success_rate(wf),
        "health": health,
        "idle_days": idle_d,
        "archive_candidate": bool(status == "active" and idle_d is not None and idle_d >= idle_days),
        "warnings": warnings,
    }


def report(workflows: Iterable[Any], *, now: Optional[datetime] = None,
           idle_days: int = 60) -> Dict[str, Any]:
    items = [assessment(w, now=now, idle_days=idle_days) for w in workflows]
    return {
        "total": len(items),
        "active": sum(1 for i in items if i["status"] == "active"),
        "archive_candidates": sorted(i["workflow_id"] for i in items if i["archive_candidate"]),
        "owner_unassigned": sorted(i["workflow_id"] for i in items if "owner_unassigned" in i["warnings"]),
        "low_health": sorted(i["workflow_id"] for i in items if "low_health" in i["warnings"]),
        "items": items,
    }