# -*- coding: utf-8 -*-
"""轮内工具结果累计预算（工作台单轮工具循环，Phase 2 设计 §5 的「轮内累计预算」）。

【为什么】工作台一次对话最多 40 轮工具循环。单条工具结果已有 spill(>100KB 落盘)
+ pruner(>32K 字符头 70%/尾 30%)，但**一轮内多条结果的累计**没有预算：小窗口线
(assistant 16K / dev 32K) 连续调十几次工具就可能把 loop_messages 撑爆。

【做什么】每轮工具执行后估算「系统提示 + 工具 schema + loop_messages」的 token；
超过 `window_policy.derive_policy(...)['l1']` 时，把**较早的** tool 结果折叠成占位
文本，保留最近 `keep_recent` 条原样。只改 tool 消息的 content，不动 assistant(tool_calls)
与 tool_call_id ⇒ 工具配对结构保持合法（可用 window_policy.validate_tool_pairs 校验）。

【开关】CP_IN_TURN_TOOL_BUDGET = off(默认，逐字旧行为) | shadow(只记录判定，不改消息)
| on(折叠旧工具结果)。CP_IN_TURN_TOOL_KEEP_RECENT 默认 4。

【边界】只作用于工作台流式工具循环的 loop_messages；不持久化、不改会话历史；
编排器 /api/chat 的 3 轮工具循环与子代理不在此模块范围。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

MODE_ENV = "CP_IN_TURN_TOOL_BUDGET"
KEEP_RECENT_ENV = "CP_IN_TURN_TOOL_KEEP_RECENT"
DEFAULT_KEEP_RECENT = 4
PLACEHOLDER_PREFIX = "[轮内已折叠]"

_TRUE = ("1", "true", "yes", "on", "enable", "enabled")


def mode() -> str:
    """当前模式：off（默认）/ shadow / on。拼错一律 off（绝不悄悄改行为）。"""
    raw = str(os.environ.get(MODE_ENV, "") or "").strip().lower()
    if raw in _TRUE:
        return "on"
    if raw == "shadow":
        return "shadow"
    return "off"


def keep_recent() -> int:
    """保留最近 N 条工具结果原样（0–20，默认 4）。"""
    try:
        n = int(str(os.environ.get(KEEP_RECENT_ENV, "") or DEFAULT_KEEP_RECENT).strip())
    except (TypeError, ValueError):
        n = DEFAULT_KEEP_RECENT
    return max(0, min(20, n))


def _message_text(message: Any) -> str:
    """取一条消息会被模型读到的文本（正文/推理/工具调用参数）。"""
    if not isinstance(message, Mapping):
        return str(message or "")
    parts: List[str] = []
    for key in ("content", "reasoning_content"):
        value = message.get(key)
        if isinstance(value, str):
            if value:
                parts.append(value)
        elif value:
            parts.append(json.dumps(value, ensure_ascii=False, default=str))
    tool_calls = message.get("tool_calls")
    if tool_calls:
        parts.append(json.dumps(tool_calls, ensure_ascii=False, default=str))
    return "\n".join(parts)


def estimate_tokens(text: str) -> int:
    """字符数 ÷ 3（与 agent.context.assembler.estimate_tokens 同口径，CJK 偏保守）。"""
    if not text:
        return 0
    return max(1, len(text) // 3)


def estimate_messages_tokens(messages: Sequence[Any]) -> int:
    return sum(estimate_tokens(_message_text(m)) for m in (messages or ()))


def estimate_request_tokens(messages: Sequence[Any], base_tokens: Any = 0) -> int:
    """估算一次请求的 token：固定开销（系统提示 + 工具 schema）+ loop_messages。"""
    try:
        base = max(0, int(base_tokens or 0))
    except (TypeError, ValueError):
        base = 0
    return base + estimate_messages_tokens(messages)


def threshold_for(window_tokens: Any, max_output_tokens: Any = 16384) -> int:
    """折叠**目标**线 = window_policy 的 L1（静态推导，与上下文策略同一套减法阈值）。"""
    try:
        from agent.context.window_policy import derive_policy
        policy = derive_policy(window_tokens, max_output_tokens)
        return int(policy.get("l1") or 0) if policy.get("valid") else 0
    except Exception:  # noqa: BLE001 策略不可用 ⇒ 不启用（保持旧行为）
        return 0


def trigger_threshold_for(window_tokens: Any, max_output_tokens: Any = 16384) -> int:
    """折叠**触发**线 = window_policy 的 L2（2026-12-21，cache-friendly，对齐 DSH 修剪器）。

    【为什么不再到 L1 就折】折叠会把较早 tool 结果原地改写为占位文本 ⇒ 从第一个被改写的
    token 起前缀缓存全部失效（DSH 的 tool-result-pruner 同样承认这一点，所以它只在压缩
    **压力**触发时修剪，而不是每次轻压力都改）。云枢旧实现每轮都按 L1 触发、且"折到刚回
    L1 内"，一个长工具轮里会连续多次改写前缀 → 实测缓存命中从 ~99% 掉到 ~35%。
    现在：到 L2（重压缩压力线）才触发，一次折到 L1 以下（留出 L2−L1 的缓存稳定余量）。
    """
    try:
        from agent.context.window_policy import derive_policy
        policy = derive_policy(window_tokens, max_output_tokens)
        return int(policy.get("l2") or 0) if policy.get("valid") else 0
    except Exception:  # noqa: BLE001 策略不可用 ⇒ 不启用
        return 0


def placeholder_for(original_chars: int) -> str:
    return ("%s 较早的工具结果已按轮内预算折叠（原 %d 字符）；需要时请重新调用该工具。"
            % (PLACEHOLDER_PREFIX, int(original_chars or 0)))


def fold_tool_results(
    messages: Sequence[Any],
    *,
    base_tokens: Any = 0,
    threshold_tokens: Any = 0,
    keep_recent_n: Optional[int] = None,
    mode: str = "on",
    trigger_tokens: Optional[Any] = None,
) -> Tuple[List[Any], Dict[str, Any]]:
    """超触发线时把较早的 tool 结果折叠为占位（纯函数，不修改入参）。

    Args:
        messages: loop_messages（assistant(tool_calls) + tool 结果等）。
        base_tokens: 固定开销估算（系统提示 + 工具 schema）。
        threshold_tokens: 折叠**目标**线（L1）；折到估算 ≤ 此值即停。<=0 视为不启用。
        keep_recent_n: 保留最近 N 条工具结果；缺省读 env / 默认 4。
        mode: on = 返回折叠后的列表；shadow = 返回原列表但 info 给出投影。
        trigger_tokens: 折叠**触发**线（L2）；缺省等于 threshold_tokens（旧行为）。
            估算 ≤ 触发线时原样返回，即使已高于目标线。

    Returns:
        (新列表, info)。info 字段：mode / threshold_tokens / keep_recent /
        estimated_before / estimated_after / folded / would_fold / kept_raw_tools。
    """
    src = list(messages or ())
    info: Dict[str, Any] = {
        "mode": mode,
        "threshold_tokens": 0,
        "trigger_tokens": 0,
        "keep_recent": DEFAULT_KEEP_RECENT,
        "estimated_before": estimate_request_tokens(src, base_tokens),
        "estimated_after": estimate_request_tokens(src, base_tokens),
        "folded": 0,
        "would_fold": 0,
        "kept_raw_tools": 0,
    }
    try:
        threshold = int(threshold_tokens or 0)
    except (TypeError, ValueError):
        threshold = 0
    info["threshold_tokens"] = threshold
    try:
        trigger = int(trigger_tokens) if trigger_tokens is not None else threshold
    except (TypeError, ValueError):
        trigger = threshold
    info["trigger_tokens"] = trigger
    try:
        k = int(keep_recent_n) if keep_recent_n is not None else keep_recent()
    except (TypeError, ValueError):
        k = DEFAULT_KEEP_RECENT
    k = max(0, min(20, k))
    info["keep_recent"] = k
    tool_indexes = [i for i, m in enumerate(src)
                    if isinstance(m, Mapping) and m.get("role") == "tool"]
    info["kept_raw_tools"] = len(tool_indexes[-k:]) if k else 0
    if threshold <= 0 or mode == "off":
        return src, info
    before = info["estimated_before"]
    if before <= trigger:
        return src, info
    # 候选：除最近 k 条之外的所有 tool 消息，从最早开始折叠，直到回到阈值内。
    candidates = tool_indexes[:-k] if k else tool_indexes
    projected = before
    folded_copy = list(src)
    folded_ids: List[str] = []
    for idx in candidates:
        if projected <= threshold:
            break
        msg = folded_copy[idx]
        if not isinstance(msg, Mapping):
            continue
        content = msg.get("content")
        if not isinstance(content, str):
            content = str(content or "")
        if not content or content.startswith(PLACEHOLDER_PREFIX):
            continue
        new_content = placeholder_for(len(content))
        old_tokens = estimate_tokens(content)
        new_tokens = estimate_tokens(new_content)
        if new_tokens >= old_tokens:
            continue
        new_msg = dict(msg)
        new_msg["content"] = new_content
        folded_copy[idx] = new_msg
        projected = max(0, projected - (old_tokens - new_tokens))
        folded_ids.append(str(msg.get("tool_call_id") or ""))
        info["would_fold"] += 1
    if mode == "shadow":
        info["estimated_after"] = projected
        return src, info
    info["folded"] = int(info["would_fold"])
    info["estimated_after"] = projected
    info["folded_tool_call_ids"] = folded_ids
    return folded_copy, info


def describe(window_tokens: Any, max_output_tokens: Any = 16384) -> Dict[str, Any]:
    """只读说明（/api/context/status 等可选用）。"""
    return {
        "mode": mode(),
        "keep_recent": keep_recent(),
        "threshold_l1": threshold_for(window_tokens, max_output_tokens),
        "trigger_l2": trigger_threshold_for(window_tokens, max_output_tokens),
    }


__all__ = [
    "MODE_ENV", "KEEP_RECENT_ENV", "DEFAULT_KEEP_RECENT", "PLACEHOLDER_PREFIX",
    "mode", "keep_recent", "estimate_tokens", "estimate_messages_tokens",
    "estimate_request_tokens", "threshold_for", "placeholder_for",
    "fold_tool_results", "describe",
]
