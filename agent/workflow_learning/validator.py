# -*- coding: utf-8 -*-
"""IR 校验器（Phase 2，2026-12-26）：编译器候选 IR 的静态校验（无 LLM、无 I/O 副作用）。

校验项：模型 schema / 步骤 id 唯一 / 工具在能力白名单内 / side_effect 与工具真实 effect 一致 /
write·execute·extend 步必须声明 expect（可校验后置条件）/ 参数模板与 condition 的引用闭包
（$input、$prev_output、$param.*、$step.<n|id>.output、$bb.<step>.<key>）。
返回 {ok, errors:[{code, step_id, message}], workflow_id, step_count}；任意失败 fail-closed。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_REF_RE = re.compile(r"\$\{([^}]+)\}|\$([a-zA-Z_][a-zA-Z0-9_.]*)")
_SIDE_EFFECTS = ("read", "write", "execute", "extend")
_STEP_REF_RE = re.compile(r"^step\.(\d+|[A-Za-z0-9_-]+)\.output$")
_BB_REF_RE = re.compile(r"^bb\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_]+$")


def _iter_refs(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        for m in _REF_RE.finditer(value):
            yield (m.group(1) or m.group(2)).strip()
    elif isinstance(value, dict):
        for v in value.values():
            yield from _iter_refs(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _iter_refs(v)


def _load_known_tools() -> Optional[set]:
    try:
        from agent.lines.models import load_tool_meta
        return set(load_tool_meta().keys())
    except Exception:  # noqa: BLE001
        return None


def _resolve_effect(tool_name: str, explicit: Optional[Dict[str, str]]) -> Optional[str]:
    if explicit and tool_name in explicit:
        return str(explicit[tool_name] or "").strip().lower() or None
    try:
        from agent.response_workflows import resolve_tool_effect
        val = str(resolve_tool_effect(tool_name) or "").strip().lower()
        return val or None
    except Exception:  # noqa: BLE001
        return None


def _err(code: str, message: str, step_id: str = "") -> Dict[str, str]:
    return {"code": code, "step_id": step_id, "message": message}


def _check_refs(refs: Iterable[str], *, idx: int, defined: List[str],
                errors: List[Dict[str, str]], step_id: str) -> None:
    for ref in refs:
        if not ref:
            continue
        if ref in ("input", "prev_output"):
            continue
        if ref.startswith("param."):
            if len(ref) <= len("param."):
                errors.append(_err("UNRESOLVED_REF", f"参数引用缺少键名: ${ref}", step_id))
            continue
        m = _STEP_REF_RE.match(ref)
        if m:
            token = m.group(1)
            ok = (token.isdigit() and int(token) < idx) or (token in defined)
            if not ok:
                errors.append(_err("UNRESOLVED_REF", f"引用了尚未定义的步骤: ${ref}", step_id))
            continue
        m = _BB_REF_RE.match(ref)
        if m:
            if m.group(1) not in defined:
                errors.append(_err("UNRESOLVED_REF", f"引用了尚未定义的步骤: ${ref}", step_id))
            continue
        errors.append(_err("UNKNOWN_REF", f"未知引用: ${ref}", step_id))


def validate_workflow_spec(raw: Any, *, known_tools: Optional[Iterable[str]] = None,
                           tool_effects: Optional[Dict[str, str]] = None,
                           max_steps: int = 30) -> Dict[str, Any]:
    """校验候选 IR（dict 或 LearnedWorkflow）。返回结构化结果；不抛异常。"""
    errors: List[Dict[str, str]] = []
    wf = None
    try:
        from .models import LearnedWorkflow
        if isinstance(raw, LearnedWorkflow):
            wf = raw
        else:
            wf = LearnedWorkflow(**raw)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [_err("SCHEMA_INVALID", str(exc)[:400])],
                "workflow_id": "", "step_count": 0}

    steps = list(wf.steps or [])
    if not steps:
        errors.append(_err("EMPTY_STEPS", "工作流没有步骤"))
    if len(steps) > max_steps:
        errors.append(_err("TOO_MANY_STEPS", f"步骤数 {len(steps)} 超过上限 {max_steps}"))

    tools = set(known_tools) if known_tools is not None else _load_known_tools()
    if tools is None:
        errors.append(_err("CAPABILITY_SOURCE_UNAVAILABLE", "能力清单不可用，无法校验工具白名单"))

    seen: List[str] = []
    prior_ids: List[str] = []
    for idx, step in enumerate(steps):
        sid = str(step.step_id or "")
        if sid in seen:
            errors.append(_err("DUPLICATE_STEP_ID", f"步骤 id 重复: {sid}", sid))
        elif sid:
            seen.append(sid)
        need_llm = bool(getattr(step, "need_llm", False))
        if need_llm:
            if not (step.prompt_template or step.description):
                errors.append(_err("LLM_STEP_NO_PROMPT", "need_llm 步骤必须提供 prompt_template 或 description", sid))
        else:
            tool = str(step.tool_name or "").strip()
            if not tool:
                errors.append(_err("MISSING_TOOL", "步骤缺少 tool_name（非 LLM 步骤）", sid))
            elif tools is not None and tool not in tools:
                errors.append(_err("TOOL_NOT_ALLOWED", f"工具不在能力白名单内: {tool}", sid))
            effect = _resolve_effect(tool, tool_effects) if tool else None
            declared = getattr(step, "side_effect", None)
            if declared and effect and declared != effect:
                errors.append(_err("SIDE_EFFECT_MISMATCH",
                                   f"声明 side_effect={declared} 与工具真实 effect={effect} 不一致", sid))
            effective = declared or effect
            if effective is None:
                errors.append(_err("UNKNOWN_EFFECT", f"无法判定工具 {tool} 的副作用等级", sid))
            elif effective in ("write", "execute", "extend") and not step.expect:
                errors.append(_err("MISSING_EXPECT",
                                   f"{effective} 步骤必须声明 expect（可校验后置条件）", sid))
        refs = list(_iter_refs(getattr(step, "params_template", None) or {}))
        if need_llm:
            refs += list(_iter_refs(getattr(step, "prompt_template", "") or ""))
        if step.condition:
            refs += list(_iter_refs(str(step.condition)))
        _check_refs(refs, idx=idx, defined=list(prior_ids), errors=errors, step_id=sid)
        if sid:
            prior_ids.append(sid)

    return {"ok": not errors, "errors": errors,
            "workflow_id": str(getattr(wf, "id", "") or ""),
            "step_count": len(steps)}