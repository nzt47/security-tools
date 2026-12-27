# -*- coding: utf-8 -*-
"""L2 人审辅助测试：IR diff / 窗口标记 / 入草稿不启用。"""
from agent.workflow_learning.review import diff_workflow_ir, new_draft_id, to_draft_workflow


def _step(sid="s1", tool="read_file", **kw):
    base = {"step_id": sid, "tool_name": tool, "params_template": {"path": "x"},
            "side_effect": "read"}
    base.update(kw)
    return base


def _ir(steps, **kw):
    base = {"id": "c-1", "name": "t", "task_signature": "读取|文件",
            "workflow_type": "toolchain", "steps": steps}
    base.update(kw)
    return base


def test_diff_changed_and_added_steps():
    base = _ir([_step("s1"), _step("s2")])
    cand = _ir([_step("s1", params_template={"path": "y"}), _step("s2"), _step("s3")])
    d = diff_workflow_ir(base, cand)
    assert d["summary"]["changed"] == 1 and d["summary"]["added"] == 1
    assert d["added_steps"] == ["s3"]
    assert d["changed_steps"][0]["step_id"] == "s1"
    assert "params_template" in d["changed_steps"][0]["fields"]


def test_diff_window_marks_out_of_window():
    base = _ir([_step("s1"), _step("s2"), _step("s3"), _step("s4")])
    cand = _ir([_step("s1", tool_name="grep"), _step("s2"), _step("s3"),
                _step("s4", tool_name="grep")])
    d = diff_workflow_ir(base, cand, failed_step="s1", window=1)
    assert d["step_window"] == {"min": 0, "max": 1}
    assert d["out_of_window"] == ["s4"]
    d2 = diff_workflow_ir(base, cand, failed_step="s1", window=3)
    assert d2["out_of_window"] == []


class _Repo:
    def __init__(self, ids=()):
        self.ids = set(ids)

    def get(self, wf_id):
        return object() if wf_id in self.ids else None

    def upsert(self, wf):
        self.ids.add(wf.id)


def test_new_draft_id_collision():
    ir = _ir([_step()])
    assert new_draft_id(_Repo(), "c-1", ir) == "c-1"
    nid = new_draft_id(_Repo({"c-1"}), "c-1", ir)
    assert nid != "c-1" and nid.startswith("c-1-")


def test_to_draft_workflow_forced_draft_disabled():
    ir = _ir([_step()], status="active", enabled=True, owner="x",
             success_count=5, failure_count=1)
    repo = _Repo({"c-1"})
    wf = to_draft_workflow(ir, repo)
    assert wf.id != "c-1"
    assert wf.enabled is False
    assert getattr(wf.status, "value", wf.status) == "draft"
    assert wf.owner == "human-review"
    assert wf.success_count == 0 and wf.failure_count == 0

def test_replan_state_ttl_reset(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    import agent.workflow_learning.review as rv
    monkeypatch.setattr(rv, "REPLAN_STATE_FILE", tmp_path / "replan.json")
    for n in (1, 2, 3):
        allowed, attempt = rv.begin_replan("wf-1")
        assert allowed is True and attempt == n
    allowed, attempt = rv.begin_replan("wf-1")
    assert allowed is False and attempt == 3
    rv.reset_replan("wf-1")
    assert rv.replan_attempts("wf-1") == 0
    rv.begin_replan("wf-2", now=datetime(2026, 12, 27, 10, 0, 0))
    assert rv.replan_attempts("wf-2", now=datetime(2026, 12, 27, 20, 0, 0)) == 1
    later = datetime(2026, 12, 28, 11, 0, 0)
    assert rv.replan_attempts("wf-2", now=later) == 0
    allowed, attempt = rv.begin_replan("wf-2", now=later)
    assert allowed is True and attempt == 1