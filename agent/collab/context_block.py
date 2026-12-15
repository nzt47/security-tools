# -*- coding: utf-8 -*-
"""把「协作台账 + git/CI」渲染成云枢提示词里的**易变块**（每轮生成，不进系统前缀）。

【为什么是易变块】台账未读数、git 状态每轮都可能变；放进稳定 system prompt 会把
整条请求的前缀缓存钉死（与工作台检索/时间上下文同一条纪律）。调用方把它拼进
_volatile_parts（工作台）或 system_prompt 的易变尾簇（编排器）。

【失败即空】任何异常返回空串；调用方不因协作块而失败。
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from . import git_activity, ledger


def _brief(text: Any, limit: int = 180) -> str:
    s = " ".join(str(text or "").split())
    if not s:
        return ""
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _msg_line(msg: Dict[str, Any]) -> str:
    ts = str(msg.get("ts") or "")
    # 只留 MM-DD HH:MM，提示块里不塞完整 ISO
    short_ts = ts[5:16].replace("T", " ") if len(ts) >= 16 else ts
    head = "[%s] %s — %s（%s，%s，id %s）" % (
        msg.get("kind") or "note", _brief(msg.get("title"), 60),
        _brief(msg.get("body"), 160), msg.get("author") or "?",
        short_ts, msg.get("id") or "?")
    return head


def build_prompt_block(
    *,
    side: str = "yunshu",
    root: Optional[os.PathLike] = None,
    max_messages: int = 3,
    max_chars: int = 1500,
    include_git: bool = True,
) -> str:
    """生成易变提示块文本；失败返回空串。"""
    try:
        side = str(side or "yunshu").strip().lower()
        lines: List[str] = ["## 与 DSH 协作（自动生成，易变）"]
        if include_git:
            try:
                text = git_activity.render_text(git_activity.snapshot(root, recent=3))
                if text:
                    lines.extend(text.splitlines())
            except Exception:  # noqa: BLE001 git/CI 读不到不影响协作块
                lines.append("git/CI：状态不可用")
        try:
            unread = ledger.unread_for(side, root=root)
            recent = ledger.read_messages(side=side, limit=max(1, int(max_messages or 3)),
                                          root=root)
        except Exception:  # noqa: BLE001 台账不可用按空处理
            unread, recent = [], []
        if recent:
            lines.append("协作台账（最近 %d 条，未读 %d）：" % (len(recent), len(unread)))
            for msg in recent:
                lines.append("- " + _msg_line(msg))
        else:
            lines.append("协作台账：暂无留言（未读 0）。")
        other = "dsh" if side == "yunshu" else "yunshu"
        lines.append("回复方式：若当前工具集有 collab_write，调用它（to=%s，可带 reply_to=<来信 id> "
                     "自动回执）；否则直接在回复里说明，由操作者转达。" % other)
        lines.append("台账文件：data/collab/ledger.jsonl · 接口 /api/collab/messages · 云端 CLI："
                     "python scripts/collab_cli.py")
        lines.append("协作方法与工作流程：docs/collab/DSH协作方法与工作流程.md（双方共享，按需读取）")
        text = "\n".join(lines)
        try:
            cap = max(400, int(max_chars or 1500))
        except (TypeError, ValueError):
            cap = 1500
        return text if len(text) <= cap else text[: cap - 1] + "…"
    except Exception:  # noqa: BLE001 失败即空
        return ""


def prompt_block_for_workbench(root: Optional[os.PathLike] = None) -> str:
    """工作台/编排器统一入口（口径一处）。"""
    return build_prompt_block(side="yunshu", root=root)


__all__ = ["build_prompt_block", "prompt_block_for_workbench"]
