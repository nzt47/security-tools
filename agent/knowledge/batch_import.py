# -*- coding: utf-8 -*-
"""知识库批量导入：多格式文档 → 知识卡片；图像 → assets 素材 + 卡片引用（QuickNote 163②）。

【范围】
  · 文档：.md/.markdown/.txt/.json/.csv 直接取文本；.pdf 走 agent.pdf_tools（pypdf）；
    .docx/.pptx/.xlsx 走 agent.office 纯标准库抽取（不依赖 LibreOffice）。
  · 图像：.png/.jpg/.jpeg/.webp/.gif/.bmp 原样落到 <knowledge>/assets/（sha256 去重），
    生成一张引用该素材的卡片。**不做 OCR/视觉摘要**（metadata.ocr=not_configured），
    不假装识别；后续可接独立管线补摘要。
  · 安全：文件名 basename 化、扩展名白名单、单文件 ≤10MB / 总数 ≤30 / 总量 ≤50MB；
    写入复用 CardStore.create（slug 冲突自动加后缀并置 explicit_slug）；dry_run 只校验不落盘。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import unicodedata
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from agent.knowledge.card import CardStore
from agent.knowledge.schema import Card, VALID_TYPES, slugify
from agent.topics import TOPICS

logger = logging.getLogger(__name__)

__all__ = ["BatchImportError", "ALLOWED_DOC_EXTS", "ALLOWED_IMAGE_EXTS", "import_files"]

ALLOWED_DOC_EXTS = {".md", ".markdown", ".txt", ".json", ".csv", ".pdf", ".docx", ".pptx", ".xlsx"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
ALLOWED_EXTS = ALLOWED_DOC_EXTS | ALLOWED_IMAGE_EXTS
MAX_FILES = 30
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_TEXT_CHARS = 200_000

_REG_LOCK = threading.Lock()


class BatchImportError(ValueError):
    """整批请求不合法（参数/数量/总大小）—— 路由转 400。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _basename(filename: str) -> str:
    """只取 basename（同时防 Windows 反斜杠与 ..）。"""
    raw = str(filename or "").replace("\\", "/").split("/")[-1]
    raw = unicodedata.normalize("NFC", raw).strip()
    return raw or "unnamed"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _registry_path(store: CardStore) -> Path:
    return Path(store._wiki_root).parent / "import_registry.json"


def _assets_dir(store: CardStore) -> Path:
    return Path(store._wiki_root).parent / "assets"


def _load_registry(store: CardStore) -> Dict[str, Any]:
    p = _registry_path(store)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        files = raw.get("files") if isinstance(raw, dict) else {}
        return files if isinstance(files, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[kb-batch-import] registry 不可读，按空处理: %s", exc)
        return {}


def _save_registry(store: CardStore, files: Dict[str, Any]) -> None:
    p = _registry_path(store)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps({"schema_version": 1, "files": files}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _office_text(ext: str, path: str, data: bytes) -> str:
    if ext == ".pdf":
        from agent.pdf_tools import read_pdf_text
        res = read_pdf_text(path)
        if not res.get("ok"):
            raise BatchImportError(str(res.get("error") or "PDF 文本抽取失败"))
        return str(res.get("text") or "")
    if ext == ".docx":
        from agent.office.docx_text import extract
        res = extract(path)
        if not res.get("ok"):
            raise BatchImportError(str(res.get("error") or "docx 抽取失败"))
        return str(res.get("text") or "")
    if ext == ".pptx":
        from agent.office.pptx_text import extract
        res = extract(path)
        if not res.get("ok"):
            raise BatchImportError(str(res.get("error") or "pptx 抽取失败"))
        return str(res.get("text") or "")
    if ext == ".xlsx":
        from agent.office.xlsx_text import extract
        res = extract(path)
        if not res.get("ok"):
            raise BatchImportError(str(res.get("error") or "xlsx 抽取失败"))
        parts: List[str] = []
        for sheet in res.get("sheets") or []:
            parts.append("## " + str(sheet.get("name") or "Sheet"))
            for row in sheet.get("rows") or []:
                parts.append("\t".join(str(c) for c in row))
        return "\n".join(parts)
    raise BatchImportError("不支持的文档扩展名: " + ext)


def _extract_document_text(filename: str, ext: str, data: bytes) -> Tuple[str, Dict[str, Any]]:
    """返回 (text, meta)。Office/PDF 落临时文件后复用既有抽取器，用完即删。"""
    if ext in (".md", ".markdown", ".txt", ".json", ".csv"):
        return _decode_text(data), {"kind": "text"}
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix="kbimport-", suffix=ext)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        text = _office_text(ext, tmp, data)
        return text, {"kind": ext.lstrip(".")}
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)


def _title_of(filename: str, ext: str, text: str) -> str:
    stem = filename[:-len(ext)] if filename.lower().endswith(ext) else filename
    stem = stem.strip() or filename
    if ext in (".md", ".markdown"):
        m = _HEADING_RE.search(text or "")
        if m and m.group(1).strip():
            stem = m.group(1).strip()
    return stem[:200]


def _insight_of(text: str, filename: str) -> str:
    for line in (text or "").splitlines():
        if line.strip().startswith("#"):
            continue  # 标题行（常是标题本身就跳）——洞见取首行正文更有信息量
        s = re.sub(r"[#>*`_~\[\]]+", " ", line).strip()
        s = re.sub(r"\s+", " ", s)
        if s:
            return s[:120] + ("…" if len(s) > 120 else "")
    return "从文件 %s 批量导入" % filename


def _safe_asset_name(sha: str, filename: str, ext: str) -> str:
    stem = filename[:-len(ext)] if filename.lower().endswith(ext) else filename
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.") or "image"
    return (sha[:12] + "-" + safe[:60] + ext)


