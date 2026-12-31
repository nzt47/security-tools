# -*- coding: utf-8 -*-
"""Office 写出（docx/xlsx/pptx）与 read_image（QuickNote 167 缺口补齐）。"""
from __future__ import annotations

import pytest

from agent.office.writers import write_docx, write_xlsx, write_pptx
from agent.office.docx_text import extract as docx_extract
from agent.office.xlsx_text import extract as xlsx_extract
from agent.office.pptx_text import extract as pptx_extract
from agent.tools.image_read_tools import read_image


def test_docx_write_roundtrip(tmp_path):
    p = tmp_path / "plan.docx"
    res = write_docx(str(p), "项目计划", [
        {"type": "heading", "text": "一、背景", "level": 1},
        {"type": "paragraph", "text": "这是正文段落"},
        {"type": "bullets", "items": ["要点一", "要点二"]},
        {"type": "table", "headers": ["列1", "列2"], "rows": [["a", "b"], ["c", "d"]]},
        {"type": "page_break"},
    ])
    # blocks 计数 = 实际写入的段落/表格/分页元素（bullets 两条各计一段）
    assert res["ok"] is True and res["blocks"] == 6 and p.exists()
    got = docx_extract(str(p))
    assert got["ok"] is True
    text = got["text"]
    assert "项目计划" in text and "一、背景" in text and "这是正文段落" in text and "要点一" in text
    assert got["tables"][0][0] == ["列1", "列2"]


def test_docx_overwrite_guard_and_bad_inputs(tmp_path):
    p = tmp_path / "dup.docx"
    assert write_docx(str(p), "t", [])["ok"] is True
    second = write_docx(str(p), "t2", [])
    assert second["ok"] is False and "overwrite" in second["error"]
    assert write_docx(str(p), "t2", [], overwrite=True)["ok"] is True
    assert write_docx(str(tmp_path / "x.txt"), "t", [])["ok"] is False
    assert write_docx(str(tmp_path / "y.docx"), "t", [{"type": "nope"}])["ok"] is False
    assert write_docx(str(tmp_path / "z.docx"), "t", [{"type": "table"}])["ok"] is False


def test_xlsx_write_roundtrip(tmp_path):
    p = tmp_path / "data.xlsx"
    res = write_xlsx(str(p), [
        {"name": "汇总", "headers": ["名称", "数量"], "rows": [["甲", 1], ["乙", 2]]},
        {"name": "明细", "rows": [["x", "y"]]},
    ])
    assert res["ok"] is True and res["sheets"] == 2
    got = xlsx_extract(str(p))
    assert got["ok"] is True
    names = [s["name"] for s in got["sheets"]]
    assert names == ["汇总", "明细"]
    assert got["sheets"][0]["rows"][0] == ["名称", "数量"]
    assert got["sheets"][0]["rows"][1] == ["甲", "1"]
    assert write_xlsx(str(p), [])["ok"] is False
    assert write_xlsx(str(tmp_path / "a.txt"), [{"rows": [[1]]}])["ok"] is False


def test_pptx_write_roundtrip(tmp_path):
    p = tmp_path / "deck.pptx"
    res = write_pptx(str(p), "演示标题", "副标题", [
        {"title": "第一页", "bullets": ["要点A", "要点B"], "notes": "演讲备注"},
    ])
    assert res["ok"] is True and res["slides"] == 2
    got = pptx_extract(str(p))
    assert got["ok"] is True
    all_text = " ".join(pg.get("paragraphs") and " ".join(pg["paragraphs"]) or "" for pg in got["slides"])
    assert "演示标题" in all_text and "第一页" in all_text and "要点A" in all_text
    assert write_pptx(str(p), "t", "", [])["ok"] is False
    assert write_pptx(str(tmp_path / "a.doc"), "t", "", [])["ok"] is False


def test_read_image_metadata(tmp_path):
    from PIL import Image
    p = tmp_path / "pic.png"
    Image.new("RGB", (32, 16), color=(128, 64, 32)).save(p)
    res = read_image(str(p), ocr=False)
    assert res["ok"] is True
    assert (res["width"], res["height"]) == (32, 16)
    assert res["format"] == "PNG" and res["bytes"] > 0
    assert res["mime"] == "image/png"
    assert "ocr" not in res
    assert read_image(str(tmp_path / "missing.png"))["ok"] is False
    bad = tmp_path / "a.txt"; bad.write_text("x", encoding="utf-8")
    assert read_image(str(bad))["ok"] is False


def test_read_image_ocr_best_effort(tmp_path, monkeypatch):
    from PIL import Image
    import agent.context.image_offload as off
    monkeypatch.setattr(off, "ocr_text", lambda path, ext=None: {"available": True, "chars": 5, "text": "识别文本"})
    p = tmp_path / "p.jpg"
    Image.new("RGB", (8, 8)).save(p)
    res = read_image(str(p), ocr=True)
    assert res["ok"] is True and res["ocr"]["available"] is True and res["ocr"]["text"] == "识别文本"
