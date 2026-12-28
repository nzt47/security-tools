"""分档提示词（2026-12-28）—— 强模型精简档 / 快速模型脚手架档。

【为什么】精简后的提示词是为强模型调优的；快速/小模型可能需要更多脚手架。
禁止一套精简提示词通吃所有档位（任务书 4.6）。

分档口径：
  - planning（规划档/深度模型）：只用五块基线（最小充分），不加脚手架；
  - fast（快速档/待命模型/未知模型）：在稳定块末尾追加显式执行脚手架。

【默认关闭】CP_PROMPT_TIER_ROUTING=on/1/true 才启用；默认关闭时编排器不调用本模块，
现有提示词逐字不变（可回滚）。
"""
from __future__ import annotations

import os
from typing import Optional

from agent.system_prompt_manager import append_to_stable_block

TIER_PLANNING = "planning"
TIER_FAST = "fast"
TIERS = (TIER_FAST, TIER_PLANNING)
ENV_FLAG = "CP_PROMPT_TIER_ROUTING"

#: 模型名提示词：小/快模型优先判定（gpt-4o-mini 同时含 gpt-4 与 mini，须先判 fast）
_FAST_HINTS = ("flash", "mini", "haiku", "small", "lite", "turbo", "3.5", "tiny")
_STRONG_HINTS = ("pro", "reasoner", "gpt-4", "gpt-5", "claude-3", "claude-4",
                 "opus", "sonnet", "qwen-max", "deepseek-v4-pro", "o1", "o3")

#: 快速档脚手架（显式步骤，约 100 tokens；不含 tools 守卫宣传标记）
DEFAULT_FAST_SCAFFOLD = (
    "## 快速档执行脚手架\n"
    "- 先明确目标与验收标准；多步任务先列步骤，按依赖推进并逐步验证。\n"
    "- 需要实时信息或读写/执行时，直接调用本轮可用工具，不要只描述打算做什么。\n"
    "- 回复前自查：结论、依据/来源、验证结果、未验证项是否齐全。"
)

DEFAULT_PLANNING_SCAFFOLD = ""

_TRUTHY = ("1", "true", "yes", "on", "enable", "enabled")


def routing_enabled() -> bool:
    """分档提示词路由开关（默认关；CP_PROMPT_TIER_ROUTING=on/1/true 开）。"""
    raw = str(os.environ.get(ENV_FLAG, "") or "").strip().lower()
    return raw in _TRUTHY


def resolve_prompt_tier(model: Optional[str]) -> str:
    """按模型名解析提示词档位（未知 → fast，更保守：给脚手架）。"""
    name = str(model or "").strip().lower()
    if not name:
        return TIER_FAST
    if any(h in name for h in _FAST_HINTS):
        return TIER_FAST
    if any(h in name for h in _STRONG_HINTS):
        return TIER_PLANNING
    return TIER_FAST


def render_tier_scaffold(tier: str, config: Optional[dict] = None) -> str:
    """返回某档要追加的脚手架文本（缺省：planning 空 / fast 默认脚手架）。"""
    tiers = (config or {}).get("tiers") if isinstance(config, dict) else None
    if isinstance(tiers, dict):
        if tier == TIER_FAST:
            val = tiers.get("fast_scaffold")
            if isinstance(val, str):
                return val
        elif tier == TIER_PLANNING:
            val = tiers.get("planning_scaffold")
            if isinstance(val, str):
                return val
    return DEFAULT_FAST_SCAFFOLD if tier == TIER_FAST else DEFAULT_PLANNING_SCAFFOLD


def apply_tier_to_prompt(system_prompt: str, tier: str, config: Optional[dict] = None) -> str:
    """把分档脚手架插入稳定块末尾（易变尾簇入口之前）。"""
    scaffold = render_tier_scaffold(tier, config)
    if not scaffold or not str(scaffold).strip():
        return system_prompt
    return append_to_stable_block(system_prompt, scaffold.strip())


def apply_tier_for_model(system_prompt: str, model: Optional[str],
                         config: Optional[dict] = None) -> str:
    """按模型名解析档位并应用（编排器调用入口）。"""
    return apply_tier_to_prompt(system_prompt, resolve_prompt_tier(model), config)


__all__ = [
    "TIER_PLANNING", "TIER_FAST", "TIERS", "ENV_FLAG", "DEFAULT_FAST_SCAFFOLD",
    "DEFAULT_PLANNING_SCAFFOLD", "routing_enabled", "resolve_prompt_tier",
    "render_tier_scaffold", "apply_tier_to_prompt", "apply_tier_for_model",
]