def _unique_slug(store: CardStore, title: str, sha: str) -> Tuple[str, bool]:
    base = slugify(title) or ("doc-" + sha[:8])
    candidate = base
    n = 1
    while store.get(candidate) is not None:
        n += 1
        candidate = "%s-%d" % (base, n)
    return candidate, candidate != slugify(title)


def import_files(
    store: CardStore,
    files: Sequence[Tuple[str, bytes]],
    *,
    topic: str = "general",
    card_type: str = "concepts",
    tags: Optional[List[str]] = None,
    source: str = "",
    dry_run: bool = False,
    max_files: int = MAX_FILES,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
) -> Dict[str, Any]:
    """批量导入文件 → 知识卡片（+ 图像素材）。参数非法抛 BatchImportError；单文件失败进 failed。"""
    topic = (topic or "general").strip().lower()
    if topic not in TOPICS:
        raise BatchImportError("非法 topic: %r（允许: %s）" % (topic, ", ".join(TOPICS)))
    card_type = (card_type or "concepts").strip()
    if card_type not in VALID_TYPES:
        raise BatchImportError("非法 type: %r（允许: %s）" % (card_type, ", ".join(sorted(VALID_TYPES))))
    files = list(files or [])
    if not files:
        raise BatchImportError("缺少 files（至少一个文件）")
    if len(files) > max_files:
        raise BatchImportError("单次最多导入 %d 个文件（收到 %d）" % (max_files, len(files)))
    total = sum(len(d or b"") for _, d in files)
    if total > max_total_bytes:
        raise BatchImportError("单次总大小超限（%d > %d 字节）" % (total, max_total_bytes))
    tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
    batch_id = uuid.uuid4().hex[:12]
    results: List[Dict[str, Any]] = []
    imported = skipped = failed = 0
    already = _load_registry(store)
    new_entries: Dict[str, Any] = {}
    today = date.today().isoformat()
    for raw_name, data in files:
        filename = _basename(raw_name)
        stem, ext = os.path.splitext(filename)
        ext = ext.lower()
        entry: Dict[str, Any] = {"filename": filename, "kind": "image" if ext in ALLOWED_IMAGE_EXTS else "document", "topic": topic}
        try:
            if ext not in ALLOWED_EXTS:
                raise BatchImportError("不支持的扩展名: %r（允许: %s）" % (ext, ", ".join(sorted(ALLOWED_EXTS))))
            data = data or b""
            if not data:
                raise BatchImportError("文件为空")
            if len(data) > max_file_bytes:
                raise BatchImportError("单文件超限（%d > %d 字节）" % (len(data), max_file_bytes))
            sha = _sha256(data)
            key = sha + ":" + card_type + ":" + topic
            if key in already or key in new_entries:
                old = already.get(key) or new_entries.get(key) or {}
                entry.update({"status": "skipped", "reason": "duplicate", "slug": old.get("slug")})
                skipped += 1
                results.append(entry)
                continue
            meta: Dict[str, Any] = {}
            asset_name = None
            if ext in ALLOWED_IMAGE_EXTS:
                asset_name = _safe_asset_name(sha, filename, ext)
                title = (stem or filename)[:200]
                text_for_card = "![%s](assets/%s)" % (title, asset_name)
                insight = "图像素材 %s（已存 assets/%s；未做 OCR/视觉摘要）" % (filename, asset_name)
                meta = {"kind": "image", "asset": asset_name, "ocr": "not_configured", "vision_summary": None}
                entry["asset"] = asset_name
            else:
                text, xmeta = _extract_document_text(filename, ext, data)
                text = (text or "").strip()
                if not text:
                    raise BatchImportError("未抽取到文本（空文档或扫描件不可读）")
                truncated = len(text) > MAX_TEXT_CHARS
                if truncated:
                    text = text[:MAX_TEXT_CHARS]
                title = _title_of(filename, ext, text)
                text_for_card = text
                insight = _insight_of(text, filename)
                meta = {"kind": xmeta.get("kind") or ext.lstrip("."), "extracted_chars": len(text), "truncated": truncated}
            slug, disambiguated = _unique_slug(store, title, sha)
            entry.update({"status": "would_import" if dry_run else "imported", "slug": slug, "title": title,
                          "chars": len(text_for_card), "disambiguated": disambiguated})
            if dry_run:
                imported += 1
                results.append(entry)
                continue
            card = Card(
                title=title, slug=slug, status="current", type=card_type,
                source=(source.strip() or ("batch_import:" + filename)),
                date=today, tags=tag_list, topic=topic, insight=insight,
                content=text_for_card,
                metadata={"import_batch": batch_id, "original_filename": filename, "sha256": sha,
                          "bytes": len(data), "imported_at": _now(), **meta},
                explicit_slug=disambiguated,
            )
            store.create(card)
            if asset_name:
                adir = _assets_dir(store)
                adir.mkdir(parents=True, exist_ok=True)
                apath = adir / asset_name
                if not apath.exists():
                    apath.write_bytes(data)
            new_entries[key] = {"filename": filename, "sha256": sha, "slug": slug,
                                "topic": topic, "type": card_type, "kind": entry["kind"],
                                "asset": asset_name, "batch_id": batch_id, "imported_at": _now()}
            imported += 1
        except Exception as exc:  # noqa: BLE001 单文件失败不影响其它文件
            entry.update({"status": "failed", "reason": str(exc)[:300]})
            failed += 1
        results.append(entry)
    if not dry_run and new_entries:
        with _REG_LOCK:
            merged = _load_registry(store)
            merged.update(new_entries)
            _save_registry(store, merged)
    return {"batch_id": None if dry_run else batch_id, "dry_run": bool(dry_run),
            "imported": imported, "skipped": skipped, "failed": failed, "results": results}
