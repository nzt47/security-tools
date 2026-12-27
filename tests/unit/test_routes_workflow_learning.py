"""工作流学习 HTTP 路由测试（技能面板操作按钮对应的 API）。

覆盖：
    - convert-to-skill 质量门控失败应返回 400（此前 WorkflowConvertError
      继承裸 Exception，漏到末位 except → 500，前端按钮报 HTTP 500）
    - convert-to-skill 结构性准入失败（单字触发词/单步，force 不可越过）返回 400
    - _svc 注入 tool_executor（execute 可直接执行）

TASK-S10-01 变更（只改 fixture，不放宽断言）：准入门槛要求"触发词有区分度 +
步骤数 ≥ 2"，故 fixture 的用户输入带上 ASCII 词（`Python` → 触发词 `python`），
使被转换对象本身是**达标**工作流——原断言（200 / skill_id / 400 门控码）语义
全部保留；新增结构性拒绝的路由级用例。
"""

import pathlib

import pytest

from flask import Flask

from agent.server_routes import routes_workflow_learning as rwl
from agent.workflow_learning import WorkflowLearningService
from agent.workflow_learning.models import LearningRecord

#: 达标样例任务（含 ASCII 词 → 有区分度触发词 `python`）
TASK_TEXT = "统计 Python 文件行数并保存"


@pytest.fixture
def wf_svc(tmp_path):
    svc = WorkflowLearningService(repo_path=str(tmp_path / "wf.json"))
    svc.set_tool_executor(lambda t, p: {"ok": True, "tool": t})
    wf = svc.learn_from_interaction(LearningRecord(
        session_id="route-test",
        user_input=TASK_TEXT,
        tool_calls=[
            {"name": "read_file", "params": {"path": "/a.txt"},
             "success": True},
            {"name": "write_file", "params": {}, "success": True},
        ],
        success=True))
    return svc, wf


@pytest.fixture
def dirty_wf_svc(tmp_path):
    """单步 + 单字触发词（结构性不可准入）"""
    svc = WorkflowLearningService(repo_path=str(tmp_path / "wf2.json"))
    svc.set_tool_executor(lambda t, p: {"ok": True, "tool": t})
    wf = svc.learn_from_interaction(LearningRecord(
        session_id="route-test-dirty",
        user_input="帮我列出当前工作目录下的文件",
        tool_calls=[
            {"name": "list_directory", "params": {"path": "."},
             "success": True},
        ],
        success=True))
    return svc, wf


@pytest.fixture
def client(wf_svc, tmp_path, monkeypatch):
    svc, _ = wf_svc
    # 【隔离】convert 内部 _resolve_skills_service 走全局单例(生产主轨)——
    # 不注入隔离 skills 会把测试产物写进生产 data/skills_mgmt.json。
    from agent.skills_mgmt import SkillsMgmtService
    iso_skills = SkillsMgmtService(
        store_path=str(tmp_path / "skills_mgmt.json"),
        repo_path=str(tmp_path / "skills_repo"))
    monkeypatch.setattr(
        "agent.state_manager.get_skills_mgmt_service",
        lambda: iso_skills)
    app = Flask(__name__)
    app.config["TESTING"] = True
    orig_svc = rwl._svc
    rwl._svc = lambda: svc
    rwl.register_routes(app, None)
    c = app.test_client()
    yield c, svc
    rwl._svc = orig_svc


@pytest.fixture
def dirty_client(dirty_wf_svc, tmp_path, monkeypatch):
    """结构性不可准入条目（单步 + 单字触发词）的 HTTP 客户端"""
    svc, _ = dirty_wf_svc
    from agent.skills_mgmt import SkillsMgmtService
    iso_skills = SkillsMgmtService(
        store_path=str(tmp_path / "skills_mgmt_dirty.json"),
        repo_path=str(tmp_path / "skills_repo_dirty"))
    monkeypatch.setattr(
        "agent.state_manager.get_skills_mgmt_service",
        lambda: iso_skills)
    app = Flask(__name__)
    app.config["TESTING"] = True
    orig_svc = rwl._svc
    rwl._svc = lambda: svc
    rwl.register_routes(app, None)
    c = app.test_client()
    yield c, svc
    rwl._svc = orig_svc


