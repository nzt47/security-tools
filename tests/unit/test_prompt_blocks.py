"""五块提示词模型（2026-12-28）单元测试。

覆盖：
1. 默认配置含五块且全部启用，节→块映射完整；
2. build_template 按块 gate：关闭某块只移除该块节，其余节与 current_status 不受影响；
3. 旧配置（无 blocks 键）加载/保存归一化补齐默认块；
4. compute_emit_info 对块关闭的节标记 emitted=False；
5. output_contract 默认/自定义渲染 + 位于稳定块末尾；
6. get_config_with_stats 暴露 blocks / block_registry / stats[*].block。
"""
from __future__ import annotations

from dataclasses import asdict

import agent.system_prompt_config as spc


def _default_config() -> dict:
    return asdict(spc.SystemPromptConfigData())


def test_default_blocks_cover_all_template_sections():
    cfg = _default_config()
    blocks = cfg["blocks"]
    assert list(blocks.keys()) == [
        "identity_boundary", "hard_gates", "task_flow", "output_contract", "reference",
    ]
    assert all(b["enabled"] is True for b in blocks.values())
    mapped = set(spc.BLOCK_FOR_SECTION)
    section_keys = {k for k, _f, _m in spc.SECTION_REGISTRY} - {"current_status"}
    assert mapped == section_keys
    # 安全/身份/输出契约属不可删块
    assert blocks["identity_boundary"]["extra_params"]["essential"] is True
    assert blocks["hard_gates"]["extra_params"]["essential"] is True
    assert blocks["output_contract"]["extra_params"]["essential"] is True
    assert blocks["task_flow"]["extra_params"]["essential"] is False
    assert blocks["reference"]["extra_params"]["essential"] is False


def test_block_off_removes_only_its_sections():
    cfg = _default_config()
    mgr = spc.SystemPromptConfigManager()
    full = mgr.build_template(cfg)
    assert "## 输出契约" in full and "## 沟通风格" in full and "## 记忆与上下文" in full

    cfg["blocks"]["task_flow"]["enabled"] = False
    no_flow = mgr.build_template(cfg)
    assert "## 沟通风格" not in no_flow and "## 执行与验收" not in no_flow
    for header in ("## 核心原则", "## 工具使用", "## 安全与边界", "## 输出契约",
                   "## 记忆线索", "## 当前状态"):
        assert header in no_flow

    cfg = _default_config()
    cfg["blocks"]["reference"]["enabled"] = False
    no_ref = mgr.build_template(cfg)
    for gone in ("## 记忆与上下文", "{skill_instructions}", "## 当前工具与技能状态",
                 "## 记忆线索"):
        assert gone not in no_ref
    assert "## 输出契约" in no_ref and "## 当前状态" in no_ref


def test_old_config_without_blocks_normalizes():
    mgr = spc.SystemPromptConfigManager()
    old = {"version": 2, "sections": {"identity": {"enabled": True}}}
    normalized = mgr._normalize_blocks(dict(old))
    assert set(normalized["blocks"]) == {k for k, _ in spc.PROMPT_BLOCK_REGISTRY}
    assert all(v["enabled"] is True for v in normalized["blocks"].values())


def test_emit_info_marks_block_disabled_sections_not_emitted():
    cfg = _default_config()
    cfg["blocks"]["task_flow"]["enabled"] = False
    sections = cfg["sections"]
    template = spc.SystemPromptConfigManager().build_template(cfg)
    info = spc.compute_emit_info(sections, template, cfg["blocks"])
    assert info["communication"]["emitted"] is False
    assert info["execution"]["emitted"] is False
    assert info["identity"]["emitted"] is True
    assert info["output_contract"]["emitted"] is True


def test_output_contract_editable_and_last_stable():
    cfg = _default_config()
    cfg["sections"]["output_contract"]["custom_content"] = "ZZ_OUTPUT_CONTRACT"
    tpl = spc.SystemPromptConfigManager().build_template(cfg)
    assert "ZZ_OUTPUT_CONTRACT" in tpl
    # 输出契约在工具状态之后、易变尾簇（当前状态/记忆线索）之前
    assert tpl.index("## 当前工具与技能状态") < tpl.index("ZZ_OUTPUT_CONTRACT")
    assert tpl.index("ZZ_OUTPUT_CONTRACT") < tpl.index("## 当前状态")
    # 默认文本不含 tools 守卫的宣传标记
    for banned in ("【工具】", "提供的工具", "首条回复必须是", "直接发起函数调用"):
        assert banned not in spc.DEFAULT_OUTPUT_CONTRACT_TEXT


def test_stats_expose_blocks(monkeypatch):
    mgr = spc.SystemPromptConfigManager()
    monkeypatch.setattr(mgr, "load", lambda: _default_config())
    out = mgr.get_config_with_stats()
    assert "blocks" in out and "block_registry" in out
    assert len(out["block_registry"]) == 5
    assert out["stats"]["identity"]["block"] == "identity_boundary"
    assert out["stats"]["tool_policy"]["block"] == "hard_gates"
    assert out["stats"]["output_contract"]["block"] == "output_contract"
