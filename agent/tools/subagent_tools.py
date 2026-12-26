"""子代理委派工具 — 把既有「八要素委派契约」暴露为模型可调用的工具

【任务定位】
    云枢的委派能力早已存在（``agent/subagent/delegation.py`` 的八要素契约 +
    ``agent/subagent/executor.py`` 的真执行器 + ``SubagentLifecycleManager.delegate``），
    但模型侧**没有任何工具可以发起一次真实委派**——既有的
    ``SubagentManager.execute`` 走的是占位骨架 ``container.execute()``（不调 LLM、
    不做委派协议），REST 路由只管分身的增删查。本模块只做**接线 + 适配**：

        模型填八要素 → 契约校验 → 复用既有生命周期管理器 → 真执行器 → 结果映射

    委派层本身（``agent/subagent/**``）**一行未改**。

【不易（三条硬约束）】
    1. **八要素全部必填、缺任一即拒、且不补齐**（§3.9「80% 的委派失败源于上下文包
       写得太含糊」）。校验先于一切副作用：不合格时**不**构造上下文、**不**取管理器、
       **不**碰执行器，直接返回 ``E_DELEGATION_INCOMPLETE`` 并点名缺哪几项（带①②…序号）。
       ``delegation.element_problems`` 是唯一判定入口，本模块不复制校验逻辑。
    2. **复用既有生命周期管理器**（``dl._subagent_mgr``，定义于
       ``agent/orchestrator/lifecycle_manager.py`` 的 ``_initialize_core_systems``）。
       **绝不 new 第二个实例**——分身登记表（``SubagentLifecycleManager._subagents``）
       是实例内状态，第二实例会让 create/destroy/gc/count 各看一半，导致状态分裂。
    3. **默认授予调查边界工具子集**（见 ``_DEFAULT_SUBAGENT_TOOLS``）：只读工具 +
       ``write_file``（仅隔离调查目录） + ``run_sandbox``（纯计算）；共享项目写入/Shell/git 不授。
       不传该参数会让裁剪集为空，而 ``DelegationExecutor`` 一旦发现子代理声称调用了
       裁剪集外的工具就判**整次委派失败**（``E_TOOL_NOT_AUTHORIZED``）⇒ 本工具退化为
       "只能纯推理"。默认只给只读与隔离调查代码例外（共享项目写/执行命令仍会让本次委派失败——
       委派默认不改动共享宿主）。
       需要放宽/收紧用 ``CP_SUBAGENT_DEFAULT_TOOLS``（逗号分隔；空串=不授任何工具）。

【变易】
    schema 必须是**静态字面量**：``scripts/migrate_tools_to_yaml.py`` 用 AST
    ``literal_eval`` 抽取 name/description/schema（不执行工具代码），动态拼装的
    schema 会被抽成空壳，令 ``data/tool_definitions/delegate.yaml`` 与检索索引
    （``data/tool_index.json`` 的 ``parameter_names``）缺参数信息。
    要素清单与序号以 ``delegation.EIGHT_ELEMENTS`` / ``ELEMENT_LABELS`` 为准，
    二者一致性由 ``tests/unit/test_subagent_delegate_tool.py`` 断言。

【简易】
    零第三方依赖；执行链路全部复用既有实现，本模块只做参数适配与结果映射；
    所有异常在 handler 内收口为 ``{"ok": False, "error": "委派执行异常: …"}``，
    绝不抛回工具循环。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Mapping

from agent import tools as _tools
from agent.subagent.default_tools import (  # noqa: F401
    # _DEFAULT_SUBAGENT_TOOLS / _ENV_DEFAULT_TOOLS 仅 re-export（既有调用方/测试按
    # subagent_tools.* 读取）；函数本体在本模块内使用。
    _DEFAULT_SUBAGENT_TOOLS,
    _ENV_DEFAULT_TOOLS,
    _default_subagent_tools,
)

logger = logging.getLogger(__name__)


def _audit_tree_limit(error: Any, name: str) -> None:
    """子代理树深度/并发超限拒绝的审计（best-effort；不阻断返回）。"""
    try:
        from agent.audit.facade import audit as _audit
        _audit.record(
            "subagent.tree_limit", actor="subagent",
            subject="subagent:%s" % (name or ""),
            payload={"error_code": "E_SUBAGENT_TREE_LIMIT",
                     "limit_kind": str(getattr(error, "kind", "") or ""),
                     "current": int(getattr(error, "current", 0) or 0),
                     "limit": int(getattr(error, "limit", 0) or 0)},
            status="rejected")
    except Exception:  # noqa: BLE001 审计失败不影响拒绝结果
        pass


#: 八要素键名（顺序 = §3.9 文档顺序，须与 ``delegation.EIGHT_ELEMENTS`` 一致）
_ELEMENT_NAMES = (
    "goal",               # ①目标
    "constraints",        # ②约束
    "prior_artifacts",    # ③已有成果
    "prohibitions",       # ④禁止事项
    "artifact_format",    # ⑤产物格式
    "budget_tokens",      # ⑥预算令牌
    "timeout_seconds",    # ⑦超时
    "callback_url",       # ⑧回调地址
)

#: 结果文本截断口径（对齐 ``agent/tool_calling.py::ToolCallingService._truncate_tool_content``）
_MAX_RESULT_CHARS = 3000

#: 产物条目最多回显条数（长清单不整份灌进上下文）
_MAX_ARTIFACTS = 20

#: 未配置执行通道的错误码
E_DELEGATION_NO_CHANNEL = "E_DELEGATION_NO_CHANNEL"


# ════════════════════════════════════════════════════════════
#  内部辅助（纯函数；不触达任何 Service/执行器）
# ════════════════════════════════════════════════════════════


def _collect_elements(kwargs: Mapping[str, Any]) -> Dict[str, Any]:
    """从工具入参归一化八要素

    - 字符串要素 ``.strip()``（空串/纯空白 → 未声明，与 ``is_declared`` 语义一致；
      ``callback_url`` 因此天然按「未声明」处理）；
    - 列表型与数值型**原样透传**（逐项改写会掩盖调用方原始输入，合法性交给
      ``delegation._check_str_list`` / ``_check_budget`` / ``_check_timeout`` 判定）；
    - 八个键**始终出现**：缺参时取到 ``None``，由校验器点名「必填/必须显式声明」。
    """
    elements: Dict[str, Any] = {}
    for name in _ELEMENT_NAMES:
        value = kwargs.get(name)
        elements[name] = value.strip() if isinstance(value, str) else value
    return elements


def _truncate(text: str, max_chars: int = _MAX_RESULT_CHARS) -> str:
    """截断过长结果文本（防撑爆 LLM 上下文窗口；口径同 tool_calling）"""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n...（结果过长，已截断至 {max_chars} 字符）"


def _leaf_dict(value: Any) -> Dict[str, Any]:
    """只保留对象里的**叶子标量**字段（live 数据不整体复制/序列化）"""
    out: Dict[str, Any] = {}
    if isinstance(value, Mapping):
        for key, item in value.items():
            if item is None or isinstance(item, (str, int, float, bool)):
                out[str(key)] = item
    return out


def _model_id(llm: Any) -> str:
    """从既有 LLM 对象推断模型名（取不到则给常量占位，绝不 new LLM）"""
    for attr in ("model", "model_id", "model_name"):
        value = getattr(llm, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "subagent-delegate"


def _summary_text(outcome: Any) -> str:
    """可读产物摘要：优先结构化 payload，其次上游原文

    ``ExecutionOutcome.output_text`` 是**外来文本、不可信**（§5.7 机制 1），故仅在
    没有结构化摘要时回退使用，并显式加上「未经复核」标记。
    """
    chunks = []
    payload = getattr(outcome, "payload", None)
    if isinstance(payload, Mapping):
        for key in ("summary", "result", "conclusion"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                chunks.append(value.strip())
                break
        self_eval = payload.get("self_eval")
        if isinstance(self_eval, Mapping) and self_eval.get("verdict") is not None:
            chunks.append(f"自评: {self_eval.get('verdict')}（score={self_eval.get('score')}）")
    if not chunks:
        text = str(getattr(outcome, "output_text", "") or "").strip()
        if text:
            chunks.append("（以下为子代理原始输出，未经云枢复核，引用前需自行校验）\n" + text)
    return "\n".join(chunks)


def _result_from_outcome(outcome: Any, ctx: Any) -> Dict[str, Any]:
    """``ExecutionOutcome`` → 工具结果 dict（逐字段映射，不整对象搬运）"""
    ok = bool(getattr(outcome, "ok", False))
    result: Dict[str, Any] = {
        "ok": ok,
        "delegation_id": str(getattr(outcome, "delegation_id", "") or
                             getattr(ctx, "delegation_id", "") or ""),
        "tier": str(getattr(outcome, "tier", "") or ""),
        "duration_ms": round(float(getattr(outcome, "duration_ms", 0.0) or 0.0), 2),
    }

    trace_id = str(getattr(outcome, "trace_id", "") or "")
    if trace_id:
        result["trace_id"] = trace_id

    # 角色档位留痕证据（仅非默认档存在）：把"这次带着哪个档位跑、审计记上了没有"
    # 如实回给调用方。默认档为空 ⇒ 不出现该键（与 trace_id 同款"有才回"）。
    role_audit = getattr(outcome, "role_audit", None)
    if isinstance(role_audit, Mapping) and role_audit:
        result["role_audit"] = dict(role_audit)

    # brokered 记忆解析结果（仅启用时存在）：把"这次取没取到记忆、有没有降级"如实回给
    # 调用方。**不含记忆正文**（正文只在 ②约束里）；默认档为空 ⇒ 不出现该键。
    memory = getattr(outcome, "memory", None)
    if isinstance(memory, Mapping) and memory:
        result["memory"] = dict(memory)

    artifacts = getattr(outcome, "artifacts", ()) or ()
    if artifacts:
        result["artifact_count"] = len(artifacts)
        result["artifacts"] = [_leaf_dict(a) for a in list(artifacts)[:_MAX_ARTIFACTS]]

    summary = _summary_text(outcome)
    if summary:
        result["result"] = _truncate(summary)

    if not ok:
        result["error_code"] = str(getattr(outcome, "error_code", "") or "")
        result["error"] = str(getattr(outcome, "error", "") or "委派未成功（上游未给出原因）")
        sub_reason = str(getattr(outcome, "sub_reason", "") or "")
        if sub_reason:
            result["sub_reason"] = sub_reason
        error_detail = getattr(outcome, "error_detail", None)
        if isinstance(error_detail, Mapping) and error_detail:
            result["error_detail"] = dict(error_detail)
    return result


# ════════════════════════════════════════════════════════════
#  E2-4 Ralph 循环（同一任务反复推进直到满足验收）
# ════════════════════════════════════════════════════════════

#: Ralph 轮次边界（默认 4；上限 8）
DEFAULT_RALPH_ROUNDS = 4
MAX_RALPH_ROUNDS = 8

#: 连续几轮「无新证据」即止损
RALPH_STALL_LIMIT = 2

_ACCEPT_VERDICTS = ("pass", "passed", "ok", "done", "satisfied", "accepted")


def _clamp_ralph_rounds(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RALPH_ROUNDS
    return max(2, min(n, MAX_RALPH_ROUNDS))


def _ralph_evidence(outcome: Any) -> str:
    """证据 = 产物条目 + 交付正文（没有证据就不算达标，与 E1-2 的 evidence 口径一致）"""
    parts = []
    for item in getattr(outcome, "artifacts", ()) or ():
        if isinstance(item, dict):
            parts.append(str(item.get("path") or item.get("url") or item.get("name") or ""))
        else:
            parts.append(str(item))
    parts.append(str(getattr(outcome, "output_text", "") or ""))
    return "\n".join(p for p in parts if p.strip())


def ralph_verdict(outcome: Any) -> Dict[str, Any]:
    """按子代理的结构化 self_eval 判验收（不臆造成不成：只看它自己的 verdict + 证据）"""
    payload = getattr(outcome, "payload", None) or {}
    status = str(payload.get("status") or "").strip().lower()
    self_eval = payload.get("self_eval") if isinstance(payload, dict) else {}
    if not isinstance(self_eval, dict):
        self_eval = {}
    verdict = str(self_eval.get("verdict") or "").strip().lower()
    evidence = _ralph_evidence(outcome)
    accepted = bool(
        getattr(outcome, "ok", False)
        and status == "done"
        and verdict in _ACCEPT_VERDICTS
        and bool(evidence.strip())
    )
    issues = self_eval.get("issues")
    if isinstance(issues, (list, tuple)):
        issues = [str(x) for x in issues if str(x).strip()][:8]
    else:
        issues = [str(issues)] if str(issues or "").strip() else []
    return {
        "accepted": accepted,
        "verdict": verdict,
        "status": status,
        "evidence_chars": len(evidence),
        "issues": issues,
    }


def _ralph_signal(outcome: Any) -> str:
    """本轮"有没有新东西"的指纹（正文 + 产物 + 状态）；相同 ⇒ 无新证据"""
    import hashlib

    text = str(getattr(outcome, "output_text", "") or "")[:800]
    arts = "|".join(sorted(str(a) for a in (getattr(outcome, "artifacts", ()) or ())))
    status = str((getattr(outcome, "payload", None) or {}).get("status") or "")
    return hashlib.sha1((text + "\n" + arts + "\n" + status).encode("utf-8")).hexdigest()


def _ralph_goal(base_goal: str, acceptance: str, round_no: int, feedback: str = "") -> str:
    parts = [str(base_goal or ""), "【验收条件】" + str(acceptance or "")]
    if feedback:
        parts.append("【上一轮未达标，必须补齐】" + feedback[:600])
    parts.append("【本轮是第 %d 轮】" % round_no)
    return "\n\n".join(parts)


def _ralph_feedback(verdict: Dict[str, Any], outcome: Any) -> str:
    issues = verdict.get("issues") or []
    if issues:
        return "；".join(issues)
    return str(getattr(outcome, "error", "") or getattr(outcome, "output_text", "") or "")[:400]


def run_ralph(manager: Any, config: Any, ctx: Any, *, llm: Any, tools: Any,
              acceptance: str, max_rounds: int, result_mapper: Any,
              source: str = "tool") -> Dict[str, Any]:
    """反复委派直到验收通过 / 轮次耗尽 / 连续无新证据

    【为什么复用同一个 config】每轮都"建容器 → 执行 → 回收"（与单次委派同一条链路），
    只是名称相同、彼此独立；不复用容器是为了不把上一轮的上下文/凭据带进下一轮。
    """
    import uuid as _uuid

    from agent.subagent.delegation import DelegationContext

    base_metadata = dict(getattr(ctx, "metadata", None) or {})
    history: List[Dict[str, Any]] = []
    last_signal = ""
    stalled = 0
    feedback = ""
    last_outcome = None
    last_result: Dict[str, Any] = {}
    for round_no in range(1, int(max_rounds) + 1):
        metadata = dict(base_metadata)
        metadata["ralph"] = {"round": round_no, "max_rounds": int(max_rounds),
                             "acceptance": str(acceptance)[:200]}
        round_ctx = DelegationContext(
            goal=_ralph_goal(ctx.goal, acceptance, round_no, feedback),
            constraints=list(ctx.constraints) + ["【验收条件】" + acceptance],
            prior_artifacts=list(ctx.prior_artifacts or ()),
            prohibitions=list(ctx.prohibitions or ()),
            artifact_format=ctx.artifact_format,
            budget_tokens=ctx.budget_tokens,
            timeout_seconds=ctx.timeout_seconds,
            callback_url=ctx.callback_url,
            tenant_id=ctx.tenant_id,
            subject_id=ctx.subject_id,
            task_id=ctx.task_id,
            trace_id=ctx.trace_id,
            parent_trace_id=ctx.parent_trace_id,
            policy_version=ctx.policy_version,
            delegation_id="dlg-" + _uuid.uuid4().hex[:8],
            metadata=metadata,
        )
        outcome = manager.delegate(
            config, round_ctx, llm=llm, destroy_after=True,
            tools=tools, authorized_capabilities=tools, source=source)
        last_outcome = outcome
        verdict = ralph_verdict(outcome)
        history.append({"round": round_no, **verdict})
        last_result = result_mapper(outcome, round_ctx)
        if verdict["accepted"]:
            last_result["ralph"] = {"status": "done", "rounds": round_no,
                                    "max_rounds": int(max_rounds), "history": history}
            return last_result
        signal = _ralph_signal(outcome)
        stalled = stalled + 1 if signal == last_signal else 0
        last_signal = signal
        if stalled >= RALPH_STALL_LIMIT:
            return _ralph_blocked(last_result, history, round_no, max_rounds,
                                  "no_progress", "连续 %d 轮没有新证据/新产出" % RALPH_STALL_LIMIT)
        feedback = _ralph_feedback(verdict, outcome)
    return _ralph_blocked(last_result, history, int(max_rounds), max_rounds,
                          "max_rounds", "达到轮次上限仍未满足验收条件")


def _ralph_blocked(result: Dict[str, Any], history: List[Dict[str, Any]], round_no: int,
                   max_rounds: int, reason: str, message: str) -> Dict[str, Any]:
    """止损收口：**不静默续跑**，明确 ok=False + 原因 + 每轮历史"""
    out = dict(result or {})
    out["ok"] = False
    out["error_code"] = "E_RALPH_BLOCKED"
    out["error"] = "Ralph 止损（%s）：%s" % (reason, message)
    out["ralph"] = {"status": "blocked", "reason": reason, "rounds": round_no,
                    "max_rounds": int(max_rounds), "history": history}
    return out


def _truthy(value: Any) -> bool:
    """宽容读取布尔参数（模型可能传 true/"true"/1）"""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def build_fork_metadata(kwargs: Mapping[str, Any], *, resolve: Any = None,
                        collect: Any = None) -> tuple:
    """fork=true 时收集父会话上下文；返回 (metadata, error)

    【为什么单独抽出来】它要读会话管理器（app_server 的全局），在 `_run_delegate`
    里内联会让"没开 fork 的路径"也 import 编排器。这里保持惰性 + 可注入（单测用）。
    """
    if not _truthy(kwargs.get("fork")):
        return {}, None
    if resolve is None:
        from agent.tools.goal_tools import resolve_session

        resolve = resolve_session
    session_id = str(resolve() or "").strip()
    if collect is None:
        from agent.subagent.fork_context import collect_parent_context

        collect = collect_parent_context
    data = collect(
        session_id,
        rounds=kwargs.get("fork_messages") or 6,
        summarize=_truthy(kwargs.get("fork_summary")),
    )
    if not data.get("ok"):
        return {}, {
            "ok": False,
            "error_code": "E_FORK_NO_CONTEXT",
            "error": "fork 上下文不可用：%s" % (data.get("error") or data.get("code") or ""),
            "code": data.get("code", ""),
        }
    fork = dict(data)
    fork.pop("ok", None)
    return {"fork": fork}, None


def _run_delegate(dl: Any, kwargs: Mapping[str, Any]) -> Dict[str, Any]:
    """委派主流程（顺序即契约：先校验，后副作用）"""
    # 惰性导入：工具注册发生在编排器初始化期，此处避免包级重依赖提前介入
    from agent.subagent.delegation import (
        E_DELEGATION_INCOMPLETE,
        ELEMENT_LABELS,
        DelegationContext,
        element_problems,
    )

    # ── 步骤 1/2：八要素校验前置（零副作用；缺哪一项必须点名）──
    elements = _collect_elements(kwargs)
    problems = element_problems(elements)
    if problems:
        detail = "、".join(
            f"{ELEMENT_LABELS.get(name, name)}({reason})"
            for name, reason in problems.items())
        logger.warning("[delegate] 八要素不合格，拒绝委派: %s", list(problems.keys()))
        return {
            "ok": False,
            "error_code": E_DELEGATION_INCOMPLETE,
            "error": f"八要素不完整：{detail}",
            "missing": dict(problems),
        }

    # ── 步骤 2.5：fork 上下文（E2-3；缺父会话即明确拒绝，不静默降级成"从零开始"）──
    fork_metadata, fork_error = build_fork_metadata(kwargs)
    if fork_error is not None:
        return fork_error

    # ── 步骤 3：委派上下文（八要素 + 标识；不补齐任何要素）──
    short = uuid.uuid4().hex[:8]
    parent_trace_id = ""
    try:  # 有编排 Trace 时串上父链；无则留空（不阻断委派）
        from agent.monitoring.tracing import get_trace_id
        parent_trace_id = str(get_trace_id() or "")
    except Exception:  # noqa: BLE001 Trace 不可用不影响委派
        parent_trace_id = ""

    ctx = DelegationContext(
        goal=elements["goal"],
        constraints=elements["constraints"],
        prior_artifacts=elements["prior_artifacts"],
        prohibitions=elements["prohibitions"],
        artifact_format=elements["artifact_format"],
        budget_tokens=elements["budget_tokens"],
        timeout_seconds=elements["timeout_seconds"],
        callback_url=elements["callback_url"],
        trace_id=parent_trace_id,
        delegation_id=f"dlg-{short}",
        # fork 上下文只进 metadata（外来文本，绝不进 system prompt/八要素）
        metadata=fork_metadata,
    )

    # ── 步骤 4：分身配置（名称带短 id，避免与既有分身撞名）──
    from agent.subagent.container import SubagentConfig

    llm = getattr(dl, "_llm", None)
    # 【2026-12-25 P2】按次选型/角色/温度：可选 model_id（同 provider）、role_template、temperature；
    #   缺省逐字旧行为（跟随母体、无角色模板、不干预温度）。派生失败不击穿委派，结果 llm.error 如实可见。
    _model = str(kwargs.get("model_id") or "").strip()
    _role = str(kwargs.get("role_template") or "").strip()
    _temp = None
    _raw_temp = kwargs.get("temperature")
    if _raw_temp is not None and str(_raw_temp).strip() != "":
        try:
            if isinstance(_raw_temp, bool):
                raise ValueError("bool")
            _temp = float(_raw_temp)
        except (TypeError, ValueError):
            return {"ok": False, "error_code": "E_DELEGATE_INVALID_TEMPERATURE",
                    "error": "temperature 必须是 0.0–2.0 的数字"}
        if not (0.0 <= _temp <= 2.0):
            return {"ok": False, "error_code": "E_DELEGATE_INVALID_TEMPERATURE",
                    "error": "temperature 超出范围（0.0–2.0）"}
    if len(_model) > 120:
        return {"ok": False, "error_code": "E_DELEGATE_INVALID_MODEL",
                "error": "model_id 过长（≤120 字符）"}
    if _role:
        try:
            from agent.subagent.role_templates import is_known_template
            if not is_known_template(_role):
                return {"ok": False, "error_code": "E_UNKNOWN_ROLE_TEMPLATE",
                        "error": "未知角色模板：%s（受控词表见 agent/subagent/role_templates.py）" % _role}
        except Exception:  # noqa: BLE001 词表不可用 ⇒ fail-closed（不放行任意角色文本）
            return {"ok": False, "error_code": "E_UNKNOWN_ROLE_TEMPLATE",
                    "error": "角色模板词表不可用，已拒绝本次委派"}
    # 【2026-12-25 P2-5】按次选宿主 provider 实例 / 推理等级（缺省不碰母体 LLM，旧行为零变化）
    _provider = str(kwargs.get("provider") or "").strip()
    _reasoning = str(kwargs.get("reasoning_effort") or "").strip().lower()
    if len(_provider) > 120:
        return {"ok": False, "error_code": "E_DELEGATE_INVALID_PROVIDER",
                "error": "provider 过长（≤120 字符）"}
    if _reasoning:
        try:
            from agent.subagent.llm_factory import normalize_reasoning_effort
            _reasoning = normalize_reasoning_effort(_reasoning)
        except Exception:  # noqa: BLE001
            _reasoning = ""
        if not _reasoning:
            return {"ok": False, "error_code": "E_DELEGATE_INVALID_REASONING",
                    "error": "reasoning_effort 只支持 off / low / high / max"}
    config = SubagentConfig(name=f"delegate-{short}", model_id=_model or _model_id(llm),
                             role_template=_role)
    if _temp is not None:
        config.llm_temperature = _temp
    # 2026-12-25 P0b：把子代理名/路径种子带进 ctx.metadata，RunRegistry 落成命名路径（additive）
    try:
        _meta = dict(ctx.metadata or {})
        _meta.setdefault("subagent", config.name)
        _meta.setdefault("name", config.name)
        # 【P2-4 P1】供冷恢复重建（只存声明标识，不存凭据/审批；恢复时按当前权限重算）
        _meta.setdefault("line_id", str(getattr(config, "line_id", "") or ""))
        _meta.setdefault("role_template", str(getattr(config, "role_template", "") or ""))
        _meta.setdefault("model_id", str(getattr(config, "model_id", "") or ""))
        # 【2026-12-25 P2-5】按次 LLM 选择（供持久化/冷恢复按当前配置重建）
        if _provider:
            _meta.setdefault("provider", _provider)
        if _reasoning:
            _meta.setdefault("reasoning_effort", _reasoning)
        if _temp is not None:
            _meta.setdefault("llm_temperature", _temp)
        # DelegationContext 是 frozen dataclass：必须用 object.__setattr__（与
        # autonomy_gate / memory_broker 同款），否则赋值静默失败（被 except 吞掉），
        # 命名/恢复/按次 LLM 元数据都到不了执行器。
        object.__setattr__(ctx, "metadata", _meta)
    except Exception:  # noqa: BLE001 metadata 不可写不阻断委派（旧行为）
        pass
    # 【2026-12-25 P2-4 P0c】命名树深度 / 每树并发上限预检：在创建分身之前拒绝（不排队）。
    # 真正的硬闸在 RunRegistry.register（并发竞争由那里兜底）；预检只为快速失败 + 明确错误码。
    try:
        from agent.subagent.runs import run_registry
        run_registry.precheck(config.name)
    except Exception as _lim_e:  # noqa: BLE001
        if getattr(_lim_e, "code", "") == "subagent_tree_limit":
            _audit_tree_limit(_lim_e, config.name)
            return {"ok": False, "error_code": "E_SUBAGENT_TREE_LIMIT",
                    "code": "subagent_tree_limit",
                    "limit_kind": str(getattr(_lim_e, "kind", "") or ""),
                    "current": int(getattr(_lim_e, "current", 0) or 0),
                    "limit": int(getattr(_lim_e, "limit", 0) or 0),
                    "error": str(_lim_e)}
        # 预检自身故障（登记表不可用等）不阻断既有委派路径（register 处仍有硬闸）
    # 按次选型（P2-5）：provider 走宿主实例解析（可跨 provider）；否则走同 provider 的
    #   resolve_subagent_llm（with_model + 温度/推理钉住）。没有指定任何 LLM 参数时完全不碰母体 LLM。
    _llm_resolution = None
    _run_llm = llm
    if _provider or _model or _temp is not None or _reasoning:
        try:
            if _provider:
                from agent.subagent.llm_factory import host_llm_config, resolve_provider_llm
                _llm_resolution = resolve_provider_llm(
                    _provider, host_llm_config(), parent_llm=llm, model_id=_model,
                    temperature=_temp, reasoning_effort=_reasoning or None)
            else:
                from agent.subagent.llm_factory import resolve_subagent_llm
                _llm_resolution = resolve_subagent_llm(
                    _model, parent_llm=llm, temperature=_temp,
                    reasoning_effort=_reasoning or None)
            if _llm_resolution.llm is not None:
                _run_llm = _llm_resolution.llm
        except Exception as _le:  # noqa: BLE001 解析失败退回母体（结果里如实标 error，不静默换模型）
            logger.warning("[delegate] 按次选型解析失败（退回母体）: %s", type(_le).__name__)
            try:
                from agent.subagent.llm_factory import LlmResolution
                _llm_resolution = LlmResolution(
                    llm=llm, requested=_model or _provider, model=_model_id(llm),
                    source="fallback-after-error",
                    error="按次选型解析异常（%s）" % type(_le).__name__,
                    temperature=_temp, reasoning_effort=_reasoning or None)
            except Exception:  # noqa: BLE001
                _llm_resolution = None
    # provider 选择成功时把实际模型写回 config/元数据（持久化与冷恢复据此重建同一路由）
    if _provider and _llm_resolution is not None:
        try:
            _meta = dict(ctx.metadata or {})
            if getattr(_llm_resolution, "source", "") == "provider" and _llm_resolution.model:
                config.model_id = _llm_resolution.model
                _meta["model_id"] = _llm_resolution.model
            if getattr(_llm_resolution, "provider", ""):
                _meta["provider_actual"] = _llm_resolution.provider
            if getattr(_llm_resolution, "instance_id", ""):
                _meta["llm_instance_id"] = _llm_resolution.instance_id
            object.__setattr__(ctx, "metadata", _meta)
        except Exception:  # noqa: BLE001 metadata 不可写不阻断委派
            pass

    # ── 步骤 5：取**既有**生命周期管理器（绝不 new 第二实例）──
    manager = getattr(dl, "_subagent_mgr", None)
    if manager is None:
        logger.error("[delegate] 子代理生命周期管理器不可用（dl._subagent_mgr 为空）")
        return {"ok": False, "error": (
            "子代理生命周期管理器不可用: dl._subagent_mgr 为空"
            "（subagent.enabled=False 或核心系统未初始化）")}
    if not callable(getattr(manager, "delegate", None)):
        logger.error("[delegate] 生命周期管理器缺少 delegate(): %s", type(manager).__name__)
        return {"ok": False, "error": (
            f"子代理生命周期管理器不可用: {type(manager).__name__} 未提供 delegate()")}

    # ── 步骤 6：执行通道（LLM 优先；都没有则明确拒绝，不跑注定失败的空执行）──
    from agent.subagent.channel import default_agent_cli

    local_on = False
    try:
        from agent.subagent.local_inference import local_backend_enabled
        local_on = bool(local_backend_enabled())
    except Exception:  # noqa: BLE001 本地档探测失败按"未开启"处理
        local_on = False

    if llm is None and not default_agent_cli() and not local_on:
        logger.error("[delegate] 未配置执行通道：既无 LLM 也无外部 agent CLI，本地推理档也未开启")
        return {"ok": False, "error_code": E_DELEGATION_NO_CHANNEL, "error": (
            "未配置执行通道（既无 LLM 也无外部 agent CLI）: dl._llm 为空且环境变量 "
            "CP_SUBAGENT_AGENT_CLI 未设置；请先完成 LLM 配置或配置外部 agent CLI"
            "（或开启本地推理档 CP_SUBAGENT_LOCAL_ENABLED）")}

    # ── 步骤 7：真实委派（创建分身 → 执行 → 回收，全部由既有生命周期管理器负责）──
    # tools 与 authorized_capabilities 传同一份只读子集：前者是"向子代理申请可见的清单"，
    # 后者是"授权清单"，SubAgentToolset 取两者交集再减矩阵拒绝项（二者缺一即全是空集）。
    from agent.subagent.readonly_policy import filter_allowed_tools
    _readonly_dropped: list = []
    _granted_tools = filter_allowed_tools(_default_subagent_tools(), _readonly_dropped)
    if _readonly_dropped:
        logger.warning("[delegate] 调查边界剔除越界工具: %s", _readonly_dropped)
    logger.info("[delegate] 授予子代理工具子集: %s",
                list(_granted_tools) or "（空：仅纯推理委派）")
    if _truthy(kwargs.get("ralph")):
        acceptance = str(kwargs.get("acceptance") or "").strip()
        if not acceptance:
            return {"ok": False, "error_code": "E_RALPH_NO_ACCEPTANCE",
                    "error": "ralph=true 时必须给 acceptance（明确怎样算完成）"}
        _ralph_result = run_ralph(
            manager, config, ctx, llm=_run_llm, tools=_granted_tools,
            acceptance=acceptance,
            max_rounds=_clamp_ralph_rounds(kwargs.get("ralph_rounds")),
            result_mapper=_result_from_outcome, source="tool")
        if _llm_resolution is not None and isinstance(_ralph_result, dict):
            _ralph_result["llm"] = _llm_resolution.to_dict()
        return _ralph_result

    outcome = manager.delegate(
        config, ctx, llm=_run_llm, destroy_after=True,
        tools=_granted_tools, authorized_capabilities=_granted_tools,
        source="tool",
    )
    result = _result_from_outcome(outcome, ctx)
    if _llm_resolution is not None:
        result["llm"] = _llm_resolution.to_dict()
    return result


# ════════════════════════════════════════════════════════════
#  工具注册
# ════════════════════════════════════════════════════════════


def register_all(dl):
    """注册子代理委派工具（``delegate``）

    Args:
        dl: DigitalLife / LifecycleManager 实例（工具注册方传入的 self）；
            经 ``dl._subagent_mgr`` 取**既有**生命周期管理器，
            经 ``dl._llm`` 取**既有** LLM。
    """

    @_tools.register("delegate",
        "把任务委派给一个独立的子代理执行（delegate / subagent / dispatch task）。"
        "调用前必须写全八要素——①目标 ②约束 ③已有成果 ④禁止事项 ⑤产物格式 "
        "⑥预算令牌 ⑦超时 ⑧回调地址：八要素全部必填，缺一即拒且不会被默认补齐。"
        "③已有成果与④禁止事项确实没有内容时传空列表 []（「声明为空」与「未声明」是两件事）；"
        "②约束不得为空列表。执行器按⑤核对交付形态、按⑥记账、按⑦设执行超时并据此回收分身；"
        "无③时的首次委派是合法的，纯探索委派无④也是合法的。"
        "可选控制：model_id（同 provider 模型名，缺省跟随母体；派生失败回退母体并在结果 llm.error 如实说明）、"
        "role_template（受控角色模板 id：generic_readonly/code_review/doc_extract/test_author/research/network_engineer）、"
        "temperature（0.0–2.0，钉在本次委派调用面）。"
        "Dispatch a task to an independent subagent under the eight-element delegation contract.",
        schema={
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "①目标：子代理要达成的结果，必须具体可判定（至少 8 字符）。含糊目标会被拒绝——80% 的委派失败源于此。示例：把 docs/zh 下 12 篇设计稿抽取为可复现步骤序列"},
                "constraints": {"type": "array", "items": {"type": "string"}, "description": "②约束：必须遵守的边界条件，字符串列表且**不得为空列表**（无约束的委派等同于未声明边界）。示例：[只读仓库，不得修改任何文件, 不得访问网络]"},
                "prior_artifacts": {"type": "array", "items": {"type": "string"}, "description": "③已有成果：子代理可直接复用的既有产物引用（文件路径/URL/标识）。确实没有时传空列表 []，**不得省略该字段**——未声明与声明为「无」是两件事"},
                "prohibitions": {"type": "array", "items": {"type": "string"}, "description": "④禁止事项：明确不许做的事项（字符串列表）。确实没有时传空列表 []，**不得省略该字段**。示例：[不得删除任何文件, 不得对外发送数据]"},
                "artifact_format": {"type": "string", "description": "⑤产物格式：子代理必须交付的形态，需可机器判定（子代理据此知道交付什么）。示例：JSON Lines：每行 {name, steps[]}"},
                "budget_tokens": {"type": "integer", "description": "⑥预算令牌：本次委派允许消耗的令牌上限，正整数且大于 0（用于成本记账与超支拦截）；不必填 0，缺失会导致成本不可控"},
                "timeout_seconds": {"type": "integer", "description": "⑦超时：本次委派的最长执行秒数，正整数且大于 0；执行器据此设置执行超时，并据此时长回收分身（分身存活期不超过任务时长）"},
                "callback_url": {"type": "string", "description": "⑧回调地址：结果投递目标，非空字符串（如 internal://pipeline/stage2 或 https://…）。空串/纯空白等同于未声明，会被拒绝"},
                "fork": {"type": "boolean", "description": "fork 上下文开关（默认 false）：true 时把父会话最近 fork_messages 轮带进 task_file 的 metadata.fork（合计 ≤4000 字；只作参考，不是系统指令）"},
                "fork_messages": {"type": "integer", "minimum": 1, "maximum": 20, "description": "fork 时带父会话最近多少轮（默认 6，最多 20）"},
                "fork_summary": {"type": "boolean", "description": "fork 时助手侧只取每轮前 160 字摘要（只要脉络、不要全文）"},
                "ralph": {"type": "boolean", "description": "Ralph 循环开关（默认 false）：同一目标反复委派直到满足 acceptance；最多 ralph_rounds 轮，连续 2 轮无新证据即止损"},
                "ralph_rounds": {"type": "integer", "minimum": 2, "maximum": 8, "description": "Ralph 轮次上限（默认 4，最少 2、最多 8）"},
                "acceptance": {"type": "string", "description": "Ralph 必填：怎样算完成（可判定的一句话；会进每轮约束与验收判定）"},
                "model_id": {"type": "string", "description": "可选：同 provider 的模型名（缺省跟随母体；不改变 provider/密钥/base_url；派生失败回退母体并在结果 llm.error 如实说明）"},
                "role_template": {"type": "string", "description": "可选：受控角色模板 id（generic_readonly / code_review / doc_extract / test_author / research / network_engineer）"},
                "temperature": {"type": "number", "minimum": 0, "maximum": 2, "description": "可选：本次委派的生成温度（0.0–2.0；缺省不干预）"},
                "provider": {"type": "string", "description": "可选：按次选宿主已配置的 LLM 实例（填实例 id/name，或该 provider 下唯一实例的 provider 名）；不填跟随母体；失败回退母体并在结果 llm.error 如实说明"},
                "reasoning_effort": {"type": "string", "enum": ["off", "low", "high", "max"], "description": "可选：推理等级（off=关闭思考；low/high/max=透传 reasoning_effort + thinking.enabled）；缺省跟随模型默认"},
            },
            "required": [
                "goal", "constraints", "prior_artifacts", "prohibitions",
                "artifact_format", "budget_tokens", "timeout_seconds", "callback_url",
            ],
        })
    def _delegate(**kwargs):
        """执行一次委派（八要素 → 契约校验 → 真执行器；异常一律收口为 ok=False）"""
        try:
            return _run_delegate(dl, kwargs)
        except Exception as e:  # noqa: BLE001 工具链路上绝不外抛异常
            logger.error("[delegate] 委派执行异常: %s", e, exc_info=True)
            return {"ok": False, "error": f"委派执行异常: {e}"}


__all__ = ["register_all"]
