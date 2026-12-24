# -*- coding: utf-8 -*-
"""跨会话消息（DSH `session_send_message` 等价，P2，2026-12-25）

把一条消息投进**另一个会话的收件箱**（复用 B3 的 agent/session_inbox.py）：
- 不新建会话、不改目标会话历史；会话空闲后由 drainer 用工作台回合入口跑一轮；
- 默认停用（YAML enabled:false），操作者显式打开后才进模型可见集；
- 仅主会话可调用（session_bind 取不到 ⇒ no_session，fail-closed）；
- 防无限流转：收件箱回合带 hop（drainer 用 ContextVar 传），最多 4 跳；
- 速率限制：同一发送会话 20 条/60 秒（内存滑窗；重启清零）；
- 审计：action=session.message_send（payload 只含目标/跳数/长度/inbox_id，不含正文）。

边界（如实）：目标会话不存在拒绝；不支持发送给自己；云枢没有「已归档」会话语义所以无法像 DSH 那样按归档拒绝；
投递是异步的（返回 queued 回执，不承诺模型已回复）。
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Deque, Dict

from agent import tools as _tools

logger = logging.getLogger(__name__)

TOOL_NAMES = ("session_send_message",)
MAX_MESSAGE_LEN = 4000
MAX_HOPS = 4
RATE_LIMIT = 20
RATE_WINDOW_SEC = 60.0
_rate_lock = threading.Lock()
_send_times: Dict[str, Deque[float]] = {}


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "code": code, "error": message}
    out.update(extra)
    return out


def _sender() -> str:
    try:
        from agent.context import session_bind
        return str(session_bind.current() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _target_exists(session_id: str) -> bool:
    try:
        from app_server import _session_mgr
        return bool(_session_mgr.get_session(session_id))
    except Exception:  # noqa: BLE001 宿主不可用 ⇒ 交给调用方按 not found/unavailable 处理
        return False


def _rate_ok(sender: str) -> bool:
    now = time.time()
    with _rate_lock:
        q = _send_times.setdefault(sender, deque())
        while q and now - q[0] > RATE_WINDOW_SEC:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return False
        q.append(now)
        return True


def _audit(sender: str, target: str, payload: Dict[str, Any]) -> None:
    try:
        from agent.audit.facade import audit as _audit_fn
        _audit_fn.record("session.message_send", actor=sender, subject="session:" + target,
                         payload=payload, status="ok")
    except Exception:  # noqa: BLE001 审计失败不影响投递
        pass


@_tools.register(
    "session_send_message",
    "把一条消息投进另一个会话的收件箱（跨会话通信）：target_session_id（必填，目标会话 id）、message（必填，≤4000 字）。"
    "默认停用（YAML enabled=false）；只投本机会话收件箱、不新建会话、不外发；目标会话空闲后由 drainer 执行一轮；"
    "最多 4 跳防循环，同一发送会话 20 条/60 秒限速；仅主会话可调用。Send a message to another session's inbox (local only).",
    schema={
        "type": "object",
        "properties": {
            "target_session_id": {"type": "string", "description": "目标会话 id（必填；必须已存在）"},
            "message": {"type": "string", "description": "要投递给目标会话的消息（必填，≤4000 字符）"},
        },
        "required": ["target_session_id", "message"],
    },
)
def session_send_message(target_session_id: str = "", message: str = "", **_: Any) -> Dict[str, Any]:
    sender = _sender()
    if not sender:
        return _err("no_session", "拿不到当前会话（仅会话内可发送跨会话消息）")
    target = str(target_session_id or "").strip()
    if not target:
        return _err("invalid_target", "target_session_id 不能为空")
    msg = str(message or "").strip()
    if not msg:
        return _err("invalid_message", "message 不能为空")
    if len(msg) > MAX_MESSAGE_LEN:
        return _err("message_too_long", "message 超过 %d 字符上限" % MAX_MESSAGE_LEN)
    if target == sender:
        return _err("self_target", "不能给自己发跨会话消息")
    from agent import session_inbox
    if not session_inbox.valid_session_id(target):
        return _err("invalid_target", "target_session_id 不是合法会话 id")
    if not _target_exists(target):
        return _err("session_not_found", "目标会话不存在", target_session_id=target)
    hop = session_inbox.current_hop() + 1
    if hop > MAX_HOPS:
        return _err("hop_limit", "跨会话消息超过 %d 跳上限（防无限流转）" % MAX_HOPS)
    if not _rate_ok(sender):
        return _err("rate_limited", "发送过快（同一会话 %d 条/%.0f 秒）" % (RATE_LIMIT, RATE_WINDOW_SEC))
    try:
        item = session_inbox.enqueue(target, {
            "prompt": msg,
            "mode": "auto",
            "raw_perm": "",
            "timeout_sec": 900,
            "task_id": "session_message:" + sender,
            "task_name": "跨会话消息",
            "hop": hop,
            "sender_session_id": sender,
        })
    except Exception as exc:  # noqa: BLE001
        return _err("enqueue_failed", "投递失败（详见服务日志）", detail=type(exc).__name__)
    _audit(sender, target, {"target_session_id": target, "from_session_id": sender,
                             "hop": hop, "message_len": len(msg), "inbox_id": item.get("id", "")})
    return {"ok": True, "queued": True, "target_session_id": target,
            "from_session_id": sender, "inbox_id": item.get("id", ""),
            "hop": hop, "pending": session_inbox.count(target)}


def register_all(dl: Any = None) -> None:  # noqa: ARG001
    for name in TOOL_NAMES:
        if name not in _tools._registry:
            logger.error("[session_message_tools] 工具 %s 未在注册表（导入期注册失败？）", name)
    logger.info("[session_message_tools] 工具 %s 已就绪（默认停用：YAML enabled=false）", ", ".join(TOOL_NAMES))
