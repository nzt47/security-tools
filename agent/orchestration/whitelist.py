"""E4-1 脚本编排的工具白名单（fail-closed）

【2026-12-30 Owner 授权 · 对标 DSH run_code 放宽】
  v1（旧口径，回滚时用）：白名单 = 主线装配集 ∩ 静态只读清单(16) ∩ allow_tools ∩ 已注册；
                          写/网络工具一律出局。
  v2（当前默认，`CP_ORCH_ALLOW_NON_READ` 默认 1）：
    白名单 = （主智能体主线装配集 `assemble_for_line` ∪ allow_tools）∩ 模型可见工具；
    再按 YAML 元数据逐把过滤（任一不满足即出局，fail-closed）：
      ① NEVER_ALLOWED / 治理家族：编排自身（嵌套=0）、terminal、fan_out/delegate
         （子代理派生仍只走 spawn + allow_spawn，保持单一开关）、run_program /
         skill_script_run / skill_node_run（执行面，与 shell 同口径不进脚本）、
         schedule_* / ext_* 与 generate_tool / scan_mcp / connect_mcp / disconnect_mcp
         （YAML plane 不全是 govern，故按名字再兜一层）；
      ② 已登记 YAML 且 plane != govern；
      ③ effect ∈ {read, write, execute}（extend 属治理扩展，永不放行）；
      ④ effective_confirm_level ∈ {L0, L1, L2}
         （L3 定义即「默认禁止、仅显式预授权」，脚本内没有逐次审批面 ⇒ 永不进白名单；L2 的 needs_approval 是逐次确认，靠 run-scope 放行）。
    写/网络（L1/L2）工具进脚本后由 E4-1b 的 run-scope（整 run 一次性授权）放行：
    外层 run_orchestration_script 的那次人工审批（人看到 script / allow_tools）即授权本次 run；
    每次嵌套调用仍完整经过 `agent.tools.call()`（注入防御/入站只读闸门/黑名单/限流/审计）。

【为什么用主智能体主线装配而不是子代理装配】
  子代理装配 `resolve_subagent_assembly` 带 2026-12-26 的只读调查边界，会把写/网络工具全滤掉；
  脚本编排是**主智能体**的批量执行手，应与「主智能体在该主线上看得见哪些工具」对齐。
  显式 line 不存在/已停用 ⇒ line_unavailable（不回退全量）；未装线/无激活主线 ⇒ 回退 v1 的
  只读默认集（同样按 ④ 过滤）。

【回滚】设置中心 `CP_ORCH_ALLOW_NON_READ=0/false/no/off` ⇒ 逐字回到 v1 口径。
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Iterable, Mapping, Sequence, Tuple

logger = logging.getLogger(__name__)

#: E4 静态只读允许清单（v1 口径；v2 下仍保证这些只读工具在主线装配集内可用）
STATIC_ALLOWED: Tuple[str, ...] = (
    # 文件系统读
    "read_file", "list_directory", "get_file_info", "search_files", "diff_files",
    "read_spill",
    # 代码检索/结构化读
    "grep", "json_query", "data_format_detect", "sqlite_query",
    # Office / PDF 纯库读取（E3-2）
    "docx_read", "xlsx_read", "pptx_read",
    "read_pdf", "get_pdf_info", "read_pdf_tables",
)

#: 永远不进白名单的工具（即使静态清单/主线装配集/allow_tools 里出现）
NEVER_ALLOWED: Tuple[str, ...] = (
    "run_orchestration_script",  # 嵌套=0：脚本里不能再编排
    "terminal",                  # PTY 会绕过命令沙箱
    "fan_out", "delegate",       # 子代理派生只走 spawn + allow_spawn（保持单一开关）
    "run_program", "skill_script_run", "skill_node_run",  # 程序/脚本执行面，与 shell 同口径
)

#: 治理家族（YAML plane 不全是 govern，按名字再兜一层；设计稿 §3「永远拒绝」）
_GOVERNANCE_NAMES: Tuple[str, ...] = (
    "generate_tool", "scan_mcp", "connect_mcp", "disconnect_mcp",
)
_GOVERNANCE_PREFIXES: Tuple[str, ...] = ("schedule_", "ext_")

#: 脚本内允许的最高确认级（L3 永不进：脚本内没有逐次审批面）
_ALLOWED_LEVELS: Tuple[str, ...] = ("L0", "L1", "L2")
#: 脚本内允许的 effect（extend 属治理扩展，永不进）
_ALLOWED_EFFECTS: Tuple[str, ...] = ("read", "write", "execute")

#: 回滚开关（A 级，默认 1 = v2 放宽口径；0 ⇒ v1 只读静态清单）
_ALLOW_NON_READ_ENV = "CP_ORCH_ALLOW_NON_READ"
_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})


def _non_read_allowed() -> bool:
    """是否启用 v2 放宽口径（默认开；CP_ORCH_ALLOW_NON_READ=0/false/no/off 回滚到 v1）"""
    try:
        raw = os.environ.get(_ALLOW_NON_READ_ENV)
    except Exception:  # noqa: BLE001 读不到 ⇒ 默认口径（与缺省一致：开）
        return True
    if raw is None or not str(raw).strip():
        return True
    return str(raw).strip().lower() not in _DISABLED_VALUES


def _excluded(name: str) -> str:
    """固定排除判定；返回原因码，空串 = 不在排除清单"""
    if name in NEVER_ALLOWED:
        return "never_allowed"
    if name in _GOVERNANCE_NAMES or name.startswith(_GOVERNANCE_PREFIXES):
        return "governance_family"
    return ""


def _available_tool_names() -> Tuple[str, ...]:
    """宿主**真实注册**的工具名（v1 回滚口径；注册表为空 ⇒ 空集 fail-closed）"""
    try:
        from agent import tools as _tools
        names = []
        for item in _tools.list_tools():
            if isinstance(item, Mapping):
                name = str(item.get("name") or "").strip()
                if name and name not in names:
                    names.append(name)
        return tuple(names)
    except Exception as exc:  # noqa: BLE001 注册表读不到 ⇒ 空集（fail-closed）
        logger.warning("[orchestration] 读取工具注册表失败（白名单按空集）: %s",
                       type(exc).__name__)
        return ()


def _visible_tool_names() -> Tuple[str, ...]:
    """模型可见（可被 LLM 调用）的已注册工具名（`get_tool_defs` 口径）

    get_tool_defs 已排除 internal / 声明不可调用 / 声明停用的工具 ⇒ 脚本与模型看到的
    工具面同源；allow_tools 只能在这个集合里选（内部工具/停用工具不能被脚本私开）。
    """
    try:
        from agent import tools as _tools
        names = []
        for item in _tools.get_tool_defs() or ():
            if not isinstance(item, Mapping):
                continue
            fn = item.get("function") if isinstance(item.get("function"), Mapping) else {}
            name = str(fn.get("name") or item.get("name") or "").strip()
            if name and name not in names:
                names.append(name)
        return tuple(names)
    except Exception as exc:  # noqa: BLE001 可见集读不到 ⇒ 空集（fail-closed）
        logger.warning("[orchestration] 读取模型可见工具失败（白名单按空集）: %s",
                       type(exc).__name__)
        return ()


def _normalize(raw: Iterable[Any]) -> Tuple[str, ...]:
    out = []
    for item in raw or ():
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return tuple(out)


def _filter_names(names: Iterable[str], meta: Mapping[str, Any],
                  *, widened: bool) -> Tuple[list, Dict[str, str]]:
    """按 YAML 元数据逐把过滤；返回 (保留名列表, {被剔除名: 原因码})"""
    tools = []
    dropped: Dict[str, str] = {}
    for name in names:
        if widened:
            reason = _excluded(name)
            if reason:
                dropped[name] = reason
                continue
        elif name in NEVER_ALLOWED:
            dropped[name] = "never_allowed"
            continue
        item = meta.get(name)
        if item is None:
            dropped[name] = "no_meta"
            continue
        plane = str(getattr(item, "plane", "") or "").strip().lower()
        effect = str(getattr(item, "effect", "") or "").strip().lower()
        level = str(getattr(item, "effective_confirm_level", "") or "").strip().upper()
        if plane == "govern":
            dropped[name] = "govern_plane"
            continue
        if widened:
            if effect not in _ALLOWED_EFFECTS:
                dropped[name] = "effect_not_allowed"
                continue
            if level not in _ALLOWED_LEVELS:
                dropped[name] = "level_not_allowed"
                continue
        elif effect != "read":
            dropped[name] = "not_read"
            continue
        tools.append(name)
    return tools, dropped


def _resolve_v1(line: str, allow_tools: Sequence[str], meta: Mapping[str, Any],
                available: Sequence[str]) -> Dict[str, Any]:
    """v1 旧口径（回滚路径）：子代理只读装配集 ∩ 静态只读清单 ∩ allow_tools ∩ 已注册"""
    from agent.lines import get_line_registry
    from agent.subagent.assembly import LineUnavailable, resolve_subagent_assembly

    registry = get_line_registry()
    try:
        assembly = resolve_subagent_assembly(line, registry, meta, available)
    except LineUnavailable as exc:
        return {"ok": False, "code": "line_unavailable", "line": line,
                "error": getattr(exc, "message", "") or "主线不可用"}
    except Exception as exc:  # noqa: BLE001 装配失败同样 fail-closed（不回退全量）
        logger.warning("[orchestration] 主线装配失败（白名单按不可用处理）: %s",
                       type(exc).__name__)
        return {"ok": False, "code": "line_unavailable", "line": line,
                "error": "主线装配失败"}
    line_tools = set(assembly.tools)
    static = set(STATIC_ALLOWED)
    extra = set(_normalize(allow_tools))
    base = ((line_tools & static) | (extra & static)) & set(available)
    tools, dropped = _filter_names(sorted(base), meta, widened=False)
    return {"ok": True, "tools": tuple(tools), "line": str(assembly.line_id or ""),
            "mode": str(assembly.mode or ""), "note": str(assembly.note or ""),
            "dropped": dropped}


def _resolve_v2(line: str, allow_tools: Sequence[str], meta: Mapping[str, Any],
                visible: Sequence[str]) -> Dict[str, Any]:
    """v2 放宽口径（2026-12-30 Owner 授权）：主智能体主线装配集 ∪ allow_tools，再逐把过滤"""
    from agent.lines import assemble_for_line, resolve_line_id

    raw_line = str(line or "").strip()
    try:
        lid = str(resolve_line_id(raw_line or None) or "")
    except Exception:  # noqa: BLE001 解析不到激活主线 ⇒ 按未装线处理
        lid = raw_line
    result = None
    if lid:
        try:
            result = assemble_for_line(list(visible), line_id=lid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orchestration] 主线装配失败（按不可用处理）: %s",
                           type(exc).__name__)
            result = None
        if result is None and raw_line:
            return {"ok": False, "code": "line_unavailable", "line": raw_line,
                    "error": "主线不存在或已停用"}
    if result is not None:
        line_tools = set(result.tools)
        resolved_line = str(result.line_id or lid)
        mode = "line"
        note = "主线装配集（主智能体可见）"
    else:
        # 未装线（无显式/会话/全局激活主线）⇒ v1 的只读默认集（不回退全量）
        from agent.lines import get_line_registry
        from agent.subagent.assembly import resolve_subagent_assembly

        try:
            assembly = resolve_subagent_assembly("", get_line_registry(), meta,
                                                 list(visible))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orchestration] 默认只读集装配失败: %s",
                           type(exc).__name__)
            return {"ok": False, "code": "line_unavailable", "line": "",
                    "error": "主线装配失败"}
        line_tools = set(assembly.tools)
        resolved_line = ""
        mode = str(assembly.mode or "default-readonly")
        note = str(assembly.note or "")

    extra = set(_normalize(allow_tools))
    visible_set = set(visible)
    base = (line_tools | extra) & visible_set
    tools, dropped = _filter_names(sorted(base), meta, widened=True)
    # 额外请求但不可见的工具：记入 dropped（诊断可见；不回退到注册表全量）
    for name in sorted(extra - visible_set):
        dropped.setdefault(name, "not_visible")
    return {"ok": True, "tools": tuple(tools), "line": resolved_line,
            "mode": mode, "note": note, "dropped": dropped}


def resolve(line: str = "", allow_tools: Sequence[str] = ()) -> Dict[str, Any]:
    """算出本次 run 的白名单

    Args:
        line: 主线 id（空串 = 读会话绑定/全局激活指针；都没有则用只读默认集）
        allow_tools: 调用方显式勾选的工具名（v2 下可显式加入写/网络等，仍受过滤约束）

    Returns:
        {"ok": True, "tools": (...), "line": str, "mode": str, "note": str,
         "dropped": {name: reason}}
        或 {"ok": False, "code": "line_unavailable", "line": str, "error": str}
    """
    from agent.lines import load_tool_meta

    meta = load_tool_meta()
    if _non_read_allowed():
        return _resolve_v2(str(line or ""), allow_tools, meta, _visible_tool_names())
    return _resolve_v1(str(line or ""), allow_tools, meta, _available_tool_names())


__all__ = ["NEVER_ALLOWED", "STATIC_ALLOWED", "resolve"]
