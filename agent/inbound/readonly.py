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

【2026-12-21 架构环修复】只读状态与判定（ContextVar / guard_call / is_allowed_tool /
tool_effect 等）已下沉到叶子契约 `agent/inbound/readonly_guard.py`（**不 import agent.tools**）；
本模块 re-export 全部公开符号，并保留需要工具清单的 `read_only_tools` / `filter_whitelist`。
`agent.tools.call()` 改从叶子取 `guard_call` ⇒ `agent.tools → agent.inbound.readonly →
agent.tools` 的环断开（`dependency_graph` 会把函数内 import 也记边，挪进函数体无效，只能依赖倒置）。
"""
from __future__ import annotations

import logging
from typing import List, Optional, Sequence

from agent.inbound.readonly_guard import (
    DENIED_MESSAGE,
    READ_ONLY_DENY,
    guard_call,
    is_allowed_tool,
    is_read_only,
    reset_read_only,
    set_read_only,
    tool_effect,
)

logger = logging.getLogger(__name__)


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
