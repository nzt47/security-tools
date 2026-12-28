"""system_prompt_config · 发出信息（emit_text / emit_order / emit_stage）单元测试

对应需求：
  1. 「身份提示词（系统提示词 · 线上配置）」下各面板项**启用**后，其对应内容应
     显示在提示词区域（例：技能指令启用 → {skill_instructions}）；
  2. 面板项**按配置项被拼进 system message 的先后顺序**（发出顺序）排列。

不变量（本文件锁死）：
  - 启用且渲染非空的模板节 → emitted=True 且 emit_order = 内容在模板中的位置（严格递增）；
  - 未启用的模板节 → emitted=False，排在同组末尾，但 emit_text 仍给出「若启用会发出的内容」；
  - 聚合节的子节（body_status / mode_info）紧随父节发出；
  - 非模板节的额外组件（tools 参数 / 用户消息前置 / 运行期注入）给出阶段与事实描述。
"""
from __future__ import annotations

import json

import pytest

import agent.system_prompt_config as spc


@pytest.fixture
def sections() -> dict:
    """最小可用配置（不读真实 data/system_prompt_config.json；2026-12-17 新节集）"""
    return {
        "identity": {"enabled": True, "label": "身份设定", "custom_content": "你是云枢。"},
        "principles": {"enabled": True, "label": "核心原则",
                       "custom_content": "## 核心原则\n先调工具再说话。"},
        "communication": {"enabled": True, "label": "沟通风格"},
        "execution": {"enabled": True, "label": "执行与验收"},
        "tool_policy": {"enabled": True, "label": "工具使用"},
        "safety": {"enabled": True, "label": "安全与边界"},
        "memory_usage": {"enabled": True, "label": "记忆与上下文"},
        "skill_instructions": {"enabled": True, "label": "技能指令", "custom_content": ""},
        "memory_context": {"enabled": True, "label": "记忆线索", "custom_content": ""},
        "current_status": {"enabled": True, "label": "当前状态（日期）"},
        "tool_status": {"enabled": False, "label": "工具与技能状态"},
        "working_memory": {"enabled": True, "label": "工作记忆"},
        "tool_definitions": {"enabled": False, "label": "工具定义"},
        "tool_urge": {"enabled": True, "label": "工具催促消息"},
        "smart_tool_selection": {"enabled": True, "label": "智能工具选择"},
    }


@pytest.fixture
def template(sections) -> str:
    """与真实组装一致的模板（仅启用节，按注册表渲染顺序拼接）"""
    return spc.SystemPromptConfigManager().build_template({"sections": sections})


class TestEmitOrder:
    def test_启用节按模板出现位置排序(self, sections, template):
        info = spc.compute_emit_info(sections, template)
        expected = ("identity", "principles", "communication", "execution",
                    "tool_policy", "safety", "memory_usage", "skill_instructions",
                    "output_contract", "current_status", "memory_context")
        emitted = {k: v for k, v in info.items()
                   if v["emitted"] and v["emit_stage"] == "system_prompt"}
        assert set(emitted) == set(expected)
        order = [info[k]["emit_order"] for k in expected]
        assert order == sorted(order)
        assert order[0] == template.index("你是云枢。")

    def test_未启用节排在同组末尾且标记未发出(self, sections, template):
        info = spc.compute_emit_info(sections, template)
        assert info["tool_status"]["emitted"] is False
        assert info["tool_status"]["emit_order"] >= 10_000
        assert info["skill_instructions"]["emit_order"] < info["tool_status"]["emit_order"]
        # 2026-12-17：已删除的旧节不再出现在 emit_info
        for gone in ("body_status", "mode_info", "lifetrace", "persona", "distillation"):
            assert gone not in info

    def test_额外组件按阶段排在模板节之后(self, sections, template):
        info = spc.compute_emit_info(sections, template)
        assert info["working_memory"]["emit_order"] < 10_000
        assert info["working_memory"]["emit_order"] > info["memory_context"]["emit_order"]
        assert info["tool_definitions"]["emit_stage"] == "tools"
        assert info["working_memory"]["emit_stage"] == "runtime"
        assert "tools 字段" in info["tool_definitions"]["emit_text"]

    def test_工具催促与智能选择描述与运行时一致(self, sections, template):
        """2026-12-17：两节此前描述的发出通道/生效范围与运行时脱节，已改准。"""
        info = spc.compute_emit_info(sections, template)
        assert info["tool_urge"]["emit_stage"] == "system_message"
        assert "工作台不注入" in info["tool_urge"]["emit_text"]
        assert "不在用户消息前追加" in info["tool_urge"]["emit_text"]
        assert "无激活主线" in info["smart_tool_selection"]["emit_text"]
        meta = spc.get_registry_meta()
        by_key = {m["key"]: m for m in meta}
        assert "工作台不注入" in by_key["tool_urge"]["description"]
        assert "无激活主线" in by_key["smart_tool_selection"]["description"]

    def test_当前状态固定输出日期(self, sections):
        info = spc.compute_emit_info(sections)
        assert info["current_status"]["emitted"] is True
        assert "当前日期：{current_date}" in info["current_status"]["emit_text"]
        assert "body_status" not in info and "mode_info" not in info

    def test_模板缺省时按注册表现场渲染(self, sections):
        """不传 template 时函数自己渲染一份（调用方漏传也不会算错顺序）"""
        info = spc.compute_emit_info(sections)
        assert info["identity"]["emitted"] is True
        assert info["identity"]["emit_order"] == 0


