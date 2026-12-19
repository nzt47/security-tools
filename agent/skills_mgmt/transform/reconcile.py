# -*- coding: utf-8 -*-
"""补账：让每个草稿目录都在统一作业台账里有一行。

2026-12-20「转化评审」合并前：页面改以 jobs ledger 为主列表；
旧 draft（created before the ledger hook / 漏写台账）没有对应 job ⇒ 合并后列表会漏它。
这里只补**缺**的 job，已有 job 一律不动；幂等；默认 dry_run。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

__all__ = ["backfill_missing_draft_jobs"]


def _draft_job_status(draft: Dict[str, Any]) -> str:
    """用草稿 manifest 的现状，决定补出来的 job 应落的初始状态（仅补缺时用）。"""
    if bool(draft.get("enabled")):
        return "enabled"
    st = str(draft.get("status") or "").strip().lower()
    if st == "registered":
        return "registered"
    if st == "merged":
        return "archived"
    return "candidate"


def backfill_missing_draft_jobs(*, dry_run: bool = True, draft_dir: Optional[Any] = None,
                               root: Optional[Any] = None) -> Dict[str, Any]:
    """给「有草稿目录、无 job 行」的 draft 补一条 job。

    只补缺（按 source_ref=draft_id 跨全部 source 检查）；不改已有 job。返回
    {dry_run, candidates:[{draft_id, source, form, title, status}], created}。
    """
    from agent.ingestion import drafts as drafts_mod
    from agent.skills_mgmt.transform import jobs as jobs_mod

    all_drafts = drafts_mod.list_drafts(draft_dir=draft_dir)
    existing = jobs_mod.list_jobs(limit=100000, include_archived=True, root=root)
    covered = {str(j.get("source_ref") or "") for j in existing}
    candidates: List[Dict[str, Any]] = []
    for d in all_drafts:
        did = str(d.get("draft_id") or "").strip()
        if not did or did in covered:
            continue
        adapter = ""
        try:
            man = drafts_mod.load_manifest(did, draft_dir=draft_dir).get("manifest") or {}
            adapter = str(man.get("adapter") or "")
        except Exception:  # noqa: BLE001 manifest 读不到时按 id 前缀兜底
            logger.debug("[draft-job-backfill] 读 manifest 失败: %s", did)
        source = "learning" if (adapter == "learning" or did.startswith("learn_")) else "ingestion"
        candidates.append({
            "draft_id": did,
            "source": source,
            "form": str(d.get("form") or "skill"),
            "title": str(d.get("skill_name") or d.get("skill_id") or did),
            "status": _draft_job_status(d),
            "artifacts": str(d.get("draft_dir") or ""),
        })
    if dry_run or not candidates:
        return {"dry_run": dry_run, "candidates": candidates, "created": []}

    created: List[Dict[str, Any]] = []
    for c in candidates:
        job = jobs_mod.upsert_job(
            source=c["source"], source_ref=c["draft_id"], form=c["form"],
            title=c["title"], artifacts=c["artifacts"], status=c["status"], root=root)
        created.append({"draft_id": c["draft_id"], "job_id": job.get("job_id"),
                        "status": job.get("status")})
    logger.info("[draft-job-backfill] 补 job %d 条（candidates=%d）", len(created), len(candidates))
    return {"dry_run": False, "candidates": candidates, "created": created}
