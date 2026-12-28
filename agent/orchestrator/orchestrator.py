"""Orchestrator — 云枢主编排器

职责:
- P12 统一对话链路（chat → process → 感知→认知→行动→反思）
- LLM 调用与工具调用协调（_call_llm / _call_llm_v2）
- 结果聚合与反思记录
- 状态查询与多模态功能入口
- 4 套旧实现已合并为统一 process() 方法

依赖:
- LifecycleManager: 提供 _memory、_llm、_behavior 等已初始化组件
- DigitalLifePersonaMixin: 提供 _build_body_status、_build_tool_status_text 等
- DigitalLifeStateMixin: 提供状态持久化方法
"""

import asyncio
import contextvars
import logging
import threading
import time
import json
import os
import re as _re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Tuple

# digital_life 符号延迟到文件末尾导入，避免与 digital_life.py:369 形成模块级循环导入
# (orchestrator.py 顶层导入 → digital_life.py:369 → agent.orchestrator.Orchestrator → orchestrator.py 未完成)

from agent import chat_limits as _chat_limits
from agent.autonomy import AutonomyContext, resolve_autonomy_level
from agent.guardrails.input_guard import InputGuard, GuardAction
from agent.guardrails.output_guard import OutputGuard
from agent.observability.subscriber import trace_store, TraceSpan
from agent.orchestrator.message_handler import MessageHandler
from agent.orchestrator.response_builder import ResponseBuilder, Response
import uuid
from agent.logging_utils import log_dict

# 任务6: 主业务链路路由可观测性埋点（各层耗时 / 流量分布 / 路由决策）
from agent.orchestrator.routing_observability import (
    log_layer_result,
    emit_route_decision,
    RouteContext,
    LAYER_INPUT_GUARD, LAYER_WORKFLOW, LAYER_TEMPLATE, LAYER_SEMANTIC,
    LAYER_WORKFLOW_LEARNING,
    LAYER_LLM, LAYER_OUTPUT_GUARD, LAYER_REJECT, LAYER_BEHAVIOR,
    DECISION_HIT, DECISION_MISS, DECISION_BLOCK, DECISION_PASS,
    DECISION_MODIFIED, DECISION_SUCCESS, DECISION_FALLBACK, DECISION_ERROR,
    DECISION_REJECT,
)

# tool_calling 和 tool_router 无循环依赖，直接模块级导入（替代原 5 处方法体内延迟导入）
from agent.tool_calling import (
    ToolCallingService,
    ToolCallError,
    _summarize_tool_result,
    _clean_for_json,
)
from agent.tool_router import get_tools_for_input
from agent.tool_router_hybrid import hybrid_select_tools

# 提示词片段（"谁拥有这段提示词"维度的单一合并入口）。
# 未装线 / 未开旁路 / 无工作流素材 ⇒ 合并结果为 ""，system prompt 与改动前逐字一致。
from agent.orchestrator.prompt_builder import (
    line_prompt_fragment,
    system_tail_text,
    task_fragment,
)
# 【F3-1 × 主线片段】稳定块回填：role=line 是跨请求不变的身份边界，必须落在
# 易变尾簇入口**之前**（否则会被 F3-1 一起搬进请求最后一条消息）。纯 stdlib 依赖，
# 与 system_prompt_manager.split_volatile_tail 共用同一边界判据。
from agent.system_prompt_manager import append_to_stable_block

# TASK-S9-01: 「本轮 tool_steps / reasoning」按会话隔离存储（修复跨轮串台）
from agent.orchestrator.turn_state import (
    TurnStateStore,
    UNSET as _TURN_STATE_UNSET,
    DEFAULT_MAX_SESSIONS as _TURN_STATE_MAX_SESSIONS_DEFAULT,
    normalize_session_key as _normalize_session_key,
)

logger = logging.getLogger(__name__)

#: 语义层相关度门控：只有这些「有界到 [0,1] 的相似度」才可用于阈值比较。
#: 反例：bm25_score 是无界原始分（实测 3.5184），rrf_normalized 是按 rank-1 归一化的
#: 融合分（top1 恒 ≈1.0）——两者都不可当作「相似度阈值」使用（见 _bounded_relevance）。
_BOUNDED_RELEVANCE_KEYS = ("tfidf_score", "vector_score", "rerank_score")

#: 【P0-1 · 2026-09-28】`SkillLoader` 质量闸"放过方式"的**契约内取值**（白名单）。
#:   编排层只认这两个字符串；认不出（含鸭子类型替身给出的幻觉属性）一律按"本层没跑闸"处理，
#:   回到 `_bounded_relevance < min_score` 的原判据保守复判 —— 见 `_semantic_layer_match`。
_LOADER_QUALITY_GATE_VALUES = frozenset({"bounded_similarity", "bm25_rank1_in_domain"})

#: 会话级 state 的惰性初始化锁（__new__ 构造的实例也要能用）
_TURN_STATE_INIT_LOCK = threading.Lock()

#: 工作流层「工具执行素材」注入 system prompt 的字符上限（防单次工具大输出撑爆上下文）。
#: 注：只截断素材，不改动上下文预算逻辑（D4 归 S9-03）。
_WF_MATERIAL_MAX_CHARS = int(os.getenv("ORCHESTRATOR_WF_MATERIAL_MAX_CHARS", "6000"))


def _tool_urge_enabled() -> bool:
    """「工具催促消息」开关（身份提示词 tool_urge，2026-12-17 Owner 方案 A）。

    只在编排器 V1 的插入点读取；配置模块不可用 / 查询异常时按默认启用，
    保持旧行为（与 SectionConfig 的 enabled=True 一致）。工作台不注入该消息。
    """
    try:
        from agent.system_prompt_config import is_section_enabled
        return bool(is_section_enabled("tool_urge", default=True))
    except Exception:  # noqa: BLE001 配置读取失败不得击穿对话
        return True


def _working_memory_enabled() -> bool:
    """「工作记忆」开关（身份提示词 working_memory，2026-12-17 接线）。

    只在编排器 V1 的追加点读取；配置读取失败按默认启用（保持旧行为）。
    工作台路径不注入工作记忆（其内部无此语义）。
    """
    try:
        from agent.system_prompt_config import is_section_enabled
        return bool(is_section_enabled("working_memory", default=True))
    except Exception:  # noqa: BLE001 配置读取失败不得击穿对话
        return True


# ── P1：本轮步骤的**外发出口**（流式层复用编排器回合，只做事件出口）──────────
#
# 【解决什么】/api/chat/stream 此前有自己的一套流式工具循环，与编排器是两套实现。
#   P1 让流式层**复用编排器这一轮**（yunshu.chat → process → _call_llm_v2），
#   由本出口把编排器内部的 on_step **实时**转发出去，流式层只做 SSE 事件出口。
# 【为什么用 contextvar】步骤出口是**本次请求**的属性，而 process/_call_llm_v2 的
#   调用链很长、并发会话共享同一实例；环境变量是进程级、实例属性会串台。
#   contextvar 按执行上下文隔离，且**不跨线程继承** ⇒ 流式层必须在真正执行
#   yunshu.chat 的那个线程里设置（与 tool_gate 的 session_source 同一纪律）。
_TURN_STEP_SINK: contextvars.ContextVar = contextvars.ContextVar(
    "cp_orchestrator_turn_step_sink", default=None)


def set_turn_step_sink(sink: Any) -> contextvars.Token:
    """把**当前上下文**的步骤出口设为 ``sink(step)``（返回 Token 供 reset）"""
    return _TURN_STEP_SINK.set(sink)


def reset_turn_step_sink(token: Any) -> None:
    """还原步骤出口（None/非法 Token ⇒ 静默空操作）"""
    if token is None:
        return
    try:
        _TURN_STEP_SINK.reset(token)
    except Exception:  # noqa: BLE001 还原失败不影响主流程
        pass


def current_turn_step_sink() -> Any:
    """当前上下文的步骤出口（未设置 ⇒ None）"""
    try:
        return _TURN_STEP_SINK.get()
    except Exception:  # noqa: BLE001
        return None


def _looks_like_tool_payload(value: Any) -> bool:
    """判断工作流层的输出是否是「工具原始载荷」而非用户可读文本。

    TASK-S9-01「答非所问」坏形态①的判定：真机实测「帮我列出当前工作目录下的文件」
    的 response 是 ``list_directory`` 原始返回值的 Python repr（36074 字符）::

        {'ok': True, 'path': '.', 'abs_path': 'C:\\\\Users\\\\Administrator\\\\agent',
         'type': 'dir', 'items': [{'type': 'dir', ...}, ...]}

    工具原始载荷 = 素材，**不得**当作最终答案直接回吐（TASK §1.3 目标 1）。
    """
    if value is None:
        return False
    if not isinstance(value, str):
        # dict / list / 其它结构化对象 → 一律视为载荷
        return True
    text = value.strip()
    if not text:
        return False
    # 字符串形态的载荷：JSON/repr 的对象或数组（首尾成对 + 内容含键值分隔符/元素）
    if text.startswith("{") and text.endswith("}") and ":" in text:
        return True
    if text.startswith("[") and text.endswith("]"):
        return True
    return False


def _workflow_user_facing_text(wf_result: Dict[str, Any]) -> Optional[str]:
    """工作流层命中结果中「可直接作为用户回答」的文本；若只是工具载荷则返回 None。"""
    raw = wf_result.get("raw_output")
    if _looks_like_tool_payload(raw):
        return None
    text = wf_result.get("output")
    if not isinstance(text, str) or not text.strip():
        return None
    return text


def _render_workflow_material(wf_result: Dict[str, Any],
                              max_chars: int = _WF_MATERIAL_MAX_CHARS) -> str:
    """把工作流层已执行的工具结果渲染成「素材」文本，注入 system prompt 供 LLM 作答。

    素材 ≠ 答案：LLM 需要把它转述成与提问相关的自然语言回答
    （TASK §1.3 目标 1「工具结果只作为素材」）。
    """
    raw = wf_result.get("raw_output")
    payload = raw if isinstance(raw, str) else repr(raw)
    if len(payload) > max_chars:
        payload = payload[:max_chars] + "\n…（素材已截断，共 %d 字符）" % len(payload)
    tools = wf_result.get("step_tools") or []
    return (
        "【工具执行素材（非最终答案）】\n"
        "用户这句话已被学习到的工作流「%s」(%s) 命中并执行完毕，共 %d 步%s。\n"
        "以下为已执行的工具返回内容（原始载荷，仅供你组织答案）：\n"
        "```\n%s\n```\n"
        "请基于以上素材，用自然语言直接回答用户的问题；"
        "这些工具**已经执行过**，不要重复调用它们。"
        % (
            wf_result.get("workflow_name") or "",
            wf_result.get("workflow_id") or "",
            int(wf_result.get("steps_executed") or 0),
            ("，涉及工具: %s" % ", ".join(str(t) for t in tools)) if tools else "",
            payload,
        )
    )


def _workflow_turn_steps(wf_result: Dict[str, Any]) -> list:
    """把工作流层的**真实**工具执行渲染成本轮 tool_steps（验收判据 4）。

    工具名取自工作流定义（``step_tools``）；取不到时不臆造，返回空列表。
    """
    tools = [str(t) for t in (wf_result.get("step_tools") or []) if t]
    if not tools:
        return []
    raw = wf_result.get("raw_output")
    summary = (raw if isinstance(raw, str) else repr(raw))[:200]
    wf_id = wf_result.get("workflow_id") or ""
    steps: list = [{"type": "tool_call", "tool": t, "args": {}, "id": wf_id}
                   for t in tools]
    steps.append({
        "type": "tool_result", "tool": tools[-1], "id": wf_id,
        "status": "success", "summary": summary,
    })
    return steps

# LLM 外呼看门狗: 独立线程池 + 有界超时（防单请求卡死 waitress 线程池）。
# Why: 压测发现 DeepSeek 服务端排队会让单个请求挂起数分钟，占满 waitress 线程。
#      LLM_CALL_TIMEOUT 走 .env 可配，默认 60s；超时后请求线程立即降级返回，
#      底层 LLM 线程随响应自然结束（不强制杀线程）。
_LLM_CALL_POOL = ThreadPoolExecutor(
    max_workers=16, thread_name_prefix="llm_call_watchdog")
_LLM_CALL_TIMEOUT = int(os.getenv("LLM_CALL_TIMEOUT", "60"))


# ── TASK-S2-01 统一 Trace 透传辅助（best-effort，失败绝不影响主链路） ──────


def _preheat_session_todos(session_id: Optional[str]) -> None:
    """会话任务起点预热计划清单（best-effort，失败绝不影响主链路）

    为什么必须有这一步：``todo_write`` 的落盘是"内存态 + 同步刷盘"，**回载只能由宿主
    触发**（``load_todos`` 刻意不注册成工具，否则模型会用它绕过 ``todo_write``）。
    此前只有"写"没有"读"——``data/todos.json`` 写了却没人回载，跨会话/重启后清单等于丢失。

    挂点选在任务级 Trace 起点（``subject_id=session_id`` 的同一点），此后
    ``todo_write`` 经 ``_current_session_key()`` 取到的键与本函数的键必然一致。

    只预热、不回退：``load_todos`` 是**内存优先**的（内存里已有该会话就直接返回，
    不读盘），故同一会话的多轮任务不会把中途进度覆盖成盘上旧值。
    """
    sid = str(session_id or "").strip()
    if not sid:
        return
    try:  # 惰性导入：编排器初始化期不必把工具包拖进依赖链
        from agent.tools.plan_tools import load_todos  # noqa: PLC0415
        load_todos(sid)
    except Exception as e:  # noqa: BLE001 预热失败只降级为"本轮看不到历史清单"
        logger.debug("[orchestrator] 计划清单预热跳过: %s", e)


def _begin_unified_task_trace(session_id: Optional[str], task_id: Optional[str] = None) -> str:
    """任务级统一 Trace 起点：注入 TraceContext（工具链透传），返回 trace_id。

    workspace_id 来源（P7.1-19）：会话绑定工作区 / 默认工作空间 → workspace-hash；
    无会话时取进程工作目录哈希（仍带 workspace_id，不触发缺字段降级）。
    P7.2-08：workspace(repository) = 逻辑租户 ⇒ tenant_id = workspace-hash。
    """
    # 计划清单预热放在 Trace 之前：观测链路不可用时，跨会话计划照样要能看到
    _preheat_session_todos(session_id)
    try:
        from agent.observability.trace_v2 import TraceFacade, derive_workspace_id
        workspace_id = ""
        if session_id:
            try:
                from agent.session_manager import SessionManager
                workspace_id = SessionManager().workspace_id_for(str(session_id))
            except Exception:  # noqa: BLE001
                workspace_id = ""
        if not workspace_id:
            workspace_id = derive_workspace_id(os.getcwd())
        return TraceFacade.instance().start(
            task_id=str(task_id or ""),
            tenant_id=workspace_id or "default",
            workspace_id=workspace_id,
            subject_id=str(session_id or ""),
        )
    except Exception:  # noqa: BLE001
        return ""


def _end_unified_task_trace(task_trace_id: str, status: str = "success",
                            error_code: str = "",
                            user_input: str = "") -> None:
    """任务级统一 Trace 收尾（best-effort）：落账任务主 Trace + 清理 TraceContext。

    TASK-S2-03：在同一收口点补 ``task.closed`` 埋点（§6.6：intent / difficulty /
    intervened / intervention_kind）——它是「会话任务完成」的**真实发生点**
    （含成功与异常早退路径），ACR 分母即由此计数（closed + failed，
    排除 explore/consult）。
    """
    if not task_trace_id:
        return
    try:
        from agent.observability.trace_v2 import TraceContext, TraceFacade
        ctx = TraceContext.current()
        if ctx is None or ctx.trace_id != task_trace_id:
            return
        trace = TraceFacade.instance().finish(
            trace_id=task_trace_id, status=status, error_code=error_code)
        _record_task_closed_metrics(ctx, status, error_code, user_input, trace)
    except Exception:  # noqa: BLE001
        pass


def _record_task_closed_metrics(ctx: Any, status: str, error_code: str,
                                user_input: str, trace: Any = None) -> None:
    """task.closed 埋点（TASK-S2-03 §6.6；best-effort，绝不阻断主链路）

    intent / difficulty 为**启发式分类结果**（只落标签，不落原始文本）；
    intervened / intervention_kind 由介入台账（同一 correlation_id）推导。
    """
    try:
        from agent.observability import acr as _acr
        intent = _acr.classify_intent(user_input)
        difficulty = _acr.classify_difficulty(user_input, intent)
        closed_status = (_acr.STATUS_CLOSED if status == "success"
                         else _acr.STATUS_FAILED)
        duration_ms = None
        timing = getattr(trace, "timing", None)
        if timing is not None:
            duration_ms = getattr(timing, "duration_ms", None)
        _acr.record_task_closed(
            task_id=str(getattr(ctx, "task_id", "") or getattr(ctx, "trace_id", "")),
            status=closed_status, intent=intent, difficulty=difficulty,
            duration_ms=duration_ms,
            trace_id=str(getattr(ctx, "trace_id", "")),
            correlation_id=str(getattr(ctx, "trace_id", "")),
            # TraceFacade.finish() 已清空 ContextVar → 叶子字段必须由 ctx 显式携带
            workspace_id=str(getattr(ctx, "workspace_id", "") or ""),
            subject_id=str(getattr(ctx, "subject_id", "") or ""),
            extra={"error_code": str(error_code or ""),
                   "source": "orchestrator.process",
                   "input_length": len(str(user_input or ""))})
    except Exception:  # noqa: BLE001 埋点不得影响主链路
        pass


# ── TASK-03 学习度量辅助（埋点异常绝不影响主链路） ──────────────
_LEARNING_SAVED_EST: Optional[int] = None


def _get_learning_saved_estimate() -> int:
    """命中 workflow/skill 时估算被跳过的 LLM 调用 token（读 config.yaml llm.max_tokens）"""
    global _LEARNING_SAVED_EST
    if _LEARNING_SAVED_EST is None:
        try:
            from pathlib import Path
            import yaml as _yaml
            _cfg_path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            with open(_cfg_path, "r", encoding="utf-8") as _f:
                _data = _yaml.safe_load(_f) or {}
            _LEARNING_SAVED_EST = int((_data.get("llm") or {}).get("max_tokens") or 2000)
        except Exception:
            _LEARNING_SAVED_EST = 2000
    return _LEARNING_SAVED_EST


def _emit_learning_metric(fn_name: str, *args, **kwargs) -> None:
    """安全包装：学习度量单例异常/缺失时静默降级，主链路零影响"""
    try:
        from agent.learning_metrics import get_learning_metrics
        _fn = getattr(get_learning_metrics(), fn_name, None)
        if _fn is not None:
            _fn(*args, **kwargs)
    except Exception:
        pass


def _trace_id():
    """获取 trace_id，优先复用上下文，无则生成临时 ID（结构化日志用）"""
    try:
        _tid = get_trace_id()
        if _tid:
            return _tid
    except Exception:
        pass
    return uuid.uuid4().hex[:16]


