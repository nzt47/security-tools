# -*- coding: utf-8 -*-
"""补账：缺 job 的旧草稿 → 补一条 job（转化评审合并前）。"""
from __future__ import annotations

import json


def _draft(base, did, *, form="skill", status="draft", enabled=False, adapter="trae", name="t"):
    d = base / did
    d.mkdir(parents=True)
    m = {"draft_id": did, "form": form, "status": status, "enabled": enabled,
         "adapter": adapter, "skill_id": did, "skill_name": name,
         "created_at": "2026-11-30T21:03:27+08:00"}
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    return d


def test_dry_run_lists_missing_and_writes_nothing(tmp_path):
    from agent.skills_mgmt.transform.reconcile import backfill_missing_draft_jobs
    _draft(tmp_path, "ing_missing", name="缺台账")
    r = backfill_missing_draft_jobs(dry_run=True, draft_dir=tmp_path, root=tmp_path)
    assert r["dry_run"] is True
    assert [c["draft_id"] for c in r["candidates"]] == ["ing_missing"]
    assert r["candidates"][0]["status"] == "candidate"
    assert r["created"] == []
    assert not (tmp_path / "data" / "transforms" / "jobs.json").exists()


def test_apply_creates_job_for_ingestion_and_learning_idempotent(tmp_path):
    from agent.skills_mgmt.transform.reconcile import backfill_missing_draft_jobs
    from agent.skills_mgmt.transform import jobs
    _draft(tmp_path, "ing_missing", form="tool", name="缺台账工具")
    _draft(tmp_path, "learn_missing", adapter="learning", name="缺台账学习")
    r = backfill_missing_draft_jobs(dry_run=False, draft_dir=tmp_path, root=tmp_path)
    assert len(r["created"]) == 2
    js = jobs.list_jobs(limit=100, include_archived=True, root=tmp_path)
    by = {j["source_ref"]: j for j in js}
    assert by["ing_missing"]["job_id"] == "ingestion:ing_missing"
    assert by["learn_missing"]["job_id"] == "learning:learn_missing"
    assert by["ing_missing"]["status"] == "candidate"
    assert by["ing_missing"]["form"] == "tool"
    assert by["ing_missing"]["title"] == "缺台账工具"
    again = backfill_missing_draft_jobs(dry_run=False, draft_dir=tmp_path, root=tmp_path)
    assert again["candidates"] == [] and again["created"] == []


def test_existing_job_is_not_modified(tmp_path):
    from agent.skills_mgmt.transform.reconcile import backfill_missing_draft_jobs
    from agent.skills_mgmt.transform import jobs
    _draft(tmp_path, "ing_known", status="draft")
    jobs.upsert_job(source="ingestion", source_ref="ing_known", form="skill", status="registered", root=tmp_path)
    r = backfill_missing_draft_jobs(dry_run=False, draft_dir=tmp_path, root=tmp_path)
    assert r["created"] == []
    j = jobs.get_job("ingestion:ing_known", root=tmp_path)
    assert j["status"] == "registered"


def test_status_mapping_for_draft_with_registered_or_enabled(tmp_path):
    from agent.skills_mgmt.transform.reconcile import backfill_missing_draft_jobs
    from agent.skills_mgmt.transform import jobs
    _draft(tmp_path, "ing_reg", status="registered")
    _draft(tmp_path, "ing_en", status="draft", enabled=True)
    _draft(tmp_path, "ing_merged", status="merged")
    backfill_missing_draft_jobs(dry_run=False, draft_dir=tmp_path, root=tmp_path)
    js = {j["source_ref"]: j for j in jobs.list_jobs(limit=100, include_archived=True, root=tmp_path)}
    assert js["ing_reg"]["status"] == "registered"
    assert js["ing_en"]["status"] == "enabled"
    assert js["ing_merged"]["status"] == "archived"
