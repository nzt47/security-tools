# -*- coding: utf-8 -*-
"""S3 URL 来源：域名白名单 + SSRF + 只读下载；下载后复用 path 管线。"""
from __future__ import annotations

import zipfile
from types import SimpleNamespace

import pytest

from agent.ingestion import remote, service
from agent.ingestion.models import InvalidSource, IngestSource


def _patch_ssrf_ok(monkeypatch):
    import agent.guardrails.ssrf_guard as guard
    monkeypatch.setattr(guard, "check_url", lambda url, resolve=True: SimpleNamespace(allowed=True))


class TestUrlValidation:
    def test_https_and_allowlisted_host_ok(self, monkeypatch):
        _patch_ssrf_ok(monkeypatch)
        assert remote.validate_url("https://github.com/o/r/archive.zip") == "https://github.com/o/r/archive.zip"

    def test_http_rejected(self):
        with pytest.raises(InvalidSource):
            remote.validate_url("http://github.com/o/r.zip")

    def test_non_allowlisted_host_rejected(self):
        with pytest.raises(InvalidSource):
            remote.validate_url("https://example.com/x.zip")

    def test_localhost_rejected(self):
        with pytest.raises(InvalidSource):
            remote.validate_url("https://127.0.0.1/x.zip")

    def test_expanded_store_domains_allowed(self, monkeypatch):
        _patch_ssrf_ok(monkeypatch)
        for url in (
            "https://skills.sh/foo", "https://claudeskills.info/foo",
            "https://claudemarketplaces.com/foo", "https://claudemarket.ai/foo",
            "https://skillsmp.com/foo", "https://smithery.ai/foo",
            "https://glama.ai/foo", "https://mcp.so/foo",
        ):
            assert remote.validate_url(url) == url

    def test_env_allowlist_override(self, monkeypatch):
        _patch_ssrf_ok(monkeypatch)
        monkeypatch.setenv("CP_INGEST_URL_ALLOWLIST", "skills.example.com")
        assert remote.validate_url("https://skills.example.com/a.zip")
        with pytest.raises(InvalidSource):
            remote.validate_url("https://github.com/a.zip")


class TestUrlFetch:
    def test_fetch_url_downloads_and_reuses(self, monkeypatch, tmp_path):
        _patch_ssrf_ok(monkeypatch)
        calls = []
        def fake_download(url, dest):
            calls.append(url)
            with zipfile.ZipFile(dest, "w") as zf:
                zf.writestr("SKILL.md", "# x")
        monkeypatch.setattr(remote, "_download_file", fake_download)
        p1 = remote.fetch_url("https://github.com/o/r/archive.zip", download_dir=tmp_path)
        assert p1.is_file()
        p2 = remote.fetch_url("https://github.com/o/r/archive.zip", download_dir=tmp_path)
        assert p1 == p2 and calls == ["https://github.com/o/r/archive.zip"]

    def test_preview_url_source_uses_path_pipeline_and_records_origin(self, monkeypatch, tmp_path):
        _patch_ssrf_ok(monkeypatch)
        d = tmp_path / "dl" / "skill"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            "---\nname: url-demo\ndescription: from url\n---\n\n# URL Demo\n\n正文。\n",
            encoding="utf-8")
        import agent.ingestion.remote as rmod
        monkeypatch.setattr(rmod, "fetch_url", lambda url: d)
        plan = service.preview({"url": "https://github.com/o/r", "label": "url-demo"})
        assert plan.skill is not None and plan.skill.id == "url-demo"
        assert plan.source.get("origin_url") == "https://github.com/o/r"
        assert plan.source.get("kind") == "path"

    def test_from_mapping_accepts_url_only(self):
        src = IngestSource.from_mapping({"url": "https://github.com/o/r"})
        assert src.kind == "url" and src.url == "https://github.com/o/r"
    def test_from_mapping_url_and_path_conflict(self):
        with pytest.raises(InvalidSource):
            IngestSource.from_mapping({"url": "https://github.com/a", "path": "x"})
