# plugins/collab.py
"""DSH ↔ 云枢 协作插件（2026-12-15）：共享台账 + git/CI 共同认知的只读/写接口。

路由：
  GET  /api/collab/messages?side=&limit=&unread=   读台账（可按侧过滤）
  POST /api/collab/messages                        追加一条消息（require_token）
  POST /api/collab/messages/<id>/ack               标记已读（require_token）
  GET  /api/collab/status                          git + CI + 未读计数（只读）

【模块级副作用】仅 Blueprint / 常量 / 函数定义（loader reload 安全）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from flask import Blueprint, jsonify, request

from agent.collab import context_block, git_activity, ledger
from agent.server_auth import require_token
from .plugin_api import Plugin, register_plugin

logger = logging.getLogger(__name__)

bp = Blueprint("collab", __name__)


def _audit(event: str, subject: str, payload: Dict[str, Any]) -> None:
    try:
        from agent.audit.facade import audit
        audit.record(event, actor="plugins.collab", subject=subject,
                     payload=payload, source="agent")
    except Exception:  # noqa: BLE001 审计失败不影响主流程
        pass


def _int_arg(name: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(request.args.get(name, default) or default)
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


@bp.route("/api/collab/messages", methods=["GET"])
def collab_messages():
    side = (request.args.get("side") or "").strip().lower() or None
    if side and side not in ledger.AUTHORS:
        return jsonify({"ok": False, "error": "side 非法（dsh/yunshu/owner）"}), 400
    limit = _int_arg("limit", 50, 1, 500)
    if (request.args.get("unread") or "").strip().lower() in ("1", "true", "yes", "on"):
        if not side:
            return jsonify({"ok": False, "error": "unread=1 需要 side"}), 400
        rows = ledger.unread_for(side)
    else:
        rows = ledger.read_messages(side=side, limit=limit)
    return jsonify({"ok": True, "messages": rows, "count": len(rows),
                    "path": str(ledger.ledger_path())})


@bp.route("/api/collab/messages", methods=["POST"])
@require_token
def collab_post():
    body = request.get_json(silent=True) or {}
    try:
        msg = ledger.append_message(
            str(body.get("title") or ""),
            str(body.get("body") or ""),
            author=str(body.get("author") or "yunshu"),
            to=str(body.get("to") or "dsh"),
            kind=str(body.get("kind") or "note"),
            refs=body.get("refs"),
            reply_to=str(body.get("reply_to") or ""),
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        logger.warning("[collab] 写入失败: %s", type(exc).__name__)
        return jsonify({"ok": False, "error": "写入协作台账失败"}), 500
    _audit("collab.message", str(msg.get("id") or ""),
           {"author": msg.get("author"), "to": msg.get("to"), "kind": msg.get("kind")})
    return jsonify({"ok": True, "message": msg})


@bp.route("/api/collab/messages/<mid>/ack", methods=["POST"])
@require_token
def collab_ack(mid: str):
    body = request.get_json(silent=True) or {}
    side = str(body.get("side") or "").strip().lower()
    if not side:
        return jsonify({"ok": False, "error": "缺少 side（dsh/yunshu/owner）"}), 400
    try:
        added = ledger.ack_messages(side, [mid], by=str(body.get("by") or "api"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    _audit("collab.ack", mid, {"side": side, "added": added})
    return jsonify({"ok": True, "id": mid, "side": side, "added": added})


@bp.route("/api/collab/status", methods=["GET"])
def collab_status():
    side = (request.args.get("side") or "yunshu").strip().lower()
    if side not in ledger.AUTHORS:
        return jsonify({"ok": False, "error": "side 非法（dsh/yunshu/owner）"}), 400
    snap = git_activity.snapshot()
    try:
        unread = ledger.unread_for(side)
        recent = ledger.read_messages(side=side, limit=5)
    except Exception:  # noqa: BLE001
        unread, recent = [], []
    return jsonify({"ok": True, "side": side, "git_ci": snap,
                    "git_text": git_activity.render_text(snap),
                    "unread": len(unread), "recent": recent,
                    "prompt_block": context_block.build_prompt_block(side=side)})


PLUGIN = register_plugin(Plugin(
    name="collab",
    version="1.0.0",
    description="DSH ↔ 云枢 协作：共享台账 + git/CI 共同认知（2026-12-15）",
    blueprint=bp,
))