class TestConvertToSkillRoute:
    def test_quality_gate_returns_400(self, client, wf_svc):
        """未达标 workflow 转技能 → 400 QUALITY_GATE_FAILED（非 500）。"""
        c, svc = client
        wf = wf_svc[1]
        r = c.post(
            f"/api/workflow-learning/workflows/{wf.id}/convert-to-skill",
            json={"force": False})
        assert r.status_code == 400
        body = r.get_json()
        assert body.get("code") == "QUALITY_GATE_FAILED"

    def test_convert_success_returns_200(self, client, wf_svc, tmp_path):
        """达标(force=True) 转技能 → 200。

        TASK-S0-01：新参数 auto_review（评审语义）；旧参数 auto_digest 兼容
        （由 test_convert_success_legacy_auto_digest_key 覆盖）。
        """
        c, svc = client
        wf = wf_svc[1]
        r = c.post(
            f"/api/workflow-learning/workflows/{wf.id}/convert-to-skill",
            json={"force": True, "auto_review": False})
        assert r.status_code == 200
        body = r.get_json()
        assert body.get("ok") is True
        assert body.get("skill_id")

    def test_convert_success_legacy_auto_digest_key(self, client, wf_svc):
        """旧参数名 auto_digest（评审语义旧名）仍被接受（≤1 minor 兼容）。"""
        c, svc = client
        wf = wf_svc[1]
        r = c.post(
            f"/api/workflow-learning/workflows/{wf.id}/convert-to-skill",
            json={"force": True, "auto_digest": False})
        assert r.status_code == 200
        assert r.get_json().get("ok") is True

    def test_structural_gate_returns_400_even_with_force(
            self, dirty_client, dirty_wf_svc):
        """结构性准入失败（单步 + 单字触发词）→ 400，force 也不放行

        TASK-S10-01：`wf-f19dc52c` → `wf-f19dc52c-skill` 的历史路径必须关闭。
        """
        c, svc = dirty_client
        wf = dirty_wf_svc[1]
        r = c.post(
            f"/api/workflow-learning/workflows/{wf.id}/convert-to-skill",
            json={"force": True})
        assert r.status_code == 400
        body = r.get_json()
        assert body.get("ok") is False
        assert body.get("code") == "QUALITY_GATE_FAILED"
        # 【契约变更 2026-11-03 / B2-b】4xx 不再回吐异常原文（CodeQL stack-trace-exposure）：
        # 响应只给固定文案 + code，具体是哪道门（结构性准入 / 相似度）见服务日志。
        assert "质量门控" in body.get("error", "")
        assert "单步" not in body.get("error", "")

    def test_dirty_workflow_not_listed_as_convertible(self, dirty_client):
        """自动升格候选接口不得列出脏条目"""
        c, svc = dirty_client
        r = c.get("/api/workflow-learning/convertible")
        assert r.status_code == 200
        assert r.get_json().get("candidates") == []


class TestExecuteRoute:
    def test_execute_missing_task_text_400(self, client, wf_svc):
        c, svc = client
        wf = wf_svc[1]
        r = c.post(f"/api/workflow-learning/execute/{wf.id}", json={})
        assert r.status_code == 400

    def test_execute_with_task_text_runs(self, client, wf_svc):
        """带 task_text 且已注入 tool_executor → 执行成功。"""
        c, svc = client
        wf = wf_svc[1]
        r = c.post(f"/api/workflow-learning/execute/{wf.id}",
                   json={"task_text": TASK_TEXT})
        assert r.status_code == 200
        body = r.get_json()
        assert body.get("ok") is True
        result = body.get("result", {})
        assert result.get("matched") is True
        assert result.get("success") is True

