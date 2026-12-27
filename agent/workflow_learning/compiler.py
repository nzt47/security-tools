# -*- coding: utf-8 -*-
"""流程编译器（Phase 2，2026-12-26）：自然语言意图 → 声明式 IR。

LLM 只在编译期参与；默认关（CP_WORKFLOW_COMPILER_ENABLED=1 才可用）；后端通过 llm_caller
注入（system_prompt, user_prompt) -> str|dict），便于测试与后续接 ModelRouter。候选 IR 必须经
validator 校验通过才返回；不可编译时返回 uncompilable 而不是编造能力。
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional

from .validator import validate_workflow_spec

SWITCH_ENV = "CP_WORKFLOW_COMPILER_ENABLED"
BUDGET_ENV = "CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT"
TOKEN_BUDGET_ENV = "CP_WORKFLOW_COMPILER_DAILY_TOKEN_LIMIT"
PROMPT_VERSION = "p2.0"
SCHEMA_VERSION = "workflow-ir-v0"
DEFAULT_DAILY_CALL_LIMIT = 100
DEFAULT_DAILY_TOKEN_LIMIT = 200000
#: 运行期预算计数（不提交；data/logs 为既有运行期目录，避免新增 data/ 顶层名）
BUDGET_FILE = Path(__file__).resolve().parents[2] / "data" / "logs" / "workflow_compiler_budget.json"

_COMPILER_SYSTEM = (
    "你是流程编译器，不是 Agent。你的唯一职责：把用户意图编译为符合 WorkflowStep(v0) 语义的"
    "声明式 JSON IR。你不执行、不猜测、不补全。只输出 JSON："
    "{status:'ok', bundle:{id,name,task_signature,workflow_type:'toolchain'|'hybrid',steps:[...]}}；"
    "能力不足时输出 {status:'uncompilable', missing_capabilities:[...]}。"
    "规则：每步必须声明 step_id 与 tool_name；工具只能用给定清单；变量只能引用"
    "$input/$prev_output/$param.<key>/$step.<n|id>.output；无需 LLM 的流程 workflow_type=toolchain；"
    "write/execute/extend 步骤必须带 expect 断言；禁止编造工具或字段。"
    "严格 JSON（双引号，不要 markdown 代码块，不要注释，不要解释）。"
    "顶层字段只能是 id、name、task_signature、workflow_type、steps（以及可选 description/trigger_patterns）。"
    "每步字段只能是 step_id、tool_name、params_template、expect、retry、side_effect、condition、description、prompt_template、need_llm。"
    "expect 必须是一个对象，键只能取：non_empty(bool)、contains(str)、not_contains(str)、equals(任意)、regex(str)、json_has_keys(list)、min_chars(int)、max_chars(int)；禁止 type/required/status 等其它键。"
    "side_effect 只能取 read/write/execute/extend；retry 形如 {\"times\":0}（0..5）。"
    "示例：{\"status\":\"ok\",\"bundle\":{\"id\":\"c-1\",\"name\":\"读取README\",\"task_signature\":\"读取|README\",\"workflow_type\":\"toolchain\",\"steps\":[{\"step_id\":\"s1\",\"tool_name\":\"read_file\",\"params_template\":{\"path\":\"README.md\"},\"side_effect\":\"read\",\"expect\":{\"non_empty\":true}}]}}"
)


def _today() -> str:
    return datetime.date.today().isoformat()


def daily_call_limit() -> int:
    """编译器日 LLM 调用上限（0=完全禁止；未配置默认 100）；非法值回落默认。"""
    raw = os.environ.get("CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT", "").strip()
    if not raw:
        return DEFAULT_DAILY_CALL_LIMIT
    try:
        return max(0, min(int(raw), 10000))
    except Exception:  # noqa: BLE001
        return DEFAULT_DAILY_CALL_LIMIT


def daily_token_limit() -> int:
    """编译器日 token 上限（0=不限制；默认 200000；非法值回落默认）。"""
    raw = os.environ.get("CP_WORKFLOW_COMPILER_DAILY_TOKEN_LIMIT", "").strip()
    if not raw:
        return DEFAULT_DAILY_TOKEN_LIMIT
    try:
        return max(0, min(int(raw), 10000000))
    except Exception:  # noqa: BLE001
        return DEFAULT_DAILY_TOKEN_LIMIT


def _write_budget(payload: Dict[str, Any]) -> None:
    try:
        path = Path(BUDGET_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        pass


def budget_status() -> Dict[str, Any]:
    limit = daily_call_limit()
    limit_tokens = daily_token_limit()
    today = _today()
    used = 0
    prompt_tokens = completion_tokens = total_tokens = 0
    try:
        data = json.loads(Path(BUDGET_FILE).read_text(encoding="utf-8"))
        if str(data.get("date") or "") == today:
            used = int(data.get("used") or 0)
            prompt_tokens = int(data.get("prompt_tokens") or 0)
            completion_tokens = int(data.get("completion_tokens") or 0)
            total_tokens = int(data.get("total_tokens") or (prompt_tokens + completion_tokens))
    except Exception:  # noqa: BLE001
        pass
    return {"date": today, "used": used, "limit": limit,
            "remaining": max(0, limit - used),
            "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
            "total_tokens": total_tokens, "limit_tokens": limit_tokens,
            "remaining_tokens": (max(0, limit_tokens - total_tokens) if limit_tokens else None)}


def _consume_call_budget() -> tuple:
    """best-effort 日计数（单进程内原子 replace；不持锁做 I/O）。"""
    status = budget_status()
    if status["used"] >= status["limit"]:
        return False, status
    if status["limit_tokens"] and status["total_tokens"] >= status["limit_tokens"]:
        return False, status
    used = status["used"] + 1
    payload = {"date": status["date"], "used": used,
               "prompt_tokens": status["prompt_tokens"],
               "completion_tokens": status["completion_tokens"],
               "total_tokens": status["total_tokens"]}
    _write_budget(payload)
    return True, {"date": status["date"], "used": used,
                  "limit": status["limit"], "remaining": max(0, status["limit"] - used),
                  "prompt_tokens": status["prompt_tokens"],
                  "completion_tokens": status["completion_tokens"],
                  "total_tokens": status["total_tokens"],
                  "limit_tokens": status["limit_tokens"],
                  "remaining_tokens": (max(0, status["limit_tokens"] - status["total_tokens"])
                                       if status["limit_tokens"] else None)}


def _record_usage(usage: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把一次默认后端调用的 usage 累加进日预算文件；无 usage 时原样返回。"""
    status = budget_status()
    if not isinstance(usage, dict):
        return status
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    if prompt <= 0 and completion <= 0 and total <= 0:
        return status
    payload = {"date": status["date"], "used": status["used"],
               "prompt_tokens": status["prompt_tokens"] + prompt,
               "completion_tokens": status["completion_tokens"] + completion,
               "total_tokens": status["total_tokens"] + total}
    _write_budget(payload)
    return budget_status()


