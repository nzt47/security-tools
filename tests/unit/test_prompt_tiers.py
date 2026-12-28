"""分档提示词（规划档/快速档）单元测试（2026-12-28）。"""
from __future__ import annotations

import pytest

from agent import prompt_tiers as PT
from agent.eval import prompt_ablation as PA


def test_resolve_tiers_by_model_name():
    assert PT.resolve_prompt_tier("deepseek-flash") == PT.TIER_FAST
    assert PT.resolve_prompt_tier("gpt-4o-mini") == PT.TIER_FAST
    assert PT.resolve_prompt_tier("claude-3-5-haiku") == PT.TIER_FAST
    assert PT.resolve_prompt_tier("deepseek-v4-pro") == PT.TIER_PLANNING
    assert PT.resolve_prompt_tier("deepseek-reasoner") == PT.TIER_PLANNING
    assert PT.resolve_prompt_tier("gpt-4") == PT.TIER_PLANNING
    assert PT.resolve_prompt_tier("") == PT.TIER_FAST
    assert PT.resolve_prompt_tier("unknown-model-x") == PT.TIER_FAST


def test_routing_flag_default_off(monkeypatch):
    monkeypatch.delenv(PT.ENV_FLAG, raising=False)
    assert PT.routing_enabled() is False
    for val in ("1", "true", "ON", "yes"):
        monkeypatch.setenv(PT.ENV_FLAG, val)
        assert PT.routing_enabled() is True
    monkeypatch.setenv(PT.ENV_FLAG, "0")
    assert PT.routing_enabled() is False


def test_fast_tier_adds_scaffold_planning_unchanged():
    base = PA.render_system_prompt()
    fast = PT.apply_tier_for_model(base, "deepseek-flash")
    plan = PT.apply_tier_for_model(base, "deepseek-v4-pro")
    assert plan == base
    assert fast != base
    assert "## 快速档执行脚手架" in fast
    assert fast.index("## 输出契约") < fast.index("## 快速档执行脚手架") < fast.index("## 当前状态")
    assert "## 记忆线索" in fast
    # 脚手架不是工具宣传标记（无工具时不会被 tools 守卫误伤）
    for banned in ("【工具】", "提供的工具", "首条回复必须是", "直接发起函数调用"):
        assert banned not in PT.DEFAULT_FAST_SCAFFOLD


def test_tier_scaffold_config_override():
    base = "你是云枢。\n\n## 当前状态\n当前日期：x\n\n## 记忆线索\nm"
    cfg = {"tiers": {"fast_scaffold": "## 自定义脚手架\n- 第一步", "planning_scaffold": "## 规划档\n- 先规划"}}
    fast = PT.apply_tier_to_prompt(base, PT.TIER_FAST, cfg)
    plan = PT.apply_tier_to_prompt(base, PT.TIER_PLANNING, cfg)
    assert "## 自定义脚手架" in fast and fast.index("## 当前状态") > fast.index("## 自定义脚手架")
    assert "## 规划档" in plan
    none = PT.apply_tier_to_prompt(base, PT.TIER_FAST, {"tiers": {"fast_scaffold": ""}})
    assert none == base


def test_tier_prompt_metrics_reflect_difference():
    base = PA.render_system_prompt()
    fast = PT.apply_tier_for_model(base, "deepseek-flash")
    assert len(fast) > len(base)
    assert PT.apply_tier_for_model(base, "") == fast  # 未知模型按快速档给脚手架
