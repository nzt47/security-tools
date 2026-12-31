# -*- coding: utf-8 -*-
"""read_image 工具（2026-12-31 QuickNote 167）：读本地图片元数据 + 尽力 OCR；也支持 image:<16hex> locator。

【如实边界】本机没有接入多模态视觉模型 ⇒ 不做语义描述/看图问答；只回尺寸/格式/字节数与
尽力 OCR（image_offload.ocr_text，OCR 不可用时 available=False，不伪装成功）。原图二进制不进上下文。
对标 DSH read_image / Claude Code Read(image) / Cherry Studio 图片理解的最小本地能力。
"""
from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Any, Dict

from agent import tools as _tools

logger = logging.getLogger(__name__)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
MAX_IMAGE_BYTES = 50 * 1024 * 1024


def read_image(path: Any = None, locator: Any = None, ocr: bool = True) -> Dict[str, Any]:
    """读取本地图片的元数据 + 尽力 OCR；locator 走 image_offload 已落盘的图片。"""
    if locator:
        try:
            from agent.context.image_offload import read_image_locator
            return read_image_locator(locator, ocr=bool(ocr))
        except Exception as e:  # noqa: BLE001
            logger.warning("[read_image] locator 读取异常: %s", type(e).__name__)
            return {"ok": False, "error": "读取图片 locator 失败（详见服务日志）"}
    raw = str(path or "").strip()
    if not raw:
        return {"ok": False, "error": "请提供 path（本地图片）或 locator（image:<16 位十六进制>）"}
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    try:
        p = p.resolve()
    except OSError:
        return {"ok": False, "error": "路径无法解析"}
    if not p.is_file():
        return {"ok": False, "error": "图片不存在: %s" % raw}
    ext = p.suffix.lower()
    if ext not in IMAGE_EXTS:
        return {"ok": False, "error": "不支持的图片扩展名: %r（允许: %s）" % (ext, ", ".join(sorted(IMAGE_EXTS)))}
    try:
        size = p.stat().st_size
    except OSError:
        return {"ok": False, "error": "读取图片元数据失败"}
    if size > MAX_IMAGE_BYTES:
        return {"ok": False, "error": "图片过大（%d > %d 字节）" % (size, MAX_IMAGE_BYTES)}
    try:
        from PIL import Image
        with Image.open(p) as im:
            width, height = im.size
            fmt, mode = im.format, im.mode
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "不是可读取的图片（详见服务日志）"}
    out: Dict[str, Any] = {
        "ok": True, "path": str(p), "bytes": size, "width": width, "height": height,
        "format": fmt, "mode": mode,
        "mime": mimetypes.guess_type(str(p))[0] or "application/octet-stream",
        "note": "只回元数据与尽力 OCR；本机未接多模态视觉模型，不做语义描述。原图二进制不进上下文。",
    }
    if ocr:
        try:
            from agent.context.image_offload import ocr_text
            out["ocr"] = ocr_text(str(p), ext)
        except Exception:  # noqa: BLE001
            out["ocr"] = {"available": False, "note": "OCR 调用失败（详见服务日志）"}
    return out


def register_all(*_args, **_kwargs) -> int:
    @_tools.register(
        "read_image",
        "读取本地图片（png/jpg/jpeg/webp/gif/bmp/tif/tiff）的元数据（尺寸/格式/字节数）并尽力 OCR；也支持已 offload 图片的 locator（image:<16 位十六进制>）。不做视觉语义描述（本机未接多模态模型）。Read local image metadata and best-effort OCR text",
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "本地图片路径（绝对或相对服务当前目录）"},
                "locator": {"type": "string", "description": "已 offload 图片的 locator，形如 image:<16 位十六进制>"},
                "ocr": {"type": "boolean", "description": "是否尝试 OCR（默认 true；不可用时如实回 available=false）"},
            },
        },
    )
    def _read_image(**kwargs: Any) -> Dict[str, Any]:
        try:
            return read_image(kwargs.get("path"), kwargs.get("locator"), bool(kwargs.get("ocr", True)))
        except Exception as e:  # noqa: BLE001
            logger.warning("[read_image] 异常: %s", type(e).__name__)
            return {"ok": False, "error": "读取图片失败（详见服务日志）"}

    return 1


__all__ = ["read_image", "register_all", "IMAGE_EXTS"]