class TestBodylessPost:
    """前端 hubPost(url) 不带 body（也没有 Content-Type）时不得 500。

    【2026-11-19 实测】POST /api/workflow-learning/workflows/<id>/toggle 无 body ⇒
    request.get_json() 抛 415/400 ⇒ 被 except Exception 收口成 500「操作失败（详见服务日志）」。
    修法：这些 handler 本来写的就是 `get_json() or {}`（意图=空字典），改成 silent=True。
    """

    def test_toggle_without_json_body_returns_200(self, client, wf_svc):
        c, svc = client
        wf = wf_svc[1]
        r = c.post(f"/api/workflow-learning/workflows/{wf.id}/toggle")
        assert r.status_code == 200, r.get_data(as_text=True)
        assert r.get_json().get("ok") is True
        assert svc.get(wf.id) is not None

    def test_toggle_with_text_plain_body_returns_200(self, client, wf_svc):
        c, svc = client
        wf = wf_svc[1]
        r = c.post(f"/api/workflow-learning/workflows/{wf.id}/toggle", data="x", content_type="text/plain")
        assert r.status_code == 200, r.get_data(as_text=True)
        assert r.get_json().get("ok") is True

    def test_toggle_without_body_flips_enabled(self, client, wf_svc):
        """不带 enabled ⇒ 翻转（前端开关就是不带 body 的 POST；此前默认 True = 停不了）。"""
        c, svc = client
        wf = wf_svc[1]
        before = svc.get(wf.id).enabled
        r = c.post(f"/api/workflow-learning/workflows/{wf.id}/toggle")
        assert r.status_code == 200
        assert svc.get(wf.id).enabled is (not before)
        r2 = c.post(f"/api/workflow-learning/workflows/{wf.id}/toggle")
        assert r2.status_code == 200
        assert svc.get(wf.id).enabled is before

    def test_toggle_with_explicit_enabled_respects_value(self, client, wf_svc):
        c, svc = client
        wf = wf_svc[1]
        r = c.post(f"/api/workflow-learning/workflows/{wf.id}/toggle", json={"enabled": False})
        assert r.status_code == 200
        assert svc.get(wf.id).enabled is False


