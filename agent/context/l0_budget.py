# -*- coding: utf-8 -*-
"""L0 常驻开销预算（纯计算，无 IO）。

依据 Phase 0 实测：工具 schema 占 L0 的 98%；assistant 线 5,360 tok / 16,384 = 34.2%（超 20% 线）。
预算机制复用既有 prune_tool_defs(budget_tokens=...)（受保护工具不裁、账目进 prune_plan）。

开关：CP_L0_TOOL_BUDGET=1 才真正把预算传给 schema 裁剪；默认关（先量后裁）。
"""
from __future__ import annotations

import os
from typing import Any, Dict

ENV_L0_TOOL_BUDGET = "CP_L0_TOOL_BUDGET"
TOOL_BUDGET_RATIO = 0.18
TOOL_BUDGET_MIN = 1536
TOOL_BUDGET_MAX = 20000
SHARE_WARN_RATIO = 0.20


def enabled() -> bool:
    raw = str(os.environ.get(ENV_L0_TOOL_BUDGET, "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def tool_budget_for_window(window_tokens: Any) -> int:
    """该窗口下工具 schema 的 token 预算；窗口不可得 => 0（调用方不裁）。"""
    try:
        w = int(window_tokens or 0)
    except (TypeError, ValueError):
        w = 0
    if w <= 0:
        return 0
    return max(TOOL_BUDGET_MIN, min(TOOL_BUDGET_MAX, int(round(w * TOOL_BUDGET_RATIO))))


def measure(window_tokens: Any, *, system_prompt_tokens: int = 0,
            tools_tokens: int = 0, skills_tokens: int = 0) -> Dict[str, Any]:
    """L0 组成与占比（只读测算；输入由装配方实测后传入）。"""
    try:
        w = int(window_tokens or 0)
    except (TypeError, ValueError):
        w = 0
    sp = max(0, int(system_prompt_tokens or 0))
    tools = max(0, int(tools_tokens or 0))
    skills = max(0, int(skills_tokens or 0))
    total = sp + tools + skills
    share = round(total / w, 4) if w > 0 else None
    budget = tool_budget_for_window(w)
    return {
        "window": w,
        "system_prompt": sp,
        "tools": tools,
        "skills": skills,
        "l0_total": total,
        "share": share,
        "over_warn_line": bool(share is not None and share > SHARE_WARN_RATIO),
        "tool_budget": budget,
        "tools_exceed_budget": bool(budget > 0 and tools > budget),
        "enforcement_enabled": enabled(),
    }


__all__ = [
    "ENV_L0_TOOL_BUDGET", "TOOL_BUDGET_RATIO", "TOOL_BUDGET_MIN", "TOOL_BUDGET_MAX",
    "SHARE_WARN_RATIO", "enabled", "tool_budget_for_window", "measure",
]