def _extract_usage(llm: Any) -> Optional[Dict[str, int]]:
    resp = getattr(llm, "_last_chat_response", None)
    if resp is None:
        return None
    try:
        from agent.llm_monitor import LLMMonitor
        raw = LLMMonitor.extract_usage(resp)
    except Exception:  # noqa: BLE001
        raw = {}
        u = getattr(resp, "usage", None)
        if u is not None:
            p = int(getattr(u, "prompt_tokens", 0) or 0)
            c = int(getattr(u, "completion_tokens", 0) or 0)
            raw = {"available": True, "prompt_tokens": p, "completion_tokens": c,
                   "total_tokens": p + c}
    if not isinstance(raw, dict) or raw.get("available") is False:
        return None
    p = int(raw.get("prompt_tokens") or 0)
    c = int(raw.get("completion_tokens") or 0)
    t = int(raw.get("total_tokens") or (p + c))
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": t}


def _compiler_model() -> str:
    return (os.environ.get("LLM_MODEL", "").strip() or "default")


def compiler_enabled() -> bool:
    return os.environ.get(SWITCH_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _resolve_known(known_tools: Optional[Iterable[str]]) -> Optional[set]:
    if known_tools is not None:
        return set(known_tools)
    try:
        from agent.lines.models import load_tool_meta
        return set(load_tool_meta().keys())
    except Exception:  # noqa: BLE001
        return None


def _tools_brief(known_tools: Optional[Iterable[str]],
                 tool_effects: Optional[Dict[str, str]]) -> str:
    names = sorted(known_tools or [])
    if not names:
        return "（未提供工具清单）"
    descs: Dict[str, str] = {}
    meta_effects: Dict[str, str] = {}
    try:
        from agent.lines.models import load_tool_meta
        meta = load_tool_meta()
        for n in names:
            t = meta.get(n)
            if t is None:
                continue
            descs[n] = " ".join(str(getattr(t, "description", "") or "").split())[:72]
            meta_effects[n] = str(getattr(t, "effect", "") or "")
    except Exception:  # noqa: BLE001
        pass
    parts = []
    for n in names:
        eff = (tool_effects or {}).get(n) or meta_effects.get(n) or "?"
        d = descs.get(n) or ""
        parts.append(f"{n}({eff})" + (f": {d}" if d else ""))
    return "\n".join(parts)


def _strip_fences(text: str) -> str:
    t = str(text or "").strip()
    if t.startswith("```"):
        lines = t.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines)
    return t


