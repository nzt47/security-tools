# -*- coding: utf-8 -*-
"""Office 文档写出：docx / xlsx / pptx（2026-12-31 QuickNote 167 工具缺口补齐）。

背景：云枢此前只有 docx_read / xlsx_read / pptx_read（只读）；对标 DSH office、
WorkBuddy、豆包工作、Cherry Studio 的文档交付能力，补上最小可用的**写出**能力。

约束：
  · 默认不覆盖已存在文件（overwrite=true 才允许）；写前建父目录；
  · 返回值一律为 dict（ok/error），可预期错误（路径/后缀/已存在/内容格式）不抛给上层；
  · 只使用 python-docx / openpyxl / python-pptx（已在本机依赖中）；纯本地文件操作。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

__all__ = ["write_docx", "write_xlsx", "write_pptx"]


def _fail(msg: str) -> Dict[str, Any]:
    return {"ok": False, "error": msg}


def _resolve(path: Any, suffix: str, overwrite: bool) -> tuple[Path | None, Dict[str, Any] | None]:
    raw = str(path or "").strip()
    if not raw:
        return None, _fail("缺少 path")
    if not raw.lower().endswith(suffix):
        return None, _fail("path 必须以 %s 结尾" % suffix)
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    try:
        p = p.resolve()
    except OSError:
        return None, _fail("路径无法解析")
    if p.exists() and not overwrite:
        return None, _fail("目标已存在（overwrite=true 才覆盖）: %s" % p)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None, _fail("无法创建目标目录")
    return p, None


def write_docx(path: Any, title: str = "", blocks: Any = None, overwrite: bool = False) -> Dict[str, Any]:
    """生成 .docx：title 可选；blocks = heading/paragraph/bullets/table/page_break 列表。"""
    p, err = _resolve(path, ".docx", bool(overwrite))
    if err:
        return err
    if blocks is None:
        blocks = []
    if not isinstance(blocks, list):
        return _fail("blocks 必须是数组")
    try:
        from docx import Document
    except Exception:
        return _fail("python-docx 不可用")
    doc = Document()
    if title:
        doc.add_heading(str(title), level=0)
    count = 0
    for idx, blk in enumerate(blocks):
        if isinstance(blk, str):
            doc.add_paragraph(blk); count += 1; continue
        if not isinstance(blk, dict):
            return _fail("blocks[%d] 必须是对象或字符串" % idx)
        kind = str(blk.get("type") or "paragraph").strip().lower()
        if kind == "heading":
            try:
                lvl = max(1, min(4, int(blk.get("level", 1))))
            except (TypeError, ValueError):
                lvl = 1
            doc.add_heading(str(blk.get("text") or ""), level=lvl); count += 1
        elif kind == "paragraph":
            doc.add_paragraph(str(blk.get("text") or "")); count += 1
        elif kind in ("bullets", "bullet_list"):
            for item in (blk.get("items") or []):
                doc.add_paragraph(str(item), style="List Bullet"); count += 1
        elif kind == "table":
            headers = [str(h) for h in (blk.get("headers") or [])]
            rows = blk.get("rows") or []
            width = len(headers) or max((len(r) for r in rows if isinstance(r, (list, tuple))), default=0)
            if width == 0:
                return _fail("blocks[%d] table 需要 headers 或 rows" % idx)
            table = doc.add_table(rows=1, cols=width)
            try:
                table.style = "Table Grid"
            except Exception:
                pass
            for c in range(width):
                table.rows[0].cells[c].text = headers[c] if c < len(headers) else ""
            for row in rows:
                cells = table.add_row().cells
                for c in range(width):
                    cells[c].text = str(row[c]) if isinstance(row, (list, tuple)) and c < len(row) else ""
            count += 1
        elif kind == "page_break":
            doc.add_page_break(); count += 1
        else:
            return _fail("blocks[%d] 不支持的 type: %s" % (idx, kind))
    try:
        doc.save(str(p))
    except Exception:
        return _fail("docx 写入失败（详见服务日志）")
    return {"ok": True, "path": str(p), "bytes": p.stat().st_size, "blocks": count, "format": "docx"}


def write_xlsx(path: Any, sheets: Any = None, overwrite: bool = False) -> Dict[str, Any]:
    """生成 .xlsx：sheets = [{name?, headers?: [...], rows?: [[...]]}]。"""
    p, err = _resolve(path, ".xlsx", bool(overwrite))
    if err:
        return err
    if sheets is None:
        sheets = []
    if not isinstance(sheets, list) or not sheets:
        return _fail("sheets 必须是非空数组")
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except Exception:
        return _fail("openpyxl 不可用")
    wb = Workbook()
    default = wb.active
    for i, sh in enumerate(sheets):
        if not isinstance(sh, dict):
            return _fail("sheets[%d] 必须是对象" % i)
        name = str(sh.get("name") or "").strip()[:31]
        ws = default if i == 0 else wb.create_sheet()
        if name:
            ws.title = name
        headers = sh.get("headers") or []
        if headers:
            ws.append([str(h) for h in headers])
            for cell in ws[1]:
                cell.font = Font(bold=True)
        rows = sh.get("rows") or []
        for row in rows:
            if isinstance(row, (list, tuple)):
                ws.append([("" if v is None else v) for v in row])
            else:
                ws.append([row])
    try:
        wb.save(str(p))
    except Exception:
        return _fail("xlsx 写入失败（详见服务日志）")
    return {"ok": True, "path": str(p), "bytes": p.stat().st_size, "sheets": len(sheets), "format": "xlsx"}


def write_pptx(path: Any, title: str = "", subtitle: str = "", slides: Any = None, overwrite: bool = False) -> Dict[str, Any]:
    """生成 .pptx：slides = [{title?, bullets?: [str], notes?}]；可选封面 title/subtitle。"""
    p, err = _resolve(path, ".pptx", bool(overwrite))
    if err:
        return err
    if slides is None:
        slides = []
    if not isinstance(slides, list):
        return _fail("slides 必须是数组")
    try:
        from pptx import Presentation
        from pptx.util import Inches
    except Exception:
        return _fail("python-pptx 不可用")
    prs = Presentation()
    if title or subtitle:
        layout = prs.slide_layouts[0]
        sl = prs.slides.add_slide(layout)
        sl.shapes.title.text = str(title or "")
        if len(sl.placeholders) > 1:
            sl.placeholders[1].text = str(subtitle or "")
    for idx, sp in enumerate(slides):
        if not isinstance(sp, dict):
            return _fail("slides[%d] 必须是对象" % idx)
        layout = prs.slide_layouts[1]
        sl = prs.slides.add_slide(layout)
        sl.shapes.title.text = str(sp.get("title") or ("第 %d 页" % (idx + 1)))
        body = sl.placeholders[1].text_frame
        bullets = sp.get("bullets") or []
        if not isinstance(bullets, list):
            return _fail("slides[%d].bullets 必须是数组" % idx)
        first = True
        for bullet in bullets:
            para = body.paragraphs[0] if first else body.add_paragraph()
            first = False
            para.text = str(bullet)
            para.level = 0
        notes = sp.get("notes")
        if notes:
            try:
                sl.notes_slide.notes_text_frame.text = str(notes)
            except Exception:
                pass
    try:
        prs.save(str(p))
    except Exception:
        return _fail("pptx 写入失败（详见服务日志）")
    return {"ok": True, "path": str(p), "bytes": p.stat().st_size, "slides": len(prs.slides), "format": "pptx"}
