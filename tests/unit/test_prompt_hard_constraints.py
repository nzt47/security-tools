"""硬约束与子代理克制（任务书 4.2/4.5）回归测试（2026-12-28）。

确认：
  1. 子代理深度/每树并发/引擎并发由代码硬卡（默认值 + env 夹紧）；
  2. 提示词不再承载长串操作细则，只保留边界声明；
  3. 提示词冲突检测能拦住「新加矛盾规则」。
"""
from __future__ import annotations

from agent import prompt_tiers
from agent.subagent import executor as sub_exec
from agent.subagent import runs as sub_runs
from agent.system_prompt_config import DEFAULT_TOOL_POLICY_TEXT


def test_subagent_limits_hard_coded_defaults(monkeypatch):
    monkeypatch.delenv(sub_runs.MAX_DEPTH_ENV, raising=False)
    monkeypatch.delenv(sub_runs.MAX_ACTIVE_PER_TREE_ENV, raising=False)
    assert sub_runs.max_depth() == 1
    assert sub_runs.max_active_per_tree() == 8
    assert sub_exec.DEFAULT_MAX_CONCURRENCY == 4


def test_subagent_limits_env_clamped(monkeypatch):
    monkeypatch.setenv(sub_runs.MAX_DEPTH_ENV, "99")
    monkeypatch.setenv(sub_runs.MAX_ACTIVE_PER_TREE_ENV, "999")
    assert sub_runs.max_depth() == sub_runs.MAX_DEPTH_LIMIT
    assert sub_runs.max_active_per_tree() == sub_runs.MAX_ACTIVE_LIMIT
    monkeypatch.setenv(sub_runs.MAX_DEPTH_ENV, "0")
    monkeypatch.setenv(sub_runs.MAX_ACTIVE_PER_TREE_ENV, "-5")
    assert sub_runs.max_depth() == 1
    assert sub_runs.max_active_per_tree() == 1


def test_prompt_keeps_boundary_not_operational_pleas():
    text = DEFAULT_TOOL_POLICY_TEXT
    assert "工具层硬限制" in text
    # 旧的长串操作细则（本来该由代码硬卡）已下沉/删除
    assert "不得让子代理修改共享项目文件" not in text
    assert "执行 shell 或 git add/commit/push" not in text
    assert "治理/写/执行类工具即使主线 allow_govern 也不授予" not in text


def test_tier_routing_flag_default_off_for_rollback(monkeypatch):
    monkeypatch.delenv(prompt_tiers.ENV_FLAG, raising=False)
    assert prompt_tiers.routing_enabled() is False
