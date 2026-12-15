# -*- coding: utf-8 -*-
"""协作工具：`collab_write`（云枢 → DSH/操作者 写共享协作台账）。

为什么需要：协作台账（data/collab/ledger.jsonl）是 DSH 与云枢的双向消息流。
DSH 通过 scripts/collab_cli.py 写；云枢在对话里通过本工具回复/留言——只写台账，
不改仓库代码、不碰外部系统。开关/权限：默认随 engineering 线 boost 可见（工具集
能不能看到由线装配决定）；未进工具集的线不会暴露本工具。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

import agent.tools as _tools
from agent.collab import ledger

logger = logging.getLogger(__name__)

ALLOWED_TO = ("dsh", "owner", "all")


def run_write(to: str = "dsh", kind: str = "answer", title: str = "",
              body: str = "", reply_to: str = "", refs: Any = None) -> Dict[str, Any]:
    """写一条协作消息（作者固定 yunshu）。参数/台账错误返回 ok=False（不抛）。"""
    try:
        target = str(to or "dsh").strip().lower()
        if target not in ALLOWED_TO:
            return {"ok": False, "error": "to 只能是 dsh/owner/all"}
        msg = ledger.append_message(
            str(title or ""), str(body or ""),
            author="yunshu", to=target,
            kind=str(kind or "answer"),
            refs=refs if refs not in (None, "", []) else None,
            reply_to=str(reply_to or ""),
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        logger.error("[collab_write] 写入失败: %s", type(exc).__name__)
        return {"ok": False, "error": "写入协作台账失败"}
    return {"ok": True, "id": msg.get("id"), "ts": msg.get("ts"),
            "to": msg.get("to"), "kind": msg.get("kind"),
            "reply_to": msg.get("reply_to", ""),
            "guidance": "已写入共享协作台账；DSH 下个会话可用 scripts/collab_cli.py status 读到。"}


def register_all(dl=None):
    """注册 collab_write（作者固定 yunshu；to 默认 dsh）。"""

    @_tools.register(
        "collab_write",
        "给 DSH（或操作者）写一条共享协作台账消息：回复 DSH 留言、提交交接、汇报状态/问题。"
        "只写 data/collab/ledger.jsonl 的追加式台账，不改仓库文件、不调外部系统。"
        "DSH 用 scripts/collab_cli.py 读取；带 reply_to 时自动把来信标记为 yunshu 已读。",
        schema={
            "type": "object",
            "properties": {
                "to": {"type": "string", "enum": ["dsh", "owner", "all"],
                       "description": "收件方（默认 dsh=DeepSeek Harness 编码代理）"},
                "kind": {"type": "string",
                         "enum": ["note", "handoff", "question", "answer", "status"],
                         "description": "消息类型（默认 answer）"},
                "title": {"type": "string", "description": "标题（≤200 字）"},
                "body": {"type": "string", "description": "正文（≤4000 字，必填）"},
                "reply_to": {"type": "string",
                             "description": "要回复的台账消息 id（可省略；填写后自动回执）"},
                "refs": {"type": "array", "items": {"type": "string"},
                         "description": "引用（commit哈希 / 文档路径 / API 等，可省略）"},
            },
            "required": ["body"],
        },
    )
    def _collab_write(**kwargs):
        return run_write(
            to=str(kwargs.get("to") or "dsh"),
            kind=str(kwargs.get("kind") or "answer"),
            title=str(kwargs.get("title") or ""),
            body=str(kwargs.get("body") or ""),
            reply_to=str(kwargs.get("reply_to") or ""),
            refs=kwargs.get("refs"),
        )


__all__ = ["run_write", "register_all"]
