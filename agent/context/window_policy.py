# -*- coding: utf-8 -*-
"""窗口策略：阈值减法推导 + 多信号决策（纯函数，无 IO、无模型调用）。

依据 docs/context_engineering/02_phase2_设计.md §6–§8：
- 阈值不用拍百分比，用 W − O − C − S 减法倒推；
- 换会话看「连续性是否变质」（污染度/任务边界/密度不划算），不看剩余 token；
- 多信号：token / 轮次 / 工具调用 / 任务边界 / 污染度；并支持「推迟压缩」。

【边界】本模块只做判定，不执行压缩/换会话；执行体是 MemoryManager / 压缩器 / session_handoff。
【开关】CP_CONTEXT_POLICY = off(默认) | shadow(只记录) | on(按策略触发)。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

POLICY_ENV = "CP_CONTEXT_POLICY"
TURN_TRIGGER_ENV = "CP_CONTEXT_TURN_TRIGGER"
TOOLCALL_TRIGGER_ENV = "CP_CONTEXT_TOOLCALL_TRIGGER"
TASK_BOUNDARY_MIN_RATIO_ENV = "CP_CONTEXT_TASK_BOUNDARY_MIN_RATIO"
#: 【2027-01-02 成本口径】"污染"信号（连续工具失败）单独触发换会话最低窗口占比。
#: 低占用时换会话要重建 system+tools+交接种子的前缀缓存（命中价约为未命中价 1/50），
#: 收益为负 ⇒ 默认要求窗口占用 ≥ 0.50（约等于 64K 窗口的 l1 52%）才换会话，
#: 交回压缩/继续。0 = 恢复旧行为（污染即换）。
POLLUTION_MIN_RATIO_ENV = "CP_CONTEXT_POLLUTION_MIN_RATIO"

DEFAULT_TURN_TRIGGER = 30
DEFAULT_TOOLCALL_TRIGGER = 60
DEFAULT_TASK_BOUNDARY_MIN_RATIO = 0.30
DEFAULT_POLLUTION_MIN_RATIO = 0.50
HARD_RESERVE_TOKENS = 1024

_TRUE = ("1", "true", "yes", "on", "enable", "enabled")
_FALSE = ("0", "false", "no", "off", "disable", "disabled")


def policy_mode() -> str:
    """当前策略模式：off（默认）/ shadow / on。拼错一律 off（绝不悄悄改行为）。"""
    raw = str(os.environ.get(POLICY_ENV, "") or "").strip().lower()
    if raw in _TRUE:
        return "on"
    if raw == "shadow":
        return "shadow"
    return "off"


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, "") or default).strip())
    except (TypeError, ValueError):
        return int(default)


def turn_trigger() -> int:
    return max(1, _env_int(TURN_TRIGGER_ENV, DEFAULT_TURN_TRIGGER))


def toolcall_trigger() -> int:
    return max(1, _env_int(TOOLCALL_TRIGGER_ENV, DEFAULT_TOOLCALL_TRIGGER))


def task_boundary_min_ratio() -> float:
    """任务边界单独换会话所需的最低窗口占用比例（默认 0.30；0 = 恢复旧行为）。

    小上下文里的任务边界换会话收益很低：要付一次交接和会话切换，却几乎不获得
    新窗口空间。低于该比例时任务边界信号不触发换会话，而是让位给压缩/轮次
    信号后在这一轮结束、下一轮被清掉（与任务边界的一次性语义一致）。
    其他换会话原因（usage>=l3 / pollution / 摘要密度）不受此门槛限制。
    """
    raw = str(os.environ.get(TASK_BOUNDARY_MIN_RATIO_ENV, "") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_TASK_BOUNDARY_MIN_RATIO
    except (TypeError, ValueError):
        value = DEFAULT_TASK_BOUNDARY_MIN_RATIO
    return min(1.0, max(0.0, value))


def pollution_min_ratio() -> float:
    """污染信号单独换会话所需的最低窗口占比（默认 0.50；0 = 旧行为污染即换）。"""
    raw = str(os.environ.get(POLLUTION_MIN_RATIO_ENV, "") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_POLLUTION_MIN_RATIO
    except (TypeError, ValueError):
        value = DEFAULT_POLLUTION_MIN_RATIO
    return min(1.0, max(0.0, value))


def effective_output_reserve(window_tokens: Any, configured_max_output: Any = 0) -> int:
    """输出预留 O_eff：配置优先，但必须 ≤ min(16384, floor(W/4))。

    【为什么按窗口收敛】云枢默认 per_message_recv_limit=16384；assistant 线窗口只有 16384，
    若直接把 16K 当输出预留，历史预算会被压到 MIN(1024)，实际就是用不了。
    """
    try:
        w = int(window_tokens or 0)
    except (TypeError, ValueError):
        w = 0
    if w <= 0:
        return 0
    cap = max(1024, min(16384, w // 4))
    try:
        cfg = int(configured_max_output or 0)
    except (TypeError, ValueError):
        cfg = 0
    if cfg <= 0:
        cfg = cap
    return max(0, min(cfg, cap))


def derive_policy(window_tokens: Any, max_output_tokens: Any = 16384) -> Dict[str, Any]:
    """按减法倒推四级触发线。

        O = effective_output_reserve(W, configured_max_output)
        C = clamp(round(W*0.15), 4096, 20000)   # 一次压缩往返预算
        S = clamp(round(W*0.08), 2048, 8192)    # 安全垫
        L1 = W − O − C − S   轻压缩（裁工具输出/折叠）
        L2 = W − O − S       重压缩（读旧写新，覆写状态卡+摘要）
        L3 = W − O           换会话（Rollover Handoff）
        hard = W − 1024      硬截断兜底
    极小窗口下各级保持严格递增（l1 ≤ l2 ≤ l3 ≤ hard ≤ W）。
    """
    try:
        w = int(window_tokens or 0)
    except (TypeError, ValueError):
        w = 0
    out: Dict[str, Any] = {
        "valid": False, "window": w, "output_reserve": 0, "compress_budget": 0,
        "safety": 0, "l1": 0, "l2": 0, "l3": 0, "hard": 0,
    }
    if w <= 0:
        return out
    o = effective_output_reserve(w, max_output_tokens)
    c = max(4096, min(20000, int(round(w * 0.15))))
    s = max(2048, min(8192, int(round(w * 0.08))))
    l1 = w - o - c - s
    l2 = w - o - s
    l3 = w - o
    if l1 <= 0:
        l1 = max(1, w // 2)
    l2 = max(l1 + 1, l2) if l2 <= l1 else l2
    l3 = max(l2 + 1, l3) if l3 <= l2 else l3
    hard = max(l3 + 1, w - HARD_RESERVE_TOKENS)
    l1 = min(w, l1)
    l2 = min(w, max(l2, l1))
    l3 = min(w, max(l3, l2))
    hard = min(w, max(hard, l3)) if w > l3 else w
    out.update({
        "valid": True, "output_reserve": o, "compress_budget": c, "safety": s,
        "l1": l1, "l2": l2, "l3": l3, "hard": hard,
    })
    return out


def decide(
    usage_tokens: Any,
    policy: Mapping[str, Any],
    *,
    turns_since: int = 0,
    tool_calls_since: int = 0,
    task_boundary: bool = False,
    pollution: bool = False,
    defer_reasons: Optional[Iterable[str]] = None,
    turn_line: Optional[int] = None,
    toolcall_line: Optional[int] = None,
    task_boundary_ratio: Optional[float] = None,
    pollution_ratio: Optional[float] = None,
) -> Dict[str, Any]:
    """多信号决策：返回 {action, reasons}。

    action ∈ none | l1_light | l2_heavy | l3_rollover | hard_backstop | defer。
    - hard / 污染达最低占比 / 达到最低上下文比例的任务边界 ⇒ 不可推迟；
    - 污染（连续工具失败）也要窗口占用 ≥ pollution_min_ratio（默认 0.50）才换会话：
      低占用时换会话会丢掉热前缀缓存（命中价约为未命中价 1/50），成本高于收益；
      不达占比时只标注 pollution_below_min_ratio，让位于压缩/继续；
    - l1/l2 遇 defer_reasons（连续调试同一报错/刚拿到检索/缓存刚命中）⇒ defer（本轮到点不处置，下一轮再看）；
    - 轮次/工具调用信号只把动作抬到 l1_light（不直接 l2/l3）。
    """
    reasons: List[str] = []
    try:
        usage = max(0, int(usage_tokens or 0))
    except (TypeError, ValueError):
        usage = 0
    if not policy or not policy.get("valid"):
        return {"action": "none", "reasons": ["no_window"]}
    l1, l2, l3, hard = (int(policy.get(k) or 0) for k in ("l1", "l2", "l3", "hard"))
    tl = int(turn_line if turn_line is not None else turn_trigger())
    cl = int(toolcall_line if toolcall_line is not None else toolcall_trigger())
    try:
        window = int(policy.get("window") or 0)
    except (TypeError, ValueError):
        window = 0
    usage_ratio = (float(usage) / window) if window > 0 else 0.0
    try:
        boundary_ratio = (task_boundary_min_ratio() if task_boundary_ratio is None
                          else float(task_boundary_ratio))
    except (TypeError, ValueError):
        boundary_ratio = DEFAULT_TASK_BOUNDARY_MIN_RATIO
    boundary_ratio = min(1.0, max(0.0, boundary_ratio))
    boundary_rollover = bool(task_boundary) and window > 0 and usage_ratio >= boundary_ratio
    try:
        p_ratio = (pollution_min_ratio() if pollution_ratio is None
                   else float(pollution_ratio))
    except (TypeError, ValueError):
        p_ratio = DEFAULT_POLLUTION_MIN_RATIO
    p_ratio = min(1.0, max(0.0, p_ratio))
    pollution_rollover = bool(pollution) and window > 0 and usage_ratio >= p_ratio
    action = "none"
    if usage >= hard:
        action = "hard_backstop"
        reasons.append("usage>=hard")
    elif usage >= l3 or pollution_rollover or boundary_rollover:
        action = "l3_rollover"
        if usage >= l3:
            reasons.append("usage>=l3")
        if pollution_rollover:
            reasons.append("pollution")
        if boundary_rollover:
            reasons.append("task_boundary")
    elif usage >= l2:
        action = "l2_heavy"
        reasons.append("usage>=l2")
    elif usage >= l1:
        action = "l1_light"
        reasons.append("usage>=l1")
    elif int(turns_since or 0) >= tl:
        action = "l1_light"
        reasons.append("turns>=%d" % tl)
    elif int(tool_calls_since or 0) >= cl:
        action = "l1_light"
        reasons.append("tool_calls>=%d" % cl)
    if pollution and not pollution_rollover:
        reasons.append("pollution_below_min_ratio")
    defer = [str(x) for x in (defer_reasons or ()) if str(x or "").strip()]
    if action in ("l1_light", "l2_heavy") and defer:
        reasons.extend("defer:" + d for d in defer)
        action = "defer"
    return {"action": action, "reasons": reasons}


def validate_tool_pairs(messages: Sequence[Mapping[str, Any]]) -> List[str]:
    """校验工具调用/结果配对边界；返回问题列表（空 = 合法）。

    协议单元 = assistant(tool_calls) 及其后**全部**对应 tool 结果。
    任何按 token 截断/摘要/交接的入口必须先过这一关，避免「只有调用没有结果」或「孤儿结果」。
    """
    issues: List[str] = []
    pending: Dict[str, int] = {}
    for idx, msg in enumerate(messages or ()):
        if not isinstance(msg, Mapping):
            continue
        role = str(msg.get("role") or "")
        if role == "assistant":
            for tc in (msg.get("tool_calls") or ()):
                if not isinstance(tc, Mapping):
                    continue
                tid = str(tc.get("id") or (tc.get("function") or {}).get("name") or "")
                if tid:
                    pending[tid] = idx
        elif role == "tool":
            tid = str(msg.get("tool_call_id") or "")
            if tid and tid in pending:
                del pending[tid]
            elif tid:
                issues.append("orphan_tool_result@%d:%s" % (idx, tid))
            else:
                issues.append("tool_result_without_id@%d" % idx)
    for tid, idx in pending.items():
        issues.append("unanswered_tool_call@%d:%s" % (idx, tid))
    return issues


def describe(window_tokens: Any, max_output_tokens: Any = 0) -> Dict[str, Any]:
    """给 /api/context/status 的只读说明（含模式与是否按策略生效）。"""
    pol = derive_policy(window_tokens, max_output_tokens)
    boundary_ratio = task_boundary_min_ratio()
    p_ratio = pollution_min_ratio()
    pol.update({"mode": policy_mode(), "turn_trigger": turn_trigger(),
                "toolcall_trigger": toolcall_trigger(),
                "task_boundary_min_ratio": boundary_ratio,
                "task_boundary_min_tokens": int(int(pol.get("window") or 0) * boundary_ratio),
                "pollution_min_ratio": p_ratio,
                "pollution_min_tokens": int(int(pol.get("window") or 0) * p_ratio)})
    return pol


__all__ = [
    "POLICY_ENV", "TURN_TRIGGER_ENV", "TOOLCALL_TRIGGER_ENV",
    "TASK_BOUNDARY_MIN_RATIO_ENV", "POLLUTION_MIN_RATIO_ENV",
    "DEFAULT_TURN_TRIGGER", "DEFAULT_TOOLCALL_TRIGGER",
    "DEFAULT_TASK_BOUNDARY_MIN_RATIO", "DEFAULT_POLLUTION_MIN_RATIO", "HARD_RESERVE_TOKENS",
    "policy_mode", "turn_trigger", "toolcall_trigger", "task_boundary_min_ratio",
    "pollution_min_ratio",
    "effective_output_reserve",
    "derive_policy", "decide", "validate_tool_pairs", "describe",
]