def _run_async_in_sync(coro, timeout: Optional[float] = None):
    """同步桥：在同步上下文（Orchestrator.process）运行规划引擎 async 调用（D7 接入）

    - 无运行中事件循环（典型同步部署）→ asyncio.run 直接执行；
    - 有运行中事件循环（async web 框架内）→ 独立线程运行新循环，避免嵌套运行冲突。
    - timeout 非 None 时经 asyncio.wait_for 硬超时（逃生通道超时依据）。

    Returns:
        coroutine 的返回值；异常/超时向上传播，由调用方决定回退路径。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # 无运行中事件循环：直接 run
        # 【排查】同步桥模式记录：asyncio_run（无事件循环）——超时语义：wait_for 对
        #         同步快路径（协程无 await 挂起点）无法中途插入超时，仅对挂起协程生效
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.async_bridge.mode', 'message': '[异步桥] 无运行中事件循环 → asyncio.run（timeout=%s）' % (timeout,), 'mode': 'asyncio_run', 'timeout_seconds': timeout}))
        return asyncio.run(
            asyncio.wait_for(coro, timeout) if timeout is not None else coro
        )
    # 有运行中事件循环：线程池隔离新循环（wait_for 已在协程内控制超时）
    import concurrent.futures
    # 【排查】同步桥模式记录：thread_pool（async web 框架内）——超时由新循环 wait_for 生效
    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.async_bridge.mode', 'message': '[异步桥] 有运行中事件循环 → 线程池新循环（timeout=%s）' % (timeout,), 'mode': 'thread_pool', 'timeout_seconds': timeout}))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as _pool:
        _fut = _pool.submit(
            lambda: asyncio.run(
                asyncio.wait_for(coro, timeout) if timeout is not None else coro
            )
        )
        return _fut.result()


def _record_intent_layer(layer: str) -> None:
    """记录意图识别各层命中（延迟导入 prometheus 避免循环依赖）

    【不易】统一入口：5 个命中点（rule/template/semantic/llm/reject）均经此函数，
           在此打印诊断日志可全覆盖埋点是否触发，避免逐点加日志的冗余
    【简易】埋点失败隔离：异常降级为 WARNING 日志，不向上传播

    Args:
        layer: rule / template / semantic / llm / reject
    """
    _tid = _trace_id()
    try:
        from agent.monitoring.prometheus import record_intent_layer as _rec
        _rec(layer)
        # [埋点诊断] 成功记录：layer + trace_id，便于日志检索"埋点是否触发"
        logger.info(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator.intent_layer.metric_recorded',
            'trace_id_ctx': _tid,
            'message': '[埋点] intent_layer 指标已记录: layer=%s' % layer,
            'layer': layer,
            'metric': 'yunshu_intent_layer_total',
        }))
    except Exception as _e:
        # [埋点诊断] 失败：记录失败原因，便于排查埋点漏掉（指标丢失）
        logger.warning(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator.intent_layer.metric_failed',
            'trace_id_ctx': _tid,
            'message': '[埋点] intent_layer 指标记录失败: layer=%s err=%s' % (layer, _e),
            'layer': layer,
            'error': str(_e),
        }))


# ════════════════════════════════════════════════════════════════════
#  拒识/兜底文案常量 + LLM 置信度判定（模块级，供测试 import 消除同源复制）
#  【不易】测试侧须 import 此处定义，禁止在测试中重新复制（漂移风险）
# ════════════════════════════════════════════════════════════════════

_REJECT_MSG = (
    "抱歉，我不太理解你的意思。能否详细描述一下你想做什么？"
    "如需人工帮助，请说「转人工」。"
)

_FALLBACK_MSG = (
    "抱歉，我暂时无法给出令人满意的回答。"
    "请尝试换种方式描述你的问题，或说「转人工」由人工协助处理。"
)

# 错误标记清单（LLM 响应含此标记 → 低置信度）
_LLM_ERROR_MARKERS = ("抱歉，处理", "遇到了问题", "无法完成", "出错了")


def _judge_llm_confidence(response: Optional[str]) -> Tuple[str, str]:
    """LLM 置信度启发式判定 — 基于响应质量

    【简易】空/纯空白/错误标记 → low；正常响应 → high
    【变易】未来可扩展为 LLM 自评 confidence 字段或工具调用成功率后验

    【S9-01 修复】原判据为 ``len(response.strip()) < 5``（"过短"即低置信度），
    但用户明确要求「只回答数字」时，LLM 的**合法**回答就是 ``5``（1 字符）——
    会被判为低置信度并用兜底文案「抱歉，我暂时无法给出令人满意的回答」替换，
    即**把已经答对的答案丢掉**（答非所问的第三条支路）。
    现改为只把「空 / 纯空白」视为无内容；长度不再是置信度依据。

    Args:
        response: LLM 响应文本（可能为 None 或空字符串）

    Returns:
        (confidence, low_reason): confidence="high"|"low",
        low_reason="normal"|"empty_or_too_short"|"error_marker_detected"
    """
    confidence = "high"
    low_reason = "normal"
    if not response or not response.strip():
        confidence = "low"
        low_reason = "empty_or_too_short"
    elif any(_marker in response for _marker in _LLM_ERROR_MARKERS):
        confidence = "low"
        low_reason = "error_marker_detected"
    return confidence, low_reason


# ════════════════════════════════════════════════════════════════════
#  TASK-01：规划接线（wire）复杂度分级 — 轻量关键词+动作词加权
#  【不易】评分逻辑复用 PlanningCore._needs_planning() 现成公式
#          （complex_count + 0.5×action_count），分级语义对齐 enhanced_planner
#          （TRIVIAL/SIMPLE/NORMAL/MODERATE/COMPLEX）；
#          wire_enabled=false（默认）时本分级不参与任何决策（接线分支整体 inert）。
#  【变易】后续可替换为 model_router.analyze_complexity / enhanced_planner 分级。
# ════════════════════════════════════════════════════════════════════
_WIRE_COMPLEXITY_LEVELS: Dict[str, int] = {
    "TRIVIAL": 0,
    "SIMPLE": 1,
    "NORMAL": 2,
    "MODERATE": 2,  # enhanced_planner 用 MODERATE，兼容别名
    "COMPLEX": 3,
}
_WIRE_COMPLEX_KEYWORDS: Tuple[str, ...] = (
    "架构", "系统", "平台", "重构", "迁移", "分布式",
    "设计一个", "帮我构建", "多步骤", "第一步", "第二步", "完整方案",
)
_WIRE_ACTION_KEYWORDS: Tuple[str, ...] = ("检查", "分析", "创建", "生成", "整理", "监控")


def _wire_complexity_detail(message: str) -> Tuple[float, list, list]:
    """复杂度判定明细（TASK-01 wire 排查用）：返回 (score, complex_matches, action_matches)

    【简易】与 _judge_wire_complexity 同源公式（complex_count + 0.5×action_count），
           仅附加命中关键词明细，供入口日志定位"为什么判为 X 级"；不改判定语义
    """
    complex_matches = [k for k in _WIRE_COMPLEX_KEYWORDS if k in message]
    action_matches = [k for k in _WIRE_ACTION_KEYWORDS if k in message]
    score = len(complex_matches) + len(action_matches) * 0.5
    return score, complex_matches, action_matches


def _judge_wire_complexity(message: str) -> str:
    """任务复杂度分级（TASK-01 wire 接线用）

    【简易】分数 = 复杂指示词数 + 0.5×动作词数（与 PlanningCore._needs_planning 同源）；
    分级：≥1.5 → COMPLEX / ≥1.0 → NORMAL / ≥0.5 → SIMPLE / 其余 TRIVIAL
    """
    score, _complex_matches, _action_matches = _wire_complexity_detail(message)
    if score >= 1.5:
        return "COMPLEX"
    if score >= 1.0:
        return "NORMAL"
    if score >= 0.5:
        return "SIMPLE"
    return "TRIVIAL"


def _wire_complexity_meets(message: str, min_complexity: str) -> bool:
    """任务复杂度 ≥ wire_min_complexity 判定

    【不易】未知级别按最高 COMPLEX（3）保守处理：配置非法时收严而非放行，守主链路稳定
    """
    min_level = _WIRE_COMPLEXITY_LEVELS.get(str(min_complexity).upper(), 3)
    return _WIRE_COMPLEXITY_LEVELS.get(_judge_wire_complexity(message), 0) >= min_level


def _reflection_note_from_lesson(it: dict) -> str:
    """把 planning/reflector 写的反思条目拼成可注入文本（空 → 空串）。

    兼容写入侧真实键 task_description / failure_point / solution；只取非空字段，
    避免把 "None / None / None" 注进上下文。
    """
    parts = []
    for key in ("task_description", "failure_point", "solution"):
        val = str(it.get(key) or "").strip()
        if val:
            parts.append(val)
    return " / ".join(parts)


class Orchestrator:
    """云枢主编排器

    协调完整的"感知 → 认知 → 行动 → 反思"闭环。
    依赖宿主类提供以下属性（由 LifecycleManager.__init__ 设置）:
    - _memory, _llm, _llm_pro, _behavior, _permission
    - _tool_calling_service, _model_router
    - _v2_lifetrace, _v2_persona, _v2_distillation
    - body, _injector

    Guardrails 安全护栏:
    - _input_guard: 输入护栏——检测提示词注入
    - _output_guard: 输出护栏——PII 遮盖
    """

    #: TASK-S9-01: 会话级 turn state 的会话数上限（超出淘汰最久未更新者，内存有界）
    _TURN_STATE_MAX_SESSIONS = _TURN_STATE_MAX_SESSIONS_DEFAULT

    # ════════════════════════════════════════════════════════════════════
    #  Guardrails 安全护栏（懒加载属性）
    # ════════════════════════════════════════════════════════════════════

    @property
    def _input_guard(self) -> InputGuard:
        """输入护栏——懒加载"""
        attr = '_guardrails_input_guard'
        if not hasattr(self, attr):
            setattr(self, attr, InputGuard())
        return getattr(self, attr)

    @property
    def _output_guard(self) -> OutputGuard:
        """输出护栏——懒加载"""
        attr = '_guardrails_output_guard'
        if not hasattr(self, attr):
            setattr(self, attr, OutputGuard())
        return getattr(self, attr)

    @property
    def _output_validator(self):
        """输出验证门控（TASK-07）——懒加载；构建失败返回 None 主链路零影响"""
        attr = '_guardrails_output_validator'
        if hasattr(self, attr):
            return getattr(self, attr)
        try:
            from agent.verification.output_validator import (
                build_validator_from_config,
            )
            validator = build_validator_from_config()
        except Exception as e:  # noqa: BLE001 门控构建失败绝不阻断主链路
            logger.warning("[OutputValidator] 构建失败，门控降级跳过: %s", e)
            validator = None
        setattr(self, attr, validator)
        return validator

    # ════════════════════════════════════════════════════════════════════
    #  核心闭环：感知 → 认知 → 行动 → 反思
    # ════════════════════════════════════════════════════════════════════

    def chat(self, user_input: str, *, session_id: Optional[str] = None, session_mgr=None) -> str:
        """与云枢对话——P12 统一入口

        这是与云枢交互的唯一外部入口。
        内部统一由 process() 处理完整的感知-认知-行动-反思闭环。

        Args:
            user_input: 用户说给云枢的话
            session_id: 会话元数据所属的会话 ID（sess_*，与 SessionManager 对齐）。
                显式传入以根治多用户并发时的全局状态覆盖（不再依赖实例全局 _session_id）
            session_mgr: SessionManager 实例，用于读取会话元数据（时区/设备/语言）

        Returns:
            云枢的回复文本
        """
        # 【审计改进】参数传递埋点：记录 chat 入口收到的显式会话上下文，
        # 与 process.session_ctx / user_context.source 串联，便于排查参数传递是否正确
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.chat.session_ctx', 'session_id': session_id or getattr(self, '_session_id', 'default'), 'session_mgr_present': session_mgr is not None, 'message': '[chat] 显式传参: session_id=%s, session_mgr=%s' % (session_id or '(未传，回退实例)', '已传入' if session_mgr is not None else '未传入(回退实例)')}))
        # 【2026-12-12】会话级主线：本轮把会话绑定挂到上下文（prompt/工具/记忆/窗口四处同源），
        #   结束后必须复位 —— 请求线程复用，不复位会让下一个会话继承上一个会话的线。
        _line_token = None
        try:
            from agent.lines import set_session_line as _set_session_line
            _session_line = ""
            if session_mgr is not None and session_id:
                try:
                    _session_line = str((session_mgr.get_session_metadata(session_id) or {}).get("line") or "")
                except Exception:  # noqa: BLE001 读不到元数据 ⇒ 跟随全局
                    _session_line = ""
            _line_token = _set_session_line(_session_line)
        except Exception:  # noqa: BLE001 主线上下文不可用 ⇒ 保持全局口径
            _line_token = None
        try:
            _autonomy_level = resolve_autonomy_level(
                session_id=session_id or getattr(self, "_session_id", None))
            with AutonomyContext(_autonomy_level):
                result = self.process(
                    user_input,
                    session_id=session_id,
                    session_mgr=session_mgr,
                )
        finally:
            try:
                from agent.lines import reset_session_line as _reset_session_line
                _reset_session_line(_line_token)
            except Exception:  # noqa: BLE001 复位失败不阻断响应
                pass
        if isinstance(result, dict):
            # TASK-S11-03 R5：把本轮响应元数据按会话留存，供 HTTP 层读取转发。
            # 修复前 `chat()` 只取 text、**直接丢弃 metadata** ⇒ S10-03 把上下文告警
            # 改走 `metadata.context_notice` 之后，该告警在 Web 端根本无从取到
            # （"修好了但没人看得见"）。`chat()` 的返回类型（str）是本公开入口的
            # 既有契约，**不改**；元数据另走 `last_response_metadata(session_id)`。
            self._set_response_metadata(session_id, result.get("metadata"))
            text = result.get("response", "")
            if not text:
                data = result.get("data", "")
                if isinstance(data, str):
                    text = data
                elif isinstance(data, dict):
                    # workflow_result: data.output, llm_result: data.text
                    text = data.get("output", "") or data.get("text", "")
            return text
        return str(result)

    def process(self, user_input: str, **kwargs) -> dict:
        """P12 统一对话处理链路

        整合之前 4 套 chat 实现（_chat_impl / _chat_v2 / _chat_with_planning / _process_user_input）
        为一条统一链路：InputGuard → WorkflowEngine → 感知+行为能力 → 意图路由+模板 → LLM → OutputGuard → 反思 → 记忆

        Args:
            user_input: 用户输入
            **kwargs: 扩展参数（planning_mode, body_status 等）

        Returns:
            标准响应字典 {"success": bool, "response": str, "error": str, "metadata": dict}
        """
        trace_id = get_trace_id() if _MONITORING_AVAILABLE else None
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '=' * 70}))
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.receive', 'trace_id_ctx': trace_id, 'message': '[Orchestrator.process] 收到对话请求'}))
        input_preview = user_input[:100] + ("..." if len(user_input) > 100 else "")
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '   用户输入: %s' % (input_preview,)}))
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '   对话次数: %d' % (self._interaction_count + 1,)}))
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '=' * 70}))

        if not self._running:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '云枢未运行，返回提示'}))
            return ResponseBuilder.success(
                "我还没有被唤醒。请先调用 start() 让我醒来。"
            ).to_dict()

        # _interaction_count 为「读-改-写」序列（非原子），多线程并发 process()
        # 会丢更新（轮次计数失真 + trace interaction_id 重复）。锁内仅内存整数
        # 递增，无 I/O（持锁纪律）；锁由宿主 LifecycleManager/V2 optimized_init
        # 在 _interaction_count 初始化时同批创建（_interaction_lock）。
        with self._interaction_lock:
            self._interaction_count += 1

        # TASK-03: 学习度量——交互总数（埋点异常不影响主链路）
        _emit_learning_metric("record_interaction")

        # 会话 ID：kwargs 显式传参优先，回退实例全局 _session_id（并发安全）
        # 修复：重构时 _sid 定义行丢失，仅剩 8 处引用（get_dialog_state/_learn_workflow 等），
        #       导致 CI Shard 1/6、6/6 NameError: name '_sid' is not defined
        _sid = kwargs.get("session_id") or getattr(self, "_session_id", None)

        # TASK-S9-01: 本轮入口先清空「本轮 tool_steps/reasoning」槽位（按会话）。
        # 走短路路径（模板/语义/工作流层）的轮次不会写入这两个值，若不先清空，
        # HTTP 响应装配会读到**上一轮**的残留值（实测 D2 串台现象）。
        self._begin_turn(_sid)

        # ── 路由可观测性: 初始化单次请求上下文（累积各层中间结果）──
        # 任务6: 所有 log_layer_result / emit_route_decision 共享此上下文
        RouteContext.init(trace_id)

        # ── Trace: 开始记录 ──
        if trace_id:
            trace_store.start_trace(trace_id, user_input)

        if _MONITORING_AVAILABLE:
            collector = get_metrics_collector()
            collector.increment_counter("count.digital_life.chat.total")
            collector.increment_counter("count.digital_life.interaction.total")

        # 统一检查上下文使用率（低频节流）
        # [2026-08-15 并发修复] 原实现每请求入口同步执行：
        # get_context 全量组装 + token 全量统计（2 次）+ 多次 summary 文件读，
        # 12 并发请求共享同一会话时被 GIL/文件 IO 放大为"假串行"（80-200s 阻塞，
        # 见 docs/zh/智能体学习机制重构计划/会话级上下文检查串行阻塞技术备忘录_20260815.md）。
        # 现按间隔节流（CONTEXT_USAGE_CHECK_INTERVAL 可配，默认 30s），
        # 两次检查之间复用最近一次 _last_context_warning。
        _ctx_check_interval = float(os.getenv("CONTEXT_USAGE_CHECK_INTERVAL", "30"))
        _last_ctx_check = getattr(self, "_ctx_usage_last_check", None)
        _now_mono = time.monotonic()
        if _last_ctx_check is None or (_now_mono - _last_ctx_check) >= _ctx_check_interval:
            self._ctx_usage_last_check = _now_mono
            self._last_context_warning = self._check_context_usage()
        if self._last_context_warning and self._last_context_warning["level"] != "info":
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '[上下文] %s（%.1f%%）' % (self._last_context_warning['message'], self._last_context_warning['pct'])}))

        # ── 第零步：InputGuard 输入安全检查 ──
        _ts_guard = time.perf_counter()
        guard_result = self._input_guard.check(user_input)
        _dur_guard = (time.perf_counter() - _ts_guard) * 1000
        if guard_result.action == GuardAction.BLOCK:
            # 任务6: 统一层日志（layer/decision/duration_ms）+ 最终路由决策
            log_layer_result(
                LAYER_INPUT_GUARD, DECISION_BLOCK, trace_id,
                level=logging.WARNING,
                action='orchestrator.process.guard',
                message='[Guard] ⛔ 输入被 InputGuard 拦截: %s（匹配: %s）' % (
                    guard_result.reason, guard_result.matched_pattern),
                duration_ms=_dur_guard,
                reason=guard_result.reason,
                matched_pattern=guard_result.matched_pattern,
            )
            emit_route_decision(LAYER_INPUT_GUARD, DECISION_BLOCK, trace_id,
                                message='[输入护栏] 输入被拦截')
            if trace_id:
                trace_store.end_trace(trace_id, guard_result.reason, status="blocked")
            return ResponseBuilder.guard_blocked(
                guard_result.reason, guard_result.matched_pattern
            ).to_dict()
        else:
            # 未命中（中间结果）→ DEBUG
            log_layer_result(
                LAYER_INPUT_GUARD, DECISION_PASS, trace_id,
                level=logging.DEBUG,
                action='orchestrator.process.guard',
                message='[Guard] 输入检查通过',
                duration_ms=_dur_guard,
            )

        # ── 第一步：Workflow Engine 匹配（0 Token 消耗）──
        # 【变易】耗时用 perf_counter 配对计时; TraceSpan 时间戳单独用墙上时钟（time.time）
        _ts_wf_wall = time.time()            # span 绝对时间戳
        ts_wf = time.perf_counter()          # 耗时统计
        workflow_result = self._workflow_engine.try_match(user_input)
        _dur_wf = (time.perf_counter() - ts_wf) * 1000
        if workflow_result is not None and workflow_result.matched:
            # 任务6: 统一层日志（决策点 INFO）
            log_layer_result(
                LAYER_WORKFLOW, DECISION_HIT, trace_id,
                action='orchestrator.process.workflow',
                message='[Workflow] 命中规则: %s, 置信度=%.2f, 耗时=%.2fms' % (
                    workflow_result.intent, workflow_result.confidence,
                    workflow_result.execution_time_ms),
                duration_ms=_dur_wf,
                score=workflow_result.confidence,
                intent=workflow_result.intent,
                confidence=workflow_result.confidence,
                execution_time_ms=workflow_result.execution_time_ms,
            )
            emit_route_decision(LAYER_WORKFLOW, DECISION_HIT, trace_id,
                                message='[规则层] 命中 workflow 规则',
                                basis_extra={'intent': workflow_result.intent,
                                             'confidence': workflow_result.confidence})
            self._memory.score_and_save_message("user", user_input)
            self._memory.score_and_save_message("assistant", workflow_result.output)
            if trace_id:
                trace_store.end_trace(trace_id, workflow_result.output)
            _record_intent_layer("rule")
            return ResponseBuilder.workflow_result(
                output=workflow_result.output,
                intent=workflow_result.intent,
                confidence=workflow_result.confidence,
            ).to_dict()
        # 未命中（中间结果）→ DEBUG
        log_layer_result(
            LAYER_WORKFLOW, DECISION_MISS, trace_id,
            level=logging.DEBUG,
            action='orchestrator.process.workflow',
            message='[Workflow] 未命中规则',
            duration_ms=_dur_wf,
        )
        if trace_id:
            trace_store.add_span(trace_id, TraceSpan(
                span_id=f"{trace_id}_workflow",
                operation="workflow_match",
                start_time=_ts_wf_wall, end_time=time.time(),
                duration_ms=_dur_wf,
                status="no_match",
            ))

        # ── 第二步：感知 + 行为能力检查 ──
        readings = self.check_health()
        body_status = self._build_body_status(readings)

        # V2: LifeTrace 记录用户输入
        if self._v2_lifetrace and self._trace_recorder:
            timestamp = datetime.now(timezone.utc).isoformat()
            self._trace_recorder.record_chat(
                role="user", content=user_input,
                metadata={"interaction_id": self._interaction_count, "timestamp": timestamp},
            )

        # V2: 人格蒸馏增量更新
        if self._v2_distillation and self._persona_extractor:
            ts = datetime.now(timezone.utc).isoformat()
            self._persona_extractor.update_incremental({
                "role": "user", "content": user_input, "timestamp": ts,
            })

        # 行为能力 + Persona 双重拒绝检查
        can_execute, reject_reason = self._behavior.can_execute(user_input)
        if self._v2_persona and self._persona_injector:
            persona_reject, persona_reason = self._persona_injector.should_refuse_task(user_input)
            if persona_reject and not can_execute:
                reject_reason = f"{reject_reason}；{persona_reason}"
            elif persona_reject:
                can_execute, reject_reason = False, persona_reason

        if not can_execute:
            response = self._build_reject_response(reject_reason, readings)
            self._memory.save_log("task_rejected", {
                "reason": reject_reason,
                "mode": self._current_mode.value,
                "input_preview": user_input[:100],
            })
            if self._v2_lifetrace and self._trace_recorder:
                self._trace_recorder.record_chat(
                    role="assistant", content=response,
                    metadata={"rejected": True, "reason": reject_reason},
                )
            # 任务6: 最终路由决策（行为能力拒绝）
            emit_route_decision(LAYER_BEHAVIOR, DECISION_REJECT, trace_id,
                                message='[行为能力] 任务被拒绝',
                                basis_extra={'reason': (reject_reason or "")[:200]})
            if trace_id:
                trace_store.end_trace(trace_id, response)
            return ResponseBuilder.rejection(
                reject_reason, self._current_mode.value
            ).to_dict()

        # ── 第二步半：DST 指代消解（省略句补全）──
        # 【变易】从上一轮对话状态继承关键词/意图，将"那个呢"/"然后呢"等
        #         省略句补全为完整查询，使前序规则层和语义层能正确匹配。
        #         补全后的输入仅用于路由决策，LLM 仍用原始输入。
        # 【变易】向量置信度：若 SkillLoader 的 vector_adapter 已"热"（语义层跑过），
        #         注入 DST 做软门控；未热则走纯正则（不强制拉起模型，守性能）。
        routing_input = user_input
        try:
            from agent.orchestrator.dialog_state import get_dialog_state
            _dst = get_dialog_state(_sid)
            # 注入已初始化的 vector_adapter（仅当热，避免冷启动延迟）
            try:
                from agent.state_manager import get_skills_mgmt_service
                _svc = get_skills_mgmt_service()
                if _svc and _svc.loader and getattr(_svc.loader, "_vector_adapter", None) is not None:
                    _dst.vector_adapter = _svc.loader._vector_adapter
            except Exception:
                pass
            _augmented = _dst.resolve(user_input)
            _is_ellipsis = _dst.is_ellipsis_query(user_input)
            _sim = getattr(_dst, 'last_similarity', None)
            _sim_msg = ('%.4f' % _sim) if isinstance(_sim, float) else 'N/A'
            if _augmented:
                # 【不易】意图路由前详细日志：记录 DST 补全前后输入 + 向量相似度
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.dst', 'trace_id_ctx': trace_id,
                    'message': '[DST] 省略句补全: "%s" → "%s" (sim=%s, turn=%d)' % (user_input, _augmented, _sim_msg, _dst.turn_count),
                    'original_input': user_input,
                    'augmented_input': _augmented,
                    'similarity': _sim,
                    'turn': _dst.turn_count,
                    'result': 'augmented'}))
                routing_input = _augmented
            elif _is_ellipsis:
                # 省略句但被门控拒绝/无上下文 — 记录便于排查为何未补全
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.dst', 'trace_id_ctx': trace_id,
                    'message': '[DST] 省略句未补全: "%s" (sim=%s, turn=%d, 用原始输入路由)' % (user_input, _sim_msg, _dst.turn_count),
                    'original_input': user_input,
                    'augmented_input': None,
                    'similarity': _sim,
                    'turn': _dst.turn_count,
                    'result': 'rejected_or_no_context'}))
            # 状态回写（intent/skill/keywords/user_input）统一由 _update_dst_after_route
            # 在路由后处理，此处不再直接写 last_keywords（消除笨拙直写）
        except Exception as _dst_e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.dst.error', 'message': '[DST] 补全失败，用原始输入: %s' % (_dst_e,)}))

        # ── 第三步：意图路由 + 模板匹配（零 LLM 消耗）──
        # D7 前置：planning_mode（显式 planning_mode=True 或自动复杂任务判定）时，
        # 跳过模板直答/拒识提前 return，强制下沉规划引擎（模板命中会提前 return，
        # 否则显式规划入口在"你好"类低复杂度输入上不可达；拒识同理，复杂任务不拒识）
        _planning_mode = bool(kwargs.get("planning_mode", False)) or \
            (self._planning_enabled and self._planner and self._needs_planning(user_input))
        try:
            from agent.response_workflows import (
                IntentRouter, ResponseTemplates, Confidence,
            )
            intent, confidence = IntentRouter.classify(routing_input)
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '[路由] 意图=%s, 置信度=%s (routing_input="%s")' % (intent, confidence, routing_input[:40])}))

            # 【不易】路由后回写 DST 状态（intent/user_input/keywords），
            # 供下一轮指代消解继承；原注释承诺的 _update_dst_after_route 落地
            # 【变易】省略句（routing_input != user_input，即本轮已发生 DST 补全）
            #         仅回写 intent，keywords/user_input 传 None 保留上一轮真实查询，
            #         守"省略句不得覆盖上一轮真实查询关键词"（与 funnel 回归对齐，
            #         修复连续省略句互相污染：'那个呢'→'然后呢' 的级联问题）
            if routing_input != user_input:
                self._update_dst_after_route(intent, None, None, session_id=_sid)
            else:
                self._update_dst_after_route(intent, None, user_input, session_id=_sid)

            is_follow_up = MessageHandler.is_follow_up({
                'text': user_input,
                'last_was_template': getattr(self, '_last_was_template', False),
                'confidence': confidence,
                'session_id': _sid,
            })
            dissatisfaction = MessageHandler.detect_dissatisfaction(user_input)
            # 【排查】追问/不满判定依据（DEBUG 输出判定输入与结果，便于排查
            # "为什么没走模板层/为什么走了模板层"的中间结果异常）
            logger.debug(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator.process.template.decision',
                'trace_id_ctx': trace_id,
                'message': '[模板层] 判定依据: is_follow_up=%s dissatisfaction=%s last_was_template=%s confidence=%s' % (
                    is_follow_up, dissatisfaction, getattr(self, '_last_was_template', False),
                    getattr(confidence, 'name', str(confidence))),
                'is_follow_up': is_follow_up,
                'dissatisfaction': dissatisfaction,
                'last_was_template': getattr(self, '_last_was_template', False),
                'confidence': getattr(confidence, 'name', str(confidence)),
            }))
            if dissatisfaction:
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.llm', 'message': '[路由] 检测到用户不满/纠正，降级到 LLM'}))
                is_follow_up = True
            if is_follow_up:
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.llm', 'message': '[路由] 检测到模板后追问，降级到 LLM'}))
                self._last_was_template = False

            if not is_follow_up and not _planning_mode:
                template_response = ResponseTemplates.for_intent(
                    intent, confidence=confidence,
                    hour=datetime.now().hour,
                )
                if template_response:
                    # 任务6: 统一层日志（模板层命中, 决策点 INFO）
                    log_layer_result(
                        LAYER_TEMPLATE, DECISION_HIT, trace_id,
                        action='orchestrator.process.llm',
                        message='[路由] 使用本地模板，跳过 LLM 调用 (intent=%s, confidence=%s)' % (
                            intent, confidence.name if hasattr(confidence, 'name') else confidence),
                        duration_ms=0.0,
                        score=getattr(confidence, 'value', None),
                        intent=intent,
                        confidence=confidence.name if hasattr(confidence, 'name') else str(confidence),
                    )
                    emit_route_decision(
                        LAYER_TEMPLATE, DECISION_HIT, trace_id,
                        message='[模板层] 模板命中跳过 LLM',
                        basis_extra={
                            'intent': intent,
                            'confidence': confidence.name if hasattr(confidence, 'name') else str(confidence),
                        },
                    )
                    self._set_thinking_mode("instinct")
                    response = template_response
                    self._last_was_template = True
                    self._last_context_warning = None
                    self._memory.score_and_save_message("user", user_input)
                    self._memory.score_and_save_message("assistant", response)
                    try:
                        self._memory.infer_working_memory(user_input, response)
                    except Exception:
                        pass
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '[路由] 模板回复完成 (#%d)' % (self._interaction_count,)}))
                    if trace_id:
                        _ts_tpl_wall = time.time()  # 模板 span 时间戳（墙上时钟, 与耗时计时不混用）
                        trace_store.add_span(trace_id, TraceSpan(
                            span_id=f"{trace_id}_template",
                            operation="template_reply",
                            start_time=_ts_tpl_wall,
                            end_time=time.time(),
                            duration_ms=0.0,
                            status="success",
                            metadata={"intent": intent,
                                      "confidence": confidence.name},
                        ))
                        trace_store.end_trace(trace_id, response)
                    _record_intent_layer("template")
                    return ResponseBuilder.success(response).to_dict()
                # 【排查】模板层查表未命中原因（DEBUG 记录 intent 查表结果与下沉方向，
                # 便于排查"为何没走模板层"——是意图未知，还是模板库无对应意图）
                logger.debug(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.process.template.miss',
                    'trace_id_ctx': trace_id,
                    'message': '[模板层] 未命中: intent=%s confidence=%s（for_intent 返回 None, 继续下沉 工作流学习层→语义层）' % (
                        intent, getattr(confidence, 'name', str(confidence))),
                    'intent': intent,
                    'confidence': getattr(confidence, 'name', str(confidence)),
                    'follow_up': is_follow_up,
                    'routing_input': (routing_input or '')[:80],
                }))
        except ImportError as _ie:
            # 【不易】不再静默吞错：response_workflows 缺失意味着模板语义层失效，
            # 所有意图将直落 LLM，违反三层漏斗架构。输出 WARNING 告警便于排查。
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.route.import_error', 'message': '[路由] response_workflows 导入失败，模板语义层失效，全部降级到 LLM: %s' % (_ie,)}))
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.llm', 'message': '[路由] 路由失败，降级到 LLM: %s' % (e,)}))
        self._last_was_template = False

        # ── 第三步零：工作流学习层匹配（自动闭环 v1，0 Token 短路）──
        # 【变易】本地优先：模板层未命中后、语义层之前，尝试命中并执行 learned workflow。
        #         命中且成功 → 短路返回（跳过 LLM，0 Token）；未命中/失败/异常 → 降级语义层。
        #         用 DST 补全后的 routing_input 匹配（省略句需补全才能命中 TF-IDF 索引）。
        #         【不易】工作流执行是真实工具调用（有副作用），置于行为能力检查之后，
        #         可被 persona/行为拒绝先行拦截；任何异常不影响主链路。
        _wfl_cfg_ = self._load_workflow_learning_layer_config()
        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.enter', 'trace_id_ctx': trace_id,
            'message': '[工作流层] 进入拦截: enabled=%s min_score=%.2f input=%r' % (
                _wfl_cfg_['enabled'], float(_wfl_cfg_['min_score']), (routing_input or '')[:60])}))
        wf_learning_result = self._workflow_learning_layer_match(routing_input, trace_id)

        # 任务6: 统一降级路径日志（命中与否，本层都要明确退出方向，便于链路追踪）
        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.exit', 'trace_id_ctx': trace_id,
            'message': '[工作流层] 退出: hit=%s wf=%s elapsed_ms=%s → 后续路径=%s' % (
                bool(wf_learning_result is not None),
                (wf_learning_result or {}).get('workflow_id', '-'),
                (wf_learning_result or {}).get('elapsed_ms', '-'),
                '短路返回(跳过LLM)' if wf_learning_result is not None else '降级→语义层(SkillLoader)' )}))

        # TASK-S9-01: 工作流层「工具执行素材」透传槽 —— 非空时本层不短路，
        # 而是把已执行的工具结果作为**素材**下沉给 LLM 生成答案（坏形态①修复）。
        _wf_material: str = ""
        _wf_allow_tools: bool = True

        if wf_learning_result is not None:
            _wf_user_text = _workflow_user_facing_text(wf_learning_result)
            if _wf_user_text is None:
                # ── 坏形态①：工作流 output 是**工具原始载荷**（dict/JSON/repr）──
                # 真机实测「帮我列出当前工作目录下的文件」→ response 是 list_directory
                # 原始返回值的 Python repr（36074 字符）。工具结果只是素材，
                # 不得当作最终答案直接回吐 ⇒ 不短路，改由 LLM 转述成自然语言答案。
                _wf_material = _render_workflow_material(wf_learning_result)
                # 工作流已真实执行过工具 ⇒ 记入本轮 tool_steps（验收判据 4）；
                # 同时**关闭本轮的再次工具调用**，避免同一副作用被执行两次。
                _wf_allow_tools = False
                _wf_steps = _workflow_turn_steps(wf_learning_result)
                if _wf_steps:
                    self._set_turn_state(_sid, tool_steps=_wf_steps)
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.wfl.material_not_answer',
                    'trace_id_ctx': trace_id,
                    'message': '[工作流层] 命中的 output 是工具原始载荷（%d 字符），'
                               '不作为答案回吐 → 转 LLM 生成答案（wf=%s, 工具=%s）' % (
                                   len(str(wf_learning_result.get('raw_output') or '')),
                                   wf_learning_result.get('workflow_id'),
                                   wf_learning_result.get('step_tools')),
                }))
                emit_route_decision(
                    LAYER_WORKFLOW_LEARNING, DECISION_PASS, trace_id,
                    message='[工作流层] 命中但产出为工具载荷（素材），下沉 LLM 转述: wf=%s' % (
                        wf_learning_result['workflow_id'],),
                    basis_extra={
                        'workflow_id': wf_learning_result['workflow_id'],
                        'workflow_name': wf_learning_result['workflow_name'],
                        'score': wf_learning_result['score'],
                        'steps_executed': wf_learning_result['steps_executed'],
                        'step_tools': wf_learning_result.get('step_tools') or [],
                        'reason': 'workflow_output_is_tool_payload',
                    },
                )

        if wf_learning_result is not None and not _wf_material:
            output_text = _workflow_user_facing_text(wf_learning_result)
            # 任务6: 统一路由决策（命中已在 _workflow_learning_layer_match 内记录层日志）
            emit_route_decision(
                LAYER_WORKFLOW_LEARNING, DECISION_HIT, trace_id,
                message='[工作流层] 命中短路返回: wf=%s score=%.3f' % (
                    wf_learning_result['workflow_id'], wf_learning_result['score']),
                basis_extra={
                    'workflow_id': wf_learning_result['workflow_id'],
                    'workflow_name': wf_learning_result['workflow_name'],
                    'score': wf_learning_result['score'],
                    'confidence': wf_learning_result['confidence'],
                    'steps_executed': wf_learning_result['steps_executed'],
                    'skipped_llm': wf_learning_result['skipped_llm'],
                },
            )

            # 记忆保存（与 WorkflowEngine/模板层/语义层命中分支保持一致）
            self._memory.score_and_save_message("user", user_input)
            self._memory.score_and_save_message("assistant", output_text)
            self._last_was_template = False
            if trace_id:
                trace_store.end_trace(trace_id, output_text)
            _record_intent_layer("workflow_learning")
            return ResponseBuilder.success(
                output_text, msg="handled_by_workflow_learning"
            ).to_dict()

        # ── 第三步半：语义层匹配（SkillLoader RRF 三路融合）──
        # 【变易】语义层接入：规则层(WorkflowEngine)+模板层(IntentRouter)未命中后，
        #         调用 SkillLoader.match 做向量+BM25+TF-IDF 三路 RRF 融合召回。
        #         命中高置信度技能时加载其 instruction（Layer 2）短路返回
        #         （与 WorkflowEngine.output 契约对称，无副作用）；
        #         未命中/异常降级到 LLM（守【不易】主链路稳定性）。
        #   【S9-01】工作流层已执行工具并把结果作为素材下沉时（_wf_material 非空），
        #   不再走语义层/拒识层 —— 素材已在手，直接由 LLM 转述为答案。
        semantic_result = None if _wf_material else self._semantic_layer_match(user_input, trace_id)

        if semantic_result is not None:
            # 语义层命中：短路返回技能 instruction
            output_text = semantic_result["output"]
            # 任务6: 统一层日志（语义层命中已在 _semantic_layer_match 内记录,
            #          此处仅输出最终路由决策 + 决策依据）
            emit_route_decision(
                LAYER_SEMANTIC, DECISION_HIT, trace_id,
                message='[语义层] 命中短路返回: skill=%s score=%.3f method=%s' % (
                    semantic_result['skill_id'], semantic_result['score'],
                    semantic_result['retrieval_method']),
                basis_extra={
                    'skill_id': semantic_result['skill_id'],
                    'score': semantic_result['score'],
                    'retrieval_method': semantic_result['retrieval_method'],
                    'reranked': semantic_result.get('reranked', False),
                    'fallback_used': semantic_result.get('fallback_used', False),
                },
            )

            # 【不易】语义层命中时回写 skill 到 DST（供下一轮"技能继承"分支）
            # 直接 set last_skill，避免再次调用 _update_dst_after_route(update) 导致
            # turn_count 重复递增；intent/user_input/keywords 已在路由后回写过
            try:
                from agent.orchestrator.dialog_state import get_dialog_state
                _dst_sk = get_dialog_state(_sid)
                _dst_sk.last_skill = semantic_result["skill_id"]
            except Exception:
                pass

            # 记忆保存（与 WorkflowEngine/模板层命中分支保持一致）
            self._memory.score_and_save_message("user", user_input)
            self._memory.score_and_save_message("assistant", output_text)
            self._last_was_template = False
            if trace_id:
                trace_store.end_trace(trace_id, output_text)
            return ResponseBuilder.success(
                output_text, msg="handled_by_semantic_layer"
            ).to_dict()

        # ── 第三步三：未知意图拒识检查（任务3）──
        # 【不易】拒识条件：(a) 输入过短 OR (b) 规则层+语义层双未命中且语义最高分 < 阈值
        # 【变易】阈值通过 ORCHESTRATOR_REJECT_THRESHOLD 配置（默认 0.3，与 min_score 解耦）
        # 【简易】软拒识——返回统一文案 + 转人工建议，不抛异常，记录 reject 指标
        import os as _os_reject
        _reject_cfg = self._load_reject_config()
        _reject_min_len = int(_os_reject.environ.get("ORCHESTRATOR_REJECT_MIN_LENGTH", "3"))
        _is_ellipsis = (routing_input != user_input)  # DST 补全过说明是指代句

        # (a) 长度拒识（保留现有逻辑：输入过短且非指代句）
        _len_reject = (not _is_ellipsis and len(user_input.strip()) < _reject_min_len)

        # (b) 语义+规则双未命中拒识（新增：基于 _should_reject 隐式判定）
        # 【S9-01】工作流层已执行工具并下沉素材时（_wf_material 非空），
        # 本轮必然要由 LLM 转述，不适用「双未命中 → 拒识」判定。
        _semantic_reject, _reject_reason = (
            (False, "wf_material: 工作流已执行工具，LLM 转述素材")
            if _wf_material else
            self._should_reject(intent, confidence, semantic_result))
        # 指代句不拒识（DST 已补全，说明有上下文继承，不应判为未知意图）
        if _is_ellipsis:
            _semantic_reject = False

        # 【排查】拒识判定中间结果（DEBUG 记录判定输入/输出，便于排查
        # "为何没拒识/为何拒识"——intent、各层分数、阈值都在此处可见）
        logger.debug(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator.process.reject.decision',
            'trace_id_ctx': trace_id,
            'message': '[拒识] 判定: len_reject=%s semantic_reject=%s reason=%r (intent=%s confidence=%s is_ellipsis=%s) → %s' % (
                _len_reject, _semantic_reject, (_reject_reason or '')[:80],
                intent, getattr(confidence, 'name', str(confidence)), _is_ellipsis,
                '拒识' if (_len_reject or _semantic_reject) else '放行→LLM'),
            'len_reject': _len_reject,
            'semantic_reject': _semantic_reject,
            'reject_reason': (_reject_reason or '')[:200],
            'intent': intent,
            'confidence': getattr(confidence, 'name', str(confidence)),
            'is_ellipsis': _is_ellipsis,
            'reject_threshold': _reject_cfg['threshold'],
            'final': 'reject' if (_len_reject or _semantic_reject) else 'pass_to_llm',
        }))

        if not _planning_mode and (_len_reject or _semantic_reject):
            _reject_type = "input_too_short" if _len_reject else "semantic_miss"
            _record_intent_layer("reject")
            # 【不易】拒识日志记录原因与各层分数（intent/confidence/semantic_result/threshold）
            logger.warning(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator.process.reject',
                'trace_id_ctx': trace_id,
                'message': '[拒识] %s: %s' % (_reject_type, _reject_reason),
                'reject_type': _reject_type,
                'intent': intent,
                'confidence': str(confidence),
                'semantic_result': semantic_result,
                'reject_threshold': _reject_cfg['threshold'],
                'input_length': len(user_input.strip()),
                'is_ellipsis': _is_ellipsis,
            }))
            # 任务6: 统一层日志（拒识层 WARNING）+ 最终路由决策（拒识）
            log_layer_result(
                LAYER_REJECT, DECISION_REJECT, trace_id,
                level=logging.WARNING,
                action='orchestrator.process.reject',
                message='[拒识] %s: %s' % (_reject_type, _reject_reason),
                duration_ms=0.0,
                reject_type=_reject_type,
                intent=intent,
                confidence=str(confidence),
                semantic_result=semantic_result,
                reject_threshold=_reject_cfg['threshold'],
            )
            emit_route_decision(
                LAYER_REJECT, DECISION_REJECT, trace_id,
                message='[拒识] 未知意图软拒识',
                basis_extra={
                    'reject_type': _reject_type,
                    'reason': (_reject_reason or "")[:200],
                    'intent': intent,
                    'confidence': str(confidence),
                    'reject_threshold': _reject_cfg['threshold'],
                },
            )
            _reject_msg = _REJECT_MSG  # 模块级常量，供测试 import 消除同源复制
            if trace_id:
                trace_store.end_trace(trace_id, _reject_msg, status="rejected")
            return ResponseBuilder.success(_reject_msg).to_dict()

        # ── 第三步三半：规划引擎接线（TASK-01 D7 接线，LLM 调用前）──
        # 【不易】wire_enabled=false（默认）时本分支整体 inert，生产行为与现状逐字节等价；
        #         仅当 wire_enabled=true 且任务复杂度 ≥ wire_min_complexity 才走规划；
        #         规划成功 → response 由 PlanningCore.chat() 生成并跳过 LLM 调用，
        #         同时抑制旧"第四步半"规划段（_planning_mode=False）防双规划；
        #         规划失败/超时/空响应 → 静默回退原 LLM 路径（守主链路稳定）。
        # ── TASK-S3-01（消费 S2-01 遗留 #2 / S2-03 遗留 #1）：任务级统一 Trace 起点上提 ──
        # 【不易】原先 `_begin_unified_task_trace()` 只存在于 LLM 段的 try/finally 内，而
        #         wire 规划成功的任务**跳过整个 LLM 段**，于是既无任务级 Trace 也无
        #         `task.closed` 埋点 → 该路径任务不进 ACR 分母（S2-03 结案报告 §5 #1 实测）。
        #         现把起点上提到 wire 段之前，两条**互斥**路径各自在唯一收口点结束：
        #         LLM 段 try/finally（原 :1169）与 wire 成功分支末尾；分流开关
        #         `_wire_planning_used` 为二值 ⇒ 恒有且仅有一次开闭，无重复开闭。
        # 【简易】默认（wire_enabled=false）时二者之间仅有 inert 的 wire 判定代码，
        #         行为与原实现等价。
        _unified_task_trace_id = _begin_unified_task_trace(
            kwargs.get("session_id"), trace_id)
        _unified_status = "success"
        _unified_error_code = ""
        _wire_cfg = self._load_planning_wire_config()
        _wire_planning_used = False
        _wire_plan_result = None
        # 【排查】wire 链路追踪 ID：入口绑定一次（优先复用 process trace_id，无则 _trace_id() 兜底），
        #         出口所有日志（成功/三路回退）统一携带，grep wire_trace_id 即可还原完整 wire 调用链
        _wire_trace_id = trace_id or _trace_id()
        # 【排查】wire 入口判定日志：开关开启时 INFO（灰度期"为什么走/没走规划"全量可观测），
        #         开关关闭时 DEBUG（默认路径零噪音）——判定结果复用于后续分支，避免重复计算
        _wire_judged = _judge_wire_complexity(user_input) if _wire_cfg["enabled"] else None
        _wire_meets = _wire_complexity_meets(user_input, _wire_cfg["min_complexity"]) if _wire_cfg["enabled"] else False
        _wire_enter = bool(_wire_cfg["enabled"] and self._planner and _wire_meets)
        # 【排查】复杂度判定明细：命中的复杂/动作关键词与得分，回答"为什么判为 X 级"
        _wire_score, _wire_cx_matches, _wire_act_matches = _wire_complexity_detail(user_input) if _wire_cfg["enabled"] else (None, [], [])
        _wire_ingress_log = log_dict({
            'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.ingress',
            'trace_id_ctx': trace_id,
            'message': '[规划接线] 入口判定: wire_enabled=%s planner_available=%s '
                       'judged_complexity=%s min_complexity=%s meets=%s → %s' % (
                _wire_cfg["enabled"], self._planner is not None, _wire_judged,
                _wire_cfg["min_complexity"], _wire_meets,
                '进入规划引擎' if _wire_enter else '跳过规划（LLM 直答）'),
            'wire_enabled': _wire_cfg["enabled"],
            'planner_available': self._planner is not None,
            'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged,
            'complexity_score': _wire_score,
            'complex_matches': _wire_cx_matches,
            'action_matches': _wire_act_matches,
            'min_complexity': _wire_cfg["min_complexity"],
            'complexity_meets': _wire_meets,
            'enter_wire': _wire_enter,
            'timeout_seconds': float(_wire_cfg["timeout_seconds"]),
        })
        if _wire_cfg["enabled"]:
            logger.info(_wire_ingress_log)
        else:
            logger.debug(_wire_ingress_log)
        if _wire_cfg["enabled"] and self._planner and _wire_meets:
            _ts_wire_pf = time.perf_counter()
            _wire_ctx = {"session_id": kwargs.get("session_id"), "user_input": user_input}
            # 【排查】规划调用开始标记（时间轴起点）：回退日志的 wire_duration_ms 与此对照可还原完整调用链路
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.call.start', 'trace_id_ctx': trace_id, 'message': '[规划接线] 调用 PlanningCore.chat()（超时上限 %.1fs）' % float(_wire_cfg["timeout_seconds"]), 'input_length': len(user_input), 'timeout_seconds': float(_wire_cfg["timeout_seconds"]), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged}))
            try:
                _wire_plan_result = _run_async_in_sync(
                    self._planner.chat(user_input, _wire_ctx),
                    timeout=float(_wire_cfg["timeout_seconds"]),
                )
                if _wire_plan_result is not None and getattr(_wire_plan_result, "response", ""):
                    _wire_planning_used = True
                    _record_intent_layer("planning")
                    response = _wire_plan_result.response
                    _planning_mode = False  # 抑制旧"第四步半"段，避免双规划
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.planning', 'trace_id_ctx': trace_id, 'message': '[规划接线] wire 规划成功（%.1fms），跳过 LLM 调用' % ((time.perf_counter() - _ts_wire_pf) * 1000,), 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'response_length': len(response) if response else 0, 'timeout_seconds': float(_wire_cfg["timeout_seconds"]), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged}))
                else:
                    # 空响应回退：区分 None / 空字符串，info 级记录 PlanResult 结构与输入上下文（灰度期全量可排查），warning 保留为降级决策记录
                    _wire_plan_type = type(_wire_plan_result).__name__ if _wire_plan_result is not None else 'None'
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.fallback.detail', 'trace_id_ctx': trace_id, 'message': '[规划接线] 空响应详情: result_type=%s response=%r 输入=%r' % (_wire_plan_type, getattr(_wire_plan_result, 'response', None), user_input[:200]), 'fallback_reason': 'plan_result_is_none' if _wire_plan_result is None else 'empty_response', 'result_type': _wire_plan_type, 'result_attrs': {k: str(getattr(_wire_plan_result, k, ''))[:200] for k in ('response', 'steps', 'plan', 'summary', 'reason') if hasattr(_wire_plan_result, k)}, 'input_preview': user_input[:200], 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged, 'timeout_seconds': float(_wire_cfg["timeout_seconds"])}))
                    logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.fallback', 'trace_id_ctx': trace_id, 'message': '[规划接线] 规划结果为空，回退 LLM 直答（result_is_none=%s）' % (_wire_plan_result is None,), 'fallback_reason': 'plan_result_is_none' if _wire_plan_result is None else 'empty_response', 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged, 'timeout_seconds': float(_wire_cfg["timeout_seconds"])}))
            except asyncio.TimeoutError:
                # 逃生通道-超时：str(TimeoutError) 为空串，需显式超时文案与 is_timeout 标识（区别于一般异常）
                # info 级记录超时上下文（输入预览/会话上下文/实际耗时），warning 保留为降级决策记录
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.fallback.detail', 'trace_id_ctx': trace_id, 'message': '[规划接线] 超时详情: 输入=%r 上下文=%s 实际耗时=%.1fms 上限=%.1fs' % (user_input[:200], {k: (str(v)[:200] if v else v) for k, v in _wire_ctx.items()}, (time.perf_counter() - _ts_wire_pf) * 1000, float(_wire_cfg["timeout_seconds"])), 'fallback_reason': 'timeout', 'is_timeout': True, 'input_preview': user_input[:200], 'wire_ctx': {k: (str(v)[:200] if v else v) for k, v in _wire_ctx.items()}, 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged, 'timeout_seconds': float(_wire_cfg["timeout_seconds"])}))
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.fallback', 'trace_id_ctx': trace_id, 'message': '[规划接线] 规划超时（上限 %.1fs），回退 LLM 直答' % float(_wire_cfg["timeout_seconds"]), 'fallback_reason': 'timeout', 'is_timeout': True, 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged, 'timeout_seconds': float(_wire_cfg["timeout_seconds"])}))
            except Exception as e:
                # 逃生通道-异常：完整记录原因链 + 调用耗时
                # info 级记录完整 traceback 尾部 + 输入/上下文（定位根因），warning 保留为降级决策记录
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.fallback.detail', 'trace_id_ctx': trace_id, 'message': '[规划接线] 异常详情: error_type=%s error=%r 输入=%r' % (type(e).__name__, str(e)[:300], user_input[:200]), 'fallback_reason': 'exception', 'is_timeout': False, 'error': str(e)[:300], 'error_type': type(e).__name__, 'traceback_tail': __import__('traceback').format_exc()[-4000:], 'input_preview': user_input[:200], 'wire_ctx': {k: (str(v)[:200] if v else v) for k, v in _wire_ctx.items()}, 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged, 'timeout_seconds': float(_wire_cfg["timeout_seconds"])}))
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wire.fallback', 'trace_id_ctx': trace_id, 'message': '[规划接线] 规划失败，回退 LLM 直答: %s' % (e,), 'fallback_reason': 'exception', 'is_timeout': False, 'wire_duration_ms': round((time.perf_counter() - _ts_wire_pf) * 1000, 1), 'error': str(e)[:200], 'error_type': type(e).__name__, 'wire_trace_id': _wire_trace_id, 'judged_complexity': _wire_judged, 'timeout_seconds': float(_wire_cfg["timeout_seconds"])}))

        # ── 第四步：LLM 调用（TASK-01 wire 规划成功时跳过，response 已由规划引擎生成）──
        if not _wire_planning_used:
            _record_intent_layer("llm")
            # 【变易】耗时用 perf_counter 配对计时; ts_llm（墙上时钟）仅供 TraceSpan 时间戳
            _ts_llm_pf = time.perf_counter()
            ts_llm = time.time()
            # ── TASK-S2-01：任务级统一 Trace 上下文（工具链 TraceContext 透传起点）──
            # TASK-S3-01：起点已上提至 wire 段之前（见上方注释），此处不再重复开启；
            #             `_unified_task_trace_id` / `_unified_status` / `_unified_error_code`
            #             由外层统一持有。
            try:
                if self._v2_lifetrace and self._trace_recorder:
                    # V2 路径：Persona 系统 + ToolCallingService
                    # 会话元数据经 kwargs 显式传递，避免依赖实例全局 _session_id（并发安全）
                    # TASK-S9-01: extra_material/allow_tools 透传工作流层的工具执行素材
                    response = self._call_llm_v2(
                        user_input, body_status,
                        session_id=kwargs.get("session_id"),
                        session_mgr=kwargs.get("session_mgr"),
                        extra_material=_wf_material,
                        allow_tools=_wf_allow_tools,
                    )
                else:
                    # 标准路径（TASK-S9-01: 显式传 session_id，本轮状态按会话写入）
                    response = self._call_llm(
                        user_input, body_status, session_id=_sid,
                        extra_material=_wf_material,
                        allow_tools=_wf_allow_tools)
            except Exception as e:
                # TASK-S2-01：任务级 Trace 标记失败（供 finally 落账）
                _unified_status = "error"
                _unified_error_code = type(e).__name__
                # 【TD-1】LLM 调用失败独立计层（llm_error 为 llm 的失败子指标）
                # llm（L507，INV-4 调用前埋点）计"尝试"；llm_error 计"失败"，
                # 成功路径不记 llm_error，面板 10 用 llm_error/llm 计算错误率
                _record_intent_layer("llm_error")
                _llm_err_ms = (time.perf_counter() - _ts_llm_pf) * 1000
                logger.error(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.fail', 'message': '[FAIL] 对话处理异常: %s' % (e,), 'error': str(e)}))
                tb_str = __import__('traceback').format_exc()
                logger.error(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '堆栈:\n%s' % (tb_str,), 'error': str(tb_str)}))
                # 任务6: 统一层日志（LLM 错误）+ 最终路由决策（错误）
                log_layer_result(
                    LAYER_LLM, DECISION_ERROR, trace_id,
                    level=logging.ERROR,
                    action='orchestrator.process.llm',
                    message='[LLM] 调用失败: %s' % (e,),
                    duration_ms=_llm_err_ms,
                    error=str(e)[:200],
                )
                emit_route_decision(
                    LAYER_LLM, DECISION_ERROR, trace_id,
                    message='[LLM] 调用异常，返回错误响应',
                    basis_extra={'error': str(e)[:200]},
                )
                if trace_id:
                    trace_store.end_trace(trace_id, str(e)[:200], status="error")
                if _MONITORING_AVAILABLE:
                    collector.increment_counter("count.digital_life.chat.error")
                    collector.increment_counter("count.digital_life.error.total")
                    if self._error_reporter:
                        try:
                            self._error_reporter.report_error(
                                error=e, level=AlertLevel.ERROR,
                                context={
                                    'user_input': user_input[:200],
                                    'trace_id': trace_id,
                                    'interaction_count': self._interaction_count,
                                    'session_id': _sid,
                                },
                            )
                            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.error_reported', 'trace_id_ctx': trace_id, 'message': '[OK] 错误已自动上报'}))
                        except Exception as report_error:
                            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.error_report_failed', 'trace_id_ctx': trace_id, 'error': str(report_error), 'message': '错误上报失败'}))
                return ResponseBuilder.error(
                    "抱歉，处理您的请求时遇到了问题：%s" % e
                ).to_dict()
            finally:
                # TASK-S2-01：任务主 Trace 落账（含早退/异常路径，无 ContextVar 泄漏）
                # TASK-S2-03：同一收口点补 task.closed 埋点（ACR 分母来源）
                _end_unified_task_trace(
                    _unified_task_trace_id, _unified_status, _unified_error_code,
                    user_input)
            llm_duration_ms = (time.perf_counter() - _ts_llm_pf) * 1000
        else:
            # wire 规划成功：跳过 LLM 调用与置信度兜底（规划结果视为高置信度）
            ts_llm = time.time()
            llm_duration_ms = 0.0
            # ── TASK-S3-01（消费 S2-01 遗留 #2 / S2-03 遗留 #1）：wire 规划成功路径的
            #    任务级统一 Trace 收口点。与 LLM 段 finally 互斥（`_wire_planning_used`
            #    为二值开关），故本任务恒有且仅有一次开闭 —— 该路径任务自此产生
            #    任务级 Trace 与 `task.closed`，进入 ACR 分母。──
            _end_unified_task_trace(
                _unified_task_trace_id, _unified_status, _unified_error_code,
                user_input)

        # ── LLM 置信度校验（任务3：基于响应质量的启发式校验 + 低置信度降级）──
        # 【简易】空/过短/错误标记 → 低置信度；正常响应 → high
        # 【变易】低置信度直接返回兜底文案（含转人工建议），不调用 HITL 异步审批
        #         未来可扩展为 LLM 自评 confidence 字段或工具调用成功率后验启发式
        _llm_confidence, _low_reason = _judge_llm_confidence(response)  # 模块级函数，供测试 import
        # 【日志】置信度判定过程（DEBUG 级别，记录触发 low 的具体原因便于排查）
        logger.debug(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator.process.llm.confidence_judge',
            'trace_id_ctx': trace_id,
            'message': '[LLM] 置信度判定: %s (reason=%s, response_length=%d, llm_duration=%.2fms)' % (
                _llm_confidence, _low_reason, len(response) if response else 0, llm_duration_ms
            ),
            'llm_confidence': _llm_confidence,
            'low_reason': _low_reason,
            'response_length': len(response) if response else 0,
            'llm_duration_ms': round(llm_duration_ms, 2),
        }))
        logger.info(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator.process.llm.confidence',
            'trace_id_ctx': trace_id,
            'message': '[LLM] 置信度=%s, 耗时=%.2fms, 响应长度=%d' % (
                _llm_confidence, llm_duration_ms, len(response) if response else 0
            ),
            'llm_confidence': _llm_confidence,
            'llm_duration_ms': round(llm_duration_ms, 2),
            'response_length': len(response) if response else 0,
        }))
        # 任务6: 统一层日志（LLM 层决策点, 含耗时 + 置信度作为决策依据）
        log_layer_result(
            LAYER_LLM, DECISION_SUCCESS, trace_id,
            message='[LLM] 调用完成, 置信度=%s' % _llm_confidence,
            duration_ms=llm_duration_ms,
            llm_confidence=_llm_confidence,
            low_reason=_low_reason,
            response_length=len(response) if response else 0,
        )

        # 【不易】低置信度触发兜底回复（任务3）：返回统一文案 + 转人工建议
        # 提前 return 跳过 OutputGuard/反思/向量记忆（低质量响应无需反思和持久化向量）
        # 但仍保存到对话记忆（便于后续分析低置信度场景）
        # TASK-01：wire 规划成功时跳过置信度兜底（规划结果视为高置信度，不降级）
        if not _wire_planning_used and _llm_confidence == "low":
            logger.warning(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator.process.llm.low_confidence_fallback',
                'trace_id_ctx': trace_id,
                'message': '[LLM] 低置信度响应，返回兜底文案 + 转人工建议',
                'original_response_preview': (response[:100] if response else ""),
                'llm_duration_ms': round(llm_duration_ms, 2),
            }))
            _record_intent_layer("llm_low_confidence_fallback")
            # 任务6: 最终路由决策（LLM 低置信度降级兜底）
            emit_route_decision(
                LAYER_LLM, DECISION_FALLBACK, trace_id,
                message='[LLM] 低置信度降级兜底',
                basis_extra={
                    'llm_confidence': _llm_confidence,
                    'low_reason': (_low_reason or "")[:200],
                    'llm_duration_ms': round(llm_duration_ms, 2),
                },
            )
            _fallback_msg = _FALLBACK_MSG  # 模块级常量，供测试 import 消除同源复制
            # 兜底响应仍走对话记忆保存（便于后续分析低置信度场景）
            self._memory.score_and_save_message("user", user_input)
            self._memory.score_and_save_message("assistant", _fallback_msg)
            if trace_id:
                trace_store.end_trace(trace_id, _fallback_msg, status="low_confidence_fallback")
            return ResponseBuilder.success(_fallback_msg).to_dict()

        # ── 第四步半：规划引擎策略增强（D7 接入，LLM 之上的策略层）──
        # 【不易】复用四层路由判定结果（语义层判定"复杂任务"或显式 planning_mode=True），
        #         不新增独立路由；规划响应仍进入既有 OutputGuard/记忆/反思/追踪链路。
        # 【变易】逃生通道：规划失败/超时/预算超限/空响应 → 回退原 LLM 直答（下方 response 保留）。
        # 【简易】get_stats() 仍暴露给状态面板（规划引擎能力不变），占位文本逻辑已移除。
        planning_mode = _planning_mode
        # 逃生通道依据：规划是否成功覆盖（供返回 metadata 携带 used_planning/plan_summary）
        _planning_used = False
        plan_result = None
        # 【排查】D7 规划入口判定日志（灰度开关/组件可用性/超时预算全量可观测，
        #         方便定位"为什么没走规划/为什么走了规划"）
        _planning_cfg = getattr(self, "_config", None) or getattr(self, "config", None) or {}
        _planning_cfg = _planning_cfg.get("planning") or {}
        _plan_timeout = float(_planning_cfg.get("timeout_seconds", 30))
        _enter_planning = bool(planning_mode and self._planner)
        logger.info(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator.process.planning.ingress',
            'trace_id_ctx': trace_id,
            'message': '[规划] 入口判定: planning_mode=%s planner_available=%s planning_enabled=%s → %s' % (
                planning_mode, self._planner is not None, getattr(self, '_planning_enabled', False),
                '进入规划引擎' if _enter_planning else '跳过规划（LLM 直答）'),
            'planning_mode': planning_mode,
            'planning_enabled': getattr(self, '_planning_enabled', False),
            'planner_available': self._planner is not None,
            'complexity_threshold': getattr(self, '_complexity_threshold', None),
            'timeout_seconds': _plan_timeout,
            'max_iterations': _planning_cfg.get('max_iterations', None),
            'enter_planning': _enter_planning,
        }))
        if planning_mode and self._planner:
            _ts_plan_pf = time.perf_counter()
            _plan_ctx = {"session_id": kwargs.get("session_id"), "user_input": user_input}
            try:
                plan_result = _run_async_in_sync(
                    self._planner.chat(user_input, _plan_ctx), timeout=_plan_timeout
                )
                _plan_dur_ms = (time.perf_counter() - _ts_plan_pf) * 1000
                if plan_result is not None and getattr(plan_result, "response", ""):
                    # 规划成功：其响应覆盖 LLM 直答结果，进入既有后链路
                    _record_intent_layer("planning")
                    _planning_used = True
                    response = plan_result.response
                    logger.info(log_dict({
                        'module_name': 'orchestrator',
                        'action': 'orchestrator.process.planning',
                        'trace_id_ctx': trace_id,
                        'message': '[规划] 复杂任务由规划引擎处理完成（used_planning=%s, %.2fms）' % (
                            bool(getattr(plan_result, 'used_planning', False)), _plan_dur_ms),
                        'used_planning': bool(getattr(plan_result, 'used_planning', False)),
                        'plan_id': (getattr(plan_result, 'plan', None).id
                                    if getattr(plan_result, 'plan', None) else None),
                        'response_length': len(response) if response else 0,
                        'planning_duration_ms': round(_plan_dur_ms, 2),
                    }))
                else:
                    # 空响应/无结果 → 回退原 LLM 直答
                    _fallback_reason = 'plan_result_is_none' if plan_result is None else 'empty_response'
                    logger.warning(log_dict({
                        'module_name': 'orchestrator',
                        'action': 'orchestrator.process.planning.fallback',
                        'trace_id_ctx': trace_id,
                        'message': '[规划] 规划结果为空，回退 LLM 直答 (reason=%s, %.2fms)' % (
                            _fallback_reason, _plan_dur_ms),
                        'fallback_reason': _fallback_reason,
                        'planning_duration_ms': round(_plan_dur_ms, 2),
                    }))
            except Exception as e:
                # 逃生通道：规划失败/超时/异常 → 回退原 LLM 直答响应
                _plan_dur_ms = (time.perf_counter() - _ts_plan_pf) * 1000
                logger.warning(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.process.planning.fallback',
                    'trace_id_ctx': trace_id,
                    'message': '[规划] 规划调用失败/超时，回退 LLM 直答: %s (%.2fms)' % (e, _plan_dur_ms),
                    'error': str(e)[:200],
                    'error_type': type(e).__name__,
                    'timeout_seconds': _plan_timeout,
                    'planning_duration_ms': round(_plan_dur_ms, 2),
                }))

        # ── 第五步：OutputGuard 输出安全检查（PII 遮盖）──
        # 【变易】耗时用 perf_counter 配对计时
        _ts_og = time.perf_counter()
        output_result = self._output_guard.check(response)
        _dur_og = (time.perf_counter() - _ts_og) * 1000
        if output_result.modified:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.guard', 'message': '[Guard] 🔒 输出已过滤，遮盖字段: %s' % (', '.join(output_result.redacted_fields),)}))
            # 任务6: 统一层日志（OutputGuard 修改决策点 INFO）
            log_layer_result(
                LAYER_OUTPUT_GUARD, DECISION_MODIFIED, trace_id,
                message='[Guard] 输出已过滤（PII 遮盖）',
                duration_ms=_dur_og,
                redacted_fields=list(output_result.redacted_fields),
            )
            response = output_result.filtered
        else:
            # 未修改（中间结果）→ DEBUG
            log_layer_result(
                LAYER_OUTPUT_GUARD, DECISION_PASS, trace_id,
                level=logging.DEBUG,
                action='orchestrator.process.guard',
                message='[Guard] 输出检查通过',
                duration_ms=_dur_og,
            )

        # ── 第五步半：输出验证门控（TASK-07，OutputGuard 之后追加）──
        # 【不易】不替换 OutputGuard；保守模式下响应零变化（仅记录 metrics/审计）
        _output_validator = self._output_validator
        if _output_validator is not None:
            _final_resp, _verdict = _output_validator.check_and_act(
                response, task_type="text_response")
            if _final_resp != response:
                response = _final_resp

        # Trace: 记录 LLM 调用 Span
        if trace_id:
            trace_store.add_span(trace_id, TraceSpan(
                span_id=f"{trace_id}_llm",
                operation="llm_call",
                start_time=ts_llm, end_time=time.time(),
                duration_ms=llm_duration_ms,
                status="success",
                metadata={"redacted_fields": list(output_result.redacted_fields)
                          if output_result.modified else []},
            ))

        # ── 第六步：认知循环——反思 ──
        if self._behavior.profile.enable_reflection:
            if self._is_skill_enabled("self_reflection"):
                self.self_reflect(user_input, response)
            else:
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.skillgate', 'message': '[SkillGate] self_reflection 已禁用，跳过'}))

        # ── 第七步：记忆保存 ──
        self._memory.score_and_save_message("user", user_input)
        self._memory.score_and_save_message("assistant", response)
        try:
            self._memory.infer_working_memory(user_input, response)
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.wm', 'message': '[WM] 工作记忆更新失败: %s' % (e,)}))

        # ── 第七步半：工作流自动学习（自动闭环 v1）──
        # 【变易】走到这里说明 LLM 成功且非低置信度（低置信度已在前面 return 兜底）。
        #         从 last_turn_state(session_id) 提取成功的工具调用序列自动 learn_from_interaction，
        #         沉淀为本地工作流供下次 0 Token 命中。
        #         【不易】内部异常只记日志，不影响主链路；失败的工具步骤被过滤不学习。
        self._learn_workflow_from_interaction(user_input, session_id=_sid)

        # 向量记忆保存
        # 【不易】显式判 None（不依赖对象真值语义）：真实 VectorStore 无 __len__ 恒真值，
        #        但未来若有人添加 __len__（FakeVectorStore 曾因此误判为空而跳过写入），
        #        真值判断会静默失效——is not None 消除该隐式契约（TASK-02 同步加固）
        if self._vector_memory is not None:
            try:
                memory_content = f"用户: {user_input}\n云枢: {response}"
                from agent.memory.topic_policy import write_topic

                item_id = self._vector_memory.add(
                    content=memory_content,
                    metadata={
                        "type": "conversation",
                        "interaction": self._interaction_count,
                        # 归因打标：这条对话记忆由哪条线产生（未声明 ⇒ general）
                        "topic": write_topic(),
                    },
                )
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.log', 'message': '[记忆] 向量记忆已保存: %s' % (item_id,)}))
            except Exception as e:
                logger.error(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.process.fail', 'message': '[FAIL] 保存向量记忆失败: %s' % (e,), 'error': str(e)}))

        # V2: LifeTrace 记录响应
        if self._v2_lifetrace and self._trace_recorder:
            self._trace_recorder.record_chat(
                role="assistant", content=response,
                metadata={"interaction_id": self._interaction_count},
            )

        # V2: 人格蒸馏批量学习
        if self._v2_distillation and self._persona_extractor and \
           self._interaction_count % self._distillation_interval == 0:
            self._run_persona_distillation()

        # 兼容旧系统
        # 【2026-11-08】带上会话 id：压缩触发按会话分口径（与界面 /api/context/status 同源）
        self._memory.add_message("user", user_input, session_id=_sid or "")
        self._memory.add_message("assistant", response, session_id=_sid or "")

        # ── 上下文告警：**不得混进正式回答**（TASK-S10-03 现象A）──
        # 修复前：只要 level=="critical" 就往 response 尾部拼
        #   "💡 **当前会话上下文即将耗尽**（已使用 {pct:.0f}%）。"
        # 两个问题：
        #   ① 文案与成因脱钩：critical 可来自 compress_rounds>=5（摘要退化，与占用无关），
        #      此时仍宣称"即将耗尽（已使用 27%）"——自相矛盾的读数；
        #   ② `response` 会被 plugins/chat.py:267-272 原样写入会话历史 ⇒ 告警文本
        #      回流成后续上下文（自我污染），且它并非模型答案却与答案同形。
        # 现在：正式回答保持原样，告警走**结构化系统提示** metadata.context_notice
        #      （含 level/reason/pct/used_tokens/limit_tokens/limit_source），
        #      调用方（前端/编排上层）据此自行呈现；last_context_warning 属性契约不变。
        _context_notice: Optional[dict] = None
        if self._last_context_warning and self._last_context_warning["level"] == "critical":
            carry_summary = ""
            try:
                summary_data = self._memory.load_summary()
                if summary_data:
                    carry_summary = summary_data[0][:2000]
            except Exception:
                pass
            if not carry_summary:
                carry_summary = (
                    f"本次对话共 {self._interaction_count} 轮，"
                    f"最新用户提问：{user_input[:200]}"
                )
            self._last_context_warning["summary"] = carry_summary
            _context_notice = dict(self._last_context_warning)
            _context_notice["kind"] = "system_notice"
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.context.notice', 'message': '[上下文] %s' % (self._last_context_warning['message'],), 'level': self._last_context_warning['level'], 'reason': self._last_context_warning.get('reason'), 'pct': self._last_context_warning['pct'], 'used_tokens': self._last_context_warning.get('used_tokens'), 'limit_tokens': self._last_context_warning.get('limit_tokens'), 'limit_source': self._last_context_warning.get('limit_source'), 'note': '告警以系统提示暴露，不拼进 response'}))

        # ── Trace: 结束记录 ──
        if trace_id:
            trace_store.end_trace(trace_id, response)

        # 任务6: 最终路由决策（LLM 正常完成, 含全链路各层耗时与中间结果）
        emit_route_decision(
            LAYER_LLM, DECISION_SUCCESS, trace_id,
            message='[LLM] 正常完成',
            basis_extra={
                'llm_duration_ms': round(llm_duration_ms, 2),
                'output_guard_modified': bool(output_result.modified),
                'redacted_fields': list(output_result.redacted_fields)
                if output_result.modified else [],
            },
        )

        if _MONITORING_AVAILABLE:
            collector.increment_counter("count.digital_life.chat.success")

        _resp = ResponseBuilder.success(response).to_dict()
        # TASK-S10-03：上下文告警随响应外发，但走**结构化系统提示**而非拼进 response
        if _context_notice is not None:
            _resp.setdefault("metadata", {})["context_notice"] = _context_notice
        # 评估标准：E2E 断言响应含 used_planning/plan_summary（D7 规划覆盖标识）
        if _planning_used:
            _resp.setdefault("metadata", {})["used_planning"] = True
            if getattr(plan_result, "plan_summary", None) is not None:
                _resp["metadata"]["plan_summary"] = plan_result.plan_summary
        # TASK-01：wire 规划成功时标注 routed_by: planning（供 TASK-03 埋点）
        if _wire_planning_used:
            _resp.setdefault("metadata", {})["routed_by"] = "planning"
            if getattr(_wire_plan_result, "plan_summary", None) is not None:
                _resp["metadata"]["plan_summary"] = _wire_plan_result.plan_summary
        return _resp

    # (以下废弃方法已在 P12 统一链路中删除:
    #  _chat_v2, _chat_with_planning, _process_user_input)
    #  所有功能已合并到 process() 方法中

    # ════════════════════════════════════════════════════════════════════
    #  DST 状态回写 — 路由后写入 intent/skill/keywords/user_input
    # ════════════════════════════════════════════════════════════════════

    def _update_dst_after_route(self, intent: Optional[str],
                                skill: Optional[str] = None,
                                user_input: str = "",
                                session_id: Optional[str] = None) -> None:
        """路由后回写 DST 状态（供下一轮指代消解继承）

        架构层级：[TLM-L0] DST 状态回写 — 兜底原本只存于注释的承诺

        Args:
            session_id: 会话 ID（显式传参，并发安全）；None 时回退实例 _session_id

        【不易】每轮仅调用一次（turn_count 单次递增）；skill 由语义层命中后
               直接 set last_skill 单独写入（不重复调用本方法）
        【变易】keywords 为空时不覆盖（保留上一轮非省略句的关键词，避免"那个呢"
               这类省略句把 last_keywords 清空导致下一轮无法继承）
        【简易】任何异常降级为 DEBUG 日志，不阻断主链路
        """
        try:
            from agent.orchestrator.dialog_state import get_dialog_state
            dst = get_dialog_state(session_id or getattr(self, '_session_id', 'default'))
            kw = MessageHandler.extract_keywords(user_input) if user_input else []
            dst.update(
                intent=intent,
                skill=skill,
                keywords=(kw if kw else None),  # 空关键词不覆盖
                user_input=(user_input or None),
            )
        except Exception as e:
            logger.debug(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator.dst.update_after_route.error',
                'message': '[DST] 回写失败: %s' % (e,),
            }))

    # ════════════════════════════════════════════════════════════════════
    #  语义层 — SkillLoader RRF 三路融合召回（三层漏斗第 2 层）
    # ════════════════════════════════════════════════════════════════════

    # 语义层配置缓存（复用 loader.py:L1079-1177 的 mtime 缓存模式）
    # _SEM_CONFIG_CACHE: (mtime_timestamp, config_dict)；mtime 变化时自动失效
    _SEM_CONFIG_CACHE: Optional[Tuple[float, Dict[str, Any]]] = None
    _SEM_CONFIG_PATH: Optional[Any] = None  # Path 对象，延迟初始化

    # 语义层硬编码默认值（最终兜底，与 config.yaml orchestrator.semantic_layer 同源）
    _SEM_DEFAULTS: Dict[str, Any] = {
        "enabled": True,
        "min_score": 0.3,
        "top_k": 5,
        "use_vector": True,
        "use_bm25": True,
        "use_reranker": False,
        "fusion_mode": "rrf",
    }

    # Workflow Learning 拦截层配置默认值（自动闭环 v1）
    # 配置优先级: 环境变量 > config.yaml orchestrator.workflow_learning_layer > 此处硬编码
    # 【不易】硬编码默认值兜底，config.yaml 缺失/解析失败不影响主链路
    _WFL_DEFAULTS: Dict[str, Any] = {
        "enabled": True,
        "min_score": 0.25,
    }

    # 自动学习钩子开关默认值（LLM 成功交互后自动 learn_from_interaction）
    _WF_LEARN_ENABLED: bool = True

    # 懒加载缓存: 是否已完成 ToolExecutor 注入（避免重复注入）
    _WFL_TOOL_EXECUTOR_INJECTED: bool = False

    # 语义层 API 热更覆盖层（优先级最高，由 HTTP API /api/orchestrator/semantic-config 设置）
    # 【变易】运行时动态覆盖，重启后从 SQLite 恢复（_load_semantic_override_from_db）
    _SEM_API_OVERRIDE: Optional[Dict[str, Any]] = None

    # SQLite 持久化（语义层配置热更）— 复用 HolographicAdapter thread-local + busy_timeout 模式
    _SEM_DB_PATH: Optional[Any] = None
    _SEM_DB_CONN_LOCAL: Any = None  # 延迟初始化为 threading.local()
    _SEM_DB_LOADED: bool = False  # 启动加载标志（首次调用 _load_semantic_layer_config 时触发）

    @classmethod
    def _load_semantic_layer_config(cls) -> Dict[str, Any]:
        """读取语义层配置 — 优先级: 环境变量 > config.yaml > 硬编码默认值

        架构层级：[TLM-L2] 语义层配置加载

        分层配置架构（与 loader.py _get_default_weights 同源模式）:
            层0: 硬编码默认值（_SEM_DEFAULTS，最终兜底）
            层1: config.yaml orchestrator.semantic_layer（业务配置主源，mtime 缓存）
            层2: 环境变量（运维 hotfix 覆盖，优先级最高）

        config.yaml 路径: orchestrator.semantic_layer.{enabled,min_score,top_k,...}
        环境变量: ORCHESTRATOR_SEMANTIC_LAYER_ENABLED / ORCHESTRATOR_SEMANTIC_MIN_SCORE

        【不易】硬编码默认值作为最终兜底，config.yaml 缺失/解析失败不影响主链路
        【变易】config.yaml mtime 缓存避免每次调用都解析 YAML；env 允许运维临时覆盖
        【简易】逐层覆盖，每层失败静默降级；返回新 dict（线程安全）
        """
        from pathlib import Path

        # 首次调用时从 SQLite 加载持久化的热更配置（延迟加载，避免模块导入时 I/O）
        if not cls._SEM_DB_LOADED:
            cls._SEM_DB_LOADED = True
            cls._load_semantic_override_from_db()

        # 层0: 硬编码默认值（最终兜底）
        config = dict(cls._SEM_DEFAULTS)

        # 层1: config.yaml（带 mtime 缓存）
        try:
            if cls._SEM_CONFIG_PATH is None:
                cls._SEM_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            cfg_path = cls._SEM_CONFIG_PATH

            if cfg_path.exists():
                try:
                    current_mtime = cfg_path.stat().st_mtime
                except OSError:
                    current_mtime = 0.0

                yaml_cfg: Optional[Dict[str, Any]] = None
                # 缓存命中检查（mtime 未变 → 复用缓存）
                _cache_invalid_reason = None  # 监控用：记录缓存失效原因
                if cls._SEM_CONFIG_CACHE is not None:
                    cached_mtime, cached_cfg = cls._SEM_CONFIG_CACHE
                    if cached_mtime == current_mtime:
                        yaml_cfg = cached_cfg
                    else:
                        # 【变易】mtime 变化 → 缓存失效，记录监控日志便于线上排查
                        _cache_invalid_reason = "mtime_changed"
                        import datetime as _dt
                        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.cache_invalidated', 'message': '[语义层] config.yaml 缓存失效 (mtime 变化): old=%.3f new=%.3f invalidated_at=%s' % (cached_mtime, current_mtime, _dt.datetime.now().isoformat())}))
                        yaml_cfg = None  # mtime 变化，触发重建
                else:
                    _cache_invalid_reason = "first_load"
                    yaml_cfg = None

                # 缓存未命中或失效 → 重新解析
                if yaml_cfg is None:
                    import yaml as _yaml
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        data = _yaml.safe_load(f) or {}
                    yaml_cfg = (data.get("orchestrator", {}) or {}).get("semantic_layer", {}) or {}
                    cls._SEM_CONFIG_CACHE = (current_mtime, yaml_cfg)
                    # 【变易】记录配置加载日志（首次加载 + mtime 变化后重载）
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.loaded', 'message': '[语义层] config.yaml 已加载 (reason=%s): mtime=%.3f keys=%s' % (_cache_invalid_reason or "cache_hit_miss", current_mtime, list(yaml_cfg.keys()))}))

                # 用 config.yaml 值覆盖默认值（仅覆盖已知键，类型与默认值一致才接受）
                for key in cls._SEM_DEFAULTS:
                    if key in yaml_cfg and yaml_cfg[key] is not None:
                        config[key] = yaml_cfg[key]
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.fallback', 'message': '[语义层] config.yaml 读取失败，降级到默认值: %s' % (e,)}))

        # 层2: 环境变量覆盖（最高优先级，运维 hotfix）
        env_enabled = os.environ.get("ORCHESTRATOR_SEMANTIC_LAYER_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            config["enabled"] = env_enabled.strip().lower() in ("true", "1", "yes")
        env_min_score = os.environ.get("ORCHESTRATOR_SEMANTIC_MIN_SCORE")
        if env_min_score is not None and env_min_score.strip():
            try:
                config["min_score"] = float(env_min_score.strip())
            except (ValueError, TypeError):
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.invalid_min_score', 'message': '[语义层] ORCHESTRATOR_SEMANTIC_MIN_SCORE 非法值已忽略: %s' % (env_min_score,)}))

        # 层3: API 热更覆盖（最高优先级，由 /api/orchestrator/semantic-config 设置）
        # 【变易】运行时动态覆盖，不持久化；None 值跳过（允许部分覆盖）
        if cls._SEM_API_OVERRIDE is not None:
            for key in cls._SEM_DEFAULTS:
                if key in cls._SEM_API_OVERRIDE and cls._SEM_API_OVERRIDE[key] is not None:
                    config[key] = cls._SEM_API_OVERRIDE[key]

        return config

    @classmethod
    def _clear_semantic_config_cache(cls) -> None:
        """手动清除语义层配置缓存（测试用 / config.yaml 修改后强制刷新）"""
        cls._SEM_CONFIG_CACHE = None

    # ═══════════════════════════════════════════════════════════════
    # Workflow Learning 拦截层（自动闭环 v1）
    # 位置：模板层(IntentRouter)未命中后、语义层(SkillLoader)之前
    # 命中并成功执行本地工作流 → 短路返回（跳过 LLM，0 Token）
    # 未命中/执行失败/异常 → 返回 None，调用方继续 LLM（守【不易】主链路稳定）
    # 模块入口：process() 第三步与第三步半之间
    # ═══════════════════════════════════════════════════════════════

    @classmethod
    def _load_workflow_learning_layer_config(cls) -> Dict[str, Any]:
        """读取工作流拦截层配置 — 优先级: 环境变量 > config.yaml > 硬编码默认值

        config.yaml 路径: orchestrator.workflow_learning_layer.{enabled,min_score}
        环境变量: ORCHESTRATOR_WORKFLOW_LEARNING_LAYER_ENABLED /
                 ORCHESTRATOR_WORKFLOW_LEARNING_MIN_SCORE

        【不易】硬编码默认值兜底，config.yaml 缺失/解析失败不影响主链路
        """
        from pathlib import Path

        config = dict(cls._WFL_DEFAULTS)
        try:
            cfg_path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            if cfg_path.exists():
                import yaml as _yaml
                with open(cfg_path, "r", encoding="utf-8") as f:
                    data = _yaml.safe_load(f) or {}
                yaml_cfg = (data.get("orchestrator", {}) or {}).get("workflow_learning_layer", {}) or {}
                for key in cls._WFL_DEFAULTS:
                    if key in yaml_cfg and yaml_cfg[key] is not None:
                        config[key] = yaml_cfg[key]
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.config.fallback', 'message': '[工作流层] config.yaml 读取失败，降级到默认值: %s' % (e,)}))

        env_enabled = os.environ.get("ORCHESTRATOR_WORKFLOW_LEARNING_LAYER_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            config["enabled"] = env_enabled.strip().lower() in ("true", "1", "yes")
        env_min = os.environ.get("ORCHESTRATOR_WORKFLOW_LEARNING_MIN_SCORE")
        if env_min is not None and env_min.strip():
            try:
                config["min_score"] = float(env_min.strip())
            except (ValueError, TypeError):
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.config.invalid_min_score', 'message': '[工作流层] ORCHESTRATOR_WORKFLOW_LEARNING_MIN_SCORE 非法值已忽略: %s' % (env_min,)}))
        return config

    def _workflow_learning_layer_match(self, routing_input: str,
                                       trace_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """工作流拦截层 — 尝试匹配并执行本地工作流（0 Token 短路）

        架构层级：三层漏斗第 2.5 层（工作流学习层）
        调用时机：模板层未命中后、语义层之前；使用 DST 补全后的 routing_input 匹配
                  （省略句"那个呢/然后呢"必须经 DST 补全才能命中 TF-IDF 索引）

        【不易】任何异常都返回 None，主链路降级到 LLM（不抛异常）
        【变易】配置来自 config.yaml orchestrator.workflow_learning_layer
                （env ORCHESTRATOR_WORKFLOW_LEARNING_LAYER_ENABLED/MIN_SCORE 可覆盖）
        【简易】命中且执行成功 → 返回结果 dict；未命中/失败/异常 → None

        Returns:
            命中时: {"output": str, "workflow_id": str, "workflow_name": str,
                     "score": float, "confidence": float, "steps_executed": int,
                     "elapsed_ms": float, "skipped_llm": bool}
            未命中/降级: None
        """
        cfg = self._load_workflow_learning_layer_config()
        if not cfg["enabled"]:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.disabled', 'trace_id_ctx': trace_id, 'message': '[工作流层] 已关闭(enabled=false)，继续语义层'}))
            return None

        _ts_pf = time.perf_counter()
        try:
            # 延迟导入避免循环依赖（state_manager 依赖较重）
            from agent.state_manager import get_workflow_learning_service
            svc = get_workflow_learning_service()
            if svc is None:
                return None

            # 懒注入 ToolExecutor（agent.tools.call 签名与 ToolExecutor 一致，仅注入一次）
            if not self._WFL_TOOL_EXECUTOR_INJECTED:
                try:
                    # 【TASK-06 §3 第 5 步"4 条身份绕过面"之面 3】原先是裸 lambda：
                    #   `lambda tool_name, params: _tool_call(tool_name, **params)`
                    #   —— 工作流回放**真的会执行工具**，但执行器不声明任何身份，
                    #   于是 `tool_gate` 看到的 session_source 落到缺省 "cli"
                    #   （一次编排触发的回放被记成"人从 CLI 调的"），identity 为空。
                    #   现改用 `identity_propagating_executor`：它在**被调用的那一
                    #   线程内**读出当前身份并如实上报（contextvars 不跨线程继承）。
                    from agent.capregistry.invoke import (
                        IDENTITY_LLM,
                        identity_propagating_executor,
                    )
                    svc.set_tool_executor(
                        identity_propagating_executor(IDENTITY_LLM)
                    )
                    self._WFL_TOOL_EXECUTOR_INJECTED = True
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.tool_executor', 'trace_id_ctx': trace_id, 'message': '[工作流层] ToolExecutor 已注入（agent.tools.call + 身份透传）'}))
                except Exception as inj_e:
                    logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.tool_executor_failed', 'trace_id_ctx': trace_id, 'message': '[工作流层] ToolExecutor 注入失败，降级 LLM: %s' % (inj_e,)}))
                    return None

                # 【工作流技能 vs 工作流】步骤级 LLM runner 注入：
                # hybrid 工作流的 need_llm 步骤（本地工具解不了、需 LLM 决策/
                # 生成的步骤）用它。runner = (prompt_text, ctx) → str，内部走
                # 主代理同一 LLMService.chat；失败抛异常由 executor 捕获降级。
                # 注意：此注入不影响 DAG 纯工具链（toolchain 无 need_llm 步骤，
                # 仍 0-Token 免 LLM）。
                try:
                    if not getattr(svc, "_llm_runner_injected", False):
                        _llm = getattr(self, "_llm", None)
                        if _llm is not None:
                            def _step_llm(prompt_text, _ctx):
                                return _llm.chat(
                                    [{"role": "user",
                                      "content": str(prompt_text)}])
                            svc.set_llm_step_runner(_step_llm)
                            svc._llm_runner_injected = True
                            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.llm_runner', 'trace_id_ctx': trace_id, 'message': '[工作流层] 步骤级 LLM runner 已注入（hybrid need_llm 步骤可用）'}))
                        else:
                            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.llm_runner_skip', 'trace_id_ctx': trace_id, 'message': '[工作流层] 无 LLM 实例，步骤级 LLM runner 跳过（hybrid need_llm 步骤将报错）'}))
                except Exception as _lr_e:
                    logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.llm_runner_failed', 'trace_id_ctx': trace_id, 'message': '[工作流层] 步骤级 LLM runner 注入失败: %s' % (_lr_e,)}))

            result = svc.try_execute(routing_input, min_score=float(cfg["min_score"]))
            elapsed_ms = (time.perf_counter() - _ts_pf) * 1000

            if not result.matched:
                # 任务6: 统一层日志（未命中, 中间结果 → DEBUG）
                log_layer_result(
                    LAYER_WORKFLOW_LEARNING, DECISION_MISS, trace_id,
                    level=logging.DEBUG,
                    action='orchestrator.wfl.miss',
                    message='[工作流层] 未命中 (%.2fms, min_score=%.2f)' % (
                        elapsed_ms, float(cfg["min_score"])),
                    duration_ms=elapsed_ms,
                )
                # TASK-03: 学习度量——工作流未命中（埋点异常不影响主链路）
                _emit_learning_metric("record_workflow_match", hit=False)
                return None

            if not result.success:
                # 执行失败：executor 已更新 failure_count 并降低 confidence，降级 LLM
                log_layer_result(
                    LAYER_WORKFLOW_LEARNING, DECISION_ERROR, trace_id,
                    level=logging.WARNING,
                    action='orchestrator.wfl.exec_failed',
                    message='[工作流层] 执行失败，降级 LLM: wf=%s err=%s' % (
                        result.workflow_id, (result.error or "")[:200]),
                    duration_ms=elapsed_ms,
                    workflow_id=result.workflow_id,
                    error=(result.error or "")[:200],
                )
                return None

            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.hit', 'trace_id_ctx': trace_id,
                'message': '[工作流层] 命中 wf=%s name=%s score=%.3f conf=%.3f (%d 步, %.2fms, 跳过LLM=%s)' % (
                    result.workflow_id, result.workflow_name, result.similarity,
                    result.confidence, result.steps_executed, elapsed_ms, result.skipped_llm)}))
            # 任务6: 统一层日志（命中, 决策点 INFO）
            log_layer_result(
                LAYER_WORKFLOW_LEARNING, DECISION_HIT, trace_id,
                action='orchestrator.wfl.hit',
                message='[工作流层] 命中短路返回: wf=%s score=%.3f' % (
                    result.workflow_id, result.similarity),
                duration_ms=elapsed_ms,
                score=result.similarity,
                workflow_id=result.workflow_id,
                workflow_name=result.workflow_name,
                confidence=result.confidence,
                steps_executed=result.steps_executed,
                skipped_llm=result.skipped_llm,
            )
            # TASK-03: 学习度量——工作流命中 + 节省 token 估算（埋点异常不影响主链路）
            _emit_learning_metric(
                "record_workflow_match", hit=True,
                saved_tokens=_get_learning_saved_estimate(),
            )
            # TASK-S9-01: 透出原始载荷与工作流定义的工具名，供上层判定
            # 「用户可读文本 vs 工具原始载荷」（坏形态①：工具结果被当作最终答案回吐）
            _raw_output = result.output
            _step_tools: list = []
            try:
                _wf_def = svc.get(result.workflow_id)
                _step_tools = [getattr(s, "tool_name", "") or ""
                               for s in (getattr(_wf_def, "steps", None) or [])]
            except Exception as _st_e:
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.step_tools_failed', 'trace_id_ctx': trace_id, 'message': '[工作流层] 步骤工具名读取失败（不影响主链路）: %s' % (_st_e,)}))
            return {
                "output": str(result.output or ""),
                "raw_output": _raw_output,
                "step_tools": _step_tools,
                "workflow_id": result.workflow_id,
                "workflow_name": result.workflow_name,
                "score": result.similarity,
                "confidence": result.confidence,
                "steps_executed": result.steps_executed,
                "elapsed_ms": elapsed_ms,
                "skipped_llm": result.skipped_llm,
            }
        except Exception as e:
            # 【不易】异常降级 LLM，不中断主链路
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.error', 'trace_id_ctx': trace_id, 'message': '[工作流层] 异常，降级 LLM: %s' % (e,)}))
            log_layer_result(
                LAYER_WORKFLOW_LEARNING, DECISION_ERROR, trace_id,
                level=logging.DEBUG,
                action='orchestrator.wfl.error',
                message='[工作流层] 异常降级: %s' % (str(e)[:200],),
            )
            return None

    # ─── 自动学习钩子（自动闭环 v1）───

    @classmethod
    def _wf_learn_enabled(cls) -> bool:
        """自动学习开关 — 优先级: 环境变量 > config.yaml workflow_learning.learn_from_interaction.enabled > 默认"""
        env = os.environ.get("ORCHESTRATOR_WF_LEARN_ENABLED")
        if env is not None and env.strip():
            return env.strip().lower() in ("true", "1", "yes")
        try:
            from pathlib import Path
            cfg_path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            if cfg_path.exists():
                import yaml as _yaml
                with open(cfg_path, "r", encoding="utf-8") as f:
                    data = _yaml.safe_load(f) or {}
                learn_cfg = (data.get("workflow_learning", {}) or {}).get("learn_from_interaction", {}) or {}
                if "enabled" in learn_cfg and learn_cfg["enabled"] is not None:
                    return bool(learn_cfg["enabled"])
        except Exception:
            pass
        return cls._WF_LEARN_ENABLED

    @staticmethod
    def _extract_tool_calls_from_steps(steps: list) -> list:
        """把 tool_calling steps 转成 LearningRecord.tool_calls 格式

        steps 格式（tool_calling.py chat_with_steps 产出）:
            [{"type":"tool_call","tool":name,"args":{...},"status":"running"},
             {"type":"tool_result","tool":name,"status":"success"|"error","summary":...}]
        输出格式:
            [{"name":..., "params":..., "output":summary, "success":bool}]

        【简易】按出现顺序配对 tool_call→tool_result，同一工具多次调用分别保留；
                执行失败的工具调用被丢弃（守学习质量，失败流程不可学）
        """
        pending: Dict[str, list] = {}
        calls: list = []
        for s in steps or []:
            if not isinstance(s, dict):
                continue
            stype = s.get("type")
            if stype == "tool_call":
                tool = s.get("tool")
                if tool:
                    pending.setdefault(tool, []).append({
                        "name": tool,
                        "params": s.get("args") or {},
                    })
            elif stype == "tool_result":
                tool = s.get("tool")
                q = pending.get(tool)
                if q:
                    entry = q.pop(0)
                    if s.get("status") == "success":
                        calls.append({
                            "name": entry["name"],
                            "params": entry["params"],
                            "output": s.get("summary", ""),
                            "success": True,
                        })
        return calls

    def _learn_workflow_from_interaction(self, user_input: str,
                                         session_id: Optional[str] = None) -> bool:
        """从成功的 LLM 交互自动学习方法（自动闭环 v1）

        数据源: self.last_turn_state(session_id)（由 _call_llm/_call_llm_v2 按会话填充）
        触发条件: 自动学习开关开启 + 工具调用序列非空（≥ learner.min_tool_calls）
        【不易】任何异常只记日志，不影响主链路

        Args:
            session_id: 会话 ID（显式传参，并发安全）；None 时回退实例 _session_id
        """
        try:
            if not self._wf_learn_enabled():
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.learn_skip',
                    'message': '[工作流] 自动学习跳过: 开关关闭(ORCHESTRATOR_WF_LEARN_ENABLED / config workflow_learning.learn_from_interaction.enabled)'}))
                return False
            # TASK-S9-01: 按会话读取本轮工具步骤（原为全局槽位，会取到其它会话的调用序列）
            steps = self.last_turn_state(session_id)["tool_steps"]
            tool_calls = self._extract_tool_calls_from_steps(steps)
            if not tool_calls:
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.learn_skip',
                    'message': '[工作流] 自动学习跳过: 本次交互无成功工具调用(共 %d 个 steps)' % (len(steps),)}))
                return False

            from agent.state_manager import get_workflow_learning_service
            svc = get_workflow_learning_service()
            if svc is None:
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.learn_skip',
                    'message': '[工作流] 自动学习跳过: 服务未初始化(get_workflow_learning_service 返回 None)'}))
                return False
            from agent.workflow_learning.models import LearningRecord
            record = LearningRecord(
                session_id=session_id or getattr(self, "_session_id", "default"),
                user_input=user_input,
                tool_calls=tool_calls,
                success=True,
            )
            wf = svc.learn_from_interaction(record)
            # TASK-03: 学习度量——工作流沉淀（埋点异常不影响主链路）
            _emit_learning_metric("record_artifact", "workflow")
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.learned',
                'message': '[工作流] 自动学习成功: wf=%s 步骤=%d 触发词=%s' % (
                    wf.id, len(wf.steps), (wf.trigger_patterns or [])[:3])}))
            return True
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.wfl.learn_failed',
                'message': '[工作流] 自动学习失败（不影响主链路）: %s' % (e,)}))
            return False

    # ═══════════════════════════════════════════════════════════════
    # SQLite 持久化（语义层配置热更）
    # 复用 HolographicAdapter thread-local + busy_timeout 模式
    # 【不易】持久化失败不影响内存热更（降级到纯内存模式）
    # 【变易】启动时延迟加载，热更时 UPSERT 写入
    # 【简易】独立 db 文件（orchestrator_config.db），不污染 holographic.db
    # ═══════════════════════════════════════════════════════════════

    @classmethod
    def _get_semantic_db_conn(cls):
        """获取语义层配置持久化 SQLite 连接（thread-local + busy_timeout）

        架构层级：[TLM-L1] 配置持久化 - 复用 HolographicAdapter 连接模式
        """
        import sqlite3 as _sqlite3
        import threading as _threading

        if cls._SEM_DB_CONN_LOCAL is None:
            cls._SEM_DB_CONN_LOCAL = _threading.local()

        if hasattr(cls._SEM_DB_CONN_LOCAL, 'conn'):
            return cls._SEM_DB_CONN_LOCAL.conn

        if cls._SEM_DB_PATH is None:
            from pathlib import Path as _Path
            cls._SEM_DB_PATH = _Path(__file__).resolve().parent.parent.parent / "data" / "orchestrator_config.db"

        # 确保目录存在
        cls._SEM_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        conn = _sqlite3.connect(str(cls._SEM_DB_PATH), check_same_thread=False)
        conn.execute("PRAGMA busy_timeout=5000")  # 【不易】处理 SQLITE_BUSY
        conn.execute("PRAGMA journal_mode=WAL")   # WAL 模式提升并发读写

        # 建表（幂等）
        conn.execute("""
            CREATE TABLE IF NOT EXISTS semantic_config_overrides (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.commit()

        cls._SEM_DB_CONN_LOCAL.conn = conn
        return conn

    @classmethod
    def _load_semantic_override_from_db(cls) -> None:
        """启动时从 SQLite 加载热更配置到 _SEM_API_OVERRIDE

        【不易】加载失败降级到纯内存模式（_SEM_API_OVERRIDE 保持 None/现有值）
        """
        try:
            conn = cls._get_semantic_db_conn()
            rows = conn.execute("SELECT key, value FROM semantic_config_overrides").fetchall()
            if rows:
                import json as _json
                overrides = {}
                for key, value in rows:
                    try:
                        overrides[key] = _json.loads(value)
                    except (ValueError, TypeError):
                        pass  # 非法 JSON 跳过
                if overrides:
                    # 合并到现有 _SEM_API_OVERRIDE（不覆盖已设置的值）
                    if cls._SEM_API_OVERRIDE is None:
                        cls._SEM_API_OVERRIDE = {}
                    cls._SEM_API_OVERRIDE.update(overrides)
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.db_loaded', 'message': '[语义层] 从 SQLite 恢复热更配置: keys=%s' % list(overrides.keys())}))
        except Exception as e:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.db_load_failed', 'message': '[语义层] SQLite 加载热更配置失败（降级到内存模式）: %s' % (e,)}))

    @classmethod
    def _save_semantic_override_to_db(cls, overrides: Dict[str, Any]) -> None:
        """热更时将配置写入 SQLite（UPSERT）

        【不易】持久化失败不影响内存热更（已更新 _SEM_API_OVERRIDE）
        【变易】使用 INSERT ... ON CONFLICT DO UPDATE（HolographicAdapter 同款 UPSERT）
        """
        try:
            import json as _json
            import datetime as _dt
            conn = cls._get_semantic_db_conn()
            now = _dt.datetime.now().isoformat()
            for key, value in overrides.items():
                conn.execute(
                    "INSERT INTO semantic_config_overrides (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (key, _json.dumps(value), now)
                )
            conn.commit()
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.db_saved', 'message': '[语义层] 热更配置已持久化到 SQLite: keys=%s' % list(overrides.keys())}))
        except Exception as e:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.config.db_save_failed', 'message': '[语义层] SQLite 持久化失败（不影响内存热更）: %s' % (e,)}))

    def _semantic_layer_match(self, user_input: str,
                              trace_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """语义层匹配 — SkillLoader RRF 三路融合召回 + 技能 instruction 加载

        架构层级：三层漏斗第 2 层（语义层）
        调用时机：规则层(WorkflowEngine)+模板层(IntentRouter)未命中后，
                  LLM 调用之前。

        【不易】任何异常都返回 None，主链路降级到 LLM（不抛异常）
        【变易】配置来自 config.yaml orchestrator.semantic_layer
               （env ORCHESTRATOR_SEMANTIC_LAYER_ENABLED/MIN_SCORE 可覆盖）
        【简易】命中 top1 score ≥ 阈值 → 加载 instruction → 返回结果 dict；
               未命中/instruction 为空/异常 → 返回 None，调用方继续 LLM

        Args:
            user_input: 用户原始输入
            trace_id: 链路追踪 ID

        Returns:
            命中时: {"output": str, "skill_id": str, "score": float,
                     "retrieval_method": str, "reranked": bool,
                     "fallback_used": bool, "elapsed_ms": float}
            未命中/降级: None
        """
        cfg = self._load_semantic_layer_config()
        if not cfg["enabled"]:
            # 【排查】语义层关闭时明确记录降级原因，避免"为什么没走语义层"的困惑
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.disabled', 'trace_id_ctx': trace_id, 'message': '[语义层] 已关闭(enabled=false)，降级 LLM'}))
            return None

        min_score = float(cfg["min_score"])
        # 【变易】耗时用 perf_counter 配对计时; ts_sem（墙上时钟）仅供 TraceSpan 时间戳
        ts_sem = time.time()
        _ts_sem_pf = time.perf_counter()

        # 【排查】调用前打印配置摘要 + 入参摘要（截断 50 字符避免敏感信息泄漏）
        _input_preview = user_input[:50] + ("..." if len(user_input) > 50 else "")
        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.invoke', 'trace_id_ctx': trace_id, 'message': '[语义层] 调用 SkillLoader.match: input="%s" min_score=%.2f top_k=%d vector=%s bm25=%s reranker=%s fusion=%s' % (_input_preview, min_score, cfg["top_k"], cfg["use_vector"], cfg["use_bm25"], cfg["use_reranker"], cfg["fusion_mode"])}))

        try:
            # 延迟导入避免循环依赖（state_manager 依赖较重）
            from agent.state_manager import get_skills_mgmt_service
            svc = get_skills_mgmt_service()
            if svc is None or svc.loader is None:
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.skip', 'trace_id_ctx': trace_id, 'message': '[语义层] skills_mgmt 服务未初始化，跳过'}))
                return None

            # 调用 SkillLoader.match 启用 RRF 三路融合
            # 【变易】use_vector + use_bm25 触发 RRF 融合（tfidf+vector+bm25）
            #         向量模型不可用时 SkillLoader 内部降级到 TF-IDF+BM25
            result = svc.loader.match(
                user_input,
                top_k=int(cfg["top_k"]),
                enabled_only=True,
                min_score=min_score,
                use_vector=bool(cfg["use_vector"]),
                use_bm25=bool(cfg["use_bm25"]),
                use_reranker=bool(cfg["use_reranker"]),
                fusion_mode=str(cfg["fusion_mode"]),
            )

            elapsed_ms = (time.perf_counter() - _ts_sem_pf) * 1000

            # 【排查】打印候选列表详情（skill_id/score），便于诊断"为什么 top1 没过阈值"
            # 仅 DEBUG 级别输出，生产环境调高日志级别即可隐藏
            if result.matches:
                _candidates = ", ".join("%s=%.3f" % (m.skill_id, m.score) for m in result.matches[:5])
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.candidates', 'trace_id_ctx': trace_id, 'message': '[语义层] 候选列表 (top%d): %s | 阈值=%.2f' % (len(result.matches[:5]), _candidates, min_score)}))

            if not result.matches:
                # 任务6: 统一层日志（语义层未命中, 中间结果 → DEBUG）
                log_layer_result(
                    LAYER_SEMANTIC, DECISION_MISS, trace_id,
                    level=logging.DEBUG,
                    action='orchestrator.semantic.miss',
                    message='[语义层] 未命中 (min_score=%.2f, %.2fms, method=%s)' % (
                        min_score, elapsed_ms, result.retrieval_method),
                    duration_ms=elapsed_ms,
                    retrieval_method=result.retrieval_method,
                )
                # TASK-03: 语义层 miss 埋点（hit=False；埋点异常不影响主链路）
                _emit_learning_metric("record_semantic_query", hit=False)
                return None

            top1 = result.matches[0]

            # ── 相关度门控（TASK-S9-01「答非所问」根因修复）──
            # 下方 `top1.score < min_score` 在 RRF 融合路径上**形同虚设**：
            # SkillLoader 对融合分做 rank-1 归一化（rrf_normalized），top1 恒 ≈1.0，
            # 任取一条候选都能越过 min_score=0.3。真机实测：
            #   query="2 加 3 等于多少？只回答数字"
            #     top1 = self_reflection   score=0.9954 (rrf_normalized)
            #     raw: tfidf_score=0.1  vector_score=None  bm25_score=3.5184
            # → 噪声级相似度 0.1 被 rank 归一化抬到 0.9954 → 短路返回技能正文（答非所问）。
            #
            # 故此处补一道**用有界相似度**（TF-IDF 余弦 / 向量相似度 / rerank 概率）
            # 的独立门控，让 orchestrator 层「二次校验阈值」恢复其注释所声明的语义。
            # BM25 原始分无界、rrf_normalized 为排名归一化值，均不参与比较。
            # 信号不可用（无 score_breakdown）→ 保持既有行为（向后兼容未改造的调用方）。
            # 【P0-1 · 2026-09-28 · 阈值语义分层（本条的第二次、也是最后一次应用）】
            #   RRF 路径上 loader **已经用标定过的质量闸判过一次**（有界相似度 ≥ 阈值，
            #   或 BM25 rank1 + 裕度 ≥ 1.2 + **域内证据**，见 loader.quality_gate）。
            #   此处若再用 `_bounded_relevance`（同一个 H/N_q）配同一个 min_score 复判：
            #     ① 是**同一个量纲错误的第二次应用**（H/N_q 不是相似度，与 query 长度反比）；
            #     ② 会把 loader 刚判过的补偿通道结果**无条件推翻** —— MINSCORE1 §4.5 实测：
            #        被 loader 救回的 3 条（0.2857/0.2353/0.1429）在编排层 100% 被拦，
            #        端到端中文仍是 4/8，即"只改 loader = 零收益"。
            #   ⇒ 闸门跑过的路径（`quality_gate` 非空）**不再复判**：质量已由 loader 定；
            #     没跑过闸的路径（旧 loader / 非 RRF 融合 / 闸门被关）**保持下列原判据不变**
            #     （向后兼容未改造的调用方，语义与注释原文一致）。
            # 【不易 · 必须**白名单严格判定**，不能用 getattr 的真值性】
            #   本字段的契约是"loader 闸门跑过、并给出放过方式"，取值只有下面两个字符串。
            #   若写成 `if getattr(result, "quality_gate", ""):`，那么**任何鸭子类型的结果对象**
            #   （测试替身 MagicMock、自定义 loader 的返回体）都会给出一个**自动创建的真值属性**
            #   ⇒ 相关度闸被整体绕过。实测（本仓既有守卫）：
            #   `test_orchestrator_turn_state_isolation.py::Test答非所问_语义层误命中` 两条立刻变红 ——
            #   正是它们该抓的东西。⇒ 只认契约内的字符串；**认不出就按"没跑闸"处理**（fail-closed，
            #   回到下面的原判据保守复判）。
            _quality_gate = getattr(result, "quality_gate", "")
            _loader_gate_passed = (isinstance(_quality_gate, str)
                                   and _quality_gate in _LOADER_QUALITY_GATE_VALUES)
            _relevance = self._bounded_relevance(top1)
            if _loader_gate_passed:
                _reject_reason_kind = ""
            elif _relevance is not None and _relevance < min_score:
                _reject_reason_kind = "low_bounded_relevance"
            elif _relevance is None and self._has_bounded_breakdown(top1):
                # 有界相似度路**存在但全部未命中**（真机形态：只 BM25 命中，
                # tfidf_score=None/vector_score=None）⇒ 融合分仅为排名归一化值，
                # 不能作为"相似度 ≥ min_score"的证据 ⇒ 不予短路，降级 LLM。
                _reject_reason_kind = "no_bounded_evidence"
            else:
                _reject_reason_kind = ""
            if _reject_reason_kind:
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.semantic.low_relevance',
                    'trace_id_ctx': trace_id,
                    'message': '[语义层] 候选不足信不予短路（kind=%s skill=%s 融合分=%.3f 有界相似度=%s min_score=%.2f），降级 LLM' % (
                        _reject_reason_kind, top1.skill_id, top1.score,
                        ("%.3f" % _relevance) if _relevance is not None else "无",
                        min_score),
                    'skill_id': top1.skill_id,
                    'rrf_score': float(top1.score),
                    'bounded_relevance': _relevance,
                    'reject_kind': _reject_reason_kind,
                    'min_score': min_score,
                    'retrieval_method': result.retrieval_method,
                }))
                log_layer_result(
                    LAYER_SEMANTIC, DECISION_MISS, trace_id,
                    level=logging.DEBUG,
                    action='orchestrator.semantic.low_relevance',
                    message='[语义层] 未命中（%s；融合分 %.3f 为排名归一化值）: skill=%s' % (
                        _reject_reason_kind, top1.score, top1.skill_id),
                    duration_ms=elapsed_ms,
                    score=top1.score,
                    skill_id=top1.skill_id,
                    retrieval_method=result.retrieval_method,
                )
                _emit_learning_metric("record_semantic_query", hit=False)
                return None

            # 【变易】二次校验阈值 — 防御 SkillLoader.match 未过滤的低分候选
            # 不依赖 SkillLoader.match 内部过滤行为，orchestrator 层面独立把控阈值
            if top1.score < min_score:
                # 任务6: 统一层日志（语义层未命中, 中间结果 → DEBUG, 含 top1 分数作为决策依据）
                log_layer_result(
                    LAYER_SEMANTIC, DECISION_MISS, trace_id,
                    level=logging.DEBUG,
                    action='orchestrator.semantic.miss',
                    message='[语义层] 未命中 (top1 score=%.3f < min_score=%.2f, %.2fms, method=%s)' % (
                        top1.score, min_score, elapsed_ms, result.retrieval_method),
                    duration_ms=elapsed_ms,
                    score=top1.score,
                    retrieval_method=result.retrieval_method,
                )
                # TASK-03: 语义层 miss 埋点（hit=False；埋点异常不影响主链路）
                _emit_learning_metric("record_semantic_query", hit=False)
                return None
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.hit', 'trace_id_ctx': trace_id, 'message': '[语义层] 命中 top1=%s score=%.3f (%d 命中, %.2fms, method=%s, reranked=%s, fallback=%s)' % (top1.skill_id, top1.score, len(result.matches), elapsed_ms, result.retrieval_method, result.reranked, result.fallback_used)}))
            # 【不易】埋点后移（P0 修复）：仅在 instruction 加载成功且非空后才记录 semantic，
            # 避免 load_instruction 失败 / 空 instruction 降级 LLM 时与 L418 llm 埋点双重计数。

            # 加载 top1 技能的 instruction（Layer 2）— 命中后短路返回的关键
            # 【不易】load_instruction 失败或返回空 → 降级 LLM（不抛异常）
            try:
                # 【2026-10-28】改用 service 入口：它带「无文件轨 → 回退主轨 content」的兜底。
                # 直接用 svc.loader 时，8 个只有主轨的技能（external_agent 运行期导入的那批）
                # 即使 L1 命中也会 instruction_failed ⇒ 静默降级 LLM，等于这些技能永远不生效。
                instr_data = svc.load_skill_instruction(top1.skill_id, source="semantic")
                if isinstance(instr_data, dict):
                    instruction = instr_data.get("instruction", "") or ""
                else:
                    instruction = str(instr_data) if instr_data else ""
            except Exception as instr_e:
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.instruction_failed', 'trace_id_ctx': trace_id, 'message': '[语义层] load_instruction 失败，降级 LLM: skill=%s err=%s' % (top1.skill_id, instr_e)}))
                # 任务6: 统一层日志（instruction 加载失败 → 降级算未命中, 中间结果 → DEBUG）
                log_layer_result(
                    LAYER_SEMANTIC, DECISION_MISS, trace_id,
                    level=logging.DEBUG,
                    action='orchestrator.semantic.instruction_failed',
                    message='[语义层] load_instruction 失败，降级 LLM: skill=%s' % (top1.skill_id,),
                    duration_ms=elapsed_ms,
                    score=top1.score,
                    skill_id=top1.skill_id,
                )
                # TASK-03: 语义层 miss 埋点（hit=False；埋点异常不影响主链路）
                _emit_learning_metric("record_semantic_query", hit=False)
                return None

            if not instruction.strip():
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.empty_instruction', 'trace_id_ctx': trace_id, 'message': '[语义层] instruction 为空，降级 LLM: skill=%s' % (top1.skill_id,)}))
                # 任务6: 统一层日志（检索命中但 instruction 为空 → 降级算未命中, 中间结果 → DEBUG）
                log_layer_result(
                    LAYER_SEMANTIC, DECISION_MISS, trace_id,
                    level=logging.DEBUG,
                    action='orchestrator.semantic.empty_instruction',
                    message='[语义层] instruction 为空，降级 LLM: skill=%s' % (top1.skill_id,),
                    duration_ms=elapsed_ms,
                    score=top1.score,
                    skill_id=top1.skill_id,
                )
                # TASK-03: 语义层 miss 埋点（hit=False；埋点异常不影响主链路）
                _emit_learning_metric("record_semantic_query", hit=False)
                return None

            # 记录 trace span
            if trace_id:
                try:
                    trace_store.add_span(trace_id, TraceSpan(
                        span_id=f"{trace_id}_semantic",
                        operation="semantic_match",
                        start_time=ts_sem, end_time=time.time(),
                        duration_ms=elapsed_ms,
                        status="hit",
                        metadata={
                            "top1_skill": top1.skill_id,
                            "top1_score": top1.score,
                            "match_count": len(result.matches),
                            "retrieval_method": result.retrieval_method,
                            "instruction_len": len(instruction),
                        },
                    ))
                except Exception:
                    pass

            # 缓存 skill_ids 供 _call_llm 增强上下文（向后兼容现有属性）
            self._semantic_matched_skills = [m.skill_id for m in result.matches]

            # 【不易】语义层埋点（P0 修复后移至此）：仅在确认命中（instruction 加载成功且非空）
            # 后记录，守 INV-2（业务结果已确定后才埋点）。
            # 上方 load_instruction 失败和空 instruction 的降级路径已 return None，不会执行本行。
            _record_intent_layer("semantic")
            # 任务6: 统一层日志（语义层命中, 决策点 INFO, 含 top1 score 作为决策依据）
            log_layer_result(
                LAYER_SEMANTIC, DECISION_HIT, trace_id,
                message='[语义层] 命中 top1=%s score=%.3f (%d 命中, %.2fms, method=%s)' % (
                    top1.skill_id, top1.score, len(result.matches), elapsed_ms,
                    result.retrieval_method),
                duration_ms=elapsed_ms,
                score=top1.score,
                skill_id=top1.skill_id,
                retrieval_method=result.retrieval_method,
                reranked=result.reranked,
                fallback_used=result.fallback_used,
            )
            # TASK-03: 语义层命中埋点（hit=True 计入 skill 命中率与 token 复用；
            # 埋点异常不影响主链路）
            _emit_learning_metric(
                "record_semantic_query", hit=True,
                saved_tokens=_get_learning_saved_estimate(),
            )
            # 【排查】打印 semantic 埋点触发时的 total 计数值 + instruction 加载状态
            # 验证两件事：(1) 分母同步——ratio 总和恒 = 1.0；(2) INV-2——instruction 已成功加载才埋点。
            # 注：能执行到此行说明 instruction 已加载成功且非空（上方失败/空路径已 return None），
            #     故 instruction_loaded 恒为 True，此字段用于 dashboard 显式过滤"埋点时机正确性"。
            try:
                from agent.monitoring.prometheus import _intent_layer_counts as _ilc
                _sem_total = sum(_ilc.values())
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.semantic.metric_total',
                    'trace_id_ctx': trace_id,
                    'message': '[埋点] semantic 触发, total=%d, counts=%s, skill=%s, score=%.3f, instr_len=%d, instr_loaded=success' % (
                        _sem_total, dict(_ilc), top1.skill_id, top1.score, len(instruction)
                    ),
                    'metric_total': _sem_total,
                    'layer_counts': dict(_ilc),
                    'skill_id': top1.skill_id,
                    'top1_score': float(top1.score),
                    'instruction_len': len(instruction),
                    'instruction_loaded': True,
                }))
            except Exception:
                pass

            return {
                "output": instruction,
                "skill_id": top1.skill_id,
                "score": top1.score,
                "retrieval_method": result.retrieval_method,
                "reranked": result.reranked,
                "fallback_used": result.fallback_used,
                "elapsed_ms": elapsed_ms,
            }

        except Exception as e:
            elapsed_ms = (time.perf_counter() - _ts_sem_pf) * 1000
            # TD-2: 语义层异常独立计层（与 semantic 互斥；与后续 llm 埋点不同阶段，不双计）
            _record_intent_layer("semantic_failed")
            # 【不易】语义层任何异常都降级到 LLM，不阻断主链路
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.error', 'trace_id_ctx': trace_id, 'message': '[语义层] 异常降级到 LLM (%.2fms): %s' % (elapsed_ms, e)}))
            # 任务6: 统一层日志（语义层异常 → WARNING）
            log_layer_result(
                LAYER_SEMANTIC, DECISION_ERROR, trace_id,
                level=logging.WARNING,
                action='orchestrator.semantic.error',
                message='[语义层] 异常降级到 LLM',
                duration_ms=elapsed_ms,
                error=str(e)[:200],
            )
            # 【变易】发送告警到监控系统，便于线上排查（上报失败不影响主链路）
            try:
                if _MONITORING_AVAILABLE:
                    collector = get_metrics_collector()
                    collector.increment_counter("count.orchestrator.semantic.error")
                if self._error_reporter:
                    self._error_reporter.report_error(
                        error=e, level=AlertLevel.WARNING,
                        context={
                            'layer': 'semantic',
                            'user_input': user_input[:200],
                            'trace_id': trace_id,
                            'elapsed_ms': round(elapsed_ms, 2),
                            'fallback': 'llm',
                            'session_id': _sid,
                        },
                    )
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.error_reported', 'trace_id_ctx': trace_id, 'message': '[语义层] 异常已上报监控系统'}))
            except Exception as report_error:
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.semantic.report_failed', 'trace_id_ctx': trace_id, 'message': '[语义层] 告警上报失败（不影响主链路）: %s' % (report_error,)}))
            return None

    # ════════════════════════════════════════════════════════════════════
    #  主链路拒识 — 未知意图判定（三层漏斗第 3 层，LLM 调用之前）
    # ════════════════════════════════════════════════════════════════════

    # 拒识配置硬编码默认值（与 config.yaml orchestrator.reject 同源）
    _REJECT_DEFAULTS: Dict[str, Any] = {
        "enabled": True,
        "threshold": 0.3,
        "llm_min_confidence": 0.5,
    }

    @classmethod
    def _load_reject_config(cls) -> Dict[str, Any]:
        """读取拒识配置 — 优先级: 环境变量 > config.yaml > 硬编码默认值

        架构层级：[TLM-L2] 拒识配置加载

        分层配置架构（与 _load_semantic_layer_config 同源模式）:
            层0: 硬编码默认值（_REJECT_DEFAULTS，最终兜底）
            层1: config.yaml orchestrator.reject（业务配置主源）
            层2: 环境变量（运维 hotfix 覆盖，优先级最高）

        config.yaml 路径: orchestrator.reject.{enabled,threshold,llm_min_confidence}
        环境变量: ORCHESTRATOR_REJECT_ENABLED / ORCHESTRATOR_REJECT_THRESHOLD
                  / ORCHESTRATOR_LLM_MIN_CONFIDENCE

        【不易】硬编码默认值作为最终兜底，config.yaml 缺失/解析失败不影响主链路
        【变易】复用 _SEM_CONFIG_PATH（共享 config.yaml 路径，避免重复初始化）
        【简易】无 SQLite 持久化（拒识配置无需热更，简化实现）
        """
        config = dict(cls._REJECT_DEFAULTS)

        # 层1: config.yaml（复用 _SEM_CONFIG_PATH，避免重复路径初始化）
        try:
            if cls._SEM_CONFIG_PATH is None:
                from pathlib import Path
                cls._SEM_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            if cls._SEM_CONFIG_PATH.exists():
                import yaml as _yaml
                with open(cls._SEM_CONFIG_PATH, "r", encoding="utf-8") as f:
                    data = _yaml.safe_load(f) or {}
                reject_cfg = (data.get("orchestrator", {}) or {}).get("reject", {}) or {}
                # 仅覆盖已知键，类型与默认值一致才接受
                for key in cls._REJECT_DEFAULTS:
                    if key in reject_cfg and reject_cfg[key] is not None:
                        config[key] = reject_cfg[key]
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.reject.config.fallback', 'message': '[拒识] config.yaml 读取失败，降级到默认值: %s' % (e,)}))

        # 层2: 环境变量覆盖（最高优先级，运维 hotfix）
        env_enabled = os.environ.get("ORCHESTRATOR_REJECT_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            config["enabled"] = env_enabled.strip().lower() in ("true", "1", "yes")

        env_threshold = os.environ.get("ORCHESTRATOR_REJECT_THRESHOLD")
        if env_threshold is not None and env_threshold.strip():
            try:
                config["threshold"] = float(env_threshold.strip())
            except (ValueError, TypeError):
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.reject.config.invalid_threshold', 'message': '[拒识] ORCHESTRATOR_REJECT_THRESHOLD 非法值已忽略: %s' % (env_threshold,)}))

        env_llm_conf = os.environ.get("ORCHESTRATOR_LLM_MIN_CONFIDENCE")
        if env_llm_conf is not None and env_llm_conf.strip():
            try:
                config["llm_min_confidence"] = float(env_llm_conf.strip())
            except (ValueError, TypeError):
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.reject.config.invalid_llm_confidence', 'message': '[拒识] ORCHESTRATOR_LLM_MIN_CONFIDENCE 非法值已忽略: %s' % (env_llm_conf,)}))

        return config

    # TASK-01：规划接线（wire）配置硬编码默认值（与 config.yaml planning.wire_* 同源）
    _WIRE_DEFAULTS: Dict[str, Any] = {
        "enabled": False,            # 灰度开关默认 false：未开启前生产行为与现状逐字节等价
        "min_complexity": "COMPLEX",  # 触发规划的最低复杂度（TRIVIAL/SIMPLE/NORMAL/COMPLEX）
        "timeout_seconds": 30,        # 规划调用超时（秒），超时回退 LLM
    }

    @classmethod
    def _load_planning_wire_config(cls) -> Dict[str, Any]:
        """读取规划接线配置（TASK-01）— 优先级: 环境变量 > config.yaml > 硬编码默认值

        架构层级：[TLM-L2] 规划接线配置加载（与 _load_reject_config 同源模式）

        config.yaml 路径: planning.wire_{enabled,min_complexity,timeout_seconds}
        环境变量: PLANNING_WIRE_ENABLED / PLANNING_WIRE_MIN_COMPLEXITY
                  / PLANNING_WIRE_TIMEOUT_SECONDS

        【不易】硬编码默认值作为最终兜底，config.yaml 缺失/解析失败不影响主链路；
               wire_enabled 默认 false（灰度开关），未开启前接线分支整体 inert。
        """
        config = dict(cls._WIRE_DEFAULTS)

        # 层1: config.yaml（复用 _SEM_CONFIG_PATH，避免重复路径初始化）
        try:
            if cls._SEM_CONFIG_PATH is None:
                from pathlib import Path
                cls._SEM_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            if cls._SEM_CONFIG_PATH.exists():
                import yaml as _yaml
                with open(cls._SEM_CONFIG_PATH, "r", encoding="utf-8") as f:
                    data = _yaml.safe_load(f) or {}
                plan_cfg = (data.get("planning", {}) or {})
                if plan_cfg.get("wire_enabled") is not None:
                    config["enabled"] = bool(plan_cfg.get("wire_enabled"))
                if plan_cfg.get("wire_min_complexity") is not None:
                    config["min_complexity"] = str(plan_cfg.get("wire_min_complexity"))
                if plan_cfg.get("wire_timeout_seconds") is not None:
                    config["timeout_seconds"] = float(plan_cfg.get("wire_timeout_seconds"))
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.planning_wire.config.fallback', 'message': '[规划接线] config.yaml 读取失败，降级到默认值: %s' % (e,)}))

        # 层2: 环境变量覆盖（最高优先级，运维 hotfix）
        env_enabled = os.environ.get("PLANNING_WIRE_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            config["enabled"] = env_enabled.strip().lower() in ("true", "1", "yes")
        env_min = os.environ.get("PLANNING_WIRE_MIN_COMPLEXITY")
        if env_min is not None and env_min.strip():
            config["min_complexity"] = env_min.strip().upper()
        env_timeout = os.environ.get("PLANNING_WIRE_TIMEOUT_SECONDS")
        if env_timeout is not None and env_timeout.strip():
            try:
                config["timeout_seconds"] = float(env_timeout.strip())
            except (ValueError, TypeError):
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.planning_wire.config.invalid_timeout', 'message': '[规划接线] PLANNING_WIRE_TIMEOUT_SECONDS 非法值已忽略: %s' % (env_timeout,)}))

        return config

    # TASK-02：学习机制接线（反思持久化 + 认知规则评估）配置硬编码默认值
    _LEARNING_DEFAULTS: Dict[str, Any] = {
        # 反思产物写入检索面开关（观察模式）：false 保持现状仅写内存/日志
        "reflection_persist": False,
        # ReflectionEngine 规则评估开关（保守模式）：false 不评估；true 只记录不干预
        "critic_evaluation_enabled": False,
    }

    @staticmethod
    def _parse_bool_flag(value: Any) -> bool:
        """yaml 开关值安全解析（TASK-02）— 布尔原样返回；字符串按 true/1/yes 判 True，
        其余（含 "false"/"0"，运维误加引号场景）判 False。
        【不易】保护 config.yaml false 默认语义：bool("false")==True 会把关闭开关误读为开启。"""
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("true", "1", "yes")

    @classmethod
    def _load_learning_config(cls) -> Dict[str, Any]:
        """读取学习机制接线配置（TASK-02）— 优先级: 环境变量 > config.yaml > 硬编码默认值

        架构层级：[TLM-L2] 学习接线配置加载（与 _load_planning_wire_config 同源模式）

        config.yaml 路径: learning.reflection_persist / features.critic_evaluation_enabled
        环境变量: LEARNING_REFLECTION_PERSIST / CRITIC_EVALUATION_ENABLED

        【不易】硬编码默认值作为最终兜底，config.yaml 缺失/解析失败不影响主链路；
               两开关默认 false（观察/保守模式），未开启前接线分支整体 inert。
        """
        config = dict(cls._LEARNING_DEFAULTS)

        # 层1: config.yaml（复用 _SEM_CONFIG_PATH，避免重复路径初始化）
        try:
            if cls._SEM_CONFIG_PATH is None:
                from pathlib import Path
                cls._SEM_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            if cls._SEM_CONFIG_PATH.exists():
                import yaml as _yaml
                with open(cls._SEM_CONFIG_PATH, "r", encoding="utf-8") as f:
                    data = _yaml.safe_load(f) or {}
                learning_cfg = data.get("learning", {}) or {}
                features_cfg = data.get("features", {}) or {}
                if learning_cfg.get("reflection_persist") is not None:
                    config["reflection_persist"] = cls._parse_bool_flag(learning_cfg.get("reflection_persist"))
                if features_cfg.get("critic_evaluation_enabled") is not None:
                    config["critic_evaluation_enabled"] = cls._parse_bool_flag(features_cfg.get("critic_evaluation_enabled"))
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.learning.config.fallback', 'message': '[学习接线] config.yaml 读取失败，降级到默认值: %s' % (e,)}))

        # 层2: 环境变量覆盖（最高优先级，运维 hotfix）
        env_reflect = os.environ.get("LEARNING_REFLECTION_PERSIST")
        if env_reflect is not None and env_reflect.strip():
            config["reflection_persist"] = env_reflect.strip().lower() in ("true", "1", "yes")
        env_critic = os.environ.get("CRITIC_EVALUATION_ENABLED")
        if env_critic is not None and env_critic.strip():
            config["critic_evaluation_enabled"] = env_critic.strip().lower() in ("true", "1", "yes")

        # 【排查】解析后最终生效值（含环境变量来源，一条日志看清三层优先级结果）
        logger.info(log_dict({'module_name': 'orchestrator',
                              'action': 'orchestrator.learning.config.loaded',
                              'message': '[学习接线] 配置生效: reflection_persist=%s critic_evaluation_enabled=%s (env_reflect=%r env_critic=%r)' % (
                                  config['reflection_persist'], config['critic_evaluation_enabled'],
                                  env_reflect, env_critic)}))

        return config

    def _should_reject(
        self,
        intent: Optional[str],
        confidence: Any,
        semantic_result: Optional[Dict[str, Any]],
    ) -> Tuple[bool, str]:
        """未知意图拒识判定 — 规则层+语义层双未命中 + 语义最高分 < 阈值

        架构层级：三层漏斗第 3 层（拒识层，LLM 调用之前）

        判定逻辑（隐式判定，守【简易】）:
        - 规则层未命中：执行到此处即 WorkflowEngine + 模板层均未命中（已隐含）
        - 语义层未命中：semantic_result is None
        - 语义最高分 < 阈值：semantic_result is None 隐含 top1.score < semantic_layer.min_score
          （_semantic_layer_match 已用 min_score 过滤低分候选）
        - 规则层置信度低：confidence 非 HIGH（IntentRouter 返回 Confidence 枚举）

        【不易】拒识返回统一文案 + 转人工建议，不抛异常
        【变易】阈值通过 ORCHESTRATOR_REJECT_THRESHOLD 配置，默认 0.3
        【简易】隐式判定，不修改 _semantic_layer_match 返回契约

        Args:
            intent: IntentRouter.classify 返回的意图字符串
            confidence: IntentRouter.classify 返回的 Confidence 枚举
            semantic_result: _semantic_layer_match 返回的 dict（含 score）或 None

        Returns:
            (should_reject, reason): should_reject=True 时 reason 含拒识原因（供日志记录）
        """
        cfg = self._load_reject_config()
        if not cfg["enabled"]:
            # 【日志】拒识总开关关闭，记录便于排查"为何未拒识"
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.should_reject.disabled', 'message': '[拒识判定] 拒识已禁用 (ORCHESTRATOR_REJECT_ENABLED=false)，放行到 LLM'}))
            return False, "reject_disabled"

        threshold = float(cfg["threshold"])

        # 条件1：语义层未命中（隐含语义最高分 < min_score，即 < 阈值默认 0.3）
        # semantic_result 非 None 表示语义层已命中，不应拒识
        if semantic_result is not None:
            _sem_score = semantic_result.get('score', 0.0) if isinstance(semantic_result, dict) else 0.0
            # 【日志】语义层命中，记录分数便于排查"为何放行"
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.should_reject.semantic_hit', 'message': '[拒识判定] 语义层已命中 (score=%.3f >= threshold=%.2f)，放行' % (_sem_score, threshold), 'semantic_score': _sem_score, 'reject_threshold': threshold}))
            return False, "semantic_hit"

        # 条件2：规则层置信度非 HIGH（confidence 为 Confidence 枚举）
        # Confidence 枚举名兼容多种实现（HIGH/HIGH_CONFIDENCE 等），用字符串包含判定
        _conf_str = str(confidence).upper() if confidence is not None else "UNKNOWN"
        _is_high = ("HIGH" in _conf_str)
        if _is_high:
            # 【日志】规则层高置信度，记录 confidence 值便于排查"为何放行"
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.should_reject.rule_high_confidence', 'message': '[拒识判定] 规则层高置信度 (%s)，放行到 LLM' % (_conf_str,), 'confidence': _conf_str}))
            return False, "rule_high_confidence"

        # 双未命中 + 低置信度 → 拒识
        # 语义层 None 时无法获取分数，按隐式判定（top1.score < min_score ≤ threshold 期望值）
        # 若 min_score 与 threshold 解耦调优，此处的隐式判定仍保守正确（语义层未命中即拒识候选）
        reason = "rule_and_semantic_both_miss: intent=%s confidence=%s semantic=None threshold=%.2f" % (
            intent, _conf_str, threshold
        )
        # 【日志】拒识触发，记录完整判定上下文（各层分数 + 阈值 + 意图）
        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.should_reject.rejected', 'message': '[拒识判定] 规则层+语义层双未命中 + 低置信度 → 拒识: %s' % (reason,), 'intent': intent, 'confidence': _conf_str, 'semantic_result': semantic_result, 'reject_threshold': threshold}))
        return True, reason

    # ════════════════════════════════════════════════════════════════════
    #  健康检查
    # ════════════════════════════════════════════════════════════════════

    def check_health(self) -> list:
        """检查我的身体状态（感知层）"""
        from sensor.sensor_reading import SensorReading
        readings = self.body.collect_quick()
        self._current_mode = self._behavior.evaluate(readings)
        self._last_health_check = time.time()

        if self._v2_lifetrace and self._trace_recorder:
            for reading in readings:
                self._trace_recorder.record_sensor(
                    sensor_type=reading.sensor_name,
                    data={
                        "value": reading.value,
                        "unit": reading.unit,
                        "severity": reading.severity,
                    },
                    metadata={"interaction_id": self._interaction_count},
                )

        return readings

    def get_behavior_mode(self):
        """获取我当前的行为模式"""
        return self._current_mode

    def context_limit_info(self) -> Dict[str, Any]:
        """上下文窗口上限 + 来源的**公开读取口**（TASK-S11-03 R3）。

        Why（真机口径分叉，代码行级）::

            `plugins/chat.py:306` 修复前是
                ``_token_limit = _cfg.get("memory", "token_limit", default=4096)``
            而 `config.yaml` 的 ``memory`` 段**没有** ``token_limit`` 键
            （`agent/orchestrator/lifecycle_manager.py:283-289` 已实测确认），
            于是分母恒为硬编码 4096；真正用于组装上下文的是
            ``_memory_token_limit``（同一处落到内置默认值 131072）。
            两个分母差 32 倍 —— 同一响应里 ``context.percentage`` 会报 >100%，
            而 ``metadata.context_notice.pct`` 只报个位数，读数互相矛盾。

        本方法是该上限对**插件/HTTP 层**暴露的唯一读取口，取代各调用方自行
        ``getattr(obj, "_memory_token_limit", 4096)`` 这类会重新长出硬编码分母的写法。

        Returns:
            ``{"limit_tokens": int|None, "limit_source": str, "available": bool}``

            【不易】上限不可得（属性缺位 / 非正整数 / 类型不对）时
            ``limit_tokens`` 记 ``None``、``limit_source`` 记 ``"unavailable"``，
            **绝不以 4096 之类的硬编码值冒充分母** —— 那样比没有读数更坏：
            它看起来像个可信的数。
        """
        limit = getattr(self, "_memory_token_limit", None)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            return {"limit_tokens": None, "limit_source": "unavailable",
                    "available": False}
        return {
            "limit_tokens": int(limit),
            "limit_source": self._context_limit_source(),
            "available": True,
        }

    def _context_limit_source(self) -> str:
        """上下文窗口上限的**来源**（供告警披露，读数必须可复核）。

        TASK-S10-03 现象A：修复前告警只给一个百分比，分母（``_memory_token_limit``）
        从哪来完全不可见——而 `plugins/chat.py:298-327` 的 ``context.percentage``
        用的是另一个硬编码 4096（见 docs/zh/真用前置_模型凭证核查_20260913.md §八 D4），
        两个分母混着读，就会出现「27% 却即将耗尽」这类自相矛盾的结论。
        故此处显式声明来源，由 LifecycleManager 在初始化时写入
        （``config.yaml:memory.token_limit`` / ``builtin_default`` / 运行时注入）。
        """
        source = getattr(self, "_memory_token_limit_source", None)
        if isinstance(source, str) and source:
            return source
        return "runtime_injected"

    #: 单次回复 token 的**硬上限**缺省值。
    #: 远小于 provider 实测能力（deepseek-flash 393216），但已足以覆盖长回答/长代码；
    #: 再往上只推高延迟与成本，不带来更好结果。可用 CP_CHAT_MAX_OUTPUT_CEILING 覆盖。
    #:
    #: 【2026-10-03 审计 P2-5】以下四个名字原先是本文件里**又一份副本**（与
    #: agent/chat_limits.py 各写一份）。现改为指向共享模块的同一对象：既保住
    #: 既有引用面（外部/测试仍可读 Orchestrator.MAX_OUTPUT_TIER_LARGE），又消除副本。
    MAX_OUTPUT_CEILING_DEFAULT = _chat_limits.MAX_OUTPUT_CEILING_DEFAULT
    #: 模型名启发式的两档（与原实现逐字一致的名单/取值），在本方法里只当**下限**
    MAX_OUTPUT_TIER_LARGE = _chat_limits.MAX_OUTPUT_TIER_LARGE
    MAX_OUTPUT_TIER_SMALL = _chat_limits.MAX_OUTPUT_TIER_SMALL
    #: 命中即按"大输出模型"对待的模型名片段（原实现 + v4-pro 一类）
    _LARGE_OUTPUT_MODEL_HINTS = _chat_limits.LARGE_OUTPUT_MODEL_HINTS

    def _resolve_max_output_tokens(self, model: str) -> int:
        """单次回复的 ``max_tokens``：**配置优先 + 启发式兜底 + 硬上限收敛**

        【为什么改成配置驱动】原实现是纯模型名启发式（``pro``/``ultra``/``reasoner`` → 16384，
        否则 8192），而同名的 ``memory.per_message_recv_limit`` 旋钮**全仓没有任何读取方**：
        界面上把它调大调小，回复长度一动不动。实测本机模型
        （``deepseek-flash`` = DeepSeek-V4.1-Flash）``max_output_tokens=393216``，
        而界面只给 8192 —— 模型的 1/48。

        规则（三条都必要，缺一条就会重演本次缺陷）：
          1. ``memory.per_message_recv_limit`` > 0 ⇒ 用它（旋钮**真正生效**）；
             未配置/为 0 ⇒ 按模型名分档，与改动前**逐字一致**；
          2. 结果**不低于**该分档值 ⇒ 单调不减：配置缺失绝不会让回复比以前更短；
          3. 结果**不超过** ``CP_CHAT_MAX_OUTPUT_CEILING``（缺省 131072）⇒ 一个手滑的大数字
             不会把 provider 打回 400（deepseek-flash 实测上限 393216）。

        Args:
            model: 本次请求实际下发的模型名（用于第 1 条的兜底分档）。

        Returns:
            可直接写进请求体的 ``max_tokens``（恒为正整数）。
        """
        cfg = getattr(self, "_config", None) or getattr(self, "config", None) or {}
        configured = 0
        try:
            memory_cfg = cfg.get("memory") or {}
            configured = int(memory_cfg.get("per_message_recv_limit") or 0)
        except (AttributeError, TypeError, ValueError):
            # 配置形状异常（None / 非映射 / 非整数）⇒ 按"未配置"处理，绝不因此报错
            configured = 0

        # 档位判定也只有一份实现（agent/chat_limits.tier_floor）
        floor = _chat_limits.tier_floor(model)
        # 三条规则的**实现只有一份**（agent/chat_limits.py）。工作台流式路径共用它 ——
        # 否则就是"同一次对话换个入口就换一套上限"：2026-10-02 实测工作台把
        # `max_tokens=2048` 写死在请求里，界面把"单次回复"调到 16384 对它毫无作用。
        from agent.chat_limits import resolve_max_output_tokens as _resolve
        return _resolve(configured, model, floor=floor)

    def _check_context_usage(self) -> Optional[dict]:
        """检查上下文使用率和压缩退化程度，返回结构化告警（或 None）

        TASK-S10-03 现象A 口径修正:
            "critical" 有**两个互相独立**的成因，文案必须分别说清，不得混用：
              1. ``summary_degraded``：``compress_rounds >= 5`` —— 摘要退化，
                 与窗口占用百分比**无关**（真机 27% 就是这一支）；
              2. ``usage_high``：``pct >= 95`` —— 真实窗口占用高。
            修复前 `process()` 无视成因，一律拼「当前会话上下文即将耗尽（已使用 27%）」，
            造出自相矛盾的读数。

        Returns:
            {"level": "info"|"warning"|"critical",
             "reason": "summary_degraded"|"usage_high"|"summary_warning"|"usage_info",
             "pct": float, "used_tokens": int, "limit_tokens": int,
             "limit_source": str, "compress_rounds": int, "message": str}
        """
        if not self._memory:
            return None
        try:
            context = self._memory.get_context(token_limit=self._memory_token_limit)
            if not context:
                return None
            total_tokens = self._memory._token_counter.count_messages(context)
            limit = self._memory_token_limit
            pct = (total_tokens / limit) * 100 if limit else 0.0
            compress_rounds = self._memory.compress_rounds
            # 【E0-2④ · 2026-11-26】编排侧的真实装配量也登记进 token-meter：
            #   与 /api/context/status、压缩触发读的是同一个入口（memory/token_meter.py）。
            try:
                from memory import token_meter as _token_meter
                _token_meter.record(self._current_session_key(),
                                    prompt_tokens=int(total_tokens),
                                    window_tokens=int(limit) if limit else None,
                                    source="orchestrator")
            except Exception:  # noqa: BLE001 读数登记失败不得影响编排
                pass

            base = {
                "pct": round(pct, 1),
                "used_tokens": int(total_tokens),
                "limit_tokens": int(limit),
                "limit_source": self._context_limit_source(),
                "compress_rounds": compress_rounds,
            }
            # 读数尾巴：把分母与来源一起给出，避免「百分比孤零零」被误读。
            # 两种变体：(1) 供「不提百分比」的摘要退化文案用；(2) 供已含百分比的占用文案用。
            usage_tail = (
                f"（窗口占用 {pct:.0f}%：{int(total_tokens)}/{int(limit)} tokens，"
                f"上限来源 {base['limit_source']}）"
            )
            usage_tail_short = (
                f"（{int(total_tokens)}/{int(limit)} tokens，"
                f"上限来源 {base['limit_source']}）"
            )

            if compress_rounds >= 5:
                # 【不易】这一支与 pct 无关：不得出现「即将耗尽」措辞
                return dict(base, level="critical", reason="summary_degraded",
                            message=(
                                f"上下文摘要已压缩 {compress_rounds} 次，摘要退化明显，"
                                f"建议创建新会话继续对话；{usage_tail}"
                            ))
            if compress_rounds >= 3:
                return dict(base, level="warning", reason="summary_warning",
                            message=(
                                f"上下文摘要已压缩 {compress_rounds} 次，"
                                f"建议准备切换到新会话；{usage_tail}"
                            ))

            if pct >= 95:
                return dict(base, level="critical", reason="usage_high",
                            message=(
                                f"上下文窗口占用已达 {pct:.0f}%，即将耗尽，"
                                f"建议创建新会话继续对话；{usage_tail_short}"
                            ))
            elif pct >= 80:
                return dict(base, level="warning", reason="usage_high",
                            message=(
                                f"上下文窗口占用 {pct:.0f}%，"
                                f"建议准备切换到新会话；{usage_tail_short}"
                            ))
            elif pct >= 60:
                return dict(base, level="info", reason="usage_info",
                            message=f"上下文窗口占用 {pct:.0f}%；{usage_tail_short}")
            return None
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._check_context_usage.log', 'message': '检查上下文使用率时出错: %s' % (e,)}))
            return None

    @staticmethod
    def _extract_keywords(text: str, max_keywords: int = 3) -> list:
        """从文本中提取关键词

        规则：
        - 空字符串/纯特殊字符 → []
        - 短句（≤4字）→ 整体作为一个关键词
        - 长句 → 按标点/空格分割，过滤停用词与过短片段，去重
        """
        if not text or not text.strip():
            return []

        # 纯特殊字符（无中文/字母数字）→ []
        if not _re.search(r'[\w\u4e00-\u9fff]', text):
            return []

        # 短句（≤4个字符）→ 整体作为关键词
        if len(text) <= 4:
            return [text]

        # 长句 → 按标点/空格分割
        segments = _re.split(r'[，。！？；：、,.\!?;:\s]+', text)
        stopwords = {'帮我', '一下', '这个', '的', '了', '是', '在', '我',
                     '你', '他', '她', '它', '和', '与', '及', '并', '而'}
        keywords = []
        for seg in segments:
            seg = seg.strip()
            if not seg or len(seg) < 2:
                continue
            if seg in stopwords:
                continue
            if seg not in keywords:
                keywords.append(seg)
            if len(keywords) >= max_keywords:
                break

        # 无标点长句分割后只有一个片段 → 直接返回
        if not keywords:
            return [text]

        return keywords[:max_keywords]

    # ════════════════════════════════════════════════════════════════════
    #  会话级「本轮」状态（tool_steps / reasoning）—— TASK-S9-01
    # ════════════════════════════════════════════════════════════════════
    #
    #  修复前：这两个值挂在全局单例的实例属性 `_last_tool_steps` / `_last_reasoning`
    #  上（last-write-wins、未按会话隔离），本轮没写就返回上一轮的值 ⇒ 跨轮串台；
    #  且 `_result.get("reasoning") or self._last_reasoning` 会在 None 时主动保留旧值。
    #
    #  修复后：唯一存储是 `_turn_state_store`（按会话键隔离），唯一写入口是
    #  `_set_turn_state`（显式赋值，无 `or` 回退），唯一读入口是 `last_turn_state`
    #  （本轮无内容返回空）。每轮入口 `_begin_turn` 先清空本轮槽位。

    def _ensure_turn_state_store(self) -> TurnStateStore:
        """惰性初始化会话级 state 存储（``__new__`` 构造的实例也要可用）。"""
        store = self.__dict__.get("_turn_state_store")
        if store is None:
            with _TURN_STATE_INIT_LOCK:
                store = self.__dict__.get("_turn_state_store")
                if store is None:
                    store = TurnStateStore(
                        max_sessions=getattr(self, "_TURN_STATE_MAX_SESSIONS",
                                             _TURN_STATE_MAX_SESSIONS_DEFAULT))
                    self.__dict__["_turn_state_store"] = store
        return store

    def _begin_turn(self, session_id: Optional[str] = None) -> str:
        """标记「本轮开始」：把上一次的本轮状态滚入 previous 并清空本轮槽位。

        每轮入口（``process``）调用一次。清空是「本轮无内容 ⇒ 返回空」的前提：
        走短路路径（模板层 / 语义层 / 工作流层）的轮次不会写 tool_steps，
        若不先清空，响应装配会读到上一轮的残留值。

        Returns:
            归一化后的会话键（供本轮后续读写复用）
        """
        key = self._turn_session_key(session_id)
        self._ensure_turn_state_store().begin(key)
        return key

    def _turn_session_key(self, session_id: Optional[str] = None) -> str:
        """会话键归一化：显式参数 → 实例 ``_session_id`` → ``__default__``"""
        return _normalize_session_key(
            session_id if session_id is not None
            else getattr(self, "_session_id", None))

    def _set_turn_state(self, session_id: Optional[str] = None, *,
                        tool_steps: Any = _TURN_STATE_UNSET,
                        reasoning: Any = _TURN_STATE_UNSET) -> None:
        """**唯一**写入口：显式写入本轮 tool_steps / reasoning。

        【不易】禁止任何 ``value or old_value`` 形式的回退 —— 显式传入 ``None``
        就必须真实落 ``None``（D2 串台的直接注入点正是这种回退）。
        """
        self._ensure_turn_state_store().set(
            self._turn_session_key(session_id),
            tool_steps=tool_steps if tool_steps is not _TURN_STATE_UNSET else _TURN_STATE_UNSET,
            reasoning=reasoning if reasoning is not _TURN_STATE_UNSET else _TURN_STATE_UNSET,
        )

    def _set_response_metadata(self, session_id: Optional[str] = None,
                               metadata: Any = None) -> None:
        """**唯一**写入口：按会话留存本轮 ``process()`` 的响应元数据（TASK-S11-03 R5）。

        由 ``chat()`` 在 ``process()`` 返回后调用。显式赋值，**无** ``or`` 回退：
        ``process()`` 本轮没产出 metadata（或传 ``None``）就真实落空。
        """
        self._ensure_turn_state_store().set_metadata(
            self._turn_session_key(session_id), metadata)

    def last_response_metadata(self, session_id: Optional[str] = None) -> Dict[str, Any]:
        """读取指定会话**本轮**的响应元数据快照（无则空 ``dict``）。

        TASK-S11-03 R5：``metadata.context_notice``（S10-03 的口径修正产物）
        经此读回并转发进 ``/api/chat`` 的 HTTP 响应；``process()`` 的
        ``metadata`` 默认即 ``{}``，故这里"无内容"同样以空 ``dict`` 表示。

        【不易】按会话隔离、且只认**本轮**：元数据描述的是"这一轮回了什么"，
        复用上一轮（或别的会话的）等于把别的请求的结构化告警当成本轮外发内容。
        """
        md = self._ensure_turn_state_store().metadata_snapshot(
            self._turn_session_key(session_id))
        return md if isinstance(md, dict) else {}

    def last_turn_state(self, session_id: Optional[str] = None) -> Dict[str, Any]:
        """读取指定会话**本轮**的 ``{"tool_steps": list, "reasoning": str|None}``。

        公开读入口（``/api/chat`` 响应装配、plugins/chat 与外部调用方均经此读取）。
        本轮没有内容时返回空（``[]`` / ``None``），**绝不**复用上一轮或其它会话的值。
        """
        return self._ensure_turn_state_store().snapshot(
            self._turn_session_key(session_id))

    def previous_turn_state(self, session_id: Optional[str] = None) -> Dict[str, Any]:
        """读取指定会话**上一轮**的状态（供上下文装配复用，无记录返回空）。"""
        return self._ensure_turn_state_store().previous(
            self._turn_session_key(session_id))

    def _turn_state_sessions(self) -> list:
        """当前持有 state 的会话键（诊断 / 有界性断言用）"""
        return self._ensure_turn_state_store().sessions()

    @staticmethod
    def _bounded_relevance(match: Any) -> Optional[float]:
        """从 SkillMatch 中取「有界到 [0,1] 的相关度」，取不到返回 ``None``。

        为什么必须单独抽出来（TASK-S9-01 答非所问根因）::

            semantic_layer.min_score 的语义是「相似度阈值」，但修复前它被拿去
            比较的是 RRF 融合分 —— RRF 按 rank-1 归一化（``rrf_normalized``），
            **top1 恒 ≈1.0**，于是阈值比较形同虚设：

                真机实测 query="2 加 3 等于多少？只回答数字"
                  self_reflection  score=0.9954 (rrf_normalized)
                     score_breakdown: tfidf_score=0.1 vector_score=None bm25_score=3.5184

            0.1 的相似度（噪声级）被 rank 归一化抬到 0.9954 → 越过 min_score=0.3
            → 语义层短路 → 把技能正文当答案回吐（实测返回 `# self_reflection` 全文）。

        因此这里只认**有界到 [0,1] 的相似度**（TF-IDF 余弦 / 向量相似度 /
        Cross-Encoder sigmoid 概率）；BM25 是无界原始分（实测 3.5184）、
        ``rrf_normalized`` 是排名归一化值，**都不可当作相似度阈值使用**。

        信号不可用（无 ``score_breakdown``、或非 dict、或无任何有界路）→ 返回
        ``None``，调用方保持既有阈值行为（向后兼容未改造的 loader / mock 调用方）。
        """
        breakdown = getattr(match, "score_breakdown", None)
        if not isinstance(breakdown, dict):
            return None
        bounded = []
        for key in _BOUNDED_RELEVANCE_KEYS:
            value = breakdown.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                bounded.append(float(value))
        if not bounded:
            return None
        return max(bounded)

    @staticmethod
    def _has_bounded_breakdown(match: Any) -> bool:
        """``score_breakdown`` 是否**声明了**有界相似度路（值可为 None）。

        与 :meth:`_bounded_relevance` 的区别很重要：真机 RRF 融合在「只有 BM25 命中」
        时会给出 ``{"tfidf_score": None, "vector_score": None, "bm25_score": 3.5184,
        "rrf_normalized": 1.0}`` —— 此时有界路**存在但全部未命中**，
        ``rrf_normalized`` 只是排名归一化值（top1 恒 ≈1.0），不能作为相似度证据。
        真机实测 query="2 加 3 等于多少？只回答数字" 正是这一形态，
        曾被短路返回 `# self_reflection` 技能正文。
        """
        breakdown = getattr(match, "score_breakdown", None)
        if not isinstance(breakdown, dict):
            return False
        return any(key in breakdown for key in _BOUNDED_RELEVANCE_KEYS)

    # ════════════════════════════════════════════════════════════════════
    #  LLM 调用
    # ════════════════════════════════════════════════════════════════════

    def _call_llm(self, user_input: str, body_status: str, *,
                  session_id: Optional[str] = None,
                  extra_material: str = "",
                  allow_tools: bool = True) -> str:
        """调用 LLM 生成响应（集成工作记忆 + Token 预算分配）

        Args:
            session_id: 会话 ID（TASK-S9-01：本轮 tool_steps/reasoning 按会话写入，
                None 时回退实例 ``_session_id``，再回退 ``__default__``）
            extra_material: TASK-S9-01 工作流层已执行的工具结果**素材**（非答案），
                追加到 system prompt 由 LLM 转述（工具结果只作为素材，不回吐）
            allow_tools: False 时本轮不再向模型暴露工具（工作流已执行过，防重复副作用）
        """
        _turn_key = self._turn_session_key(session_id)
        mode = self._current_mode
        profile = self._behavior.profile

        self._set_thinking_mode()

        # ── 1. 构建 system prompt ──
        memory_context = ""
        try:
            summary_data = self._memory.load_summary()
            if summary_data and summary_data[0]:
                memory_context = summary_data[0][:300]
            else:
                context_messages = self._memory.get_context(token_limit=5000)
                if context_messages:
                    recent = context_messages[-2:]
                    lines = []
                    for m in recent:
                        if m.get('content'):
                            lines.append("%s: %s" % (m['role'], m['content'][:100]))
                    memory_context = " | ".join(lines)
        except Exception:
            pass
        if not memory_context:
            memory_context = "（暂无历史对话）"

        # 简短工作记忆
        wm_text = ""
        try:
            wm = self._memory.get_working_memory()
            if wm:
                items = []
                for k, v in wm.items():
                    if k == "interaction_count":
                        continue
                    if isinstance(v, list):
                        items.append("%s: %s" % (k, '; '.join(str(x)[:60] for x in v[-3:])))
                    else:
                        items.append("%s: %s" % (k, str(v)[:80]))
                if items:
                    combined = " | ".join(items)
                    if len(combined) > 200:
                        combined = combined[:200] + "..."
                    wm_text = "\n[工作中] " + combined
        except Exception:
            pass

        # ── 当轮下发集定稿（**必须早于提示词渲染**：宣告数 = 下发数）──
        # 【B1 不变量】提示词里的「【工具】本轮向模型下发(N 个): …」必须等于本轮
        # 请求体 `tools=` 里的那一份。而这一份要经 ① 启用白名单 → ② 主线装配 →
        # ③ 智能选择 → ④ schema 裁剪 四步才定稿，所以定稿必须先于渲染。
        # 【本卡修的缺陷】修复前渲染在本块之前（早约 136 行）：③ 只在「无激活主线
        # + 开启智能选择」时触发（`hybrid_select_tools` 按 user_input 再收窄一次），
        # 那条路径上宣告值取自**收窄前**的白名单 ⇒ 宣告≠下发（B1 §6.2 B1-TODO-1）。
        # 生产默认路径有激活主线（engineering），不含该步，故线上两侧本就一致。
        # 【为什么可以上移】本块只依赖 `user_input`、`allow_tools` 与
        # `_get_enabled_tools_whitelist` / `line_whitelist` / `hybrid_select_tools` /
        # `get_tool_defs` / `prune_tool_defs`：既不读 `system_prompt`，也不改任何
        # 被后续步骤读取的状态 ⇒ 上移不改变其它步骤的顺序与语义。
        # 【不易】`_tool_defs is None` 表示**未定稿**：无 LLM（下方走离线兜底，
        # 提示词不出网）或定稿失败时保持修复前的默认渲染口径，绝不因此抛穿主链路。
        _tool_defs = None
        # 【2026-12-12】本轮 shadow 计划（prune_tool_defs 回填）；只在 shadow 模式下非空
        _shadow_plan = None
        if self._llm:
            try:
                from agent import tools as _tools
                _whitelist = self._get_enabled_tools_whitelist()
                # ── 入站只读闸门（2026-12-12 inbound-message-channel）──
                # 外部 IM 进来的回合只能"问"：把下发集收窄到 effect=read 的工具。
                # 这一层只是"看不见"；"做不了"由 agent.tools.call() 的闸门保证。
                # 非只读上下文 ⇒ 原样返回（含 None），旧行为逐位不变。
                try:
                    from agent.inbound.readonly import filter_whitelist as _ro_filter
                    _whitelist = _ro_filter(_whitelist)
                except Exception as _ro_err:  # noqa: BLE001 闸门故障不得击穿对话
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.readonly_filter_failed', 'message': '只读白名单过滤失败，按原白名单继续: %s' % (_ro_err,)}))
                # ── 主线装配（Agent 身份层的能力边界）──
                # 有激活主线 ⇒ 用装配器算工具集（effect 上限 + 平面保底）；
                # 无激活主线 ⇒ 完全回退旧行为。装配故障一律回退，绝不断对话。
                _line_used = None
                try:
                    from agent.lines import line_whitelist as _line_wl
                    _line_tools, _line_res = _line_wl(_whitelist)
                    if _line_tools:
                        _whitelist = _line_tools
                        _line_used = _line_res
                        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.line', 'message': '[主线装配] %s: %d 个工具（上限 %d），需确认 %d 个' % (
                            _line_res.line_id, len(_line_tools), _line_res.max_tools, len(_line_res.needs_approval))}))
                except Exception as _le:  # noqa: BLE001
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.line_failed', 'message': '主线装配失败，回退旧路径: %s' % (_le,)}))
                if _line_used is None and self._is_smart_tool_selection_enabled():
                    try:
                        _smart_tools = hybrid_select_tools(user_input, _whitelist) or get_tools_for_input(user_input, _whitelist)
                        if _smart_tools:
                            _whitelist = _smart_tools
                            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.log', 'message': '[工具路由] 智能选择: %d/%d 个工具' % (len(_smart_tools), len(_tools.list_tools()))}))
                    except Exception as _e:
                        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.log', 'message': '工具路由失败: %s' % (_e,)}))
                _tool_defs = _tools.get_tool_defs(whitelist=_whitelist)
                # TASK-S9-01: 工作流层已执行过工具 ⇒ 本轮不向模型暴露工具（防重复副作用）
                if not allow_tools:
                    _tool_defs = []
                # 【Schema 裁剪】tool_router 选定后裁剪,守 [不易] required 不动、deprecated 移除
                try:
                    from agent.tool_schema_pruner import prune_tool_defs
                    _orig_tool_count = len(_tool_defs)
                    _prune_ctx = {"selected_tools": list(_whitelist or [])}
                    _tool_defs = prune_tool_defs(
                        _tool_defs,
                        intent_context=_prune_ctx,
                        budget_order=_whitelist,
                    ) or _tool_defs
                    _plan = _prune_ctx.get("prune_plan")
                    _shadow_plan = _plan if isinstance(_plan, dict) else None
                    _pruned_count = _orig_tool_count - len(_tool_defs)
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.schema_prune', 'message': '[SchemaPruner] 工具数 %d → %d (移除 %d 个工具级 deprecated)' % (_orig_tool_count, len(_tool_defs), _pruned_count)}))
                except Exception as _spe:
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.schema_prune_failed', 'message': '[SchemaPruner] 裁剪失败降级原 tool_defs: %s' % (_spe,)}))
            except Exception as _defs_e:  # noqa: BLE001 定稿失败不得击穿对话主链路
                _tool_defs = None
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.dispatch_defs_failed', 'message': '[工具下发集] 定稿失败，提示词回退默认解析口径: %s' % (_defs_e,)}))

        # ── DSML 根因防线（提示词侧·上游收口）──
        # `allow_tools=False`（工作流层已执行过工具，见 `_tool_defs = []`）时
        # 绝不能在提示词里宣传工具，否则模型会退回 DSML 文本协议。这里在**源头**
        # 就不生成宣传文本；下面每轮出网前的 `tools_prompt_guard` 是第二道收口。
        # 【B1-T2】`tool_defs=_tool_defs` ⇒ 渲染的就是上面**定稿的那一份**（同源）；
        # 未定稿时退回默认解析口径（与修复前逐字一致）。
        if _tool_defs is None:
            tool_status = self._build_tool_status_text(expose_tools=allow_tools)
        else:
            tool_status = self._build_tool_status_text(
                expose_tools=allow_tools, tool_defs=_tool_defs)
        skill_instructions = self._build_skill_instructions()

        # 分档提示词（2026-12-28；默认关闭，CP_PROMPT_TIER_ROUTING=on 才启用）
        _tier_selection = None
        try:
            from agent.prompt_tiers import routing_enabled as _tier_routing_enabled
            if _tier_routing_enabled():
                _tier_selection = self._select_model_for_request(user_input)
        except Exception:  # noqa: BLE001
            _tier_selection = None
        _sp_template = _get_template()
        system_prompt = _sp_template.format(
            current_date=f"{datetime.now().year}年{datetime.now().month}月{datetime.now().day}日",
            body_status=body_status,
            mode_name=profile.label,
            mode_description=profile.description,
            memory_context=memory_context,
            tool_status=tool_status,
            skill_instructions=skill_instructions,
        )
        if wm_text and _working_memory_enabled():
            system_prompt += wm_text

        # ── ContextAssembler 旁路注入（CEL，观察模式；异常静默降级零影响）──
        # 标准路径（_call_llm）与 V2 路径（_call_llm_v2）双覆盖，
        # 保证无论 lifetrace/persona 开关状态，主链路均注入组装产物
        _ctx_extra = self._context_assembler_extra(user_input)

        # ── 提示词片段：一次合并（顺序由片段声明，不再由代码位置决定）──
        #   role=line  ← 生效主线的 prompt_note（未装线 ⇒ None）—— **稳定块**
        #   role=task  ← ContextAssembler 旁路注入（CEL，观察模式）—— 易变尾簇
        #   role=task  ← TASK-S9-01 工作流层工具执行素材（只是**素材**，由 LLM 转述成答案，
        #                而不是把它（原始 JSON/repr）当作最终答案直接回吐）—— 易变尾簇
        # 三者都没有时 _line_text/_tail 均为空串 ⇒ 与改动前逐字一致。
        # 【为什么 line 进稳定块】它是本线跨请求不变的身份边界，按词表顺序
        #   （line 在 skill/tool/memory 之前）也应落在易变尾簇入口之前；否则 F3-1
        #   会把它随「记忆线索」一起搬进请求最后一条消息，白丢稳定前缀。
        _line_fragment = line_prompt_fragment()
        _line_text = system_tail_text([_line_fragment]) if _line_fragment is not None else ""
        _task_fragments = [
            f for f in (
                task_fragment(_ctx_extra, "context_assembler"),
                task_fragment(extra_material, "workflow_material"),
            ) if f is not None
        ]
        _tail = system_tail_text(_task_fragments)
        if _line_fragment is not None:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.line_prompt_note', 'message': '[主线] 已注入 prompt_note 片段: %s（%d 字符）' % (_line_fragment.source, len(_line_fragment.content))}))
        if extra_material:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.wf_material', 'message': '[工作流层] 已注入工具执行素材: %d 字符（allow_tools=%s）' % (len(extra_material), allow_tools)}))
        if _line_text:
            system_prompt = append_to_stable_block(system_prompt, _line_text)
        if _tail:
            system_prompt = system_prompt + "\n\n" + _tail
        # DSH ↔ 云枢 协作状态（2026-12-15）：共享台账未读 + git/CI；放在易变尾簇里
        #   （template 的「## 记忆线索」标记之后 ⇒ split_volatile_tail 会把整段搬到请求尾部）。
        try:
            from agent.collab.context_block import prompt_block_for_workbench as _collab_text
            _collab_block = _collab_text()
            if _collab_block:
                system_prompt = system_prompt + "\n\n" + _collab_block
        except Exception:  # noqa: BLE001 协作块失败不影响编排主链路
            pass

        # ── System prompt Token 预算检查 ──
        try:
            _sp_tokens = self._memory._token_counter.count(system_prompt)
            _sp_budget = 10000
            if _sp_tokens > _sp_budget:
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.token', 'message': '[Token] system prompt %d tokens 超预算 %d，截断工具状态' % (_sp_tokens, _sp_budget)}))
                _brief_tools = (tool_status[:300] + "\n...（已截断）") if len(tool_status) > 300 else tool_status
                system_prompt = _sp_template.format(
                    current_date=f"{datetime.now().year}年{datetime.now().month}月{datetime.now().day}日",
                    body_status=body_status,
                    mode_name=profile.label,
                    mode_description=profile.description,
                    memory_context=memory_context,
                    tool_status=_brief_tools,
                    skill_instructions="",
                )
                if wm_text and _working_memory_enabled():
                    system_prompt += wm_text
                # 截断口径与改动前一致：可裁剪的尾部素材（task）丢弃、tool 段截到
                # 300 字符、skill 段置空；但**不可裁剪的硬片段**（role=line）必须
                # 活下来 —— 丢掉它会让"本线自称的身份边界"与真实能力边界不一致。
                # 与上面同一位置：回填到**稳定块**（无易变标记的模板则追加末尾）。
                # 无 line 片段时 _line_text 为 "" ⇒ 与改动前逐字一致。
                if _line_text:
                    system_prompt = append_to_stable_block(system_prompt, _line_text)
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.token', 'message': '[Token] system prompt: %d tokens (预算 %d)' % (_sp_tokens, _sp_budget)}))
        except Exception:
            pass

        # ── 分档提示词脚手架（2026-12-28；开关关闭时 _tier_selection=None 零改动）──
        if _tier_selection is not None:
            try:
                from agent.prompt_tiers import apply_tier_for_model as _apply_tier
                system_prompt = _apply_tier(system_prompt, _tier_selection[1])
            except Exception as _tier_exc:  # noqa: BLE001
                logger.debug("[orchestrator] 分档脚手架应用失败（跳过）: %s", _tier_exc)

        # ── 2. 组装上下文消息 ──
        messages = []
        # 固定 system 消息前置（提升 LLM 前缀缓存命中率）
        # TASK-S9-01: allow_tools=False（工作流层已执行过工具）时不注入"立即调用工具"催促，
        # 避免模型重复调用已在工作流中执行过的工具（尤其写类工具会重复产生副作用）。
        if self._tool_calling_service and allow_tools and _tool_urge_enabled():
            messages.append({
                "role": "system",
                "content": (
                    "⚡ 立即检查：用户这句话需要工具吗？如果需要，直接发起函数调用。"
                    "绝对禁止只发文字描述你将要做的操作。"
                    "没调用工具 = 没执行。立即行动。"
                ),
            })
        # 动态历史消息
        try:
            recent = self._memory._storage.load_recent_messages(limit=50)
            summary_data = self._memory.load_summary()
            summary_text = summary_data[0] if summary_data else None
            # TASK-S9-01: 预算装配复用**本会话上一轮**的工具结果（原来是全局槽位，
            # 会跨会话串台）。本轮槽位已在 process() 入口 _begin_turn 清空。
            tool_results = self.previous_turn_state(session_id)["tool_steps"]

            budget_context = self._memory.get_budget_context(
                recent_messages=recent,
                summary_text=summary_text,
                tool_results=tool_results,
            )
            messages.extend(budget_context)
        except Exception as e:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.budget', 'message': 'Budget context assembly failed: %s, falling back' % (e,)}))
            try:
                context = self._memory.get_context(token_limit=self._memory_token_limit)
                if context:
                    messages.extend(context)
            except Exception:
                pass

        messages.append({"role": "user", "content": user_input})

        logger.debug(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator._call_llm.prompt_order',
            'message': '[PromptOrder] fixed=[tool_urge@idx0] dynamic=[budget_context@idx1-%d, user_input@idx%d]' % (
                len(messages) - 2, len(messages) - 1
            ),
            'messages_count': len(messages),
            'has_tool_urge': bool(self._tool_calling_service),
        }))

        if self._llm:
            try:
                # TASK-S9-01: 本轮工具步骤用**局部列表**（原为实例属性 _current_tool_steps，
                # 并发会话会互相追加）；单次写入会话级 state 由 _set_turn_state 收口。
                _current_steps: list = []
                # TASK-S9-01: allow_tools=False（工作流层已执行工具）时不清空本轮 tool_steps，
                # 该槽位已由 process() 写入工作流的真实工具执行痕迹（验收判据 4）。
                if allow_tools:
                    self._set_turn_state(_turn_key, tool_steps=[])

                # （工具下发集定稿块已上移到 system prompt 渲染之前，见本方法开头
                #   「当轮下发集定稿」：提示词宣告数必须等于当轮下发数，B1-T2）
                _client = self._llm._get_client()

                # 智能调度：选择最合适的模型
                _selected_llm, _selected_model = _tier_selection or self._select_model_for_request(user_input)
                _use_pro = _selected_model != self._llm.model
                if _use_pro and self._llm_pro:
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm._call_llm', 'message': '[_call_llm] 调度到深度模型: %s (主模型: %s)' % (_selected_model, self._llm.model)}))
                    _client = self._llm_pro._get_client()
                    _working_model = _selected_model
                else:
                    _working_model = self._llm.model
                    logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm._call_llm', 'message': '[_call_llm] 使用主模型: %s (pro可用=%s)' % (_working_model, self._llm_pro is not None)}))

                _working = list(messages)
                # 【Dynamic Few-shot 注入】从 tool_fewshot_store 采样脱敏样本,插入 user_input 之前
                # 【不易】 Few-shot 仅来自真实成功调用(由 ToolFewshotStore 保证);注入位置=user_input 前(动态区后置)
                try:
                    from agent.tool_fewshot_store import ToolFewshotStore
                    from agent.orchestrator.prompt_builder import build_fewshot_message
                    _fs_whitelist = list(_whitelist or [])
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'fewshot_sample_start', 'message': '[Fewshot] 采样开始: whitelist_size=%d whitelist=%s' % (len(_fs_whitelist), _fs_whitelist)}))
                    _fs_samples = ToolFewshotStore.instance().sample_for_tools(_fs_whitelist)
                    _fs_tools_with_samples = sum(1 for v in _fs_samples.values() if v)
                    _fs_total = sum(len(v) for v in _fs_samples.values())
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'fewshot_sample_done', 'message': '[Fewshot] 采样完成: tools_with_samples=%d total_samples=%d samples=%s' % (_fs_tools_with_samples, _fs_total, dict(_fs_samples))}))
                    _fmsg = build_fewshot_message(_fs_samples)
                    if _fmsg is None:
                        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'fewshot_build_none', 'message': '[Fewshot] build_fewshot_message 返回 None(无样本或降级),跳过注入'}))
                    else:
                        if _working:
                            _inject_pos = len(_working) - 1
                            _working.insert(_inject_pos, _fmsg)
                            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'fewshot_injected', 'message': '[Fewshot] 注入成功: position=user_input_before(idx=%d) working_count=%d' % (_inject_pos, len(_working))}))
                        else:
                            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'fewshot_no_user_input', 'message': '[Fewshot] _working 为空,无法注入(无 user_input)'}))
                except Exception as _fse:
                    logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'fewshot_inject_failed', 'message': '[Fewshot] 注入失败降级跳过: %s: %s traceback=%s' % (type(_fse).__name__, _fse, __import__('traceback').format_exc())}))
                _reasoning = None
                _max_rounds = 3
                response = ""

                # 输出上限：**配置驱动**（memory.per_message_recv_limit）；
                # 模型名启发式降级为**下限**（保住既有行为），并按硬上限收敛。
                # 【为什么必须改】原实现是纯模型名启发式（命中 pro/ultra/reasoner… → 16384，
                # 否则 8192），而同名的 /api/context/config 旋钮**全仓无人读** ⇒ 界面调它无效；
                # 实测 deepseek-flash(DeepSeek-V4.1-Flash) 的 max_output_tokens=393216，
                # 界面却只给 8192（模型的 1/48）。
                _max_output = self._resolve_max_output_tokens(_working_model)

                for _round_idx in range(_max_rounds):
                    # ── DSML 根因防线：提示词宣传 与 tools 下发 必须一致 ──
                    # 本循环有两处会让"提示词说有工具、请求却不带 tools"同时成立：
                    #   ① `allow_tools=False` ⇒ 上面 `_tool_defs = []`（工作流层已执行过工具）
                    #   ② 最后一轮 ⇒ 原实现 `_kwargs.pop("tools")`（强制收尾）
                    # 实测（`_baseline/dsml-evidence/cond4_P1`）：该不一致会让上游
                    # 退回 DSML 文本协议，标记被当正文返回 ⇒ 用户可见泄漏。
                    # 这里按轮算出**本轮真正会下发的工具集**，不一致时就地中和提示词与
                    # 催促消息，并记 `event=tools_prompt_mismatch`（使不一致可观测）。
                    _is_final_round = (_round_idx == _max_rounds - 1)
                    _tools_this_round = [] if _is_final_round else _tool_defs
                    _sp_this_round = system_prompt
                    _msgs_this_round = _working
                    try:
                        from agent.tools_prompt_guard import align_system_prompt_with_tools
                        _sp_this_round, _msgs_this_round = align_system_prompt_with_tools(
                            system_prompt, bool(_tools_this_round),
                            site="orchestrator._call_llm.r%d" % _round_idx,
                            messages=_working,
                            tools_count=len(_tools_this_round),
                        )
                    except Exception as _g_e:  # noqa: BLE001 守卫异常不得击穿主链路
                        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.tools_prompt_guard', 'message': '[_call_llm] 一致性守卫异常（按原样继续）: %s' % (_g_e,)}))

                    if _is_final_round:
                        # 保留原语义：催促消息进**持久**的 _working（供后续分支读取），
                        # 请求体用"对齐后的副本 + 催促消息"（对齐副本不回写 _working，
                        # 否则守卫剔除的条目会污染跨轮累积的历史）。
                        _final_nudge = {"role": "system",
                                        "content": "这是最后一轮，请根据之前获取到的信息给出完整总结。"}
                        _working.append(_final_nudge)
                        _msgs_this_round = list(_msgs_this_round) + [_final_nudge]

                    # ── [F3-1] 易变尾簇搬到请求尾部（让稳定前缀尽量长）──
                    # 见 agent/system_prompt_manager.split_volatile_tail 的段落说明。
                    # 【不变】稳定块（身份/原则/技能指令/工具状态）顺序与内容一字不动；
                    # 【回滚】YUNSHU_PROMPT_VOLATILE_TAIL=0 时 split 原样返回 ⇒ 旧顺序。
                    try:
                        from agent.system_prompt_manager import split_volatile_tail as _split_vt
                        _sp_stable, _sp_volatile = _split_vt(_sp_this_round)
                    except Exception:  # noqa: BLE001 搬运失败=旧顺序，绝不影响出网
                        _sp_stable, _sp_volatile = _sp_this_round, ""
                    _api_msgs = [{"role": "system", "content": _sp_stable}] + _msgs_this_round
                    if _sp_volatile:
                        # 【不易】易变块必须是**最后一条消息**：只有它之前的一切
                        # （稳定 system + tools 段 + 历史消息）能整段命中前缀缓存。
                        _api_msgs.append({"role": "system", "content": _sp_volatile})
                    _kwargs = {
                        "model": _working_model,
                        "messages": _api_msgs,
                        "max_tokens": _max_output,
                        "temperature": 0.3,
                    }
                    # `_tools_this_round` 为空 ⇒ 不写 tools 键（= 原 pop 的效果），
                    # 且此时提示词已被上面的守卫中和，两侧口径一致。
                    if _tools_this_round:
                        _kwargs["tools"] = _tools_this_round

                    _resp = _client.chat.completions.create(**_kwargs)
                    _msg = _resp.choices[0].message

                    _reasoning = _reasoning or getattr(_msg, "reasoning_content", None)
                    if _reasoning:
                        # TASK-S9-01: 显式写入本会话本轮（禁止 or 回退旧值）
                        self._set_turn_state(_turn_key, reasoning=_reasoning)

                    _msg_content_clean = _msg.content
                    if not (hasattr(_msg, 'tool_calls') and _msg.tool_calls):
                        # 文本协议工具调用检测（XML / **DSML**）。
                        # 原门控 `<[^>]*tool_calls[^>]*>` 对实测 DSML **完全失配**
                        # （分隔符是全角竖线 U+FF5C、外层标签是 `calls`），
                        # 导致标记被当作正文原样返回给用户。
                        # 改用解析层唯一入口，并同时拿到「剥离标记后的正文」。
                        _xml_tools = []
                        _dsml_res = None
                        if _msg.content:
                            try:
                                _msg_content_clean, _xml_tools, _dsml_res = \
                                    ToolCallingService._prepare_text_and_tool_calls(_msg.content)
                            except Exception as _xml_e:
                                _msg_content_clean, _xml_tools, _dsml_res = _msg.content, [], None
                                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm._call_llm', 'message': '[_call_llm] XML/DSML 工具提取失败: %s' % (_xml_e,)}))
                        if _xml_tools:
                            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm._call_llm', 'message': '[_call_llm] 检测到 XML 格式工具调用: %d 个' % (len(_xml_tools),)}))
                            _assistant_tc = []
                            _tool_results = []
                            for _xc in _xml_tools:
                                _fn_name = _xc["function"]["name"]
                                _fn_args = json.loads(_xc["function"]["arguments"])
                                _tc_id = _xc["id"]
                                _assistant_tc.append(_xc)
                                _current_steps.append({
                                    "type": "tool_call", "tool": _fn_name,
                                    "args": _fn_args, "id": _tc_id,
                                })
                                try:
                                    _tool_result_data = _tools.call(_fn_name, **_fn_args)
                                    _tool_summary = _summarize_tool_result(_fn_name, _tool_result_data)
                                    # 状态与摘要同口径：工具"返回"失败（如被集中式工具闸门拒绝，
                                    # 返回 {"ok": False, "blocked": True}）时记为 error，
                                    # 而不是"没抛异常就算成功"。
                                    _status = "success" if (
                                        not isinstance(_tool_result_data, dict)
                                        or _tool_result_data.get("ok", True)
                                    ) else "error"
                                except Exception as _te:
                                    _tool_summary = f"执行失败: {_te}"
                                    _status = "error"
                                _current_steps.append({
                                    "type": "tool_result", "tool": _fn_name, "id": _tc_id,
                                    "status": _status, "summary": _tool_summary[:200],
                                })
                                _tool_results.append({
                                    "role": "tool", "tool_call_id": _tc_id,
                                    "content": _tool_summary[:2000],
                                })
                            self._set_turn_state(_turn_key, tool_steps=_current_steps)
                            # 【2026-12-12】shadow 观测落盘（P1）：台账此前**没有生产调用方**（9 行全是探针写的）
                            #   ⇒ 7/14 判据永远到不了。这里在「本轮真的调了工具」之后记一行：
                            #   若按预算会裁谁 × 本轮调了谁；纯文本轮不记（否则把判据刷成一堆 safe）。
                            try:
                                from agent.capregistry.pruning import record_round_from_steps as _rec_shadow
                                _rec_shadow(plan=_shadow_plan, steps=_current_steps)
                            except Exception:  # noqa: BLE001 旁路观测，绝不影响对话
                                pass
                            _working.append({
                                "role": "assistant", "content": _msg_content_clean,
                                "tool_calls": _assistant_tc,
                            })
                            _working.extend(_tool_results)
                            continue
                        # 识别到文本协议工具调用标记，但一个都没解析成功
                        # （未知工具名 / 参数类型还原失败 / 标记未闭合 / 超限）。
                        # 必须给明确降级文案：既不泄漏标记，也不静默执行。
                        _dsml_degraded = ""
                        if _dsml_res is not None and _dsml_res.found:
                            try:
                                from agent import dsml_adapter as _dsa_mod
                                _dsml_degraded = _dsa_mod.degraded_message(_dsml_res)
                            except Exception:  # noqa: BLE001
                                _dsml_degraded = ""
                            if _dsml_degraded:
                                logger.warning(log_dict({
                                    'module_name': 'orchestrator',
                                    'action': 'orchestrator._call_llm._call_llm',
                                    'message': '[_call_llm] 文本协议工具调用解析失败，已降级: %s'
                                               % (json.dumps(_dsml_res.log_fields(), ensure_ascii=False),)}))
                        response = _dsml_degraded or _msg_content_clean or _reasoning or ""
                        break

                    _assistant_tc = []
                    _tool_results = []
                    for _tc in _msg.tool_calls:
                        _fn_name = _tc.function.name
                        _fn_args = json.loads(_tc.function.arguments)
                        _tc_id = _tc.id
                        _assistant_tc.append({
                            "id": _tc_id, "type": "function",
                            "function": {"name": _fn_name, "arguments": _tc.function.arguments},
                        })
                        _current_steps.append({
                            "type": "tool_call", "tool": _fn_name, "args": _fn_args, "id": _tc_id,
                        })
                        try:
                            _tool_result_data = _tools.call(_fn_name, **_fn_args)
                            _tool_summary = _summarize_tool_result(_fn_name, _tool_result_data)
                            # 同上一处：状态与摘要同口径（被闸门拒绝/工具自报失败 ⇒ error）
                            _status = "success" if (
                                not isinstance(_tool_result_data, dict)
                                or _tool_result_data.get("ok", True)
                            ) else "error"
                        except Exception as _te:
                            _tool_summary = f"执行失败: {_te}"
                            _status = "error"
                        _current_steps.append({
                            "type": "tool_result", "tool": _fn_name, "id": _tc_id,
                            "status": _status, "summary": _tool_summary[:200],
                        })
                        _tool_results.append({
                            "role": "tool", "tool_call_id": _tc_id,
                            "content": json.dumps(_clean_for_json(_tool_result_data),
                                                  ensure_ascii=False)[:2000],
                        })

                    self._set_turn_state(_turn_key, tool_steps=_current_steps)
                    # 【2026-12-12】shadow 观测落盘（P1）：同 DSML 分支，一行台账/轮（只记有工具调用的轮次）
                    try:
                        from agent.capregistry.pruning import record_round_from_steps as _rec_shadow
                        _rec_shadow(plan=_shadow_plan, steps=_current_steps)
                    except Exception:  # noqa: BLE001 旁路观测，绝不影响对话
                        pass
                    _working.append({
                        "role": "assistant", "content": _msg.content,
                        "tool_calls": _assistant_tc,
                    })
                    _working.extend(_tool_results)
                else:
                    if not response:
                        _last_summaries = [s.get("summary", "") for s in _current_steps
                                           if s["type"] == "tool_result"][-3:]
                        response = ("（已获取以下信息：）" + "\n" +
                                    "\n".join(_last_summaries)) if _last_summaries else "（已处理完毕）"

                if profile.response_prefix:
                    response = profile.response_prefix + "\n" + response

                # 兜底消毒闸（**第二道防线，不是主要修法**）：
                # 上面的解析层已经剥离标记；这里再扫一次最终文本，防止任何分支
                # （如 response_prefix 拼接、工具摘要回填）把标记带回用户可见出口。
                # 原实现用的是同一失配正则 `<[^>]*tool_calls[^>]*>`，对 DSML 不生效。
                if response:
                    try:
                        from agent import dsml_adapter as _dsa_gate
                        _clean_resp, _n_stripped = _dsa_gate.sanitize_visible_text(response)
                        if _n_stripped:
                            logger.warning(log_dict({
                                'module_name': 'orchestrator',
                                'action': 'orchestrator._call_llm._call_llm',
                                'event': 'dsml_leak_blocked',
                                'message': '[_call_llm] 用户可见出口检测到文本协议工具调用残留，已剥离 %d 处'
                                           % (_n_stripped,)}))
                            _fb_summaries = [s.get("summary", "") for s in _current_steps
                                             if s["type"] == "tool_result"][-5:]
                            response = _clean_resp or (
                                ("已获取到以下信息：\n" + "\n".join(f"  - {s}" for s in _fb_summaries))
                                if _fb_summaries else "（已处理完毕）")
                    except Exception as _gate_e:  # noqa: BLE001 消毒闸异常不得击穿主链路
                        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm._call_llm', 'message': '[_call_llm] 兜底消毒闸异常: %s' % (_gate_e,)}))

                return response
            except Exception as _e:
                logger.error(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm.llm', 'message': 'LLM 调用失败: %s' % (_e,), 'error': str(_e)}))
                return "（抱歉，处理时遇到了问题: %s）" % str(_e)
        else:
            self._set_thinking_mode("instinct")
            return self._build_offline_response(user_input)

    def _get_user_context(self, session_id: Optional[str] = None,
                          session_mgr=None) -> Optional[str]:
        """获取会话的用户上下文（时区/设备/语言），用于调整说话风格与临场感

        显式参数优先，未传时回退实例全局 _session_id/_session_mgr
        （兼容 CLI 等未接入 SessionManager 的调用方）。

        防御性实现：
        - 无 session_mgr 时返回 None（不注入）
        - 会话不存在或元数据为空时返回 None（优雅降级，不影响对话链路）

        Args:
            session_id: 会话 ID（sess_*），显式传入以根治并发全局覆盖
            session_mgr: SessionManager 实例；None 时回退 getattr(self, '_session_mgr')

        Returns:
            形如 "用户时区: Asia/Shanghai；设备类型: mobile；语言环境: zh-CN" 的文本，或 None
        """
        # ── 来源判定：显式参数优先，未传才回退实例全局属性 ──
        # 显式传入 = 修复后链路（chat(session_id=..., session_mgr=...)），并发安全；
        # 实例回退 = CLI 等未接入 SessionManager 的调用方，仅单会话场景安全。
        _mgr_source = "显式参数"
        if session_mgr is None:
            session_mgr = getattr(self, '_session_mgr', None)
            _mgr_source = "实例回退"
        if session_mgr is None:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.user_context.skip', 'message': '[user_context] 无 session_mgr（未接入会话元数据），跳过注入'}))
            return None

        _sid_source = "显式参数"
        if not session_id:
            session_id = getattr(self, '_session_id', None)
            _sid_source = "实例回退"
        if not session_id:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.user_context.skip', 'message': '[user_context] 无 session_id，跳过注入'}))
            return None

        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.user_context.source', 'session_id': session_id, 'session_mgr_source': _mgr_source, 'session_id_source': _sid_source, 'message': '[user_context] 来源: session_mgr=%s, session_id=%s (id=%s)' % (_mgr_source, _sid_source, session_id)}))
        try:
            meta = session_mgr.get_session_metadata(session_id)
            if not meta:
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.user_context.empty', 'session_id': session_id, 'message': '[user_context] 会话无元数据（timezone/device/locale 均空），跳过注入'}))
                return None
            parts = []
            for _k, _label in (("timezone", "用户时区"), ("device_type", "设备类型"), ("locale", "语言环境")):
                if meta.get(_k):
                    parts.append(f"{_label}: {meta[_k]}")
            ctx = "；".join(parts) if parts else None
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.user_context.generated', 'session_id': session_id, 'user_context': ctx, 'message': '[user_context] 生成: %s' % (ctx,)}))
            return ctx
        except Exception as e:
            logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._get_user_context.fail', 'message': '[user_context] 获取失败（忽略）: %s' % (e,)}))
            return None

    # ── ContextAssembler 集成（D2D3 替代方案 · CEL 框架；learning.context_assembler.enabled 默认 false）──

    def _load_context_assembler_config(self) -> Dict[str, Any]:
        """读取 learning.context_assembler 配置（config.yaml + 环境变量覆盖，默认关闭）

        【L8 · 2026-09-25 修】原实现用 **相对 CWD** 的 "config.yaml" 打开文件：
        进程 CWD 不是仓库根时该层**静默失效**（except 吞掉 FileNotFoundError → 回退 enabled=False），
        而开关中心（按登记表 learning.context_assembler.enabled 读 config.yaml）会显示配置里的值
        ⇒ 两者在非仓库根 CWD 下**互相矛盾**。现改为与同文件其它配置读取同款的
        **仓库根锚定路径**（Path(__file__).resolve().parent.parent.parent / "config.yaml"）。

        ★ **行为变更声明**：在「CWD 不是仓库根」的进程里，该层此前等于不存在，现在会真正生效
        （当前 config.yaml 的 learning.context_assembler.enabled 为 true ⇒ 这类进程里
        ContextAssembler 旁路注入会**由关变开**）。仓库根 CWD 的常规启动方式（start_yunshu.bat /
        main.py）此前就一直读到该文件，行为不变。
        """
        cfg = {"enabled": False, "token_budget": 3000,
               "experience_enabled": False, "experience_top_k": 3,
               "experience_use_vector": False}
        try:
            import yaml
            from pathlib import Path

            # 锚定仓库根（agent/orchestrator/orchestrator.py → <repo>/config.yaml）
            _path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
            with open(_path, "r", encoding="utf-8") as _f:
                raw = yaml.safe_load(_f) or {}
            lc = (raw.get("learning") or {}).get("context_assembler") or {}
            cfg["enabled"] = bool(lc.get("enabled", False))
            cfg["token_budget"] = int(lc.get("token_budget", 3000))
            # ── 经验库注入（方案 P4）——**默认关**，与 experience_persist /
            #    precipitate_enabled 同款"安全底线"姿态：开启会改变 system prompt 组成。
            cfg["experience_enabled"] = bool(lc.get("experience_enabled", False))
            cfg["experience_top_k"] = int(lc.get("experience_top_k", 3))
            cfg["experience_use_vector"] = bool(lc.get("experience_use_vector", False))
        except Exception:
            pass
        env = os.environ.get("LEARNING_CONTEXT_ASSEMBLER_ENABLED", "").strip().lower()
        if env in ("1", "true", "yes"):
            cfg["enabled"] = True
        _e = os.environ.get("CP_EXPERIENCE_INJECT_ENABLED", "").strip().lower()
        if _e in ("1", "true", "yes"):
            cfg["experience_enabled"] = True
        elif _e in ("0", "false", "no"):
            cfg["experience_enabled"] = False
        return cfg

    def _injection_defense_guard_context(self) -> bool:
        """注入防御机制 1（taint 禁入 system prompt）是否启用 — **默认关**

        【为什么默认关】开启后 `assemble_guarded()` 会把长期检索层等外来段从
        `system_text` 摘出、改挂沙箱槽位——这是 **system prompt 组成的变更**，
        属通用硬约束"既有公开行为不变"的例外，必须由部署侧显式打开。
        开关：`CP_GUARDRAILS_GUARD_CONTEXT=1`（见
        `agent.guardrails.injection_defense.guard_context_enabled`）。

        任何异常（组件缺失/导入失败）一律返回 False → 退回既有组装路径。
        """
        try:
            from agent.guardrails.injection_defense import guard_context_enabled
            return bool(guard_context_enabled())
        except Exception as exc:
            logger.debug(log_dict({'module_name': 'orchestrator',
                                   'action': 'orchestrator.injection_defense.unavailable',
                                   'error': str(exc),
                                   'message': '[注入防御] 开关读取失败，按关闭处理'}))
            return False

    def _context_assembler_long_term(self, task: str) -> list:
        """长期检索记忆提供者 — 反思经验文件 data/reflection/{experiences,lessons}.json"""
        chunks = []
        try:
            for name in ("experiences.json", "lessons.json"):
                p = os.path.join("data", "reflection", name)
                if not os.path.exists(p):
                    continue
                with open(p, "r", encoding="utf-8") as _f:
                    data = json.load(_f)
                items = data if isinstance(data, list) else (data.get("items", []) if isinstance(data, dict) else [])
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    note = it.get("note") or it.get("content") or it.get("lesson") or it.get("experience")
                    if not note:
                        # 【2026-10-28】读写契约对不上：planning/reflector.py 写的是
                        # task_description / failure_point / solution，而这里只认
                        # note/content/lesson/experience ⇒ data/reflection/lessons.json
                        # 唯一一条永远读不出来，装配侧「反思经验」长期 0 注入（实测）。
                        # 按写入侧真实键拼一条可读经验，而不是静默跳过。
                        note = _reflection_note_from_lesson(it)
                    if not note:
                        continue
                    chunks.append({
                        "layer": "反思经验",
                        "title": "%s·%s" % (name.split(".")[0], it.get("task_type", "general")),
                        "content": str(note),
                    })
        except Exception:
            pass
        return chunks

    def _context_assembler_experience(self, task: str) -> list:
        """经验库提供者（方案 P4）— 命中 DSH 历史会话提炼的经验条目。

        【必须带相关性下限】经验检索的 RRF 分数是排名派生量、无绝对意义，
        不加下限时**任何查询都会返回 top-K**，注入将退化为"每轮硬塞几条"，
        并在前缀缓存尾部造成无谓波动。故传相关性下限（默认
        _DEFAULT_MIN_BM25_SCORE，可由 CP_EXPERIENCE_MIN_SCORE 覆盖）。

        ⚠️ **该下限的标定依据已被独立复核证伪，开启注入前务必先读**：
        原标定的"可分间隔 [24.9, 36.4]"实为**查询长度差异**而非相关性
        （BM25 原始分是查询词上的求和、不做长度归一）；自然提问实测落在
        7.4~19.3，而离题提问是 8.9~24.9 —— 前者在后者内部，**无单一阈值可解**。
        故本路径当前对真实短提问会判"未命中"、注入恒空。
        详见 agent/skills_mgmt/experience_index.py:_DEFAULT_MIN_BM25_SCORE。

        【只取 verified=pass】由 ExperienceIndex.search 默认保证（方案硬约束⑤）。

        【渲染模板】本地拼装、0 token：任务摘要 + 改动规模 + 踩坑 + 来源日期。
        方案要求「强制附带来源与日期」，故二者必出现在片段里。

        任何异常返回空列表（上层 _pull_experience 亦有 try），主链路零影响。
        """
        try:
            cfg = self._load_context_assembler_config()
            if not cfg.get("experience_enabled"):
                return []
            from agent.skills_mgmt.experience_index import (ExperienceIndex,
                                                            _DEFAULT_MIN_BM25_SCORE)
            if getattr(self, "_ctx_experience_index", None) is None:
                self._ctx_experience_index = ExperienceIndex(
                    os.environ.get("CP_EXPERIENCE_CORPUS",
                                   os.path.join("data", "experience", "samples.ndjson")),
                    use_vector=bool(cfg.get("experience_use_vector")),
                )
                self._ctx_experience_index.load()
            idx = self._ctx_experience_index
            # 【必须读环境变量】agent/settings/registry.py 已登记
            # CP_EXPERIENCE_MIN_SCORE 并声明"置 0 即关闭判定"，但本路径此前
            # **硬编码常量** ⇒ 运维在开关中心改它不会影响注入（登记表在说谎，
            # 属本仓最忌讳的"残余谎报"）。此处对齐：env > 常量默认。
            _ms = os.environ.get("CP_EXPERIENCE_MIN_SCORE", "").strip()
            try:
                _min_score = float(_ms) if _ms else _DEFAULT_MIN_BM25_SCORE
            except ValueError:
                _min_score = _DEFAULT_MIN_BM25_SCORE
            # 按类装载：经验注入与向量/知识同源同一份白名单
            from agent.memory.topic_policy import effective_topics

            _topics = effective_topics()
            hits = idx.search(task, top_k=int(cfg.get("experience_top_k", 3)),
                              min_bm25_score=_min_score, topics=_topics)
            out = []
            for h in hits:
                m = h.get("meta") or {}
                tf = (m.get("description") or "").strip().replace("\n", " ")[:120]
                if not tf:
                    continue
                bits = ["[经验] " + tf]
                nf = m.get("_files_changed") or 0
                if nf:
                    bits.append("  改动 %d 个文件(%s)" % (nf, m.get("_lang") or "?"))
                npit = m.get("_n_pitfalls") or 0
                if npit:
                    bits.append("  含 %d 条踩坑记录" % npit)
                bits.append("  来源 %s · %s" % (m.get("_task_type") or "?",
                                                (m.get("_created_at") or "")[:10]))
                out.append({"id": h.get("id"), "content": "\n".join(bits),
                            "source": (m.get("_created_at") or "")[:10],
                            "title": tf[:40]})
            if out:
                logger.info(log_dict({
                    "module_name": "orchestrator",
                    "action": "orchestrator.context_assembler.experience.pulled",
                    "trace_id_ctx": _trace_id(),
                    "hits": [o["id"] for o in out],
                    "message": "[ContextAssembler] 经验库命中 %d 条" % len(out)}))
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug("[context_assembler] 经验库提供者异常: %s", exc)
            return []

    def _context_assembler_procedural(self, task: str) -> Tuple[list, Optional[dict]]:
        """程序性记忆提供者 — SkillLoader 真实数据（懒初始化单例）"""
        try:
            if getattr(self, "_ctx_skills_loader", None) is None:
                from agent.skills_mgmt.loader import SkillLoader
                self._ctx_skills_loader = SkillLoader()
            result = self._ctx_skills_loader.match(task, top_k=2)
            skills = []
            for m in result.matches[:2]:
                text = None
                try:
                    instr = self._ctx_skills_loader.load_instruction(m.skill_id, source="inject") or {}
                    text = instr.get("instruction") or instr.get("body") or instr.get("content")
                except Exception:
                    text = None
                if not text:
                    text = m.description
                skills.append({"skill_id": m.skill_id, "name": m.name, "instruction": text})
            # ── 技能侧身份减法（**第二条注入通道**）──
            # 只堵系统提示词的技能段，会让"按意图命中注入"变成绕开本线 skills:
            # 白名单的旁路。此处过滤失败一律原样保留（技能侧 fail-open 纪律）。
            # 未装线 / 本线未声明技能 ⇒ 不限制，行为与接线前逐字一致。
            try:
                from agent.lines import filter_skill_entries

                skills, dropped = filter_skill_entries(skills)
                if dropped:
                    logger.info(
                        log_dict({'module_name': 'orchestrator',
                                  'action': 'context_assembler_procedural.line_skillpack',
                                  'message': '[主线] 本线技能白名单剔除 %d 条按意图命中的技能: %s'
                                             % (len(dropped),
                                                [s.get("skill_id") for s in dropped])}))
            except Exception as e:  # noqa: BLE001 过滤故障不得让注入链路挂掉
                logger.warning("[context_assembler] 技能白名单过滤降级（按不限制处理）: %s", e)
            return skills, None
        except Exception:
            return [], None

    def _emit_context_assembler_metric(self, action: str, **kwargs) -> None:
        """ContextAssembler 监控指标埋点（Prometheus，安全降级不影响主链路）

        action:
            - injected: 注入成功（耗时 + 注入 token）
            - empty:    三层全空跳过（仅耗时）
            - degraded: 组装异常降级（计数 + 耗时，告警源）
        """
        try:
            from agent.monitoring.prometheus import (
                record_context_assembler_injected,
                record_context_assembler_degraded,
                record_context_assembler_duration,
            )
            _ms = kwargs["duration_ms"]
            if action == "injected":
                record_context_assembler_injected(_ms, kwargs["tokens"])
            elif action == "degraded":
                record_context_assembler_degraded()
                record_context_assembler_duration(_ms)
            elif action == "empty":
                record_context_assembler_duration(_ms)
        except Exception:
            pass  # 埋点失败不影响主链路（prometheus_client 不可用等）

    def _context_assembler_extra(self, user_input: str, mode: str = "default") -> Optional[str]:
        """ContextAssembler 旁路注入 — 任何异常静默降级返回 None（主链路零影响）

        观察模式日志（结构化，INFO 级实时可见）:
            - injected:   注入成功（含耗时/token/各层命中统计）
            - empty:      三层全空，跳过注入
            - degraded:   组装异常，降级跳过（WARNING）
        """
        _t0 = time.time()
        try:
            cfg = self._load_context_assembler_config()
            if not cfg["enabled"]:
                logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.context_assembler.disabled',
                                       'trace_id_ctx': _trace_id(), 'message': '[ContextAssembler] 未启用，跳过'}))
                return None
            from agent.context.assembler import ContextAssembler
            assembler = ContextAssembler(
                token_budget=int(cfg["token_budget"]),
                working_memory_fn=(
                    (lambda: self._memory.get_context(token_limit=self._memory_token_limit))
                    if getattr(self, "_memory", None) else None
                ),
                long_term_fn=self._context_assembler_long_term,
                procedural_fn=self._context_assembler_procedural,
                # 经验库（P4）：未启用时该 fn 返回空列表 ⇒ 该层恒空，行为零变化
                experience_fn=self._context_assembler_experience,
            )
            ctx = assembler.assemble(user_input, mode=mode)
            # ── TASK-S4-03 注入防御机制 1 接线（**默认关**：开启会改变 system prompt 组成）──
            # `assemble_guarded()` 把判定为外来文本的段（长期检索层 / 带 source 声明的段）
            # 从 system prompt 摘出、改挂沙箱槽位；关掉时行为与今天逐字一致。
            guarded = self._injection_defense_guard_context()
            if guarded:
                ctx = assembler.assemble_guarded(user_input, mode=mode)
                if not ctx.memory_sections and not ctx.skill_instructions and not ctx.workflow_hint:
                    logger.info(log_dict({
                        'module_name': 'orchestrator',
                        'action': 'orchestrator.context_assembler.all_blocked',
                        'trace_id_ctx': _trace_id(),
                        'sandbox_blocks': len(ctx.sandbox_blocks),
                        'message': '[ContextAssembler] 全段被判定为外来文本，跳过注入'}))
                    self._emit_context_assembler_metric(
                        "empty", duration_ms=(time.time() - _t0) * 1000)
                    return None
            if not ctx.memory_sections and not ctx.skill_instructions and not ctx.workflow_hint:
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.context_assembler.empty',
                                      'trace_id_ctx': _trace_id(),
                                      'duration_ms': round((time.time() - _t0) * 1000, 2),
                                      'task_preview': user_input[:60],
                                      'message': '[ContextAssembler] 三层全空，跳过注入'}))
                self._emit_context_assembler_metric(
                    "empty", duration_ms=(time.time() - _t0) * 1000)
                return None
            text = assembler.render_guarded_text(ctx) if guarded else assembler.render_text(ctx)
            logger.info(log_dict({
                'module_name': 'orchestrator', 'action': 'orchestrator.context_assembler.injected',
                'trace_id_ctx': _trace_id(),
                'duration_ms': round((time.time() - _t0) * 1000, 2),
                'task_preview': user_input[:60],
                'enabled': True,
                'injected_chars': len(text),
                'token_total': ctx.total_tokens,
                'token_budget': ctx.budget,
                'truncated': ctx.truncated,
                'layer_tokens': ctx.layer_tokens,
                'skills_hit': [s.get('skill_id') for s in ctx.skill_instructions],
                'workflow_hit': ctx.workflow_hint.get('wf_id') if ctx.workflow_hint else None,
                'reflections_hit': len(ctx.reflection_notes),
                'sandbox_blocks': len(ctx.sandbox_blocks),
                'injection_defense_guard': guarded,
                'message': '[ContextAssembler] 旁路注入: %d 字符, token=%d/%d' % (len(text), ctx.total_tokens, ctx.budget),
            }))
            self._emit_context_assembler_metric(
                "injected", duration_ms=(time.time() - _t0) * 1000, tokens=ctx.total_tokens)
            return text
        except Exception as exc:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.context_assembler.degraded',
                                     'trace_id_ctx': _trace_id(),
                                     'duration_ms': round((time.time() - _t0) * 1000, 2),
                                     'error': str(exc),
                                     'message': '[ContextAssembler] 降级跳过（主链路零影响）: %s' % (exc,)}))
            self._emit_context_assembler_metric(
                "degraded", duration_ms=(time.time() - _t0) * 1000)
            return None

    def _run_llm_bounded(self, fn, timeout: int = 0):
        """在独立线程执行 LLM 外呼，总时长有界（防单请求卡死 waitress 线程池）

        不易: LLM 外呼必须可超时——请求线程绝不无限等待；
        变易: timeout 由调用方或 LLM_CALL_TIMEOUT(.env) 控制；
        简易: 只做"提交→限时取结果"，不做线程强杀（让底层线程自然结束）。
        """
        _t = timeout or _LLM_CALL_TIMEOUT
        # 【P1】把**调用方上下文**复制进池线程：`on_step` 出口（_TURN_STEP_SINK）等
        #   contextvar 只按执行上下文隔离、**不跨线程继承**；不复制的话池线程里读到的
        #   永远是默认值，流式层设的步骤出口就形同虚设（本仓 tool_gate 的
        #   session_source 有同款纪律："设置点必须在真正执行的线程内"）。
        #   复制上下文不改变 fn 本身，只让池线程看到与调用方相同的上下文。
        try:
            _ctx = contextvars.copy_context()
            _fut = _LLM_CALL_POOL.submit(_ctx.run, fn)
        except Exception:  # noqa: BLE001 复制失败 ⇒ 按既有语义提交（不阻断 LLM 外呼）
            _fut = _LLM_CALL_POOL.submit(fn)
        return _fut.result(timeout=_t)

    def _call_llm_v2(self, user_input: str, body_status: str, *,
                     session_id: Optional[str] = None,
                     session_mgr=None,
                     extra_material: str = "",
                     allow_tools: bool = True) -> str:
        """V2 调用 LLM 生成响应（使用 Persona 系统）

        Args:
            user_input: 用户输入
            body_status: 身体状态描述
            session_id: 会话 ID（显式传入，并发安全；None 时回退实例全局）
            session_mgr: SessionManager 实例（显式传入，并发安全）
            extra_material: TASK-S9-01 工作流层已执行的工具结果**素材**（非答案）
            allow_tools: False 时本轮不启用 ToolCallingService（工作流已执行过工具，
                防重复副作用）
        """
        profile = self._behavior.profile
        self._set_thinking_mode()

        # ── 当轮下发集定稿（**必须早于提示词渲染**：宣告数 = 下发数）──
        # 【B1-T2】与 `_call_llm` 同一条不变量：提示词的「【工具】…(N 个)」必须等于
        # 本轮真正下发给模型的工具集。V2 的收窄链（主线装配 → 智能选择）原本写在
        # 出网块内（晚于渲染约 60 行），于是「无激活主线 + 开启智能选择」时宣告值
        # 取自**收窄前**的白名单 ⇒ 宣告≠下发。这里把收窄提前到渲染之前，出网块只复用结果。
        # 【为什么可以上移】本块只依赖 `user_input` / `allow_tools` /
        # `self._tool_calling_service` 与 `_get_enabled_tools_whitelist` /
        # `line_whitelist` / `hybrid_select_tools` / `get_tool_defs`：不读
        # `system_prompt`，也不改任何被后续步骤读取的状态。
        # 【不易】`_v2_dispatch_defs is None` = 本轮**不下发** tools（无
        # tool_calling_service / allow_tools=False / 定稿失败）⇒ 渲染退回默认解析口径。
        tools_whitelist = None
        _v2_dispatch_defs = None
        if self._tool_calling_service and allow_tools:
            try:
                tools_whitelist = self._get_enabled_tools_whitelist()
                # ── 入站只读闸门（2026-12-12）：与 _call_llm 同一口径，两条下发路径都要收 ──
                try:
                    from agent.inbound.readonly import filter_whitelist as _ro_filter
                    tools_whitelist = _ro_filter(tools_whitelist)
                except Exception as _ro_err:  # noqa: BLE001
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.readonly_filter_failed', 'message': '只读白名单过滤失败V2，按原白名单继续: %s' % (_ro_err,)}))
                # ── 主线装配：身份层先做减法（effect 上限 / mute / 平面启用）──
                # 这是 V2 主路径；未装线时 _line_tools 为空，继续走下面的智能选择。
                _line_used = False
                try:
                    from agent.lines import line_whitelist as _line_wl
                    _line_tools, _line_res = _line_wl(tools_whitelist)
                    if _line_tools:
                        tools_whitelist = _line_tools
                        _line_used = True
                        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.line', 'message': '[主线装配V2] %s: %d 个工具（上限 %d），需确认 %d 个' % (
                            _line_res.line_id, len(_line_tools), _line_res.max_tools, len(_line_res.needs_approval))}))
                except Exception as _le:  # noqa: BLE001
                    logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.line_failed', 'message': '主线装配V2失败，回退旧路径: %s' % (_le,)}))
                if not _line_used and self._is_smart_tool_selection_enabled():
                    try:
                        _smart = hybrid_select_tools(user_input, tools_whitelist) or get_tools_for_input(user_input, tools_whitelist)
                        if _smart:
                            tools_whitelist = _smart
                            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.log', 'message': '[工具路由V2] 智能选择: %d 个工具' % (len(_smart),)}))
                    except Exception as _e:
                        logger.debug(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.log', 'message': '工具路由V2失败: %s' % (_e,)}))
                # 与出网口**同源**：`chat_with_steps` 内部就是这一行
                # （`agent/tool_calling.py:277 tools.get_tool_defs(whitelist=…)`），
                # 中间不再有第二次收窄 ⇒ 本值即本轮真正下发的工具集。
                from agent import tools as _tools
                _v2_dispatch_defs = _tools.get_tool_defs(whitelist=tools_whitelist)
            except Exception as _defs_e:  # noqa: BLE001 定稿失败不得击穿对话主链路
                _v2_dispatch_defs = None
                logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.dispatch_defs_failed', 'message': '[工具下发集V2] 定稿失败，提示词回退默认解析口径: %s' % (_defs_e,)}))

        # 分档提示词（2026-12-28；默认关闭，CP_PROMPT_TIER_ROUTING=on 才启用）
        _tier_selection_v2 = None
        try:
            from agent.prompt_tiers import routing_enabled as _tier_routing_enabled_v2
            if _tier_routing_enabled_v2():
                _tier_selection_v2 = self._select_model_for_request(user_input)
        except Exception:  # noqa: BLE001
            _tier_selection_v2 = None

        if self._v2_persona and self._persona_injector:
            memory_context = self._get_lifetrace_context(user_input)
            # 【B1-T2】`tool_defs=` ⇒ 渲染的就是上面定稿的当轮下发集（同源）
            tool_status_text = self._build_tool_status_text(
                expose_tools=allow_tools, tool_defs=_v2_dispatch_defs)
            user_context = self._get_user_context(
                session_id=session_id,
                session_mgr=session_mgr,
            )
            system_prompt = self._persona_injector.build_system_prompt(
                body_status=body_status,
                memory_context=memory_context,
                tool_status=tool_status_text,
                user_context=user_context,
            )
        else:
            memory_context = self._get_lifetrace_context(user_input) if self._v2_lifetrace else ""
            # 【B1-T2】`tool_defs=` ⇒ 渲染的就是上面定稿的当轮下发集（同源）
            tool_status = self._build_tool_status_text(
                expose_tools=allow_tools, tool_defs=_v2_dispatch_defs)
            skill_instructions = self._build_skill_instructions()
            _sp_template = _get_template()
            system_prompt = _sp_template.format(
                current_date=f"{datetime.now().year}年{datetime.now().month}月{datetime.now().day}日",
                body_status=body_status,
                mode_name=profile.label,
                mode_description=profile.description,
                memory_context=memory_context or "（暂无记忆内容）",
                tool_status=tool_status,
                skill_instructions=skill_instructions,
            )

        # ── 提示词片段：一次合并（与 _call_llm 同一套声明顺序）──
        #   role=line  ← 生效主线的 prompt_note（未装线 ⇒ None）—— **稳定块**
        #   role=task  ← ContextAssembler 旁路注入
        #                 （learning.context_assembler.enabled 默认 false，观察模式；
        #                   任何异常静默降级，主链路零影响）—— 易变尾簇
        #   role=task  ← TASK-S9-01 工作流层工具执行素材（只是**素材**，由 LLM 转述成答案，
        #                而不是把它（原始 JSON/repr）当作最终答案直接回吐）—— 易变尾簇
        # 三者都没有时 _line_text/_tail 均为空串 ⇒ 与改动前逐字一致。
        # 【为什么 line 进稳定块】同 _call_llm：跨请求不变的身份边界不得被 F3-1
        #   的易变尾簇搬运带走（本路径下面紧接着就做 split_volatile_tail）。
        # 注：本路径今天**没有** system prompt 的 token 预算检查，故不新增（保持原样）。
        _ctx_extra = self._context_assembler_extra(user_input)
        _line_fragment = line_prompt_fragment()
        _line_text = system_tail_text([_line_fragment]) if _line_fragment is not None else ""
        _task_fragments = [
            f for f in (
                task_fragment(_ctx_extra, "context_assembler"),
                task_fragment(extra_material, "workflow_material"),
            ) if f is not None
        ]
        _tail = system_tail_text(_task_fragments)
        if _line_fragment is not None:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.line_prompt_note', 'message': '[主线] 已注入 prompt_note 片段: %s（%d 字符）' % (_line_fragment.source, len(_line_fragment.content))}))
        if extra_material:
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.wf_material', 'message': '[工作流层] 已注入工具执行素材: %d 字符（allow_tools=%s）' % (len(extra_material), allow_tools)}))
        if _line_text:
            system_prompt = append_to_stable_block(system_prompt, _line_text)
        if _tail:
            system_prompt = system_prompt + "\n\n" + _tail

        # ── E1-1 计划模式：稳定块追加（与工作台 /api/chat/stream 同一口径）──
        try:
            from agent.context.plan_mode import system_directive as _plan_directive
            _plan_block = _plan_directive(session_id or getattr(self, "_session_id", None))
            if _plan_block:
                system_prompt = append_to_stable_block(system_prompt, _plan_block)
        except Exception:  # noqa: BLE001 计划提示注入失败不影响本轮
            pass

        # ── E1-2b 目标：稳定块追加（与工作台同一口径；active 才注入）──
        try:
            from agent.context.goal import system_directive as _goal_directive
            _goal_block = _goal_directive(session_id or getattr(self, "_session_id", None))
            if _goal_block:
                system_prompt = append_to_stable_block(system_prompt, _goal_block)
        except Exception:  # noqa: BLE001 目标提示注入失败不影响本轮
            pass

        # ── 2026-12-27 #149 工作模式（自动）：稳定块追加（与工作台同一口径；仅 auto 注入）──
        try:
            from agent.context.work_mode import system_directive as _wm_directive
            _wm_block = _wm_directive(session_id or getattr(self, "_session_id", None))
            if _wm_block:
                system_prompt = append_to_stable_block(system_prompt, _wm_block)
        except Exception:  # noqa: BLE001 工作模式提示注入失败不影响本轮
            pass

        # DSH ↔ 云枢 协作状态（2026-12-15）：与 _call_llm 同一口径，放在易变尾簇。
        try:
            from agent.collab.context_block import prompt_block_for_workbench as _collab_text2
            _collab_block2 = _collab_text2()
            if _collab_block2:
                system_prompt = system_prompt + "\n\n" + _collab_block2
        except Exception:  # noqa: BLE001 协作块失败不影响编排主链路
            pass

        # ── 分档提示词脚手架（2026-12-28；开关关闭时 _tier_selection_v2=None 零改动）──
        if _tier_selection_v2 is not None:
            try:
                from agent.prompt_tiers import apply_tier_for_model as _apply_tier_v2
                system_prompt = _apply_tier_v2(system_prompt, _tier_selection_v2[1])
            except Exception as _tier_exc2:  # noqa: BLE001
                logger.debug("[orchestrator] 分档脚手架应用失败（跳过）: %s", _tier_exc2)

        messages = []
        try:
            context = self._memory.get_context(token_limit=self._memory_token_limit)
            if context:
                messages.extend(context)
        except Exception:
            pass

        messages.append({"role": "user", "content": user_input})

        # ── [F3-1] 易变尾簇搬到请求尾部（让稳定前缀尽量长）──
        # 见 agent/system_prompt_manager.split_volatile_tail 的段落说明。
        # 【为什么搬在这里】本方法的出网口不止一个（chat_with_steps 的工具循环 /
        #   无工具时的 self._llm.chat / 首轮失败的纯文本降级），它们吃的是同一对
        #   (messages, system_prompt) ⇒ 在这一处搬一次即全覆盖，且不碰 tools 段。
        # 【不变】稳定块（身份/原则/技能指令/工具状态）顺序与内容一字不动。
        # 【回滚】YUNSHU_PROMPT_VOLATILE_TAIL=0 时 split 原样返回 ⇒ 旧顺序。
        try:
            from agent.system_prompt_manager import split_volatile_tail as _split_vt
            _sp_stable, _sp_volatile = _split_vt(system_prompt)
        except Exception:  # noqa: BLE001 搬运失败=旧顺序，绝不影响出网
            _sp_stable, _sp_volatile = system_prompt, ""
        if _sp_volatile:
            system_prompt = _sp_stable
            messages = list(messages) + [{"role": "system", "content": _sp_volatile}]
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.volatile_tail', 'message': '[F3-1] 易变尾簇已搬到请求尾部: 稳定 system %d 字符 / 尾簇 %d 字符' % (len(_sp_stable), len(_sp_volatile))}))

        if self._llm:
            try:
                # TASK-S9-01: 本轮工具步骤用局部列表（原为实例属性 _current_tool_steps，
                # 并发会话会互相追加；且未走工具路径时 XML 兜底会读到上一轮的值）
                _current_steps: list = []
                _round_steps: list = []

                # P1：本轮每个步骤既进本地列表（既有行为，供 turn_state/XML 兜底），
                #   也转发到**请求级出口**（流式层复用编排器回合时的事件来源）。
                def _on_turn_step(_step, _acc=_current_steps):
                    _acc.append(_step)
                    _sink = current_turn_step_sink()
                    if _sink is not None:
                        try:
                            _sink(_step)
                        except Exception as _se:  # noqa: BLE001 出口异常不阻断回合
                            logger.debug("[orchestrator] 步骤出口异常: %s", _se)

                if self._tool_calling_service and allow_tools:
                    # `tools_whitelist` 已在本方法开头（提示词渲染之前）定稿，
                    # 「提示词宣告数 == 出网 tools 数」由那一份保证（B1-T2）；
                    # 此处不再重算，否则又会把口径覆盖回**收窄前**的白名单。

                    _selected_llm, _selected_model = _tier_selection_v2 or self._select_model_for_request(user_input)
                    _use_pro = _selected_model != self._llm.model

                    if _use_pro and self._llm_pro:
                        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.log', 'message': '[调度] %s → 深度模型处理' % (user_input[:20],)}))
                        _tc_pro = ToolCallingService(
                            llm_service=self._llm_pro,
                            max_rounds=self._tool_calling_service._max_rounds,
                            tool_timeout=self._tool_calling_service._tool_timeout,
                        )
                        _result = self._run_llm_bounded(lambda: _tc_pro.chat_with_steps(
                            messages=messages, system_prompt=system_prompt,
                            max_tokens=self._resolve_max_output_tokens(_selected_model),
                            temperature=0.3,
                            tools_whitelist=tools_whitelist,
                            on_step=_on_turn_step,
                        ))
                        response = _result["text"]
                        _round_steps = _result.get("steps", [])
                    else:
                        _result = self._run_llm_bounded(lambda: self._tool_calling_service.chat_with_steps(
                            messages=messages, system_prompt=system_prompt,
                            # 【2026-10-03 审计 P1-2】原先写死 8192 —— V2 支路（lifetrace 开时走它）
                            # 会让「单次回复」旋钮重新变成死旋钮。与其他两处统一走解析值。
                            max_tokens=self._resolve_max_output_tokens(_selected_model),
                            temperature=0.3,
                            tools_whitelist=tools_whitelist,
                            on_step=_on_turn_step,
                        ))
                        response = _result["text"]
                        _round_steps = _result.get("steps", [])
                    # TASK-S9-01: 显式赋值（修复前为 `_result.get("reasoning") or self._last_reasoning`
                    # —— `or` 在本轮 reasoning 为 None 时保留上一轮的值，是 D2 串台的直接注入点）
                    self._set_turn_state(
                        session_id,
                        tool_steps=_round_steps,
                        reasoning=_result.get("reasoning"),
                    )
                else:
                    response = self._run_llm_bounded(lambda: self._llm.chat(
                        messages=messages,
                        system_prompt=system_prompt,
                        # 【2026-10-03 审计 P1-2】同上：不得再出现字面量 8192
                        # 【2026-10-03 回归修复】这里**不能**用 _selected_model：它只在
                        #   `if self._tool_calling_service and allow_tools:` 分支里被赋值，
                        #   本 else 分支（无工具调用服务，实测 test_digital_life_comprehensive.py
                        #   ::TestCallLLMV2 走的就是它）会直接
                        #   NameError: cannot access free variable '_selected_model'。
                        #   本分支真正调用的模型是 self._llm.model ⇒ 按它的档位解析，语义也对。
                        max_tokens=self._resolve_max_output_tokens(self._llm.model),
                        temperature=0.3,
                    ))
                if profile.response_prefix:
                    response = "%s\n%s" % (profile.response_prefix, response)

                # 兜底：检测 XML 工具调用
                if response and _re.search(r'<[^>]*tool_calls[^>]*>', response):
                    logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2._call_llm_v2', 'message': '[_call_llm_v2] 响应中包含 XML 工具调用，使用摘要替换'}))
                    _fb_steps = _round_steps
                    _fb_summaries = [s.get("summary", "") for s in _fb_steps
                                     if s.get("type") == "tool_result"][-5:]
                    if _fb_summaries:
                        response = "已获取到以下信息：\n" + "\n".join(f"  - {s}" for s in _fb_summaries)
                    else:
                        response = "（已处理完毕）"
                # [护栏集成] LLM 回复校验: 幻觉/PII/Prompt Injection
                # [链路追踪] guard_trace 贯穿护栏调用边界, 便于排查跨服务调用
                _gtrace = uuid.uuid4().hex[:16]
                _gt0 = time.time()
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.guard_trace.start',
                    'message': '[链路追踪] 护栏调用开始 | guard_trace=%s | input_len=%d | intent=%s'
                               % (_gtrace, len(response), (user_input or '')[:40]),
                }))
                response = self._guard_llm_output(response, user_input, guard_trace=_gtrace)
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator.guard_trace.end',
                    'message': '[链路追踪] 护栏调用结束 | guard_trace=%s | duration_ms=%.1f | output_len=%d'
                               % (_gtrace, (time.time() - _gt0) * 1000, len(response)),
                }))
                # TASK-03: LLM token 消耗埋点（LLMMonitor.estimate_tokens 估算；
                # 埋点异常不影响主链路）
                try:
                    from agent.monitoring.llm_monitor import LLMMonitor
                    _est_tokens = LLMMonitor.estimate_tokens(response)
                    _emit_learning_metric("record_llm_tokens", tokens=_est_tokens)
                except Exception:
                    pass
                return response
            except TimeoutError:
                logger.error(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.timeout', 'message': 'LLM 调用超时(>%ds) 降级返回' % _LLM_CALL_TIMEOUT, 'timeout_seconds': _LLM_CALL_TIMEOUT}))
                return (
                    "（LLM 响应超时）\n\n"
                    "我尝试调用 LLM 但超过了 %d 秒仍未得到响应，请稍后重试。" % _LLM_CALL_TIMEOUT
                )
            except (LLMServiceError, ToolCallError) as e:
                error_msg = str(e)
                logger.error(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator._call_llm_v2.llm', 'message': 'LLM 调用失败: %s' % (error_msg,), 'error': str(error_msg)}))
                return (
                    "（LLM 调用失败）\n\n"
                    "我尝试调用 LLM 但遇到了问题：%s\n\n"
                    "请检查设置中的 API Key 和模型名称是否正确。" % error_msg
                )
        else:
            return self._build_offline_response(user_input)

    def _guard_llm_output(self, response: str, user_input: str, *,
                         guard_trace: str = "") -> str:
        """[护栏集成] LLM 输出护栏: 校验幻觉/PII/Prompt Injection

        [不易] 护栏异常不阻塞主流程, 失败时返回原 response
        [变易] severity=critical 时用脱敏输出或降级提示; warn/error 用脱敏输出
        [链路追踪] guard_trace 由调用方 (_call_llm_v2) 传入, 贯穿 start/end,
                  critical 决策日志携带该值, 便于跨服务排查降级路径
        """
        logger.info(log_dict({
            'module_name': 'orchestrator',
            'action': 'orchestrator._guard_llm_output.enter',
            'message': '[护栏] 入口 | response_len=%d | loaded_skills=%d | intent=%s'
                       % (len(response or ""), len(getattr(self, "_loaded_skill_ids", [])),
                          (user_input or "")[:40]),
        }))
        try:
            from agent.state_manager import get_skills_mgmt_service
            svc = get_skills_mgmt_service()
            if svc is None:
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator._guard_llm_output.skip_no_svc',
                    'message': '[护栏] skills_mgmt_svc 未初始化, 跳过校验',
                }))
                return response
            loaded = getattr(self, "_loaded_skill_ids", [])
            result = svc.validate_llm_output(
                response, loaded_skills=loaded, intent=user_input,
            )
            severity = result.get("severity", "info")
            sanitized = result.get("sanitized_output")
            findings_count = len(result.get("findings", []))
            logger.info(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator._guard_llm_output.result',
                'message': '[护栏] 校验完成 | severity=%s | findings=%d | has_sanitized=%s'
                           % (severity, findings_count, bool(sanitized)),
                'severity': severity,
            }))

            if severity == "critical":
                logger.warning(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator._guard_llm_output.critical',
                    'message': '[护栏] LLM 输出 critical 拦截 findings=%d' % findings_count,
                    'severity': severity,
                }))
                # [变易] critical 降级策略日志: 记录具体决策, 便于线上排查
                # 策略: has_sanitized=True → 返回脱敏输出 (保留可用信息)
                #       has_sanitized=False → 返回拦截提示 (建议触发重试或降级到兜底回复)
                logger.warning(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator._guard_llm_output.critical_strategy',
                    'message': '[护栏] critical 降级策略 | has_sanitized=%s | 决策=%s | 建议=%s'
                               % (bool(sanitized),
                                  '返回脱敏输出' if sanitized else '返回拦截提示',
                                  '保留脱敏信息继续流程' if sanitized
                                  else '触发重试或降级到兜底回复'),
                    'severity': severity,
                }))
                # [链路追踪] critical 决策点 — 串联 guard_trace, 跨服务排查降级路径
                # 与 guard_trace.start/end 同 trace_id, 在日志系统按 guard_trace 聚合
                # 可定位: start → (enter → result → critical_strategy) → critical_decision → end
                if guard_trace:
                    logger.warning(log_dict({
                        'module_name': 'orchestrator',
                        'action': 'orchestrator.guard_trace.critical_decision',
                        'message': '[链路追踪] critical 降级决策点 | guard_trace=%s | has_sanitized=%s | 决策=%s'
                                   % (guard_trace, bool(sanitized),
                                      '返回脱敏输出' if sanitized else '返回拦截提示'),
                        'guard_trace': guard_trace,
                        'severity': severity,
                    }))
                # critical: 优先用脱敏输出, 无则降级提示
                return sanitized if sanitized else "（输出校验未通过，已拦截）"
            if severity == "error":
                logger.info(log_dict({
                    'module_name': 'orchestrator',
                    'action': 'orchestrator._guard_llm_output.error',
                    'message': '[护栏] LLM 输出 error 警告 findings=%d' % findings_count,
                }))
                return sanitized if sanitized else response
            # warn/info: 用脱敏输出 (如有), 不阻塞
            logger.info(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator._guard_llm_output.pass',
                'message': '[护栏] 通过 (severity=%s), 返回%s'
                           % (severity, '脱敏输出' if sanitized else '原输出'),
            }))
            return sanitized if sanitized else response
        except Exception as e:  # noqa: BLE001 [不易] 护栏不阻塞
            logger.warning(log_dict({
                'module_name': 'orchestrator',
                'action': 'orchestrator._guard_llm_output.exception',
                'message': '[护栏] 异常, 跳过校验: %s' % str(e)[:100],
            }))
            return response

    # ════════════════════════════════════════════════════════════════════
    #  反思
    # ════════════════════════════════════════════════════════════════════

    def self_reflect(self, task: str, response: str) -> dict:
        """自我反思——纯本地实现，零 LLM 调用"""
        reflection_text = self._local_reflect(task[:500], response[:1000])

        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "interaction": self._interaction_count,
            "task": task[:200],
            "mode": self._current_mode.value,
            "reflection": reflection_text,
        }
        self._reflection_history.append(entry)

        if self._v2_lifetrace and self._trace_recorder:
            self._trace_recorder.add_to_topic(
                topic="reflection",
                content=reflection_text,
                tags=["reflection", f"interaction_{self._interaction_count}"],
            )

        self._memory.save_log("self_reflect", {
            "interaction": self._interaction_count,
            "mode": self._current_mode.value,
            "task_preview": task[:100],
            "reflection_preview": reflection_text[:200],
        })

        # TASK-02：认知规则评估（保守模式）→ 反思产物持久化（观察模式）
        # 【不易】两开关均默认 false：未开启前行为与现状逐字节等价（仅内存 + 日志）
        # 【变易】开关经 _load_learning_config 三层优先级（环境变量 > config.yaml > 默认值）
        # 【简易】只追加调用，不改 self_reflect 既有行为与返回格式
        learning_cfg = self._load_learning_config()
        # 【排查】接线入口一屏可见两开关状态——"为何未写检索面/未评估"先查此条
        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.learning_gate', 'message': '[学习接线] 反思接线开关（交互 #%d）: reflection_persist=%s critic_evaluation_enabled=%s' % (self._interaction_count, learning_cfg.get("reflection_persist"), learning_cfg.get("critic_evaluation_enabled"))}))
        eval_result = None
        if learning_cfg.get("critic_evaluation_enabled"):
            eval_result = self._run_rule_evaluation(task, response)
        if learning_cfg.get("reflection_persist"):
            self._persist_reflection(entry, task, eval_result)

        logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.log', 'message': '反思完成 (#%d): %s...' % (self._interaction_count, reflection_text[:100])}))
        # TASK-03: 反思产物沉淀埋点（reflection 类 artifact 增量；埋点异常不影响主链路）
        _emit_learning_metric("record_artifact", "reflection")
        return entry

    def _run_rule_evaluation(self, task: str, response: str) -> Optional[Any]:
        """TASK-02：ReflectionEngine 规则评估（保守模式，只记录不干预）

        features.critic_evaluation_enabled=true 时在 self_reflect 后调用；
        6 维规则零 Token。评估结果（score/passed）写入 learning.eval_* 指标族
        （TASK-03 度量体系消费）；不触发重试、不拦截响应（保守模式）。
        【变易】评估器异常仅记 WARNING 降级返回 None，不影响主链路。

        Returns:
            ReflectionResult 或 None（评估异常时）
        """
        try:
            from agent.cognitive.reflection import ReflectionEngine
            # 【排查】评估入口：确认评估被触发及入参规模（评估器异常时与下方 WARNING 配对定位）
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.eval.start', 'message': '[评估] 规则评估开始（交互 #%d）: input_len=%d output_len=%d' % (self._interaction_count, len(task[:500]), len(response[:1000]))}))
            engine = ReflectionEngine()
            result = engine.evaluate(
                task_id="interaction_%d" % self._interaction_count,
                input_text=task[:500],
                output=response[:1000],
            )
            if _MONITORING_AVAILABLE:
                collector = get_metrics_collector()
                collector.increment_counter("learning.eval.total")
                if result.passed:
                    collector.increment_counter("learning.eval.passed")
                else:
                    collector.increment_counter("learning.eval.failed")
                collector.record_latency("learning.eval.score", result.score)
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.eval', 'message': '[评估] 规则评估完成 (#%d): score=%.2f passed=%s' % (self._interaction_count, result.score, result.passed)}))
            return result
        except Exception as e:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.eval.fallback', 'message': '[评估] 规则评估异常，降级跳过: %s' % (e,)}))
            return None

    def _persist_reflection(self, entry: dict, task: str, eval_result: Optional[Any] = None) -> None:
        """TASK-02：反思产物写入检索面（观察模式）

        learning.reflection_persist=true 时在 self_reflect 后追加结构化写入
        VectorStore（type=reflection），供后续对话注入与 TASK-04 沉淀管道消费。
        【不易】反思产物 schema 写死（供 TASK-04 对接防漂移）：
                {type, interaction, task_id, input_hash, score, suggestions, created_at}
        【变易】写入失败静默降级（WARNING），不中断主链路。
        """
        try:
            # 【不易】显式判 None（不依赖对象真值语义）：真实 VectorStore 无 __len__ 恒真值，
            #        若未来有人添加 __len__（FakeVectorStore 曾因此把空存储误判为假而跳过写入），
            #        真值判断会静默失效——is None 消除该隐式契约（TASK-02 同步加固）
            if self._vector_memory is None:
                # 【排查】明确记录"检索面未初始化导致跳过"（避免误判写入逻辑失效）
                logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.persist.skipped', 'message': '[反思] 向量检索面未初始化，跳过持久化（交互 #%d）' % (entry["interaction"],)}))
                return
            import hashlib
            # 【排查】持久化入口：确认写入被触发（与下方 success/fallback 配对定位）
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.persist.start', 'message': '[反思] 反思产物写入检索面开始（交互 #%d, 反思长度=%d）' % (entry["interaction"], len(entry["reflection"]))}))
            score = eval_result.score if eval_result is not None else 0.0
            suggestions = list(eval_result.suggestions or []) if eval_result is not None else []
            from agent.memory.topic_policy import write_topic

            item_id = self._vector_memory.add(
                content="反思(#%d): %s" % (entry["interaction"], entry["reflection"]),
                metadata={
                    "type": "reflection",
                    # 归因打标（同对话记忆）：反思由哪条线产生就归哪一类
                    "topic": write_topic(),
                    "interaction": entry["interaction"],
                    "task_id": str(entry["interaction"]),
                    "input_hash": hashlib.sha1(task.encode("utf-8")).hexdigest()[:12],
                    "score": score,
                    "suggestions": suggestions,
                    "created_at": entry["timestamp"],
                },
            )
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.persist', 'message': '[反思] 反思产物已写入检索面: %s' % (item_id,)}))
        except Exception as e:
            logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.self_reflect.persist.fallback', 'message': '[反思] 反思产物写入失败，静默降级: %s' % (e,)}))

    @staticmethod
    def _local_reflect(task: str, response: str) -> str:
        """基于规则的本地反思评估，零 LLM 调用"""
        if not task or not response:
            return "（任务或响应为空，跳过反思）"

        task_lower = task.lower()
        resp_lower = response.lower()
        lines = []

        # 维度 1：理解准确度
        key_terms = set(_re.findall(r'[a-zA-Z_]\w{3,}', task_lower))
        stop_words = {'this', 'that', 'with', 'from', 'have', 'been', 'what', 'which',
                      'there', 'their', 'about', 'would', 'could', 'should', 'your',
                      'will', 'them', 'then', 'than', 'when', 'where', 'more', 'also',
                      'some', 'into', 'other', 'only', 'over', 'such', 'very', 'just',
                      'well', 'make', 'like', 'take', 'know', 'think'}
        key_terms -= stop_words
        if key_terms:
            covered = sum(1 for t in key_terms if t in resp_lower)
            ratio = covered / max(len(key_terms), 1)
            if ratio >= 0.8:
                lines.append("✅ 准确理解了用户需求，覆盖了大部分关键点")
            elif ratio >= 0.5:
                lines.append("🟡 基本理解了需求，但部分细节可以更深入")
            else:
                lines.append("🔄 可能需要进一步确认用户需求中的关键点")
        else:
            lines.append("ℹ️ 任务以中文为主，基于上下文判断理解准确")

        # 维度 2：响应完整性
        resp_len = len(response)
        task_len = max(len(task), 1)
        ratio = resp_len / task_len
        has_code = bool(_re.search(r'```[\s\S]*?```', response))
        has_steps = bool(_re.search(r'(?:步骤|第一步|首先|其次|最后|\d+\.\s)', response))
        has_solution = bool(_re.search(r'(可以|建议|推荐|使用|采用|方案|方法|方式)', response))
        completeness_signals = sum([has_code, has_steps, has_solution])
        if ratio < 0.3:
            lines.append("📏 响应相对简洁，如需更详细可要求我展开")
        elif ratio > 5:
            lines.append("📏 响应较为详细，已提供充分信息")
        else:
            if completeness_signals >= 2:
                lines.append("✅ 响应完整，包含代码/步骤和具体建议")
            elif completeness_signals >= 1:
                lines.append("🟡 响应基本完整，可考虑补充更多细节")
            else:
                lines.append("📏 响应包含基础信息")

        # 维度 3：改进方向
        improvements = []
        if _re.search(r'(但是|不过|然而|缺点|局限|注意)', response):
            improvements.append("已指出局限性")
        if _re.search(r'(下一步|后续|进一步|可以试试|参考)', response):
            improvements.append("给出了后续方向")
        if _re.search(r'(欢迎|随时|继续|进一步|如果需要)', response):
            improvements.append("开放了追问空间")
        if improvements:
            lines.append("💡 改进: " + "；".join(improvements))
        else:
            lines.append("💡 可以补充后续建议或开放追问空间")

        # 维度 4：值得记住的经验
        if key_terms:
            term_list = sorted(key_terms)[:3]
            experience = f"本次交互涉及: {', '.join(term_list)}"
            lines.append(f"📝 {experience}")

        return "\n".join(lines)

    # ════════════════════════════════════════════════════════════════════
    #  权限与中止
    # ════════════════════════════════════════════════════════════════════

    def request_permission(self, action: str, context: str = ""):
        """申请执行危险操作的权限"""
        return self._permission.check_action(action, context)

    def check_action_with_autonomy(self, action: str, context: str = ""):
        """TASK-07：自主权聚合视图（可查询）

        【不易】内部仍调 _permission.check_action，既有判定语义零变化；
        仅叠加 L1-L5 等级视图（越级/确认/审计要求）供日志与审计使用。
        """
        base_result = self._permission.check_action(action, context)
        try:
            from agent.autonomy import AutonomyPolicy
            from agent.autonomy import get_autonomy_level

            return AutonomyPolicy.aggregate(base_result, action, level=get_autonomy_level())
        except Exception as e:  # noqa: BLE001 视图层异常不影响既有判定
            logger.warning("[自主权] 聚合视图构建失败，仅返回既有判定: %s", e)
            return base_result

    def abort_chat(self):
        """手动中止当前对话"""
        if self._tool_calling_service:
            self._tool_calling_service.abort()
            logger.info(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.abort_chat.orchestrator', 'message': '[Orchestrator] 对话中止请求已发送'}))
            return True
        logger.warning(log_dict({'module_name': 'orchestrator', 'action': 'orchestrator.abort_chat.orchestrator', 'message': '[Orchestrator] 工具调用引擎未启用，无法中止'}))
        return False

    @property
    def last_context_warning(self) -> Optional[dict]:
        """获取上一条回复的上下文使用警告"""
        return self._last_context_warning

    # ════════════════════════════════════════════════════════════════════
    #  子模块访问器（懒加载）
    # ════════════════════════════════════════════════════════════════════

    @property
    def subagent(self):
        """分身管理器——分身完整生命周期管理"""
        attr = '_subagent_mgr_proxy'
        if not hasattr(self, attr):
            from .subagent_manager import SubagentManager
            object.__setattr__(self, attr, SubagentManager(self))
        return getattr(self, attr)

    @property
    def voice(self):
        """语音/视觉多模态模块"""
        attr = '_voice_vision_proxy'
        if not hasattr(self, attr):
            from .voice_vision import VoiceVision
            object.__setattr__(self, attr, VoiceVision(self))
        return getattr(self, attr)

    @property
    def status(self):
        """状态报告模块"""
        attr = '_status_reporter_proxy'
        if not hasattr(self, attr):
            from .status_reporter import StatusReporter
            object.__setattr__(self, attr, StatusReporter(self))
        return getattr(self, attr)

    # ════════════════════════════════════════════════════════════════════
    #  代理方法（向后兼容）
    # ════════════════════════════════════════════════════════════════════

    # -- Subagent 代理 --

    def create_subagent(self, config):
        """创建一个新分身（代理至 SubagentManager）"""
        return self.subagent.create(config)

    def destroy_subagent(self, name: str):
        """销毁指定分身（代理至 SubagentManager）"""
        return self.subagent.destroy(name)

    def hot_reload_subagent(self, name: str, new_config: dict):
        """热更新分身配置（代理至 SubagentManager）"""
        return self.subagent.hot_reload(name, new_config)

    def list_subagents(self):
        """列出所有活跃分身（代理至 SubagentManager）"""
        return self.subagent.list()

    def get_subagent(self, name: str):
        """获取指定分身状态（代理至 SubagentManager）"""
        return self.subagent.get(name)

    def execute_subagent(self, name: str, task: str):
        """在分身中执行任务（代理至 SubagentManager）"""
        return self.subagent.execute(name, task)

    # -- 语音/视觉代理 --

    def speak(self, text: str, save_to_file: bool = False):
        """语音合成（代理至 VoiceVision）"""
        return self.voice.speak(text, save_to_file)

    def listen(self, duration: int = 5):
        """语音识别（代理至 VoiceVision）"""
        return self.voice.listen(duration)

    def voice_chat(self, duration: int = 5, speak_response: bool = True):
        """语音对话（代理至 VoiceVision）"""
        return self.voice.voice_chat(duration, speak_response)

    def look_at_screen(self, region=None):
        """观察屏幕（代理至 VoiceVision）"""
        return self.voice.look_at_screen(region)

    def get_voice_status(self):
        """获取语音功能状态（代理至 VoiceVision）"""
        return self.voice.get_voice_status()

    def get_multimodal_status(self):
        """获取多模态功能总状态（代理至 VoiceVision）"""
        return self.voice.get_multimodal_status()

    # -- 状态报告代理 --

    def get_status(self):
        """获取完整状态报告（代理至 StatusReporter）"""
        return self.status.get_status()

    def get_status_text(self):
        """获取人类可读状态描述（代理至 StatusReporter）"""
        return self.status.get_status_text()

    def check_health(self):
        """健康检查（代理至 StatusReporter）"""
        return self.status.check_health()


# 延迟导入: 放在 Orchestrator 类定义之后，避免与 digital_life 形成模块级循环导入.
# 不变量(不易): 这些符号仅在方法/函数内使用(运行时解析), 模块加载完成时已就绪.
# 循环链(修复前): orchestrator.py:24→digital_life.py:369→agent.orchestrator.Orchestrator→orchestrator.py(未完成)
# 修复后: Orchestrator 类先定义, digital_life.py:369 经 __getattr__ 获取 Orchestrator 时类已就绪.
from agent.digital_life import (
    _MONITORING_AVAILABLE, _PLANNING_AVAILABLE,
    TraceContext, get_metrics_collector, get_trace_id,
    get_error_reporter, AlertLevel,
    BehaviorMode,
    _get_template,
    LLMServiceError,
)