def _default_caller() -> Optional[Callable[[str, str], Any]]:
    """按 .env 构建真实 LLM 后端（与 session_title/CoT 同口径）；构建失败返回 None。"""
    try:
        from agent.context.session_title import build_llm
        llm = build_llm(timeout=90)
    except Exception:  # noqa: BLE001
        llm = None
    if llm is None:
        return None

    def _call(system_prompt: str, user_prompt: str):
        rows = [{"role": "user", "content": user_prompt}]
        try:
            raw = llm.chat(rows, system_prompt=system_prompt, max_tokens=4000,
                           temperature=0.1,
                           extra_body={"thinking": {"type": "disabled"}})
        except TypeError:
            raw = llm.chat(rows, system_prompt=system_prompt, max_tokens=4000,
                           temperature=0.1)
        _call.last_usage = _extract_usage(llm)
        return raw

    _call.last_usage = None
    return _call


def compile_intent(intent: str, *, llm_caller: Optional[Callable[[str, str], Any]] = None,
                   params: Optional[Dict[str, Any]] = None,
                   known_tools: Optional[Iterable[str]] = None,
                   tool_effects: Optional[Dict[str, str]] = None,
                   max_attempts: int = 2,
                   use_default_backend: bool = True) -> Dict[str, Any]:
    """编译意图为 IR；返回 {ok, ir|errors, code, attempts, prompt_version}。不抛异常。"""
    if not compiler_enabled():
        return {"ok": False, "code": "COMPILER_DISABLED",
                "error": "CP_WORKFLOW_COMPILER_ENABLED 未开启（默认关）"}
    default_backend = False
    if llm_caller is None and use_default_backend:
        llm_caller = _default_caller()
        default_backend = llm_caller is not None
    if llm_caller is None:
        return {"ok": False, "code": "COMPILER_BACKEND_UNAVAILABLE",
                "error": "未注入编译后端（llm_caller）且默认后端不可用"}
    text = str(intent or "").strip()
    if not text:
        return {"ok": False, "code": "EMPTY_INTENT", "error": "意图为空"}
    tools = _resolve_known(known_tools)
    attempts = 0
    errors: list = []
    last_usage: Optional[Dict[str, int]] = None
    for attempt in range(1, max(1, int(max_attempts)) + 1):
        attempts = attempt
        user = f"【用户意图】\n{text}\n"
        if params:
            user += f"\n【参数】\n{json.dumps(params, ensure_ascii=False)[:2000]}\n"
        user += f"\n【可用工具名（名称(effect)）】\n{_tools_brief(tools, tool_effects)}\n"
        if errors:
            user += "\n【上次校验错误（机器可读）】\n" + json.dumps(errors, ensure_ascii=False)[:1500]
        if default_backend:
            ok_budget, budget = _consume_call_budget()
            if not ok_budget:
                return {"ok": False, "code": "COMPILER_BUDGET_EXCEEDED",
                        "error": "编译器日调用预算已用尽（CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT）",
                        "budget": budget, "attempts": attempts,
                        "prompt_version": PROMPT_VERSION}
        try:
            raw = llm_caller(_COMPILER_SYSTEM, user)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "code": "COMPILER_BACKEND_ERROR",
                    "error": str(exc)[:300], "attempts": attempts,
                    "prompt_version": PROMPT_VERSION}
        if default_backend:
            usage = getattr(llm_caller, "last_usage", None)
            if usage:
                _record_usage(usage)
                last_usage = usage
        try:
            obj = raw if isinstance(raw, dict) else json.loads(_strip_fences(str(raw)))
        except Exception as exc:  # noqa: BLE001
            errors = [{"code": "OUTPUT_NOT_JSON", "message": str(exc)[:200]}]
            continue
        if not isinstance(obj, dict):
            errors = [{"code": "OUTPUT_NOT_OBJECT", "message": "顶层必须是对象"}]
            continue
        if str(obj.get("status") or "").lower() == "uncompilable":
            return {"ok": False, "code": "UNCOMPILABLE",
                    "missing_capabilities": obj.get("missing_capabilities") or [],
                    "attempts": attempts, "prompt_version": PROMPT_VERSION}
        bundle = obj.get("bundle") if isinstance(obj.get("bundle"), dict) else obj
        check = validate_workflow_spec(bundle, known_tools=tools,
                                       tool_effects=tool_effects)
        if check.get("ok"):
            return {"ok": True, "ir": bundle, "attempts": attempts,
                    "prompt_version": PROMPT_VERSION,
                    "schema_version": SCHEMA_VERSION,
                    "compiler_model": _compiler_model(),
                    "usage": last_usage or {},
                    **({"budget": budget_status()} if default_backend else {}),
                    "workflow_id": check.get("workflow_id", "")}
        errors = check.get("errors") or []
    return {"ok": False, "code": "VALIDATION_FAILED", "errors": errors,
            "attempts": attempts, "prompt_version": PROMPT_VERSION}

