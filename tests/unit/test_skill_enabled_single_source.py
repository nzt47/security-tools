# -*- coding: utf-8 -*-
"""技能启停状态单一事实源（2026-12-24 双轨启停对齐）

【背景】Skills Center 的开关写**主轨** data/skills_mgmt.json（主轨有该 id 时），
文件轨 skill.md front matter 不会跟着改。此前：
  - digital_life_persona._build_tool_status_text 拼「【技能】已启用/已禁用」仍读
    legacy data/skills.json（不再随启停更新的兼容快照）⇒ 模型看到的状态与真实相反；
  - 技能召回索引（index_cache 合并视图）对重叠 id 取文件轨 front matter 的 enabled
    ⇒ 主轨停用后 TF-IDF/BM25/ContextInjector 仍能召回并注入（见
    test_skill_index_cache::TestMainTrackEnabledPrecedence）。
本文件钉住「模型可见的技能启停清单来自 SkillRegistry」。
"""
from __future__ import annotations


def _status_text(**kwargs):
    from agent.digital_life_persona import DigitalLifePersonaMixin

    class _P(DigitalLifePersonaMixin):
        def __init__(self):
            self._cached_tool_status = None
            self._cached_skill_instructions = None
            self._loaded_skill_ids = []

    return _P()._build_tool_status_text(**kwargs)


def test_技能启停清单走SkillRegistry(monkeypatch, tmp_path):
    """停用的技能应出现在「已禁用」，不再从 legacy skills.json 读到旧的 enabled=true"""
    import agent.skills_mgmt.registry as reg_mod
    import agent.state_manager as sm_mod

    class _FakeRegistry:
        def __init__(self, *a, **kw):
            pass

        def as_legacy_rows(self):
            return [
                {"id": "alpha", "name": "Alpha", "enabled": False},
                {"id": "beta", "name": "Beta", "enabled": True},
            ]

    monkeypatch.setattr(reg_mod, "SkillRegistry", _FakeRegistry)
    # 不走共享服务（避免测试读真实运行期 skills_mgmt.json）⇒ 走 SkillRegistry() 替身
    monkeypatch.setattr(sm_mod, "get_skills_mgmt_service",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no service")))
    # 旧来源放一条 alpha enabled=true，若仍读 legacy 就会显示「已启用」
    legacy = tmp_path / "skills.json"
    legacy.write_text(
        '{"skills": [{"id": "alpha", "name": "Alpha", "enabled": true}]}',
        encoding="utf-8",
    )
    text = _status_text()
    # 扩展技能（ExtensionStore）也会并进同一清单，故按行断言归属而不是整行相等
    lines = text.splitlines()
    enabled_lines = [l for l in lines if l.startswith("【技能】已启用")]
    disabled_lines = [l for l in lines if l.startswith("【技能】已禁用")]
    assert enabled_lines and disabled_lines, text
    assert any("Beta" in l for l in enabled_lines), enabled_lines
    assert any("Alpha" in l for l in disabled_lines), disabled_lines
    assert all("Alpha" not in l for l in enabled_lines), (
        "Alpha 在主轨是 disabled，不能出现在已启用清单：%s" % enabled_lines)
