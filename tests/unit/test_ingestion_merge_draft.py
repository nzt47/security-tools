# -*- coding: utf-8 -*-
"""草稿评审「合并到建议目标」：merge_draft（2026-12-19）。"""
from __future__ import annotations

import json

import pytest

from agent.ingestion import register_draft as reg


def _draft(base, status="registered", form="skill", target="target-skill"):
    root = base / "ing_merge_demo"
    root.mkdir(parents=True)
    manifest = {
        "draft_id": "ing_merge_demo", "form": form, "status": status, "enabled": False,
        "skill_id": "demo-skill", "skill_name": "demo",
        "conversion": {"decision": "merge_candidate", "target_id": target},
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


class _Svc:
    calls: list = []

    def merge_duplicate_skills(self, src_id, dst_id, *, strategy="auto"):
        _Svc.calls.append((src_id, dst_id, strategy))
        return {"merged_id": dst_id, "removed_id": src_id,
                "merged_fields": ["tags"], "version_added": "1.0.0"}


def _patch(monkeypatch):
    import agent.skills_mgmt.service as sm_service
    import agent.skills_mgmt.cleanup as sm_cleanup
    _Svc.calls = []
    monkeypatch.setattr(sm_service, "SkillsMgmtService", _Svc)
    cleaned = []
    monkeypatch.setattr(sm_cleanup, "remove_skill_everywhere",
                        lambda svc, sid: cleaned.append(sid) or {})
    return cleaned


def test_merge_registered_draft_into_target(tmp_path, monkeypatch):
    _draft(tmp_path)
    cleaned = _patch(monkeypatch)
    out = reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    assert _Svc.calls == [("demo-skill", "target-skill", "keep_dst")]
    assert out["merged"] is True and out["merged_into"] == "target-skill"
    assert out["removed_id"] == "demo-skill" and out["merged_fields"] == ["tags"]
    assert cleaned == ["demo-skill"]
    m = json.loads((tmp_path / "ing_merge_demo" / "manifest.json").read_text(encoding="utf-8"))
    assert m["status"] == "merged" and m["merged_into"] == "target-skill" and m["enabled"] is False


def test_draft_not_registered_first_then_merged(tmp_path, monkeypatch):
    _draft(tmp_path, status="draft")
    _patch(monkeypatch)
    seen = []

    def fake_register(draft_id, *, enable=False, draft_dir=None):
        seen.append((draft_id, enable))
        p = tmp_path / "ing_merge_demo" / "manifest.json"
        m = json.loads(p.read_text(encoding="utf-8")); m["status"] = "registered"
        p.write_text(json.dumps(m), encoding="utf-8")
        return {"form": "skill", "skill_id": "demo-skill"}

    monkeypatch.setattr(reg, "register_draft", fake_register)
    out = reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    assert seen == [("ing_merge_demo", False)]
    assert out["merged"] and out["merged_into"] == "target-skill"
    assert _Svc.calls == [("demo-skill", "target-skill", "keep_dst")]


def test_merge_errors_are_explicit(tmp_path, monkeypatch):
    _patch(monkeypatch)
    _draft(tmp_path, target="")
    with pytest.raises(reg.RegisterError, match="没有合并目标"):
        reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    import shutil; shutil.rmtree(tmp_path / "ing_merge_demo")
    _draft(tmp_path, form="tool")
    with pytest.raises(reg.RegisterError, match="只有 skill 草稿"):
        reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    import shutil; shutil.rmtree(tmp_path / "ing_merge_demo")
    _draft(tmp_path, status="merged")
    with pytest.raises(reg.RegisterError, match="已合并"):
        reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)


def test_merge_carries_draft_payload_into_target(tmp_path, monkeypatch):
    """【2026-12-22】merge_draft 不只并主轨：草稿 scripts/*.py + assets/** 也并入目标
    （keep_dst：目标已有同名文件保留、只补缺失；被并方 src 文件轨由 cleanup 清掉）。"""
    root = _draft(tmp_path)
    (root / "scripts").mkdir()
    (root / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
    (root / "scripts" / "new.py").write_text("print(2)\n", encoding="utf-8")
    (root / "assets" / "references").mkdir(parents=True)
    (root / "assets" / "references" / "guide.md").write_text("# guide\n", encoding="utf-8")
    (root / "assets" / "references" / "keep.md").write_text("# new\n", encoding="utf-8")
    repo = tmp_path / "skills_repo"
    target = repo / "target-skill"
    (target / "scripts").mkdir(parents=True)
    (target / "scripts" / "run.py").write_text("target wins\n", encoding="utf-8")
    (target / "scripts" / "keep.py").write_text("keep\n", encoding="utf-8")
    (target / "assets" / "references").mkdir(parents=True)
    (target / "assets" / "references" / "keep.md").write_text("target keep\n", encoding="utf-8")
    monkeypatch.setattr(reg, "SKILLS_REPO", repo)
    _patch(monkeypatch)
    out = reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    assert out["merged"] is True
    assert out["scripts"] == ["new.py"] and out["assets"] == ["references/guide.md"]
    assert "scripts/run.py" in out["payload_skipped"]
    assert "assets/references/keep.md" in out["payload_skipped"]
    assert (target / "scripts" / "run.py").read_text(encoding="utf-8") == "target wins\n"
    assert (target / "scripts" / "keep.py").exists()
    assert (target / "scripts" / "new.py").read_text(encoding="utf-8") == "print(2)\n"
    assert (target / "assets" / "references" / "guide.md").read_text(encoding="utf-8") == "# guide\n"
    assert (target / "assets" / "references" / "keep.md").read_text(encoding="utf-8") == "target keep\n"
    m = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert m["merged_result"]["scripts"] == ["new.py"]
    assert m["merged_result"]["assets"] == ["references/guide.md"]


def test_merge_payload_missing_target_dir_reported_not_raised(tmp_path, monkeypatch):
    root = _draft(tmp_path)
    (root / "scripts").mkdir()
    (root / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
    repo = tmp_path / "skills_repo"
    repo.mkdir()
    monkeypatch.setattr(reg, "SKILLS_REPO", repo)
    _patch(monkeypatch)
    out = reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    assert out["merged"] is True and out["scripts"] == [] and out["assets"] == []
    assert any("目标技能目录不存在" in e for e in out["payload_errors"])
    assert not (repo / "target-skill").exists(), "不新建没有 skill.md 的孤儿目录"


def test_merge_legacy_draft_without_payload_has_no_error(tmp_path, monkeypatch):
    _draft(tmp_path)
    _patch(monkeypatch)
    out = reg.merge_draft("ing_merge_demo", draft_dir=tmp_path)
    assert out["merged"] is True
    assert out["scripts"] == [] and out["assets"] == [] and out["payload_errors"] == []
