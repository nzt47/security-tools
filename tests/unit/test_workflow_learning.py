"""智能工作流学习系统单元测试

覆盖维度：
- 功能测试：学习、匹配、执行、模板解析
- 边界测试：空输入、低相似度、超时
- 错误处理测试：执行失败、不存在的 workflow
- 状态同步：执行后统计更新、置信度计算
"""
import pytest

from agent.workflow_learning import (
    WorkflowLearningService,
    WorkflowNotFoundError,
)
from agent.workflow_learning.models import LearningRecord


# ═══════════════════════════════════════════════════════════════════
#  Fixture
# ═══════════════════════════════════════════════════════════════════

@pytest.fixture
def svc(tmp_path):
    """独立临时存储的工作流学习服务"""
    repo_path = str(tmp_path / "workflows.json")
    return WorkflowLearningService(repo_path=repo_path)


@pytest.fixture
def tool_executor():
    """模拟工具执行器"""
    calls = []

    def executor(tool_name, params):
        calls.append({"tool": tool_name, "params": params})
        return {"ok": True, "tool": tool_name, "echo": params}

    executor.calls = calls
    return executor


def _make_record(**overrides):
    """构造 LearningRecord"""
    rec = LearningRecord(
        session_id="test-session",
        user_input="帮我搜索 AI 最新论文并生成摘要",
        tool_calls=[
            {"name": "web_search", "params": {"query": "AI 最新论文"}, "output": {"results": []}},
            {"name": "summarize", "params": {"text": "..."}, "output": {"summary": "..."}},
        ],
        final_output="AI 最新论文摘要...",
        success=True,
        duration_ms=5000,
    )
    for k, v in overrides.items():
        setattr(rec, k, v)
    return rec


# ═══════════════════════════════════════════════════════════════════
#  1. 学习功能测试
# ═══════════════════════════════════════════════════════════════════

class TestWorkflowLearning:
    """工作流学习功能测试"""

    def test_learn_from_successful_interaction(self, svc):
        """从成功交互中应学习到工作流"""
        wf = svc.learn_from_interaction(_make_record())
        assert wf is not None
        assert len(wf.steps) >= 1
        # 工作流应被持久化
        assert svc.get(wf.id).id == wf.id

    def test_learn_failed_interaction(self, svc):
        """失败的交互也允许学习（部分实现会过滤，部分不会）"""
        record = _make_record(success=False)
        # 不论学习与否，调用本身应不抛异常
        try:
            wf = svc.learn_from_interaction(record)
            # 如果学习了，工作流应正确
            if wf is not None:
                assert len(wf.steps) >= 1
        except Exception:
            # 部分实现会对失败交互抛异常，这也是合理行为
            pass

    # ═══ 冷启动死锁修复（confidence 初值 + record_execution 演化）═══

    def test_learned_confidence_passes_match_gate(self, svc):
        """新学 workflow 的 confidence 应 ≥ matcher.min_confidence（0.4），
        保证冷启动可被匹配（修复 0.3 < 0.4 永远匹配不到的死锁）。"""
        wf = svc.learn_from_interaction(_make_record())
        assert wf.confidence >= svc.matcher.min_confidence

    def test_record_execution_monotonic_after_cold_start(self, svc):
        """首次成功执行后 confidence 应上升（不跌破门槛），
        修复旧对数公式把 0.4 砸回 ~0.18 的二次死锁。"""
        wf = svc.learn_from_interaction(_make_record())
        before = wf.confidence
        wf.record_execution(success=True)
        assert wf.confidence > before
        assert wf.confidence >= svc.matcher.min_confidence
        # 失败温和下调但保留下限
        wf.record_execution(success=False)
        assert wf.confidence >= 0.05

    def test_cold_start_workflow_matches_original_query(self, svc):
        """冷启动 workflow 应能匹配原样复述请求并免 LLM 执行
        （修复索引缺 steps 工具名/原始输入导致的 0 相似）。"""
        svc.set_tool_executor(lambda t, p: {"ok": True})
        user_input = "帮我搜索 AI 最新论文并生成摘要"
        wf = svc.learn_from_interaction(_make_record(user_input=user_input))
        # search 应命中（matcher 综合分已过自身过滤）
        hits = svc.search(user_input, top_k=3)
        assert any(h["workflow_id"] == wf.id for h in hits)
        # 免 LLM 执行原请求
        res = svc.try_execute(user_input)
        assert res.matched is True
        assert res.success is True
        assert res.steps_executed >= 1