def compile_minimal_replan(intent: str, base_ir: Dict[str, Any], failed_step: str,
                           error: str, *, llm_caller: Optional[Callable[[str, str], Any]] = None,
                           known_tools: Optional[Iterable[str]] = None,
                           tool_effects: Optional[Dict[str, str]] = None,
                           use_default_backend: bool = True) -> Dict[str, Any]:
    """L2 最小重规划（人审模式）：只围绕失败步骤给候选 IR，绝不自动发布/执行。

    返回 ok/ir 时带 requires_human_review=True；校验失败返回 VALIDATION_FAILED。
    """
    if not compiler_enabled():
        return {"ok": False, "code": "COMPILER_DISABLED",
                "error": "CP_WORKFLOW_COMPILER_ENABLED 未开启（默认关）"}
    default_backend = False
    if llm_caller is None and use_default_backend:
        llm_caller = _default_caller()
        default_backend = llm_caller is not None
    if llm_caller is None:
        return {"ok": False, "code": "COMPILER_BACKEND_UNAVAILABLE",
                "error": "未注入编译后端（llm_caller）且默认后端不可用"}
    tools = _resolve_known(known_tools)
    user = ("【原意图】\n" + str(intent or "")[:800] +
            "\n【原 IR】\n" + json.dumps(base_ir or {}, ensure_ascii=False)[:6000] +
            "\n【失败步骤】\n" + str(failed_step or "") +
            "\n【结构化错误】\n" + str(error or "")[:800] +
            "\n【可用工具】\n" + _tools_brief(tools, tool_effects) +
            "\n【要求】只做最小改动：修复失败步骤局部子图，保持其他步骤与参数引用；"
            "只输出完整 JSON IR（顶层直接是 bundle 对象，不要解释）。")
    if default_backend:
        ok_budget, budget = _consume_call_budget()
        if not ok_budget:
            return {"ok": False, "code": "COMPILER_BUDGET_EXCEEDED",
                    "error": "编译器日调用预算已用尽（调用次数或 token）",
                    "budget": budget, "prompt_version": PROMPT_VERSION}
    last_usage = None
    try:
        raw = llm_caller(_COMPILER_SYSTEM, user)
        if default_backend:
            usage = getattr(llm_caller, "last_usage", None)
            if usage:
                _record_usage(usage)
                last_usage = usage
        obj = raw if isinstance(raw, dict) else json.loads(_strip_fences(str(raw)))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": "COMPILER_BACKEND_ERROR",
                "error": str(exc)[:300], "prompt_version": PROMPT_VERSION}
    if not isinstance(obj, dict):
        return {"ok": False, "code": "OUTPUT_NOT_OBJECT", "error": "顶层必须是对象"}
    if str(obj.get("status") or "").lower() == "uncompilable":
        return {"ok": False, "code": "UNCOMPILABLE",
                "missing_capabilities": obj.get("missing_capabilities") or [],
                "prompt_version": PROMPT_VERSION}
    bundle = obj.get("bundle") if isinstance(obj.get("bundle"), dict) else obj
    check = validate_workflow_spec(bundle, known_tools=tools, tool_effects=tool_effects)
    if check.get("ok"):
        return {"ok": True, "ir": bundle, "requires_human_review": True,
                "prompt_version": PROMPT_VERSION,
                "schema_version": SCHEMA_VERSION,
                "compiler_model": _compiler_model(),
                "usage": last_usage or {},
                **({"budget": budget_status()} if default_backend else {}),
                "workflow_id": check.get("workflow_id", "")}
    return {"ok": False, "code": "VALIDATION_FAILED",
            "errors": check.get("errors") or [], "prompt_version": PROMPT_VERSION}