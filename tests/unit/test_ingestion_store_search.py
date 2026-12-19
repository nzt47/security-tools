# -*- coding: utf-8 -*-
"""商店发现：ClawHub / GitHub 搜索映射（不触网；_get_json monkeypatch）。"""
from __future__ import annotations

import pytest


def test_clawhub_search_maps_result_and_download_url(monkeypatch):
    from agent.ingestion import store_search as ss
    seen = {}
    def fake(url, timeout=20.0):
        seen["url"] = url
        return {"results": [{"slug": "pdf", "displayName": "Pdf", "ownerHandle": "awspace",
            "summary": "PDF toolkit", "downloads": 53788, "official": True,
            "install": {"reference": "awspace/pdf"}, "version": {"version": "1.2.3"},
            "trust": {"installability": "installable", "clawHubVerdict": "clean"}}]}
    monkeypatch.setattr(ss, "_get_json", fake)
    rows = ss.search_clawhub("pdf", 5)
    assert "q=pdf" in seen["url"]
    r = rows[0]
    assert r["store"] == "clawhub" and r["name"] == "Pdf" and r["author"] == "awspace"
    assert r["url"] == "https://clawhub.ai/awspace/skills/pdf"
    assert "clawhub.ai/api/v1/download?" in r["download_url"]
    assert "slug=pdf" in r["download_url"] and "version=1.2.3" in r["download_url"]
    assert r["downloads"] == 53788 and r["official"] is True


def test_github_search_maps_codeload_zip(monkeypatch):
    from agent.ingestion import store_search as ss
    monkeypatch.setattr(ss, "_get_json", lambda url, timeout=20.0: {"items": [{
        "full_name": "o/skills", "name": "skills", "description": "d", "html_url": "https://github.com/o/skills",
        "default_branch": "main", "stargazers_count": 7, "owner": {"login": "o"},
        "updated_at": "2026-12-19T00:00:00Z", "topics": ["skill"],
    }]})
    rows = ss.search_github("skills", 3)
    assert rows[0]["store"] == "github" and rows[0]["downloads"] == 7
    assert rows[0]["download_url"] == "https://codeload.github.com/o/skills/zip/refs/heads/main"


def test_search_store_one_source_failure_does_not_lose_other(monkeypatch):
    from agent.ingestion import store_search as ss
    monkeypatch.setattr(ss, "search_clawhub", lambda q, n: [{"store": "clawhub", "id": "x"}])
    monkeypatch.setattr(ss, "search_github", lambda q, n: (_ for _ in ()).throw(RuntimeError("boom")))
    out = ss.search_store("pdf", source="all", limit=8)
    assert out["count"] == 1 and out["results"][0]["id"] == "x"
    assert out["errors"] == [{"source": "github", "error": "boom"}]


def test_search_store_validates_args():
    from agent.ingestion import store_search as ss
    with pytest.raises(ss.StoreSearchError):
        ss.search_store("")
    with pytest.raises(ss.StoreSearchError):
        ss.search_store("x", source="bad")
