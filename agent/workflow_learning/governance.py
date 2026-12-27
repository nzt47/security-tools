# -*- coding: utf-8 -*-
"""模板治理（Phase 3，2026-12-26）：Owner / semver / 健康分 / 归档候选 / 重复冲突（纯函数，无 I/O）。

口径：健康分 = 成功次数 ÷ 总运行次数（无运行 = 0.5 未验证）；
归档候选 = 活跃模板且距最近使用/创建 ≥ idle_days（默认 60 天）；
低健康 = 运行 ≥5 且健康分 <0.5；Owner 默认归属：显式 owner > builtin:template（内置/种子）> session:<session_id>；
重复 = 未归档且 task_signature 归一化相同；冲突 = 重复组中 active+enabled 多于 1 个。只读，不改仓库。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple


def success_rate(wf: Any) -> Optional[float]:
    s = int(getattr(wf, "success_count", 0) or 0)
    f = int(getattr(wf, "failure_count", 0) or 0)
    t = s + f
    return round(s / t, 4) if t else None


def health_score(wf: Any) -> float:
    rate = success_rate(wf)
    return 0.5 if rate is None else float(rate)


def _status(wf: Any) -> str:
    st = getattr(wf, "status", "")
    return str(getattr(st, "value", st) or "")


def _parse_dt(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value))
    except Exception:  # noqa: BLE001
        return None


def effective_owner(wf: Any) -> Tuple[str, str]:
    """默认归属规则：显式 owner > builtin:template > session:<source_session_id>。"""
    owner = str(getattr(wf, "owner", "") or "").strip()
    if owner:
        return owner, "explicit"
    wid = str(getattr(wf, "id", "") or "")
    src = str(getattr(wf, "source_session_id", "") or "").strip()
    if src == "builtin:template" or wid.startswith("tpl-"):
        return "builtin:template", "default:template"
    if src:
        return "session:" + src, "default:session"
    return "", "unassigned"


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
    owner, owner_source = effective_owner(wf)
    status = _status(wf)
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
        "owner_source": owner_source,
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


def duplicates_conflicts(workflows: Iterable[Any]) -> Dict[str, Any]:
    """重复/冲突检测：未归档、task_signature 归一化相同即重复；重复组里 active+enabled 多于 1 个即冲突。"""
    groups: Dict[str, List[Any]] = {}
    for w in workflows:
        if _status(w) == "archived":
            continue
        sig = " ".join(str(getattr(w, "task_signature", "") or "").split()).lower()
        if not sig:
            continue
        groups.setdefault(sig, []).append(w)
    duplicates: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    for sig in sorted(groups):
        ws = groups[sig]
        if len(ws) <= 1:
            continue
        ids = sorted(str(getattr(w, "id", "") or "") for w in ws)
        duplicates.append({"task_signature": sig, "workflow_ids": ids})
        active = [str(getattr(w, "id", "") or "") for w in ws
                  if _status(w) == "active" and bool(getattr(w, "enabled", False))]
        if len(active) > 1:
            conflicts.append({"task_signature": sig, "active_ids": sorted(active)})
    return {"duplicates": duplicates, "conflicts": conflicts}


def report(workflows: Iterable[Any], *, now: Optional[datetime] = None,
           idle_days: int = 60, root: Any = None) -> Dict[str, Any]:
    ws = list(workflows)
    items = [assessment(w, now=now, idle_days=idle_days) for w in ws]
    dc = duplicates_conflicts(ws)
    drift = detect_drift(ws, root=root)
    queue = plan_recompile_queue(ws, drift=drift)
    return {
        "total": len(items),
        "active": sum(1 for i in items if i["status"] == "active"),
        "archive_candidates": sorted(i["workflow_id"] for i in items if i["archive_candidate"]),
        "owner_unassigned": sorted(i["workflow_id"] for i in items if "owner_unassigned" in i["warnings"]),
        "low_health": sorted(i["workflow_id"] for i in items if "low_health" in i["warnings"]),
        "duplicates": dc["duplicates"],
        "conflicts": dc["conflicts"],
        "drift": sorted(d["workflow_id"] for d in drift),
        "drift_details": drift,
        "recompile_queue": queue,
        "items": items,
    }

def detect_drift(workflows: Iterable[Any], *, known_tools: Optional[Iterable[str]] = None,
                 root: Any = None) -> List[Dict[str, Any]]:
    """漂移检测（只读）：工具不在当前能力清单、静态 path/root_path 文件已不存在。"""
    from pathlib import Path
    root_path = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    if known_tools is None:
        try:
            from agent.lines.models import load_tool_meta
            known_tools = set(load_tool_meta().keys())
        except Exception:  # noqa: BLE001
            known_tools = None
    known = set(known_tools) if known_tools is not None else None
    out: List[Dict[str, Any]] = []
    for wf in workflows:
        if _status(wf) == "archived":
            continue
        reasons: List[Dict[str, Any]] = []
        for step in (getattr(wf, "steps", None) or []):
            sid = str(getattr(step, "step_id", "") or "")
            tool = str(getattr(step, "tool_name", "") or "")
            if known is not None and tool and tool not in known:
                reasons.append({"code": "tool_missing", "step_id": sid, "value": tool})
            pt = getattr(step, "params_template", None)
            if isinstance(pt, dict):
                for key in ("path", "root_path", "file_path", "directory"):
                    val = pt.get(key)
                    if not isinstance(val, str) or not val.strip() or "$" in val or "{{" in val:
                        continue
                    p = Path(val)
                    if not p.is_absolute() and not (root_path / p).exists():
                        reasons.append({"code": "path_missing", "step_id": sid,
                                        "key": key, "value": val})
        if reasons:
            out.append({"workflow_id": str(getattr(wf, "id", "") or ""),
                        "reasons": reasons})
    return out

#: Phase 3 重编译队列约定：每日上限默认 10、SLA 24h（无状态规划；实际调度由后续任务器接入）
RECOMPILE_MAX_PER_DAY = 10
RECOMPILE_SLA_HOURS = 24


def plan_recompile_queue(workflows: Iterable[Any], *, drift: Optional[List[Dict[str, Any]]] = None,
                         max_per_day: int = RECOMPILE_MAX_PER_DAY) -> Dict[str, Any]:
    """无状态重编译队列规划：按 priority 高→低、漂移原因数多→少排序，截断每日上限。"""
    ws = list(workflows)
    by_id = {str(getattr(w, "id", "") or ""): w for w in ws}
    dr = drift if drift is not None else detect_drift(ws)
    entries: List[Dict[str, Any]] = []
    for d in dr:
        wid = str(d.get("workflow_id") or "")
        wf = by_id.get(wid)
        try:
            priority = int(getattr(wf, "priority", 50) or 50)
        except Exception:  # noqa: BLE001
            priority = 50
        entries.append({"workflow_id": wid, "priority": priority,
                        "reason_count": len(d.get("reasons") or []),
                        "reasons": d.get("reasons") or []})
    entries.sort(key=lambda e: (-e["priority"], -e["reason_count"], e["workflow_id"]))
    cap = max(0, int(max_per_day))
    scheduled = entries[:cap]
    deferred = entries[cap:]
    for e in scheduled:
        e["queue_status"] = "scheduled"
    for e in deferred:
        e["queue_status"] = "deferred"
    return {"sla_hours": RECOMPILE_SLA_HOURS, "max_per_day": cap,
            "scheduled": scheduled, "deferred": deferred,
            "note": "无状态批量规划；每日上限由调度器执行"}