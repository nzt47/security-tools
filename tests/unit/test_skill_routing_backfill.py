"""技能路由元数据确定性回填测试（2026-12-28）。"""
from __future__ import annotations

from agent.skills_mgmt.routing_metadata import (
    SIDE_EFFECTS_PROMPT, SIDE_EFFECTS_REFERENCE, SIDE_EFFECTS_SCRIPTS,
    backfill_file, extract_negative_section, infer_side_effects, infer_when_not_to_use,
)

GOOD = """---
id: demo-x
name: 演示技能
description: demo description
author: test
category: custom
source: test
tags: [demo]
content_type: markdown
enabled: true
---

# Demo

## 何时使用
- 演示时。
"""


def test_extract_negative_section_and_fallback():
    body = "## 何时使用\n- 用\n\n## 何时不该用\n- 不要用于生产变更。\n- 缺少输入时不要用。\n"
    assert "生产变更" in extract_negative_section(body)
    assert infer_when_not_to_use({"name": "演示技能"}, body).startswith("不要用于生产变更")
    generic = infer_when_not_to_use({"name": "演示技能"}, "## 何时使用\n- 用\n")
    assert "演示技能" in generic and "适用场景不匹配" in generic


def test_infer_side_effects_by_structure(tmp_path):
    d = tmp_path / "skill-a"
    (d / "assets" / "scripts").mkdir(parents=True)
    (d / "assets" / "scripts" / "run.mjs").write_text("1", encoding="utf-8")
    assert infer_side_effects(d, {"content_type": "markdown"}) == SIDE_EFFECTS_SCRIPTS
    d2 = tmp_path / "skill-b"
    d2.mkdir()
    assert infer_side_effects(d2, {"content_type": "reference"}) == SIDE_EFFECTS_REFERENCE
    assert infer_side_effects(d2, {"content_type": "markdown"}) == SIDE_EFFECTS_PROMPT


def test_backfill_write_and_idempotent(tmp_path):
    p = tmp_path / "skill.md"
    p.write_text(GOOD, encoding="utf-8")
    res = backfill_file(p, write=True, skill_dir=tmp_path)
    assert res["changed"] is True
    text = p.read_text(encoding="utf-8")
    assert "when_not_to_use:" in text and "side_effects:" in text
    assert "description: demo description" in text
    res2 = backfill_file(p, write=True, skill_dir=tmp_path)
    assert res2["changed"] is False and res2["patch"] == {}
    # 已有值不被覆盖
    p2 = tmp_path / "skill2.md"
    p2.write_text(GOOD.replace("enabled: true", "enabled: true\nwhen_not_to_use: 保持原值\nside_effects: 保持原值"), encoding="utf-8")
    res3 = backfill_file(p2, write=True, skill_dir=tmp_path)
    assert res3["changed"] is False
    assert "保持原值" in p2.read_text(encoding="utf-8")
