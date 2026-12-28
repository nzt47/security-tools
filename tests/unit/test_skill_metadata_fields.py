"""技能路由元数据字段与审计/评估 Skill 单元测试（2026-12-28）。"""
from __future__ import annotations

from pathlib import Path

from agent.skills_mgmt import skill_md_schema as schema
from agent.skills_mgmt.file_store import SkillFileStore, SkillMDParser
from agent.skills_mgmt.models import Skill

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT / "data" / "skills_repo"


def test_new_audit_skills_are_complete_and_routable():
    for sid in ("status-audit", "solution-eval"):
        md = REPO / sid / "skill.md"
        assert md.is_file(), sid
        text = md.read_text(encoding="utf-8")
        res = schema.validate_text(text, dir_name=sid)
        assert res["ok"] is True, res["errors"]
        meta, body = SkillMDParser.parse(text)
        assert meta["when_not_to_use"].strip()
        assert meta["side_effects"].strip()
        assert "Use when" in meta["description"]
        assert "## 何时使用" in body and "## 何时不该用" in body
        from memory.token_counter import TokenCounter
        assert 40 <= TokenCounter().count(meta["description"]) <= 100


def test_new_audit_skills_in_metadata_index():
    store = SkillFileStore(repo_path=str(REPO))
    idx = store.load_metadata_index(refresh=True) or {}
    for sid in ("status-audit", "solution-eval"):
        assert sid in idx
        assert idx[sid]["when_not_to_use"]
        assert idx[sid]["side_effects"]
        assert idx[sid]["enabled"] is True


def test_schema_warns_when_routing_metadata_missing():
    good = (REPO / "status-audit" / "skill.md").read_text(encoding="utf-8")
    stripped = "\n".join(
        line for line in good.splitlines()
        if not line.startswith("when_not_to_use:") and not line.startswith("side_effects:")
    ) + "\n"
    res = schema.validate_text(stripped, dir_name="status-audit")
    assert res["ok"] is True
    joined = "；".join(res["warnings"])
    assert "when_not_to_use" in joined and "side_effects" in joined


def test_skill_model_accepts_routing_metadata_fields():
    s = Skill(id="demo-meta", name="demo", description="d",
              when_not_to_use="不要用于实施", side_effects="只读")
    assert s.when_not_to_use and s.side_effects


def test_metadata_report_has_full_table_and_required_ids():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "skill_metadata_report", ROOT / "scripts" / "audit" / "skill_metadata_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    report = mod.collect_metadata(REPO)
    by_id = {r["id"]: r for r in report["skills"]}
    for sid in ("status-audit", "solution-eval"):
        assert by_id[sid]["has_when_not_to_use"] and by_id[sid]["has_side_effects"]
        assert by_id[sid]["trigger"]
        assert 40 <= by_id[sid]["description_tokens"] <= 100
    md = mod.render_markdown(report)
    assert "## 技能元数据表" not in md and "# 技能元数据表" in md
    assert "status-audit" in md and "solution-eval" in md
