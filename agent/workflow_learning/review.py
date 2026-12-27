# -*- coding: utf-8 -*-
"""L2 人审辅助（Phase 2，2026-12-27）：IR 机器可读 diff 与候选入草稿。

纯函数优先：diff 只做比较；不保存/不执行/不启用。入草稿强制 status=draft、enabled=False。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional

from .models import LearnedWorkflow, WorkflowStatus

_STEP_FIELDS = (
    "step_id", "tool_name", "params_template", "expect", "retry",
    "side_effect", "condition", "description", "prompt_template",
    "need_llm", "output_key", "output_schema",
)


def _norm(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _steps(ir: Any) -> List[Dict[str, Any]]:
    raw = (ir or {}).get("steps") if isinstance(ir, dict) else []
    return [s for s in (raw or []) if isinstance(s, dict)]


def _step_ids(steps: List[Dict[str, Any]]) -> List[str]:
    return [str(s.get("step_id") or i) for i, s in enumerate(steps)]


def diff_workflow_ir(base_ir: Dict[str, Any], candidate_ir: Dict[str, Any], *,
                     failed_step: Optional[str] = None, window: int = 1) -> Dict[str, Any]:
    """候选 IR 相对基准的机器可读 diff；changed/added 步骤与失败步骤的窗口关系。"""
    base = base_ir if isinstance(base_ir, dict) else {}
    cand = candidate_ir if isinstance(candidate_ir, dict) else {}
    base_steps = _steps(base)
    cand_steps = _steps(cand)
    b_ids = _step_ids(base_steps)
    c_ids = _step_ids(cand_steps)
    b_idx = {sid: i for i, sid in enumerate(b_ids)}
    c_idx = {sid: i for i, sid in enumerate(c_ids)}
    added = [sid for sid in c_ids if sid not in b_idx]
    removed = [sid for sid in b_ids if sid not in c_idx]
    fail_index: Optional[int] = None
    if failed_step:
        if failed_step in b_idx:
            fail_index = b_idx[failed_step]
        elif failed_step in c_idx:
            fail_index = c_idx[failed_step]
    lo = max(0, fail_index - window) if fail_index is not None else None
    hi = (fail_index + window) if fail_index is not None else None
    changed: List[Dict[str, Any]] = []
    out_of_window: List[str] = []
    for sid in c_ids:
        if sid not in b_idx:
            continue
        b = base_steps[b_idx[sid]]
        c = cand_steps[c_idx[sid]]
        fields = [f for f in _STEP_FIELDS if _norm(b.get(f)) != _norm(c.get(f))]
        for f in sorted(set(b) | set(c)):
            if f not in _STEP_FIELDS and _norm(b.get(f)) != _norm(c.get(f)):
                fields.append(f)
        if fields:
            idx = c_idx[sid]
            changed.append({"step_id": sid, "index": idx, "fields": fields})
            if fail_index is not None and not (lo <= idx <= hi):
                out_of_window.append(sid)
    if fail_index is not None:
        for sid in added:
            if not (lo <= c_idx[sid] <= hi):
                out_of_window.append(sid)
    top_fields = [k for k in sorted(set(base) | set(cand))
                  if k != "steps" and _norm(base.get(k)) != _norm(cand.get(k))]
    return {
        "failed_step": failed_step,
        "step_window": ({"min": lo, "max": hi} if fail_index is not None else None),
        "added_steps": added,
        "removed_steps": removed,
        "changed_steps": changed,
        "changed_top_fields": top_fields,
        "out_of_window": sorted(set(out_of_window)),
        "summary": {"added": len(added), "removed": len(removed),
                    "changed": len(changed), "top_fields": len(top_fields)},
    }


def new_draft_id(repo: Any, desired: str, ir: Dict[str, Any]) -> str:
    """给候选分配不冲突的新 id（已有则追加内容 hash 后缀；不覆盖现有模板）。"""
    base = (str(desired or "").strip() or "wf-review")[:48]
    if repo.get(base) is None:
        return base
    digest = hashlib.sha1(_norm(ir).encode("utf-8")).hexdigest()[:6]
    cand = "%s-%s" % (base, digest)
    n = 2
    while repo.get(cand) is not None:
        cand = "%s-%s-%d" % (base, digest, n)
        n += 1
    return cand


def to_draft_workflow(ir: Dict[str, Any], repo: Any, *,
                      owner: str = "human-review") -> LearnedWorkflow:
    """人审批准后落库为 **draft + disabled**（绝不自动启用/执行）；id 冲突时新建。"""
    wf = LearnedWorkflow(**ir)
    new_id = new_draft_id(repo, wf.id, ir)
    return wf.model_copy(update={
        "id": new_id,
        "status": WorkflowStatus.DRAFT,
        "enabled": False,
        "owner": owner,
        "source_session_id": "human-review",
        "success_count": 0,
        "failure_count": 0,
    })