class TestCompilerRoutes:
    """Phase 2 编译/L2 重规划 HTTP 入口（默认关，仅返回候选、需人审）。"""

    def test_compile_disabled_by_default(self, client, monkeypatch):
        monkeypatch.delenv("CP_WORKFLOW_COMPILER_ENABLED", raising=False)
        c, _ = client
        r = c.post("/api/workflow-learning/compile", json={"intent": "读取 README"})
        assert r.status_code == 403
        assert r.get_json().get("code") == "COMPILER_DISABLED"

    def test_compile_returns_candidate_requires_review(self, client, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        import agent.workflow_learning.compiler as compiler
        seen = {}

        def fake_compile(intent, **kw):
            seen.update(intent=intent, **kw)
            return {"ok": True, "ir": {"id": "c-1"}, "attempts": 1}

        monkeypatch.setattr(compiler, "compile_intent", fake_compile)
        c, _ = client
        r = c.post("/api/workflow-learning/compile",
                   json={"intent": "读取 README", "params": {"a": 1}})
        assert r.status_code == 200
        body = r.get_json()
        assert body["ok"] is True and body["requires_human_review"] is True
        assert body["candidate"]["ir"]["id"] == "c-1"
        assert seen["intent"] == "读取 README" and seen["params"] == {"a": 1}

    def test_compile_validation_failed_returns_400(self, client, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        import agent.workflow_learning.compiler as compiler
        monkeypatch.setattr(compiler, "compile_intent",
                            lambda intent, **kw: {"ok": False,
                                                  "code": "VALIDATION_FAILED",
                                                  "errors": [{"code": "MISSING_EXPECT"}]})
        c, _ = client
        r = c.post("/api/workflow-learning/compile", json={"intent": "写文件"})
        assert r.status_code == 400
        body = r.get_json()
        assert body["ok"] is False and body["code"] == "VALIDATION_FAILED"

    def test_compile_rejects_missing_intent(self, client, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        c, _ = client
        r = c.post("/api/workflow-learning/compile", json={})
        assert r.status_code == 400 and r.get_json()["code"] == "VALIDATION_ERROR"

    def test_replan_returns_candidate(self, client, wf_svc, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        import agent.workflow_learning.compiler as compiler
        seen = {}

        def fake_replan(intent, base_ir, failed_step, error, **kw):
            seen.update(failed_step=failed_step, error=error, has_steps=bool(base_ir.get("steps")))
            return {"ok": True, "ir": wf_svc[1].model_dump(),
                    "requires_human_review": True}

        monkeypatch.setattr(compiler, "compile_minimal_replan", fake_replan)
        c, _ = client
        wf = wf_svc[1]
        r = c.post("/api/workflow-learning/replan",
                   json={"workflow_id": wf.id, "failed_step": "s1", "error": "boom"})
        assert r.status_code == 200
        body = r.get_json()
        assert body["ok"] is True and body["requires_human_review"] is True
        assert seen["failed_step"] == "s1" and seen["has_steps"] is True
        assert body["review"]["diff"]["summary"]["changed"] == 0
        assert body["review"]["dry_run"]["success"] is True

    def test_replan_unknown_workflow_404(self, client, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        c, _ = client
        r = c.post("/api/workflow-learning/replan",
                   json={"workflow_id": "nope", "failed_step": "s1"})
        assert r.status_code == 404

class TestReviewAccept:
    """L2 人审批准：显式 approve → 校验 → dry-run → 只存 draft/disabled。"""

    def _candidate(self, wid="c-acc-1"):
        return {
            "id": wid, "name": "人审候选", "task_signature": "读取|README",
            "workflow_type": "toolchain",
            "steps": [{"step_id": "s1", "tool_name": "read_file",
                       "params_template": {"path": "README.md"},
                       "side_effect": "read", "expect": {"non_empty": True}}],
        }

    def test_requires_explicit_approve(self, client, wf_svc, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        c, svc = client
        r = c.post("/api/workflow-learning/review/accept",
                   json={"candidate": self._candidate()})
        assert r.status_code == 400 and r.get_json()["code"] == "NEEDS_HUMAN_APPROVAL"
        assert svc.repo.get("c-acc-1") is None

    def test_accept_saves_draft_disabled(self, client, wf_svc, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        c, svc = client
        r = c.post("/api/workflow-learning/review/accept",
                   json={"candidate": self._candidate(), "approve": True})
        assert r.status_code == 201, r.get_json()
        wf = svc.repo.get("c-acc-1")
        assert wf is not None and wf.enabled is False
        assert getattr(wf.status, "value", wf.status) == "draft"
        assert wf.owner == "human-review"

    def test_accept_collision_creates_new_id(self, client, wf_svc, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        c, svc = client
        existing = wf_svc[1]
        r = c.post("/api/workflow-learning/review/accept",
                   json={"candidate": self._candidate(existing.id), "approve": True})
        assert r.status_code == 201, r.get_json()
        body = r.get_json()
        assert body["workflow"]["id"] != existing.id
        assert svc.repo.get(existing.id).enabled == existing.enabled

    def test_accept_dry_run_failure_does_not_save(self, client, wf_svc, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        from types import SimpleNamespace
        c, svc = client
        monkeypatch.setattr(svc, "dry_run_candidate",
                            lambda wf, task, params=None: SimpleNamespace(
                                success=False, dry_run=True, steps_executed=1,
                                error="boom", step_log=[]))
        r = c.post("/api/workflow-learning/review/accept",
                   json={"candidate": self._candidate(), "approve": True})
        assert r.status_code == 400 and r.get_json()["code"] == "DRY_RUN_FAILED"
        assert svc.repo.get("c-acc-1") is None

    def test_accept_invalid_candidate_rejected(self, client, wf_svc, monkeypatch):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        c, svc = client
        r = c.post("/api/workflow-learning/review/accept",
                   json={"candidate": {"id": "bad"}, "approve": True})
        assert r.status_code == 400 and r.get_json()["code"] == "VALIDATION_FAILED"

class TestMatchHybrid:
    def test_match_hybrid_returns_candidates(self, client, monkeypatch):
        c, svc = client
        monkeypatch.setattr(svc, "search_hybrid",
                            lambda task_text, **kw: [{"workflow_id": "tpl-handoff-open",
                                                     "rrf_score": 0.03, "exact": True}])
        r = c.post("/api/workflow-learning/match",
                   json={"task_text": "查看交接未完成项", "hybrid": True})
        assert r.status_code == 200
        body = r.get_json()
        assert body["ok"] is True and body["hybrid"] is True
        assert body["candidates"][0]["workflow_id"] == "tpl-handoff-open"

class TestReplanEscalation:
    def test_replan_escalates_after_3_and_accept_resets(self, client, wf_svc, monkeypatch, tmp_path):
        monkeypatch.setenv("CP_WORKFLOW_COMPILER_ENABLED", "1")
        import agent.workflow_learning.compiler as compiler
        import agent.workflow_learning.review as review
        monkeypatch.setattr(review, "REPLAN_STATE_FILE", tmp_path / "replan_state.json")
        wf = wf_svc[1]
        calls = {"n": 0}

        def fake_replan(intent, base_ir, failed_step, error, **kw):
            calls["n"] += 1
            return {"ok": True, "ir": wf.model_dump(), "requires_human_review": True}

        monkeypatch.setattr(compiler, "compile_minimal_replan", fake_replan)
        c, svc = client
        for _ in range(3):
            r = c.post("/api/workflow-learning/replan",
                       json={"workflow_id": wf.id, "failed_step": "s1"})
            assert r.status_code == 200, r.get_json()
        r4 = c.post("/api/workflow-learning/replan",
                    json={"workflow_id": wf.id, "failed_step": "s1"})
        assert r4.status_code == 409
        assert r4.get_json()["code"] == "L3_ESCALATION_REQUIRED"
        assert calls["n"] == 3
        candidate = {
            "id": wf.id, "name": "L3 候选", "task_signature": "读取|README",
            "workflow_type": "toolchain",
            "steps": [{"step_id": "s1", "tool_name": "read_file",
                       "params_template": {"path": "README.md"},
                       "side_effect": "read", "expect": {"non_empty": True}}],
        }
        ra = c.post("/api/workflow-learning/review/accept",
                    json={"candidate": candidate, "approve": True,
                          "source_workflow_id": wf.id})
        assert ra.status_code == 201, ra.get_json()
        assert review.replan_attempts(wf.id) == 0
        r5 = c.post("/api/workflow-learning/replan",
                    json={"workflow_id": wf.id, "failed_step": "s1"})
        assert r5.status_code == 200

class TestExternalBackoffRoute:
    def test_execute_by_id_external_backoff_uses_wrapper(self, client, wf_svc, monkeypatch):
        c, svc = client
        wf = wf_svc[1]
        called = {}

        class _Res:
            def model_dump(self):
                return {"success": True, "external_backoff": True}

        def fake(wf_id, task_text, **kw):
            called.update(wf_id=wf_id, task_text=task_text)
            return _Res()

        monkeypatch.setattr(svc, "execute_by_id_with_backoff", fake)
        r = c.post(f"/api/workflow-learning/execute/{wf.id}",
                   json={"task_text": "任务", "external_backoff": True})
        assert r.status_code == 200
        assert called["wf_id"] == wf.id and called["task_text"] == "任务"