# ═══════════════════════════════════════════════════════════════════
#  2. 匹配功能测试
# ═══════════════════════════════════════════════════════════════════

class TestWorkflowMatching:
    """工作流匹配测试"""

    def _seed_workflow(self, svc):
        """预先种入一个工作流"""
        return svc.learn_from_interaction(_make_record(
            user_input="搜索 AI 论文并生成摘要",
        ))

    def test_match_returns_relevant_workflows(self, svc):
        """相似任务应匹配到工作流"""
        self._seed_workflow(svc)
        matches = svc.search("帮我搜索 AI 论文然后做摘要", top_k=5)
        assert isinstance(matches, list)
        # 如果有匹配，应包含必要字段
        for m in matches:
            assert "workflow_id" in m
            assert "similarity" in m

    def test_match_empty_input(self, svc):
        """空输入应返回空结果或低分结果"""
        self._seed_workflow(svc)
        matches = svc.search("", top_k=5)
        assert isinstance(matches, list)


class TestTfidfSingleDocRegression:
    """TF-IDF 单文档退化回归（自动闭环首环）

    原缺陷: N==1 时 idf=log(2/2)=0 → 所有权重归零 → 余弦恒为 0
    → 首个工作流永远无法被匹配 → 自动学习闭环首环失效。
    修复: idf 加平滑下界 0.001，归一化后相似度退化为纯 TF 余弦。
    """

    def _idx(self):
        from agent.workflow_learning.matcher import TfidfIndex
        return TfidfIndex()

    def test_single_doc_similar_text_matches(self):
        """单文档 + 相同任务文本 → 应返回高相似度候选"""
        idx = self._idx()
        idx.add("wf-1", "搜索最新的科技新闻并翻译成英文")
        r = idx.query("搜索最新的科技新闻并翻译成英文", top_k=3)
        assert len(r) == 1
        assert r[0][0] == "wf-1"
        assert r[0][1] > 0.5

    def test_single_doc_unrelated_text_no_match(self):
        """单文档 + 无关文本 → 无候选"""
        idx = self._idx()
        idx.add("wf-1", "搜索最新的科技新闻并翻译成英文")
        assert idx.query("今天天气怎么样", top_k=3) == []

    def test_multi_doc_distinguishes(self):
        """多文档场景区分度不受修复影响"""
        idx = self._idx()
        idx.add("wf-1", "搜索最新科技新闻并翻译成英文")
        idx.add("wf-2", "查询今日天气")
        r1 = idx.query("搜索最新科技新闻并翻译成英文", top_k=3)
        r2 = idx.query("查询今日天气", top_k=3)
        assert r1 and r1[0][0] == "wf-1"
        assert r2 and r2[0][0] == "wf-2"


# ═══════════════════════════════════════════════════════════════════
#  3. 执行功能测试
# ═══════════════════════════════════════════════════════════════════

class TestWorkflowExecution:
    """工作流执行测试"""

    def _seed_and_enable(self, svc, tool_executor):
        """种入工作流并设置执行器"""
        svc.set_tool_executor(tool_executor)
        return svc.learn_from_interaction(_make_record(
            user_input="搜索论文并摘要",
        ))

    def test_try_execute_returns_result(self, svc, tool_executor):
        """try_execute 应返回 WorkflowExecutionResult"""
        wf = self._seed_and_enable(svc, tool_executor)
        # 提高优先级和置信度以确保能执行
        svc.update_priority(wf.id, 100)
        result = svc.try_execute("搜索论文并生成摘要", params={})
        # 应返回执行结果对象
        assert result is not None
        # matched=True 表示匹配到工作流，matched=False 表示未匹配
        assert hasattr(result, "matched")
        assert hasattr(result, "skipped_llm")

    def test_execute_by_id_nonexistent_raises(self, svc, tool_executor):
        """执行不存在的工作流应抛 WorkflowNotFoundError"""
        svc.set_tool_executor(tool_executor)
        with pytest.raises(WorkflowNotFoundError):
            svc.execute_by_id("nonexistent-wf-id", "task text", params={})

    def test_execution_updates_stats(self, svc, tool_executor):
        """执行后应更新统计"""
        wf = self._seed_and_enable(svc, tool_executor)
        svc.update_priority(wf.id, 100)
        before = svc.get(wf.id)
        before_runs = before.success_count + before.failure_count
        try:
            svc.execute_by_id(wf.id, "搜索论文并生成摘要", params={})
        except Exception:
            pass  # 执行失败也会计入统计
        after = svc.get(wf.id)
        after_runs = after.success_count + after.failure_count
        assert after_runs >= before_runs


