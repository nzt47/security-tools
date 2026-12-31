# -*- coding: utf-8 -*-
"""Office 写出工具：docx_write / xlsx_write / pptx_write（2026-12-31 QuickNote 167 缺口补齐）

对标 DSH office、WorkBuddy、豆包工作、Cherry Studio 的文档交付能力：云枢此前只有读（docx_read/
xlsx_read/pptx_read）。实现落在 agent/office/writers.py；本模块只做工具注册与入参转发。
风险：写文件（act/execute）；YAML 声明 risk=high、permission_level=restricted、sandbox_allowed=false。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from agent import tools as _tools

logger = logging.getLogger(__name__)


def register_all(*_args, **_kwargs) -> int:
    @_tools.register(
        "docx_write",
        "生成 .docx（Word）文档：可写标题 + 段落/小标题/项目符号/表格/分页。默认不覆盖已有文件（overwrite=true 才覆盖）。只生成本地文件，不执行宏。Create a .docx Word document from structured blocks",
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "输出文件路径（必须以 .docx 结尾；相对路径按服务当前目录）"},
                "title": {"type": "string", "description": "文档标题（可选）"},
                "blocks": {
                    "type": "array", "description": "内容块数组",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "enum": ["heading", "paragraph", "bullets", "table", "page_break"]},
                            "text": {"type": "string"},
                            "level": {"type": "integer", "description": "heading 级别 1-4"},
                            "items": {"type": "array", "items": {"type": "string"}},
                            "headers": {"type": "array", "items": {"type": "string"}},
                            "rows": {"type": "array", "items": {"type": "array"}},
                        },
                    },
                },
                "overwrite": {"type": "boolean", "description": "是否覆盖已存在文件（默认 false）"},
            },
            "required": ["path"],
        },
    )
    def _docx_write(**kwargs: Any) -> Dict[str, Any]:
        try:
            from agent.office.writers import write_docx
            return write_docx(kwargs.get("path"), kwargs.get("title") or "", kwargs.get("blocks"), bool(kwargs.get("overwrite", False)))
        except Exception as e:  # noqa: BLE001
            logger.warning("[office_write] docx_write 异常: %s", type(e).__name__)
            return {"ok": False, "error": "docx 写入失败（详见服务日志）"}

    @_tools.register(
        "xlsx_write",
        "生成 .xlsx（Excel）工作簿：多个工作表，每表可带表头与行数据（值原样写入，不计算公式）。默认不覆盖已有文件（overwrite=true 才覆盖）。Create a .xlsx workbook from sheets/headers/rows",
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "输出文件路径（必须以 .xlsx 结尾）"},
                "sheets": {
                    "type": "array", "description": "工作表数组（至少一项）",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "表名（≤31 字符）"},
                            "headers": {"type": "array", "items": {"type": "string"}},
                            "rows": {"type": "array", "items": {"type": "array"}},
                        },
                    },
                },
                "overwrite": {"type": "boolean"},
            },
            "required": ["path", "sheets"],
        },
    )
    def _xlsx_write(**kwargs: Any) -> Dict[str, Any]:
        try:
            from agent.office.writers import write_xlsx
            return write_xlsx(kwargs.get("path"), kwargs.get("sheets"), bool(kwargs.get("overwrite", False)))
        except Exception as e:  # noqa: BLE001
            logger.warning("[office_write] xlsx_write 异常: %s", type(e).__name__)
            return {"ok": False, "error": "xlsx 写入失败（详见服务日志）"}

    @_tools.register(
        "pptx_write",
        "生成 .pptx（PowerPoint）演示文稿：可选封面（标题/副标题）+ 多页（标题 + 要点列表 + 备注）。默认不覆盖已有文件（overwrite=true 才覆盖）。Create a .pptx presentation from slides/bullets",
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "输出文件路径（必须以 .pptx 结尾）"},
                "title": {"type": "string", "description": "封面标题（可选；给了就生成封面页）"},
                "subtitle": {"type": "string", "description": "封面副标题（可选）"},
                "slides": {
                    "type": "array", "description": "内容页数组",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "bullets": {"type": "array", "items": {"type": "string"}},
                            "notes": {"type": "string", "description": "演讲者备注（可选）"},
                        },
                    },
                },
                "overwrite": {"type": "boolean"},
            },
            "required": ["path", "slides"],
        },
    )
    def _pptx_write(**kwargs: Any) -> Dict[str, Any]:
        try:
            from agent.office.writers import write_pptx
            return write_pptx(kwargs.get("path"), kwargs.get("title") or "", kwargs.get("subtitle") or "", kwargs.get("slides"), bool(kwargs.get("overwrite", False)))
        except Exception as e:  # noqa: BLE001
            logger.warning("[office_write] pptx_write 异常: %s", type(e).__name__)
            return {"ok": False, "error": "pptx 写入失败（详见服务日志）"}

    return 3


__all__ = ["register_all"]
