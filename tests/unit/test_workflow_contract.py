# -*- coding: utf-8 -*-
"""Phase 1 IR v0 契约：expect / retry / side_effect + dry-run + 结构化 step log。"""
from __future__ import annotations

import pytest

from agent.workflow_learning.contract import evaluate_expect, retry_plan
from agent.workflow_learning.executor import WorkflowExecutor
from agent.workflow_learning.matcher import WorkflowMatcher
from agent.workflow_learning.models import LearnedWorkflow, WorkflowStep
from agent.workflow_learning.repository import WorkflowRepository


def _repo(tmp_path):
    return WorkflowRepository(path=str(tmp_path / "wf.json"))


def _wf(steps, **kw):
    base = dict(id="c-1", name="契约测试", task_signature="契约|测试",
                workflow_type="toolchain", steps=steps)
    base.update(kw)
    return LearnedWorkflow(**base)


class TestEvaluateExpect:
    def test_空_expect_恒过(self):
        assert evaluate_expect(None, "x") == (True, "")
        assert evaluate_expect({}, None) == (True, "")

    def test_contains_列表与_non_empty(self):
        assert evaluate_expect({"contains": ["a", "b"]}, "xxa b")[0] is True
        assert evaluate_expect({"contains": "z"}, "abc")[0] is False
        assert evaluate_expect({"non_empty": True}, "  ")[0] is False
        assert evaluate_expect({"non_empty": True}, {"k": 1})[0] is True

    def test_json_has_keys(self):
        assert evaluate_expect({"json_has_keys": ["items"]}, '{"items": 1}')[0] is True
        assert evaluate_expect({"json_has_keys": ["items"]}, "{}")[0] is False
        assert evaluate_expect({"json_has_keys": ["items"]}, "not-json")[0] is False
        assert evaluate_expect({"json_has_keys": ["items"]}, {"items": []})[0] is True

    def test_regex_and_chars(self):
        assert evaluate_expect({"regex": "P5"}, "x P5 y")[0] is True
        assert evaluate_expect({"max_chars": 3}, "abcd")[0] is False
        assert evaluate_expect({"min_chars": 3}, "ab")[0] is False

    def test_未知键_fail_closed(self):
        ok, detail = evaluate_expect({"nope": 1}, "x")
        assert ok is False and "未知" in detail


class TestContractValidation:
    def test_非法_side_effect_被拒(self):
        with pytest.raises(ValueError):
            WorkflowStep(step_id="s1", tool_name="read_file", side_effect="delete")

    def test_非法_expect_被拒(self):
        with pytest.raises(ValueError):
            WorkflowStep(step_id="s1", tool_name="read_file", expect={"bogus": 1})
        with pytest.raises(ValueError):
            WorkflowStep(step_id="s1", tool_name="read_file", expect={"min_chars": -1})

    def test_retry_越界被拒(self):
        with pytest.raises(ValueError):
            WorkflowStep(step_id="s1", tool_name="read_file", retry={"times": 9})
        with pytest.raises(ValueError):
            WorkflowStep(step_id="s1", tool_name="read_file", retry={"backoff_ms": -1})
        assert retry_plan(None) == (0, 0)
        assert retry_plan({"times": 2, "backoff_ms": 50}) == (2, 50)


