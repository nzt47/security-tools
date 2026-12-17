# -*- coding: utf-8 -*-
"""TaskDispatcher 混入测试（2026-12-17：死入口 dispatch_task 已清理，保留混入方法覆盖）。

TaskDispatcher 现在是 DigitalLife（Orchestrator + TaskDispatcher + ...）的混入：
- _is_smart_tool_selection_enabled / _is_extra_section_enabled：读身份提示词开关
- _needs_planning：规划判定（orchestrator 仍使用）
- _select_model_for_request：模型选择（orchestrator 仍使用）

【为什么保留本文件路径】scripts/shard_time_weights.json 里登记了本文件；
删文件会让 test_shard_time_weights 的「表内路径都存在」守卫变红（2026-12-17 CI 实测）。
"""
from unittest.mock import MagicMock

from agent.orchestrator.task_dispatcher import TaskDispatcher


class TestTaskDispatcherMixin:
    def test_智能工具选择开关读配置节(self, monkeypatch):
        import agent.system_prompt_config as spc
        d = TaskDispatcher()
        monkeypatch.setattr(
            spc, "is_section_enabled",
            lambda name, default=True: True if name == "smart_tool_selection" else default)
        assert d._is_smart_tool_selection_enabled() is True
        monkeypatch.setattr(
            spc, "is_section_enabled",
            lambda name, default=True: False if name == "smart_tool_selection" else default)
        assert d._is_smart_tool_selection_enabled() is False

    def test_额外配置节开关透传默认值(self, monkeypatch):
        import agent.system_prompt_config as spc
        monkeypatch.setattr(spc, "is_section_enabled", lambda name, default=True: default)
        d = TaskDispatcher()
        assert d._is_extra_section_enabled("tool_urge", default=True) is True
        assert d._is_extra_section_enabled("tool_urge", default=False) is False

    def test_无规划引擎时不需要规划(self):
        d = TaskDispatcher()
        assert d._needs_planning("帮我完成数据分析流程") is False

    def test_无深度模型时回退待命模型(self):
        d = TaskDispatcher()
        llm = MagicMock()
        llm.model = "standby-model"
        d._llm = llm
        d._set_thinking_mode = MagicMock()
        d._llm_pro = None
        d._model_router = None
        out_llm, model = d._select_model_for_request("你好")
        assert out_llm is llm and model == "standby-model"
