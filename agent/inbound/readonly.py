
"""入站只读闸门（2026-12-12 inbound-message-channel）。

【为什么单独一层】外部 IM 进来的消息只能"问"，不能"做"。但编排链路本身不知道
消息从哪来 —— 用 ContextVar 把「本轮是入站只读」挂在**当前执行线程**上
（与会话主线 `agent/lines/integration.py` 同一手法），在两处生效：

  ① 编排器算工具白名单时（`_get_enabled_tools_whitelist()` 之后）：
     模型**看不到**写工具/审批工具，不会去试；
  ② `agent.tools.call()` 这个**唯一执行汇聚点**：即使模型硬编一个写工具名，
     也执行不了。

两处都要：① 只是"看不见"，② 才是"做不了"。只做 ① 会被提示词/历史消息绕过，
只做 ② 会让模型反复撞墙（浪费回合）。

【判定用 effect，不用手写名单】工具的后果等级来自 `resolve_tool_effect`
（read/write/execute/extend，台账 `agent.lines.models.load_tool_meta`）。
**未知效果一律拒**（fail-closed）—— 手写"只读名单"会在新增工具时静默放行。
"""
from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

#: 当前线程是否处于「入站只读」上下文。默认 False ⇒ 所有既有调用方行为不变。
_READONLY_ACTIVE: ContextVar[bool] = ContextVar("inbound_read_only", default=False)

#: 即使 effect=read 也不给入站用的工具：
#:   · ask_user_question —— 会挂起等"人"回答，入站没有交互通道，会把回合卡死；
#:   · present —— 把文件登记成交付物（本质是写，只是被归到 read）。
READ_ONLY_DENY = frozenset({"ask_user_question", "present"})

#: 拒绝回执里的固定文案（不带工具参数，避免把用户输入回显进对话）
DENIED_MESSAGE = "入站只读会话不允许执行写操作或审批（该工具已被拒绝）。"


def set_read_only(active: bool = True):
    """进入/退出只读上下文，返回 token（调用方必须在 finally 里 reset）。"""
    return _READONLY_ACTIVE.set(bool(active))


def reset_read_only(token) -> None:
    """复位只读上下文；token 不匹配时记日志但不抛（不能因为复位失败炸回合）。"""
    try:
        _READONLY_ACTIVE.reset(token)
    except (ValueError, RuntimeError, LookupError) as exc:  # noqa: BLE001
        logger.warning("[inbound] 只读上下文复位失败: %s", exc)


def is_read_only() -> bool:
    return bool(_READONLY_ACTIVE.get())


def tool_effect(name: str) -> str:
    """工具后果等级；取不到返回空串（= 未知）。"""
    try:
        from agent.response_workflows import resolve_tool_effect
        return str(resolve_tool_effect(name) or "")
    except Exception:  # noqa: BLE001 台账不可用 ⇒ 未知 ⇒ 下面按"不允许"处理
        return ""


def is_allowed_tool(name: str) -> bool:
    """该工具能否在入站只读会话里用（effect=read 且不在显式禁止集）。"""
    if not name:
        return False
    if str(name) in READ_ONLY_DENY:
        return False
    return tool_effect(str(name)) == "read"


def read_only_tools() -> List[str]:
    """当前注册表里所有「入站可用」的工具名（排序稳定，便于断言/展示）。"""
    try:
        from agent.tools import list_tools
        names = [str(t.get("name") or "") for t in (list_tools() or []) if isinstance(t, dict)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[inbound] 读取工具清单失败（按空集处理）: %s", exc)
        return []
    return sorted(n for n in names if is_allowed_tool(n))


def filter_whitelist(whitelist: Optional[Sequence[str]]) -> Optional[List[str]]:
    """非只读上下文 ⇒ 原样返回（含 None，语义不变）；只读 ⇒ 只留只读工具。

    入参 None 在旧口径里表示「无禁用 ⇒ 全部工具」，这里必须展开成全量再过滤，
    否则 None 会被当成"没有限制"直接放到模型面前。
    """
    if not is_read_only():
        return list(whitelist) if whitelist is not None else None
    # 给了具体白名单 ⇒ 逐个按 effect 判（不依赖"注册表是否已装配"，也不用再读全量清单）
    if whitelist is not None:
        return [n for n in whitelist if is_allowed_tool(str(n))]
    return read_only_tools()


def guard_call(name: str) -> Optional[Dict[str, Any]]:
    """执行前闸门：只读上下文下拒绝非只读工具；返回 None 表示放行。"""
    if not is_read_only():
        return None
    if is_allowed_tool(name):
        return None
    logger.warning("[inbound] 只读会话拒绝工具调用: %s", name)
    return {
        "ok": False,
        "error": DENIED_MESSAGE,
        "error_code": "INBOUND_READ_ONLY",
        "blocked": True,
    }


__all__ = [
    "DENIED_MESSAGE",
    "READ_ONLY_DENY",
    "filter_whitelist",
    "guard_call",
    "is_allowed_tool",
    "is_read_only",
    "read_only_tools",
    "reset_read_only",
    "set_read_only",
    "tool_effect",
]
