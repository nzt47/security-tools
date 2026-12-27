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

def test_default_owner_rules():
    a = assessment(_wf(id="tpl-x"))
    assert a["owner"] == "builtin:template" and a["owner_source"] == "default:template"
    assert "owner_unassigned" not in a["warnings"]
    b = assessment(_wf(id="wf-x", source_session_id="sess-1"))
    assert b["owner"] == "session:sess-1" and b["owner_source"] == "default:session"
    assert "owner_unassigned" not in b["warnings"]


def test_duplicates_and_active_conflicts():
    from agent.workflow_learning.governance import report
    w1 = _wf(id="w1", task_signature="读取|文件", status="active", enabled=True, owner="a")
    w2 = _wf(id="w2", task_signature=" 读取|文件 ", status="active", enabled=True, owner="b")
    w3 = _wf(id="w3", task_signature="读取|文件", status="draft", enabled=False, owner="c")
    rep = report([w1, w2, w3])
    assert rep["duplicates"] == [{"task_signature": "读取|文件", "workflow_ids": ["w1", "w2", "w3"]}]
    assert rep["conflicts"] == [{"task_signature": "读取|文件", "active_ids": ["w1", "w2"]}]
    assert rep["duplicates"] and rep["total"] == 3

def test_drift_detection(tmp_path):
    from agent.workflow_learning.governance import detect_drift, report
    from agent.workflow_learning.models import WorkflowStep
    (tmp_path / "exists.txt").write_text("x", encoding="utf-8")
    s1 = WorkflowStep(step_id="s1", tool_name="read_file",
                      params_template={"path": "exists.txt"})
    s2 = WorkflowStep(step_id="s2", tool_name="nope",
                      params_template={"path": "missing.txt"})
    w = _wf(id="d-1", steps=[s1, s2], owner="x", status="active")
    drift = detect_drift([w], known_tools={"read_file"}, root=tmp_path)
    assert drift[0]["workflow_id"] == "d-1"
    codes = {r["code"] for r in drift[0]["reasons"]}
    assert {"tool_missing", "path_missing"} <= codes
    rep = report([w], root=tmp_path)
    assert "d-1" in rep["drift"]

def test_plan_recompile_queue_priority_and_cap():
    from agent.workflow_learning.governance import RECOMPILE_SLA_HOURS, plan_recompile_queue
    w1 = _wf(id="q-1", priority=90, owner="x", status="active")
    w2 = _wf(id="q-2", priority=10, owner="y", status="active")
    drift = [
        {"workflow_id": "q-2", "reasons": [{"code": "path_missing"}]},
        {"workflow_id": "q-1", "reasons": [{"code": "tool_missing"}]},
    ]
    q = plan_recompile_queue([w1, w2], drift=drift, max_per_day=1)
    assert q["scheduled"][0]["workflow_id"] == "q-1"
    assert q["deferred"][0]["workflow_id"] == "q-2"
    assert q["scheduled"][0]["queue_status"] == "scheduled"
    assert q["deferred"][0]["queue_status"] == "deferred"
    assert q["sla_hours"] == RECOMPILE_SLA_HOURS == 24
    assert q["max_per_day"] == 1