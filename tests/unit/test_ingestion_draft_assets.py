# -*- coding: utf-8 -*-
"""2026-12-21 增强：技能草稿随附 scripts/*.py + assets/，登记时随技能入库。"""
from __future__ import annotations

import json
from pathlib import Path

from agent.ingestion import drafts, register_draft, service


def _asset_skill(tmp_path):
    """与本目录 test_ingestion_assets 同形的带资产技能来源（claude 目录布局）。"""
    d = tmp_path / ".claude" / "skills" / "asset-draft"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        "---\nname: asset-draft\ndescription: 带脚本与资产的技能\n---\n\n# asset-draft\n\n正文。\n",
        encoding="utf-8")
    (d / "scripts").mkdir()
    (d / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
    (d / "scripts" / "solve.mjs").write_bytes(b"export const x = 1;\n")
    (d / "references").mkdir()
    (d / "references" / "guide.md").write_bytes(b"# guide\n")
    (d / "examples").mkdir()
    (d / "examples" / "e.json").write_text("{}", encoding="utf-8")
    (d / "assets").mkdir()
    (d / "assets" / "logo.bin").write_bytes(b"\x00\x01\xff")
    (d / "README.md").write_text("# readme\n", encoding="utf-8")
    return d


def _stub_service(monkeypatch):
    class _Svc:
        def backfill_file_track(self, *, dry_run=True):
            return {}
    import agent.skills_mgmt as sm
    monkeypatch.setattr(sm, "SkillsMgmtService", lambda: _Svc())


def test_write_skill_draft_carries_scripts_and_assets(tmp_path):
    d = _asset_skill(tmp_path)
    plan = service.preview(d)
    out = drafts.write_skill_draft(plan.skill, plan, draft_dir=tmp_path / "drafts")
    root = Path(out["draft_dir"])
    assert (root / "scripts" / "run.py").read_text(encoding="utf-8") == "print(1)\n"
    assert (root / "assets" / "scripts" / "solve.mjs").read_bytes() == b"export const x = 1;\n"
    assert (root / "assets" / "references" / "guide.md").read_bytes() == b"# guide\n"
    assert (root / "assets" / "examples" / "e.json").read_text(encoding="utf-8") == "{}"
    assert (root / "assets" / "assets" / "logo.bin").read_bytes() == b"\x00\x01\xff"
    assert (root / "assets" / "README.md").read_text(encoding="utf-8") == "# readme\n"
    # 可执行脚本不进资产层（与 file_store / install_from_zip 口径一致）
    assert not (root / "assets" / "scripts" / "run.py").exists()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for rel in ("scripts/run.py", "assets/scripts/solve.mjs", "assets/references/guide.md",
                "assets/examples/e.json", "assets/assets/logo.bin", "assets/README.md"):
        assert rel in manifest["files"], rel


def test_register_skill_copies_payload_into_skill_dir(tmp_path, monkeypatch):
    d = _asset_skill(tmp_path)
    plan = service.preview(d)
    draft_dir = tmp_path / "drafts"
    out = drafts.write_skill_draft(plan.skill, plan, draft_dir=draft_dir)
    repo = tmp_path / "repo"
    monkeypatch.setattr(register_draft, "SKILLS_REPO", repo)
    _stub_service(monkeypatch)
    manifest = drafts.load_manifest(out["draft_id"], draft_dir=draft_dir)["manifest"]
    result = register_draft.register_skill(Path(out["draft_dir"]), manifest, enable=True)
    dest = repo / result["skill_id"]
    assert "enabled: true" in (dest / "skill.md").read_text(encoding="utf-8")
    assert (dest / "scripts" / "run.py").read_text(encoding="utf-8") == "print(1)\n"
    assert (dest / "assets" / "scripts" / "solve.mjs").read_bytes() == b"export const x = 1;\n"
    assert (dest / "assets" / "references" / "guide.md").read_bytes() == b"# guide\n"
    assert (dest / "assets" / "assets" / "logo.bin").read_bytes() == b"\x00\x01\xff"
    assert result["scripts"] == ["run.py"]
    assert "references/guide.md" in result["assets"]


def test_reregister_replaces_stale_scripts_assets(tmp_path, monkeypatch):
    d = _asset_skill(tmp_path)
    plan = service.preview(d)
    draft_dir = tmp_path / "drafts"
    out = drafts.write_skill_draft(plan.skill, plan, draft_dir=draft_dir)
    repo = tmp_path / "repo"
    monkeypatch.setattr(register_draft, "SKILLS_REPO", repo)
    _stub_service(monkeypatch)
    manifest = drafts.load_manifest(out["draft_id"], draft_dir=draft_dir)["manifest"]
    register_draft.register_skill(Path(out["draft_dir"]), manifest, enable=True)
    dest = repo / result_sid(manifest)
    (dest / "scripts" / "stale.py").write_text("print('stale')\n", encoding="utf-8")
    (dest / "assets" / "stale.txt").write_text("stale", encoding="utf-8")
    register_draft.register_skill(Path(out["draft_dir"]), manifest, enable=True)
    assert not (dest / "scripts" / "stale.py").exists()
    assert not (dest / "assets" / "stale.txt").exists()
    assert (dest / "scripts" / "run.py").exists()
    assert (dest / "assets" / "references" / "guide.md").exists()


def result_sid(manifest):
    return str(manifest["skill_id"])


def test_legacy_draft_without_payload_keeps_existing_behavior(tmp_path, monkeypatch):
    root = tmp_path / "drafts" / "ing_legacy"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nid: legacy-skill\nname: legacy\nstatus: draft\nenabled: false\n---\n\n# legacy\n",
        encoding="utf-8")
    (root / "CARD.md").write_text("# legacy\n", encoding="utf-8")
    manifest = {"draft_id": "ing_legacy", "form": "skill", "status": "draft",
                "skill_id": "legacy-skill", "skill_name": "legacy"}
    repo = tmp_path / "repo"
    monkeypatch.setattr(register_draft, "SKILLS_REPO", repo)
    _stub_service(monkeypatch)
    result = register_draft.register_skill(root, manifest, enable=True)
    dest = repo / result["skill_id"]
    assert (dest / "skill.md").is_file() and (dest / "CARD.md").is_file()
    assert result["scripts"] == [] and result["assets"] == []


def test_safe_asset_rel_rejects_traversal():
    assert drafts.safe_asset_rel("references/guide.md") == "references/guide.md"
    assert drafts.safe_asset_rel("references\\guide.md") == "references/guide.md"
    for bad in ("..\\evil.txt", "/abs.txt", "C:/abs.txt", "a//b", "./x", ""):
        assert drafts.safe_asset_rel(bad) == "", bad
