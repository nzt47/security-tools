# -*- coding: utf-8 -*-
"""技能说明注入时的路径适配（2026-12-22）：外部技能相对引用 vs 云枢文件轨 assets/ 布局。"""
from __future__ import annotations

from agent.skills_mgmt.skill_paths import adapt_instruction_paths


def test_baseDir_and_asset_paths_are_adapted():
    body = (
        "run `{baseDir}/scripts/novel-outline.mjs`\n"
        "read `{baseDir}/references/guide.md` and `references/guide.md`\n"
        "dir `{baseDir}/references/` and `examples/`\n"
        "python `{baseDir}/scripts/main.py`\n"
        "url https://example.com/references/guide.md\n"
    )
    out = adapt_instruction_paths(
        body, "novel-outline",
        ["scripts/novel-outline.mjs", "references/guide.md", "examples/e.json"],
    )
    d = "data/skills_repo/novel-outline"
    assert f"`{d}/assets/scripts/novel-outline.mjs`" in out
    assert f"`{d}/assets/references/guide.md`" in out
    assert "`assets/references/guide.md`" in out
    assert f"`{d}/assets/references/`" in out
    assert "`assets/examples/`" in out
    assert f"`{d}/scripts/main.py`" in out, "可执行 .py 保持 scripts/ 不变"
    assert "https://example.com/references/guide.md" in out, "URL 里的路径不改"


def test_no_assets_only_replaces_baseDir():
    out = adapt_instruction_paths("run {baseDir}/scripts/main.py", "x")
    assert out == "run data/skills_repo/x/scripts/main.py"


def test_top_level_asset_only_full_path_is_rewritten():
    out = adapt_instruction_paths("see `{baseDir}/README.md`; README.md", "x", ["README.md"])
    assert "`data/skills_repo/x/assets/README.md`" in out
    assert out.endswith("; README.md"), "顶层文件裸提及不动，避免把正文里的 README 全改掉"


def test_source_assets_dir_maps_to_assets_assets():
    out = adapt_instruction_paths("![pic]({baseDir}/assets/pic.png)", "x", ["assets/pic.png"])
    assert "data/skills_repo/x/assets/assets/pic.png" in out


def test_loader_instruction_is_adapted(monkeypatch):
    import agent.skills_mgmt.loader as L
    import agent.skills_mgmt.usage_log as usage_log

    class _FS:
        def load_instruction(self, sid):
            return "read {baseDir}/references/guide.md"

        def list_assets(self, sid):
            return ["references/guide.md"]

    monkeypatch.setattr(usage_log, "record", lambda *a, **k: None)
    ld = L.SkillLoader(file_store=_FS())
    got = ld.load_instruction("demo")
    assert "data/skills_repo/demo/assets/references/guide.md" in got["instruction"]
