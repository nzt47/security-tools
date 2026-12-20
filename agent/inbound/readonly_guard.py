"""入站只读闸门 · 叶子契约（只放**不依赖 agent.tools** 的状态与判定）

【为什么单独一层（2026-12-21 架构环修复）】
    入站只读闸门原先整个住在 `agent/inbound/readonly.py`：
      · `agent.tools.call()` 在每次工具调用时从 readonly 取 `guard_call`；
      · readonly 的 `read_only_tools()` 又要 `from agent.tools import list_tools` 取注册表；
    ⇒ `agent.tools → agent.inbound.readonly → agent.tools`，被「架构规则校验」的
    `no_circular_dependency`（high）判为违规。
    「挪进函数体 / 懒加载」对该规则**无效**（`dependency_graph` 用 `ast.walk` 把函数体
    里的 import 也记成边，见 `agent/observability/arch_rules.py` 的 S11-09 订正），
    只能依赖倒置：把**不依赖上层包的只读状态与判定**下沉到本叶子。

    拆分后：
      · `agent.tools` 只 import 本模块（叶子不 import agent.tools）；
      · `agent/inbound/readonly.py` 仍 import `agent.tools` 取全量工具清单（仅单向，不成环），
        并**原样 re-export** 本模块的全部公开符号，既有调用方/测试的导入路径不变。

【不变式】
    · 只读上下文默认 False ⇒ 所有既有调用方行为不变；
    · 未知 effect（含台账不可用）一律拒（fail-closed）；
    · logger 名沿用 `agent.inbound.readonly`，日志归口与拆分前一致。
"""
from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any, Dict, Optional

# 保持拆分前的 logger 归口（日志解析/告警按模块名聚合时不会换桶）
logger = logging.getLogger("agent.inbound.readonly")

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
    "guard_call",
    "is_allowed_tool",
    "is_read_only",
    "reset_read_only",
    "set_read_only",
    "tool_effect",
]
