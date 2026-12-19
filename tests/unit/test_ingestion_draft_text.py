# -*- coding: utf-8 -*-
"""转化评审详情抽屉：草稿正文只读预览（白名单，不允许路径）。"""
from __future__ import annotations

import json

import pytest


def _draft(base, did="ing_text_demo"):
    root = base / did
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"draft_id": did, "form": "skill"}), encoding="utf-8")
    (root / "SKILL.md").write_text("# 标题\n\n正文内容\n", encoding="utf-8")
    (root / "CARD.md").write_text("卡片内容", encoding="utf-8")
    return root


def test_read_skill_and_card_text(tmp_path):
    from agent.ingestion import drafts
    _draft(tmp_path)
    r = drafts.read_draft_text("ing_text_demo", "SKILL.md", draft_dir=tmp_path)
    assert r["file"] == "SKILL.md" and "正文内容" in r["text"]
    assert r["bytes"] > 0 and r["truncated"] is False
    assert "卡片内容" in drafts.read_draft_text("ing_text_demo", "CARD.md", draft_dir=tmp_path)["text"]


def test_rejects_paths_outside_whitelist(tmp_path):
    from agent.ingestion import drafts
    _draft(tmp_path)
    for name in ("../manifest.json", "manifest.json", "agent/tools/x.py", "../../etc/passwd"):
        with pytest.raises(ValueError):
            drafts.read_draft_text("ing_text_demo", name, draft_dir=tmp_path)


def test_missing_file_and_draft_are_404_style(tmp_path):
    from agent.ingestion import drafts
    _draft(tmp_path)
    with pytest.raises(FileNotFoundError):
        drafts.read_draft_text("ing_text_demo", "README.md", draft_dir=tmp_path)
    with pytest.raises(FileNotFoundError):
        drafts.read_draft_text("ing_no_such", draft_dir=tmp_path)


def test_truncates_at_limit(tmp_path, monkeypatch):
    from agent.ingestion import drafts
    _draft(tmp_path)
    (tmp_path / "ing_text_demo" / "SKILL.md").write_bytes(b"a" * 20)
    monkeypatch.setattr(drafts, "_MAX_TEXT_PREVIEW_BYTES", 5)
    r = drafts.read_draft_text("ing_text_demo", "SKILL.md", draft_dir=tmp_path)
    assert r["truncated"] is True and r["bytes"] == 20 and r["text"] == "aaaaa"