class TestEmitText:
    def test_技能指令启用后给占位符内容(self, sections, template):
        info = spc.compute_emit_info(sections, template)
        assert info["skill_instructions"]["emit_text"] == "{skill_instructions}"

    def test_未启用节仍给若启用会发出的内容(self, sections, template):
        """面板项刚点开开关、尚未保存时也要能显示发出内容（探测渲染）"""
        info = spc.compute_emit_info(sections, template)
        assert info["tool_status"]["emitted"] is False
        assert "{tool_status}" in info["tool_status"]["emit_text"]

    def test_当前状态禁用时给若启用会发出的日期节(self, sections):
        sections["current_status"]["enabled"] = False
        info = spc.compute_emit_info(sections)
        assert info["current_status"]["emitted"] is False
        assert "当前日期：{current_date}" in info["current_status"]["emit_text"]

    def test_自定义内容优先于默认渲染(self, sections, template):
        info = spc.compute_emit_info(sections, template)
        assert info["identity"]["emit_text"] == "你是云枢。"
        assert info["principles"]["emit_text"].startswith("## 核心原则")


class TestConfigWithStats:
    @pytest.fixture
    def isolated_config(self, tmp_path, monkeypatch, sections):
        cfg = tmp_path / "system_prompt_config.json"
        cfg.write_text(json.dumps({"version": 2, "sections": sections}, ensure_ascii=False),
                       encoding="utf-8")
        monkeypatch.setattr(spc, "CONFIG_FILE", str(cfg))
        manager = spc.SystemPromptConfigManager()
        return manager

    def test_stats_携带发出字段(self, isolated_config):
        res = isolated_config.get_config_with_stats()
        assert res["stats"]["skill_instructions"]["emit_text"] == "{skill_instructions}"
        assert res["stats"]["skill_instructions"]["emit_order"] >= 0
        assert res["stats"]["skill_instructions"]["emit_stage_label"] == "system message 注入"
        assert res["stats"]["tool_status"]["emitted"] is False

    def test_响应携带全量_emit_info_与阶段标签(self, isolated_config):
        res = isolated_config.get_config_with_stats()
        assert "emit_info" in res and "emit_stage_labels" in res
        # 2026-12-17：新增的 5 节 + 日期节都在 emit_info；已删除的旧节不在
        for key in ("communication", "execution", "tool_policy", "safety",
                    "memory_usage", "current_status"):
            assert key in res["emit_info"]
        assert "body_status" not in res["emit_info"]
        assert "mode_info" not in res["emit_info"]
        assert res["emit_stage_labels"]["system_prompt"]

    def test_面板排序即发出顺序(self, isolated_config):
        """模拟前端排序：按 emit_order 升序 → 前若干项应与模板段序一致"""
        res = isolated_config.get_config_with_stats()
        rows = sorted(res["emit_info"].items(), key=lambda kv: kv[1]["emit_order"])
        emitted = [k for k, v in rows if v["emitted"] and v["emit_stage"] == "system_prompt"]
        assert emitted == ["identity", "principles", "communication", "execution",
                           "tool_policy", "safety", "memory_usage", "skill_instructions",
                           "output_contract", "current_status", "memory_context"]


class TestRefactorDefaults:
    """2026-12-17 重构：新节默认文本、可编辑性、旧节移除。"""

    def test_五节默认文本与旧节移除(self):
        from dataclasses import asdict
        cfg = asdict(spc.SystemPromptConfigData())
        sections = cfg["sections"]
        for key in ("communication", "execution", "tool_policy", "safety", "memory_usage"):
            assert key in sections and sections[key]["enabled"] is True
        for gone in ("lifetrace", "persona", "distillation", "body_status", "mode_info"):
            assert gone not in sections
        tpl = spc.SystemPromptConfigManager().build_template(cfg)
        for header in ("## 核心原则", "## 沟通风格", "## 执行与验收", "## 工具使用",
                       "## 安全与边界", "## 记忆与上下文", "## 当前状态",
                       "当前日期：{current_date}", "## 记忆线索"):
            assert header in tpl

    def test_新节均可编辑(self):
        reg = {k: (fn, meta) for k, fn, meta in spc.SECTION_REGISTRY}
        for key in ("communication", "execution", "tool_policy", "safety", "memory_usage"):
            fn, meta = reg[key]
            assert meta.get("editable") is True
            assert fn({key: {"enabled": True, "custom_content": "ZZ_SENTINEL"}}) == "ZZ_SENTINEL"
