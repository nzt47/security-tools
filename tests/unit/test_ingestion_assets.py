# -*- coding: utf-8 -*-
"""2026-12-18 S2：能力获取（ingestion）适配器共用资产层。"""
from __future__ import annotations

import json
import zipfile

from agent.ingestion import rewrite, service


def _skill_md(name: str, description: str) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n正文说明。\n"


def _asset_skill(tmp_path):
    d = tmp_path / ".claude" / "skills" / "asset-demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(_skill_md("asset-demo", "带资产层的技能"), encoding="utf-8")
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


class TestIngestionAssets:
    def test_preview_把资产收进_normalized_skill(self, tmp_path):
        d = _asset_skill(tmp_path)
        plan = service.preview(d)
        assert plan.skill is not None
        assets = plan.skill.assets
        for key in ("scripts/solve.mjs", "references/guide.md", "examples/e.json",
                    "assets/logo.bin", "README.md"):
            assert key in assets, key
        assert assets["assets/logo.bin"] == b"\x00\x01\xff"
        assert "run.py" in plan.skill.scripts
        assert "scripts/run.py" not in assets
        assert "scripts/solve.mjs" in plan.skill.to_dict()["assets"]

    def test_build_zip_写资产且安装后_assets_可读(self, tmp_path):
        d = _asset_skill(tmp_path)
        plan = service.preview(d)
        out = tmp_path / "out"
        out.mkdir()
        zpath = service._build_zip(plan.skill, out)
        with zipfile.ZipFile(zpath) as zf:
            names = zf.namelist()
            assert "assets/scripts/solve.mjs" in names
            assert "assets/references/guide.md" in names
            assert "assets/assets/logo.bin" in names
            assert zf.read("assets/assets/logo.bin") == b"\x00\x01\xff"
            assert "scripts/run.py" in names
            assert "assets/scripts/run.py" not in names
        from agent.skills_mgmt.skill_manager import SkillManager
        mgr = SkillManager(repo_path=str(tmp_path / "repo"))
        sid = mgr.install_from_zip(str(zpath))
        fs = mgr.file_store
        assert fs.list_scripts(sid) == ["run.py"]
        assert "scripts/solve.mjs" in fs.list_assets(sid)
        assert fs.read_asset(sid, "references/guide.md") == b"# guide\n"
        assert fs.read_asset(sid, "assets/logo.bin") == b"\x00\x01\xff"

    def test_zip_适配器也收_assets(self, tmp_path):
        z = tmp_path / "pkg.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("manifest.json", json.dumps(
                {"id": "zip-assets", "name": "Zip Assets", "description": "zip assets"}))
            zf.writestr("skill.md", _skill_md("Zip Assets", "zip assets"))
            zf.writestr("scripts/main.py", "print(1)\n")
            zf.writestr("scripts/solve.mjs", "export const x = 1;\n")
            zf.writestr("references/guide.md", "# guide\n")
            zf.writestr("examples/e.json", "{}")
            zf.writestr("assets/logo.bin", b"\x00\x01\xff")
            zf.writestr("README.md", "# readme\n")
        plan = service.preview(z)
        assert plan.skill is not None
        assets = plan.skill.assets
        assert "scripts/solve.mjs" in assets
        assert "references/guide.md" in assets
        assert assets["assets/logo.bin"] == b"\x00\x01\xff"
        assert "README.md" in assets
        assert "main.py" in plan.skill.scripts
        assert "scripts/main.py" not in assets

    def test_validate_rewrite_与存档保留_assets(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rewrite, "DEFAULT_ARCHIVE_DIR", tmp_path / "archive")
        monkeypatch.setattr(service, "_audit", lambda payload: None)
        monkeypatch.setattr(service, "_get_skills_service", lambda: None)
        valid = """---
id: rewrite-assets
name: Rewrite Assets
description: 重写后仍保留资产层
---
# Rewrite Assets

## 适用场景
当需要用资产层做重写测试时使用。

## 触发条件
用户提到重写资产时触发。

## 步骤
1. 读取材料。
2. 执行步骤。
3. 输出结果。

## 参数
无额外参数。

## 示例
按步骤执行即可。
"""
        d = tmp_path / "notes"
        d.mkdir()
        (d / "README.md").write_text("# 普通文档\n\n这是一段普通说明，不是技能。\n" * 10, encoding="utf-8")
        (d / "references").mkdir()
        (d / "references" / "guide.md").write_bytes(b"# guide\n")
        (d / "scripts").mkdir()
        (d / "scripts" / "solve.mjs").write_bytes(b"export const x = 1;\n")

        class FakeLLM:
            model = "fake-model"
            def chat(self, messages, system_prompt="", max_tokens=0, temperature=0):
                return valid

        plan = service.preview(d, rewrite=True, llm_client=FakeLLM())
        assert plan.rewritten is True
        assert plan.skill is not None
        assert plan.skill.assets.get("scripts/solve.mjs") == b"export const x = 1;\n"
        assert plan.skill.assets.get("references/guide.md") == b"# guide\n"
        archive = rewrite.load_archive(plan.archive_id)
        assert archive is not None
        restored = rewrite.skill_from_archive(archive)
        assert restored is not None
        assert restored.assets == plan.skill.assets
