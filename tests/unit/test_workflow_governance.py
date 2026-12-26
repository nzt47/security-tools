# -*- coding: utf-8 -*-
"""Phase 3 模板治理纯函数测试。"""
from datetime import datetime, timedelta

from agent.workflow_learning.governance import assessment, health_score, success_rate
from agent.workflow_learning.models import LearnedWorkflow

NOW = datetime(2026, 12, 26, 12, 0, 0)


def _wf(**kw):
    base = dict(id="g-1", name="治理", task_signature="治理|测试")
    base.update(kw)
    return LearnedWorkflow(**base)


def test_health_and_rate():
    wf = _wf(success_count=9, failure_count=1)
    assert success_rate(wf) == 0.9
    assert health_score(wf) == 0.9
    assert health_score(_wf()) == 0.5


def test_archive_candidate_and_owner_warning():
    old = (NOW - timedelta(days=61)).isoformat()
    wf = _wf(status="active", last_used_at=old, success_count=3, failure_count=0)
    a = assessment(wf, now=NOW)
    assert a["idle_days"] == 61 and a["archive_candidate"] is True
    assert "owner_unassigned" in a["warnings"]
    assert "idle_archive_candidate" in a["warnings"]
    fresh = _wf(owner="builtin:template", last_used_at=(NOW - timedelta(days=1)).isoformat())
    a2 = assessment(fresh, now=NOW)
    assert a2["archive_candidate"] is False and a2["warnings"] == []
    assert a2["template_version"] == "1.0.0"


def test_low_health_warning():
    wf = _wf(success_count=1, failure_count=9, owner="x")
    a = assessment(wf, now=NOW)
    assert a["health"] == 0.1 and "low_health" in a["warnings"]