class TestExecutorDryRunAndExpect:
    def test_dry_run_写步骤不执行且不记统计(self, tmp_path):
        repo = _repo(tmp_path)
        calls = []
        wf = _wf([WorkflowStep(step_id="w", tool_name="write_file",
                               params_template={"path": "a.txt", "content": "x"},
                               side_effect="write", expect={"non_empty": True})])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(),
                              tool_executor=lambda n, p: calls.append(n) or "ok")
        res = ex.execute_by_id(wf.id, "契约测试", dry_run=True)
        assert calls == []
        assert res.dry_run is True and res.run_id
        assert res.step_log[0]["status"] == "would_execute"
        assert repo.get(wf.id).success_count == 0
        assert res.step_log[0]["side_effect"] == "write"

    def test_dry_run_只读步骤真实预检并验_expect(self, tmp_path):
        repo = _repo(tmp_path)
        calls = []
        wf = _wf([WorkflowStep(step_id="r", tool_name="read_file",
                               params_template={"path": "x"},
                               side_effect="read", expect={"contains": "hello"})])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(),
                              tool_executor=lambda n, p: calls.append(n) or "hello world")
        res = ex.execute_by_id(wf.id, "契约测试", dry_run=True)
        assert calls == ["read_file"]
        assert res.success is True
        assert res.step_log[0]["status"] == "passed"
        assert res.step_log[0]["expect_ok"] is True
        assert repo.get(wf.id).success_count == 0

    def test_expect_失败后重试成功(self, tmp_path):
        repo = _repo(tmp_path)
        n = {"i": 0}

        def _tool(name, params):
            n["i"] += 1
            return "bad" if n["i"] < 2 else "good"

        wf = _wf([WorkflowStep(step_id="r", tool_name="read_file",
                               params_template={"path": "x"},
                               side_effect="read", expect={"contains": "good"},
                               retry={"times": 1, "backoff_ms": 0})])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(), tool_executor=_tool)
        res = ex.execute_by_id(wf.id, "契约测试")
        assert res.success is True
        assert n["i"] == 2
        assert res.step_log[0]["status"] == "passed"
        assert res.step_log[0]["attempts"] == 2

    def test_expect_重试耗尽则失败(self, tmp_path):
        repo = _repo(tmp_path)
        calls = []
        wf = _wf([WorkflowStep(step_id="r", tool_name="read_file",
                               params_template={"path": "x"},
                               side_effect="read", expect={"contains": "good"})])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(),
                              tool_executor=lambda n, p: calls.append(n) or "bad")
        res = ex.execute_by_id(wf.id, "契约测试")
        assert res.success is False
        assert calls == ["read_file"]
        assert "expect" in (res.error or "")
        assert res.step_log[-1]["status"] == "failed"
        assert res.run_id

    def test_不执行时仍返回_step_log(self, tmp_path):
        repo = _repo(tmp_path)
        wf = _wf([WorkflowStep(step_id="s1", tool_name="read_file",
                               params_template={"path": "x"}, side_effect="read"),
                  WorkflowStep(step_id="s2", tool_name="read_file",
                               params_template={"path": "x"}, side_effect="read")])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(),
                              tool_executor=lambda n, p: "ok")
        res = ex.execute_by_id(wf.id, "契约测试")
        assert res.success is True and len(res.step_log) == 2
        assert all(x["status"] == "passed" for x in res.step_log)
        assert res.step_log[0]["attempts"] == 1

class TestCheckpointResume:
    def test_失败落盘_续跑跳过已完成步骤(self, tmp_path, monkeypatch):
        import agent.workflow_learning.checkpoint_store as cs
        monkeypatch.setattr(cs, "RUN_DIR", tmp_path / "runs")
        repo = _repo(tmp_path)
        calls = {"one": 0, "two": 0}
        state = {"fail": True}

        def _tool(name, params):
            calls[params.get("path")] += 1
            if params.get("path") == "two" and state["fail"]:
                raise RuntimeError("boom")
            return name + ":ok"

        wf = _wf([
            WorkflowStep(step_id="s1", tool_name="read_file",
                         params_template={"path": "one"}, side_effect="read"),
            WorkflowStep(step_id="s2", tool_name="read_file",
                         params_template={"path": "two"}, side_effect="read"),
        ])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(), tool_executor=_tool)
        res = ex.execute_by_id(wf.id, "契约测试")
        assert res.success is False
        assert calls == {"one": 1, "two": 1}
        cp = cs.load_checkpoint(res.run_id)
        assert cp is not None and cp["done_steps"] == ["s1"]
        assert cp["ctx"]["step"]["s1"]["output"] == "read_file:ok"

        state["fail"] = False
        res2 = ex.execute_by_id(wf.id, "契约测试", resume_run_id=res.run_id)
        assert res2.success is True
        assert res2.run_id == res.run_id
        assert calls == {"one": 1, "two": 2}
        assert res2.step_log[0]["status"] == "skipped"
        assert res2.step_log[0]["reason"] == "resumed"
        assert cs.load_checkpoint(res.run_id) is None

    def test_成功与_dry_run_不落_checkpoint(self, tmp_path, monkeypatch):
        import agent.workflow_learning.checkpoint_store as cs
        monkeypatch.setattr(cs, "RUN_DIR", tmp_path / "runs")
        repo = _repo(tmp_path)
        wf = _wf([WorkflowStep(step_id="s1", tool_name="read_file",
                               params_template={"path": "x"}, side_effect="read")])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(),
                              tool_executor=lambda n, p: "ok")
        res = ex.execute_by_id(wf.id, "契约测试")
        assert res.success is True
        assert cs.load_checkpoint(res.run_id) is None
        res2 = ex.execute_by_id(wf.id, "契约测试", dry_run=True)
        assert res2.dry_run is True
        assert cs.load_checkpoint(res2.run_id) is None

