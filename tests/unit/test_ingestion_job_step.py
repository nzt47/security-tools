# -*- coding: utf-8 -*-
"""S1 作业台账：草稿评审登记路径必须把 ingestion job 推进出 candidate（2026-12-19）。

实测：53 条 candidate 里 47 条草稿早已 registered+enabled —— 因为状态机 candidate→registered
非法，旧 _job_step 的 transition 抛 JobError 被 except 吞掉。
"""
from __future__ import annotations


def _jobs(tmp_path, monkeypatch):
    from agent.skills_mgmt.transform import jobs
    monkeypatch.setattr(jobs, "JOBS_REL", tmp_path / "jobs.json")
    return jobs


def _seed(jobs, did="ing_x"):
    jobs.upsert_job(source="ingestion", source_ref=did, form="skill", title="t")
    return jobs.job_id("ingestion", did)


def test_candidate_to_registered_via_reviewed(tmp_path, monkeypatch):
    jobs = _jobs(tmp_path, monkeypatch)
    jid = _seed(jobs)
    from plugins.ingestion import _job_step
    _job_step("ing_x", "registered")
    j = jobs.get_job(jid)
    assert j["status"] == "registered"
    assert [h["to"] for h in j["history"]] == ["reviewed", "registered"]


def test_candidate_to_enabled_walks_to_enabled(tmp_path, monkeypatch):
    jobs = _jobs(tmp_path, monkeypatch)
    jid = _seed(jobs, "ing_y")
    from plugins.ingestion import _job_step
    _job_step("ing_y", "enabled")
    j = jobs.get_job(jid)
    assert j["status"] == "enabled"
    assert [h["to"] for h in j["history"]] == ["reviewed", "registered", "enabled"]


def test_register_failed_uses_legal_failed_state(tmp_path, monkeypatch):
    jobs = _jobs(tmp_path, monkeypatch)
    jid = _seed(jobs, "ing_z")
    from plugins.ingestion import _job_step
    _job_step("ing_z", "register_failed")
    assert jobs.get_job(jid)["status"] == "failed"


def test_normalized_path_unchanged(tmp_path, monkeypatch):
    jobs = _jobs(tmp_path, monkeypatch)
    jid = _seed(jobs, "ing_n")
    from plugins.ingestion import _job_step
    _job_step("ing_n", "normalized")
    assert jobs.get_job(jid)["status"] == "normalized"