# -*- coding: utf-8 -*-
"""知识库批量导入（QuickNote 163②）：多格式文档/图像 → 卡片/素材 + 去重 + dry_run + 路由。"""
from __future__ import annotations

from io import BytesIO
from unittest.mock import patch

import pytest
from flask import Flask

from agent.knowledge.batch_import import BatchImportError, import_files
from agent.knowledge.card import CardStore
from agent.server_routes.routes_knowledge import register_routes


def _md(title: str, body: str) -> bytes:
    return ("# " + title + "\n\n" + body).encode("utf-8")


@pytest.fixture
def store(tmp_path):
    return CardStore(tmp_path / "kb" / "wiki")


def test_批量导入多格式文档创建卡片并登记(tmp_path, store):
    res = import_files(store, [
        ("guide.md", _md("入门指南", "第一行正文\n第二行细节")),
        ("note.txt", "纯文本内容\n细节".encode("utf-8")),
        ("items.json", b'{"a": 1}'),
        ("table.csv", "col1,col2\n1,2".encode("utf-8")),
    ], topic="engineering", card_type="concepts", tags=["import"], source="unit-test")
    assert res["imported"] == 4 and res["failed"] == 0 and res["skipped"] == 0
    assert res["batch_id"]
    cards = store.list(topic="engineering")
    assert len(cards) == 4
    guide = next(c for c in cards if c.title == "入门指南")
    assert guide.topic == "engineering" and guide.tags == ["import"] and guide.source == "unit-test"
    assert guide.insight.startswith("第一行正文")
    assert guide.metadata["original_filename"] == "guide.md"
    assert guide.metadata["import_batch"] == res["batch_id"]
    assert guide.metadata["sha256"] and guide.metadata["bytes"] > 0
    assert "第一行正文" in guide.content
    # registry 落盘
    assert (tmp_path / "kb" / "import_registry.json").exists()


def test_同内容同主题重复导入跳过_不同主题再导入(store):
    data = _md("重复文档", "正文")
    assert import_files(store, [("a.md", data)], topic="ops")["imported"] == 1
    second = import_files(store, [("b.md", data)], topic="ops")
    assert second["imported"] == 0 and second["skipped"] == 1
    assert second["results"][0]["reason"] == "duplicate"
    third = import_files(store, [("c.md", data)], topic="product")
    assert third["imported"] == 1


def test_同名标题自动加后缀且不覆盖(store):
    res = import_files(store, [("a.md", _md("同名标题", "甲")), ("b.md", _md("同名标题", "乙"))])
    assert res["imported"] == 2
    slugs = sorted(c.slug for c in store.list())
    assert len(slugs) == 2 and len(set(slugs)) == 2
    assert any(s.endswith("-2") for s in slugs)


def test_dry_run只校验不落盘(store):
    res = import_files(store, [("draft.md", _md("草稿", "正文")), ("bad.exe", b"x")], dry_run=True)
    assert res["dry_run"] is True and res["batch_id"] is None
    assert res["imported"] == 1 and res["failed"] == 1
    statuses = {r["filename"]: r["status"] for r in res["results"]}
    assert statuses == {"draft.md": "would_import", "bad.exe": "failed"}
    assert store.list() == []


def test_图像落assets并生成引用卡片(tmp_path, store):
    png = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes"
    res = import_files(store, [("架构图.png", png)], topic="general")
    assert res["imported"] == 1
    card = store.list()[0]
    asset = card.metadata["asset"]
    assert asset and asset.endswith(".png")
    assert (tmp_path / "kb" / "assets" / asset).read_bytes() == png
    assert card.content.startswith("![架构图](assets/")
    assert card.metadata["ocr"] == "not_configured"
    assert "未做 OCR/视觉摘要" in card.insight
    # 同图重复导入跳过
    assert import_files(store, [("another-name.png", png)])["skipped"] == 1


def test_参数与上限校验(store):
    with pytest.raises(BatchImportError):
        import_files(store, [("a.md", b"x")], topic="no-such-topic")
    with pytest.raises(BatchImportError):
        import_files(store, [("a.md", b"x")], card_type="no-such-type")
    with pytest.raises(BatchImportError):
        import_files(store, [])
    with pytest.raises(BatchImportError):
        import_files(store, [("a.md", b"x"), ("b.md", b"y")], max_files=1)
    with pytest.raises(BatchImportError):
        import_files(store, [("a.md", b"12345")], max_total_bytes=3)
    # 单文件超限是逐文件失败（不拖垮同批其它文件）
    over = import_files(store, [("a.md", b"12345")], max_file_bytes=3)
    assert over["failed"] == 1 and over["imported"] == 0 and "超限" in over["results"][0]["reason"]


def test_单文件失败不影响其它文件(store):
    res = import_files(store, [("bad.exe", b"x"), ("empty.md", b""), ("ok.md", _md("正常", "内容"))])
    assert res["imported"] == 1 and res["failed"] == 2
    by_name = {r["filename"]: r for r in res["results"]}
    assert by_name["bad.exe"]["status"] == "failed" and "不支持" in by_name["bad.exe"]["reason"]
    assert by_name["empty.md"]["status"] == "failed"
    assert by_name["ok.md"]["status"] == "imported"


@pytest.fixture
def client(tmp_path):
    store = CardStore(tmp_path / "kb" / "wiki")
    Yunshu = type("_Yunshu", (), {"_card_store": store})()
    state = type("_State", (), {"Yunshu": Yunshu})()
    app = Flask(__name__)
    app.config.update(TESTING=True)
    with patch("agent.server_routes.routes_knowledge.require_token", lambda f: f):
        register_routes(app, state)
    return app.test_client(), store


def test_路由_multipart导入与校验(client):
    c, store = client
    resp = c.post("/api/knowledge/import/batch", data={
        "files": [(BytesIO(_md("路由导入", "正文内容")), "route.md")],
        "topic": "ops", "type": "concepts", "tags": "导入,测试", "source": "upload",
    }, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True and body["imported"] == 1 and body["results"][0]["slug"]
    card = store.list()[0]
    assert card.topic == "ops" and card.tags == ["导入", "测试"] and card.source == "upload"

    bad_topic = c.post("/api/knowledge/import/batch", data={
        "files": [(BytesIO(_md("x", "正文")), "x.md")], "topic": "nope",
    }, content_type="multipart/form-data")
    assert bad_topic.status_code == 400 and bad_topic.get_json()["ok"] is False

    no_files = c.post("/api/knowledge/import/batch", data={"topic": "general"}, content_type="multipart/form-data")
    assert no_files.status_code == 400

    dry = c.post("/api/knowledge/import/batch", data={
        "files": [(BytesIO(_md("预览文档", "正文")), "preview.md")], "dry_run": "1",
    }, content_type="multipart/form-data")
    j = dry.get_json()
    assert dry.status_code == 200 and j["dry_run"] is True and j["imported"] == 1
    assert len(store.list()) == 1  # 预览未写库（仍只有 route.md 那张）