class TestReloadIfChanged:
    def test_外部写入后列表热重载(self, tmp_path):
        from agent.workflow_learning.service import WorkflowLearningService
        from agent.workflow_learning.templates import seed_templates

        repo_path = str(tmp_path / "wf.json")
        svc = WorkflowLearningService(repo_path=repo_path)
        assert svc.list_workflows() == []
        out = seed_templates(repo_path)
        assert out["added"]
        assert svc.reload_if_changed() is True
        ids = {w.id for w in svc.list_workflows()}
        assert "tpl-handoff-open" in ids
        assert svc.reload_if_changed() is False  # 未再变 → 不重复重载

class TestBackoffLockDiscipline:
    def test_retry_backoff_not_slept_and_exposed(self, tmp_path, monkeypatch):
        import agent.workflow_learning.executor as ex_mod

        def _boom(_seconds):
            raise AssertionError("sleep called inside workflow lock")

        monkeypatch.setattr(ex_mod.time, "sleep", _boom)
        repo = _repo(tmp_path)
        calls = {"n": 0}

        def _tool(name, params):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("flaky")
            return "ok"

        wf = _wf([WorkflowStep(step_id="s1", tool_name="read_file",
                               params_template={"path": "x"}, side_effect="read",
                               retry={"times": 2, "backoff_ms": 200})])
        repo.upsert(wf)
        ex = WorkflowExecutor(repo, WorkflowMatcher(), tool_executor=_tool)
        res = ex.execute_by_id(wf.id, "契约测试")
        assert res.success is True and calls["n"] == 2
        assert res.step_log[0]["attempts"] == 2
        assert res.step_log[0]["backoff_ms"] == 200

def test_dry_run_candidate_does_not_record_stats(tmp_path):
    repo = _repo(tmp_path)
    wf = _wf([WorkflowStep(step_id="s1", tool_name="read_file",
                           params_template={"path": "x"}, side_effect="read")])
    repo.upsert(wf)
    ex = WorkflowExecutor(repo, WorkflowMatcher(),
                          tool_executor=lambda name, params: "ok")
    res = ex.dry_run_candidate(wf, "任务", params={})
    assert res.dry_run is True and res.success is True
    assert repo.get(wf.id).success_count == 0
    assert repo.get(wf.id).failure_count == 0

def test_execute_by_id_with_backoff_sleeps_outside_and_resumes(tmp_path, monkeypatch):
    import time as _time
    import agent.workflow_learning.executor as ex_mod
    from agent.workflow_learning.models import WorkflowStep
    repo = _repo(tmp_path)
    calls = {"n": 0, "sleep": []}

    def _tool(name, params):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("flaky")
        return "ok"

    wf = _wf([WorkflowStep(step_id="s1", tool_name="read_file",
                           params_template={"path": "x"}, side_effect="read",
                           retry={"times": 2, "backoff_ms": 50})])
    repo.upsert(wf)
    ex = WorkflowExecutor(repo, WorkflowMatcher(), tool_executor=_tool)

    class _TimeProxy:
        def sleep(self, seconds):
            calls["sleep"].append(seconds)

        def __getattr__(self, name):
            return getattr(_time, name)

    monkeypatch.setattr(ex_mod, "time", _TimeProxy())
    res = ex.execute_by_id_with_backoff(wf.id, "任务", params={})
    assert res.success is True and calls["n"] == 2
    assert calls["sleep"] == [0.05]
    wf2 = repo.get(wf.id)
    assert wf2.success_count == 1 and wf2.failure_count == 0