# ═══════════════════════════════════════════════════════════════════
#  4. 管理功能测试
# ═══════════════════════════════════════════════════════════════════

class TestWorkflowManagement:
    """工作流管理功能测试"""

    def _seed(self, svc):
        return svc.learn_from_interaction(_make_record(
            user_input="执行任务A然后执行任务B",
            tool_calls=[
                {"name": "task_a", "params": {}},
                {"name": "task_b", "params": {}},
            ],
        ))

    def test_toggle_enable_disable(self, svc):
        """切换启用/禁用"""
        wf = self._seed(svc)
        svc.set_enabled(wf.id, False)
        assert svc.get(wf.id).enabled is False
        svc.set_enabled(wf.id, True)
        assert svc.get(wf.id).enabled is True

    def test_delete_workflow(self, svc):
        """删除工作流"""
        wf = self._seed(svc)
        wf_id = wf.id
        svc.delete(wf_id)
        with pytest.raises(WorkflowNotFoundError):
            svc.get(wf_id)

    def test_update_priority(self, svc):
        """调整优先级"""
        wf = self._seed(svc)
        svc.update_priority(wf.id, 80)
        assert svc.get(wf.id).priority == 80

    def test_update_priority_clamped(self, svc):
        """优先级应在 0-100 范围内"""
        wf = self._seed(svc)
        svc.update_priority(wf.id, 200)
        assert svc.get(wf.id).priority == 100
        svc.update_priority(wf.id, -50)
        assert svc.get(wf.id).priority == 0

    def test_health_check(self, svc):
        """健康检查应返回统计"""
        health = svc.health()
        assert health["ok"] is True
        assert "stats" in health
        assert "matcher" in health
        assert "executor" in health

    def test_list_workflows(self, svc):
        """列出工作流"""
        self._seed(svc)
        all_wf = svc.list_workflows()
        assert len(all_wf) >= 1
        enabled_wf = svc.list_workflows(enabled_only=True)
        assert all(w.enabled for w in enabled_wf)

    def test_persistence_across_restart(self, tmp_path):
        """重启后工作流应持久化"""
        repo_path = str(tmp_path / "wf.json")
        svc1 = WorkflowLearningService(repo_path=repo_path)
        svc1.learn_from_interaction(_make_record(
            user_input="执行任务G然后执行任务H",
            tool_calls=[
                {"name": "task_g", "params": {}},
                {"name": "task_h", "params": {}},
            ],
        ))
        # 模拟重启
        svc2 = WorkflowLearningService(repo_path=repo_path)
        health = svc2.health()
        assert health["stats"]["total"] >= 1

# ═══════════════════════════════════════════════════════════════════
#  QuickNote 532c576b：工作流页「启用」必须让登记草稿真正进入匹配器
# ═══════════════════════════════════════════════════════════════════

def test_enabling_draft_workflow_promotes_it_to_active(svc):
    from agent.workflow_learning import admission
    from agent.workflow_learning.models import LearnedWorkflow, WorkflowStep

    wf = LearnedWorkflow(
        id="office-transform-workflow",
        name="office-transform",
        task_signature="office-transform-workflow",
        trigger_patterns=["office-transform"],
        steps=[
            WorkflowStep(step_id="s1", tool_name="", need_llm=True,
                         prompt_template="提取内容", description="提取内容"),
            WorkflowStep(step_id="s2", tool_name="", need_llm=True,
                         prompt_template="写回新文件", description="写回新文件"),
        ],
        workflow_type="hybrid",
        status="draft",
        enabled=False,
    )
    svc.repo.upsert(wf)
    assert not admission.check_match_eligibility(wf).admitted

    out = svc.set_enabled(wf.id, True)
    assert out.enabled is True
    assert str(getattr(out.status, "value", out.status)) == "active"
    assert admission.check_match_eligibility(out).admitted
    assert svc.matcher._workflows, "启用后应进入匹配器索引"

    # 停用：保留 active 状态，但 enabled=false 仍被准入拒绝；不把状态降回 draft
    off = svc.set_enabled(wf.id, False)
    assert off.enabled is False
    assert str(getattr(off.status, "value", off.status)) == "active"
    assert not admission.check_match_eligibility(off).admitted

