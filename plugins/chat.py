# -*- coding: utf-8 -*-
"""云枢对话域插件（T1.2）：对话 / 会话 / 历史记录 / 语音 / 新闻 / 清空。

从 app_server.py 迁移而来，路由路径与行为 100% 不变。
约定（PLAN-1 §4）：
  - Blueprint 不设 url_prefix，路由保持 /api/... 原样；
  - 插件模块顶层只 import flask / plugin_api / 标准库；
  - 共享依赖（require_token、log_request、_Yunshu、_session_mgr、_CHAT_HISTORY 等）
    保留在 app_server.py，视图函数内部延迟 import，规避循环导入。
"""
import datetime
import functools
import json
import logging
import os
import re
import time
import uuid
from typing import Optional

from flask import Blueprint, request, jsonify

from .plugin_api import Plugin, context_limit_info, register_plugin

# 【2026-10-03 审计 P2-5】默认值不再在本文件里抄一份字面量（改常量时不会漏）
from config import (  # noqa: E402
    PER_MESSAGE_SEND_LIMIT_DEFAULT,
    PER_MESSAGE_RECV_LIMIT_DEFAULT,
    MEMORY_TOKEN_LIMIT_DEFAULT,
)

bp = Blueprint("chat", __name__)


@bp.teardown_request
def _clear_session_context(_exc=None):
    """请求结束清掉 LLM 会话上下文（2026-11-29）。

    ContextVar 在线程池里会**残留**：下一个请求若没设置，就会继承上一个请求的会话，
    于是 LLM 记录张冠李戴。入口设置 + 出口清空，两端都做才闭环。
    """
    try:
        from agent.llm_monitor import clear_session_context as _clear_sess_ctx
        _clear_sess_ctx()
    except Exception:  # noqa: BLE001 清理失败不影响响应
        pass

#: 模块级 logger：**只给没有在函数内延迟 import app_server.logger 的视图用**。
#: 2026-11-07 修：llm-preview 的 except 分支此前直接引用全局 `logger`，而本模块的
#: `logger` 只在各视图里 `from app_server import ... logger` 得到局部名 ⇒ 那条分支
#: 一旦执行就 NameError（把 502 变成 500）。函数内已有局部 logger 的视图不受影响。
_log = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════════════════
#  共享装饰器（延迟包装）
# ----------------------------------------------------------------------------
# require_token / log_request 保留在 app_server.py；插件顶层不得 import app_server
# （循环导入红线，PLAN-1 §4），故在请求时取用真实装饰器再调用。
# 包装顺序与语义和迁移前一致：日志装饰器在内、令牌校验装饰器在外。
# ════════════════════════════════════════════════════════════════════════════

# 【2026-10-03 迁移 · 审计 M-40】原实现是每个插件各抄一份 _lazy_wrap/_require_token/_log_request
# （实测 5 份定义、64 处使用；改一处不会同步其余四处 —— 本仓已有两份掩码规则「对齐而非
# 共用」、以及一次 require_token 空装饰器 fail-open 的前科）。现统一到 plugins/plugin_api.py，
# 此处只保留**同名别名**，使全部 @_require_token / @_log_request 调用点零改动。
from .plugin_api import log_request as _log_request, require_auth as _require_token


def _json_safe_metadata(metadata):
    """仅保留可 JSON 序列化的元数据键（TASK-S11-03 R5）。

    Why: ``/api/chat`` 的响应由 ``jsonify`` 序列化，而 ``metadata`` 由编排层装配
    （``context_notice`` / ``plan_summary`` / ``used_planning`` …）。一旦混入
    不可序列化对象，``jsonify`` 会抛 ``TypeError`` ⇒ **整个对话接口 500**。
    读数通道不得拖垮主链路，故在边界上过滤。

    被丢弃的键**显式披露**在返回值里（由调用方放进 ``metadata_omitted_keys``），
    不静默吞掉 —— 否则"键不见了"会被误读成"编排层没产出这个键"。

    Returns:
        ``(safe: dict, dropped_keys: list[str])``
    """
    if not isinstance(metadata, dict):
        return {}, []
    safe = {}
    dropped = []
    for key, value in metadata.items():
        try:
            json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            dropped.append(str(key))
        else:
            safe[key] = value
    return safe, dropped


#: 上下文窗口读数 —— 单一实现在 plugins/plugin_api.py（2026-10-03 上收）。
#: 本文件保留 ``_context_limit_info`` 这个旧名，避免既有调用点与测试漂移；
#: 逻辑本体只有一份：`plugins/plugin_api.py::context_limit_info`。
_context_limit_info = context_limit_info


def _console_log_summary(logs) -> str:
    """控制台日志摘要（B2-a，2026-11-03）。

    只回「时间 + 条数 + 去哪看全文」，**不回日志内容**：`logs` 的条目里含请求原文
    与上游错误文本（语音合成失败原因常夹带供应商回显的凭据），逐条 `print` 会被
    CodeQL 判为 py/clear-text-logging-sensitive-data（plugins/chat.py:261）。
    全文仍可从两处取：响应体的 `logs` 字段、服务日志 logger。
    """
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"📊 对话请求日志 [{stamp}] —— 共 {len(logs)} 条（详见响应 logs 字段）"


def _workbench_smart_tool_selection_enabled() -> bool:
    """工作台「无主线时智能工具选择」是否启用（与编排器读同一个身份提示词开关）。

    2026-12-17 Owner 方案 A：此前工作台在该分支无条件智能选择、不看
    `smart_tool_selection`；现在统一由配置节决定。异常/模块缺失按关闭处理
    （与编排器 TaskDispatcher._is_smart_tool_selection_enabled 同口径），
    选择链失败仍由外层退回全量工具，不让工作台缺工具。
    """
    try:
        from agent.system_prompt_config import is_section_enabled
        return bool(is_section_enabled("smart_tool_selection", default=False))
    except Exception:  # noqa: BLE001
        return False


@bp.route("/api/chat", methods=["POST"])
@_require_token
def api_chat():
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    # _CHAT_HISTORY 是 app_server 的模块级共享缓存（api_config 等仍在原文件使用），
    # 经模块属性读写保证同一对象、重绑定语义与迁移前一致。
    import app_server as _app_server
    from app_server import (
        _Yunshu, _session_mgr, _get_current_session_id, _safety_guard,
        _save_conversation_record, _get_token_counter, _cfg, logger,
        PROMETHEUS_AVAILABLE, SECURITY_BLOCKS,
    )
    import time
    start_time = time.time()
    
    data = request.get_json()
    user_input = (data or {}).get("message", "").strip()
    voice_mode = (data or {}).get("voice", False)
    
    logs = []
    logs.append(f"[START] 收到对话请求 - 时间: {datetime.datetime.now().isoformat()}")
    logs.append(f"[INPUT] 用户输入: {user_input[:100]}{'...' if len(user_input) > 100 else ''}")
    logs.append(f"[CONFIG] 语音模式: {voice_mode}")
    
    if not user_input:
        return jsonify({"error": "消息不能为空"}), 400

    # 获取会话 ID（优先级：请求体 session_id > 查询参数 session > 全局默认）
    # [2026-08-15 并发修复] 压测/外部调用方在 JSON body 传 session_id，
    # 原实现只读 query 参数导致 12 并发请求全部收敛到同一默认会话
    # （会话级串行根因之一，见 会话级上下文检查串行阻塞技术备忘录_20260815.md）。
    # body 优先实现真正的请求级会话隔离；query 回退保持 Web 前端兼容。
    body_session_id = (data or {}).get("session_id") or ""
    session_id = body_session_id or request.args.get("session") or _get_current_session_id()
    # [2026-08-15 并发修复] 显式会话不存在时自动创建：
    # SessionManager.add_message 对不存在会话抛 SessionNotFoundError → 500，
    # 外部调用方传入任意 session_id 时无法工作。自动创建即可实现真正会话隔离。
    if body_session_id or request.args.get("session"):
        try:
            if not _session_mgr.get_session(session_id):
                _session_mgr.create_session(
                    session_id=session_id,
                    title=f"会话 {session_id[:24]}",
                )
                logger.info("已自动创建会话: %s", session_id)
        except ValueError as _e:
            # 非法会话 ID（含路径穿越字符）回退默认会话
            logger.warning("会话 ID 非法，回退默认会话: %s", _e)
            session_id = _get_current_session_id()
        except OSError as _e:
            # [2026-08-15 边界修复] Windows 路径超长等 mkdir 抛 OSError → 500，
            # 与非法 ID 同策略回退默认会话（不因外部参数崩掉请求）
            logger.warning("会话 ID 创建失败（OSError），回退默认会话: %s", _e)
            session_id = _get_current_session_id()
    logs.append(f"[SESSION] 会话 ID: {session_id}")
    # 【2026-12-29】续接会话已有内容 ⇒ 旧会话不允许再输入新内容（提示去续会话）
    try:
        from agent.context import rollover as _rollover_input
        _block_msg = _rollover_input.input_block_message(session_id)
    except Exception:  # noqa: BLE001
        _block_msg = ""
    if _block_msg:
        return jsonify({"error": _block_msg, "code": "session_rollover_blocked",
                        "blocked": True, "session_id": session_id}), 409
    # 【2026-11-09】摘要按会话分家后，读侧取「当前会话」（agent/current_session）；
    # 真正在聊的会话必须就是当前会话，否则上下文会读到别的会话的摘要。
    # 指针更新失败不影响对话（fail-soft，最坏退化成"读上一次的当前会话"）。
    try:
        _session_mgr.set_current(session_id)
    except Exception:  # noqa: BLE001 指针失败不得击穿对话主链路
        pass
    # 【2026-11-29】请求级会话上下文：编排链路的 LLM 实例由生命周期管理器按需创建，
    #   拿不到实例属性 ⇒ 用 ContextVar 让监控记录带上 session_id（面板按会话统计才准）。
    try:
        from agent.llm_monitor import set_session_context as _set_sess_ctx2
        _set_sess_ctx2(session_id)
    except Exception:  # noqa: BLE001
        pass
    # 【2026-12-24 QuickNote 126】监控记录要显示本次提问（messages 里最后一条用户消息前
    #   可能拼了易变上下文，直接从 messages 取会取到那堆块）⇒ 请求入口把真实 user_input 带进上下文。
    try:
        from agent.llm_monitor import set_question_context as _set_q_ctx
        _set_q_ctx(user_input)
    except Exception:  # noqa: BLE001
        pass

    # 安全检查（受技能开关控制）
    safety_start = time.time()
    if not getattr(_Yunshu, '_is_skill_enabled', lambda x: True)("safety_guard"):
        safety_result = {"level": "safe", "matches": [], "safe": True}
        logs.append("[SAFETY] 安全守护技能已禁用，跳过检查")
    else:
        safety_result = _safety_guard.check(user_input)
    safety_time = (time.time() - safety_start) * 1000
    logs.append(f"[SAFETY] 安全检查完成 - 耗时: {safety_time:.2f}ms, 级别: {safety_result['level']}")

    if safety_result["level"] == "critical":
        match_lines = chr(10).join(
            f"• {m['description']} [{m['category']}]"
            for m in safety_result["matches"][:5]
        )
        blocked_msg = (
            f"⚠️ 安全警告：检测到危险操作！\n\n{match_lines}"
            f"\n\n此操作已被拦截。如需执行，请确认您了解相关风险。"
        )
        logs.append(f"[BLOCKED] 安全拦截触发")
        
        # 记录 Prometheus 指标
        if PROMETHEUS_AVAILABLE and SECURITY_BLOCKS:
            for match in safety_result["matches"]:
                SECURITY_BLOCKS.labels(
                    rule=match.get('description', 'unknown'),
                    level=match.get('level', 'unknown'),
                    category=match.get('category', 'unknown')
                ).inc()
        
        return jsonify({
            "response": blocked_msg,
            "mode": _Yunshu.get_behavior_mode().value,
            "mode_label": _Yunshu._behavior.profile.label,
            "blocked": True,
            "safety": safety_result,
            "logs": logs,
            "timing": {"total": (time.time() - start_time) * 1000},
        }), 403

    # 【2026-11-20】LLM 禁用时段（计费高峰）：所有 LLM 请求一律拒绝（Owner 口径）。
    # 在进入对话主链路前给出可读回执；SDK 层 agent.llm_idle_gate.guard 仍是最后防线，
    # 这里只是让用户拿到一句人话（而不是"处理出错"）。
    try:
        from agent.llm_idle_gate import blocked_state as _llm_blocked_state
        _idle_gate_state = _llm_blocked_state()
    except Exception:  # noqa: BLE001 闸门自身异常不得击穿对话入口（fail-open）
        _idle_gate_state = None
    if _idle_gate_state:
        logs.append("[IDLE-GATE] 处于 LLM 禁用时段，拒绝请求")
        return jsonify({
            "response": _idle_gate_state["message"],
            "blocked": True,
            "idle_gate": _idle_gate_state,
            "mode": _Yunshu.get_behavior_mode().value,
            "mode_label": _Yunshu._behavior.profile.label,
            "logs": logs,
            "timing": {"total": (time.time() - start_time) * 1000},
        }), 403

    # 记录 LLM 状态便于诊断
    llm_state = _Yunshu.get_config()
    logs.append(f"[LLM] 配置状态 - 已配置: {llm_state['configured']}, 提供商: {llm_state['provider']}, API Key已设置: {llm_state['api_key_set']}")

    # 对话处理
    chat_start = time.time()
    # 【2026-10-02】供下方业务指标埋点区分成功/失败（失败路径在 except 里置 False）
    _chat_ok = True
    # 【2026-12-25 B3】会话活动标记：this_session 收件箱 drainer 只在本会话空闲时投递
    _inbox_activity = False
    try:
        from agent.session_inbox import begin_turn as _inbox_begin
        _inbox_begin(session_id)
        _inbox_activity = True
    except Exception as _ibe:  # noqa: BLE001 标记失败不影响对话
        logger.debug("[CHAT] 会话活动标记失败（不影响对话）: %s", _ibe)
    try:
        logs.append(f"[CHAT] 开始调用 DigitalLife.chat()")
        # 会话元数据显式传入（并发安全），避免全局 _session_id 被并发覆盖
        response = _Yunshu.chat(
            user_input,
            session_id=session_id,
            session_mgr=_session_mgr,
        )
        chat_time = (time.time() - chat_start) * 1000
        logs.append(f"[CHAT] 对话响应生成完成 - 耗时: {chat_time:.2f}ms")
        logs.append(f"[CHAT] 响应长度: {len(response)} 字符")
    except Exception as e:
        import traceback
        chat_time = (time.time() - chat_start) * 1000
        _chat_ok = False
        logger.error(f"Chat error: {e}", exc_info=True)
        response = "（处理出错，详见服务日志）"
        logs.append(f"[ERROR] 对话处理失败 - 耗时: {chat_time:.2f}ms（详见服务日志）")
        # 堆栈只进日志（logger.error 已带 exc_info），不进响应
        logs.append("[STACK TRACE] 详见服务日志")
    finally:
        if _inbox_activity:
            try:
                from agent.session_inbox import end_turn as _inbox_end
                _inbox_end(session_id)
            except Exception:  # noqa: BLE001
                pass

    # 语音合成（如果启用）
    voice_time = 0
    voice_result = None
    if voice_mode:
        voice_start = time.time()
        try:
            logs.append(f"[VOICE] 开始语音合成")
            voice_result = _Yunshu.speak(response)
            voice_time = (time.time() - voice_start) * 1000
            if voice_result.get("ok"):
                logs.append(f"[VOICE] 语音合成成功 - 耗时: {voice_time:.2f}ms")
            else:
                # [B2-a 2026-11-03] 上游错误文本可能夹带凭据（TTS 供应商常在 4xx 里回显 key），
                # 不再写进响应 logs；原文交 logger。
                _voice_err = voice_result.get("error")
                if _voice_err:
                    logger.warning("[CHAT] 语音合成失败: %s", _voice_err)
                logs.append(f"[VOICE] 语音合成失败 - 耗时: {voice_time:.2f}ms（详见服务日志）")
        except Exception as e:
            import traceback
            voice_time = (time.time() - voice_start) * 1000
            logs.append(f"[ERROR] 语音合成异常 - 耗时: {voice_time:.2f}ms（详见服务日志）")
            # 堆栈只进日志（logger.error 已带 exc_info），不进响应
            logs.append("[STACK TRACE] 详见服务日志")

    entry = {
        "user": user_input,
        "Yunshu": response,
        "mode": _Yunshu.get_behavior_mode().value,
        "timestamp": datetime.datetime.now().isoformat(),
    }
    # 保存到会话（附带工具步骤和推理过程，用于页面刷新后恢复显示）
    # TASK-S9-01: 按会话读取本轮状态（修复前读全局实例属性，本轮没写就返回上一轮值）
    _turn_state = _Yunshu.last_turn_state(session_id)
    _session_mgr.add_message(session_id, "user", user_input)
    _session_mgr.add_message(
        session_id, "assistant", response,
        tool_steps=_turn_state["tool_steps"],
        reasoning=_turn_state["reasoning"],
    )
    _app_server._CHAT_HISTORY.append(entry)

    # 自动保存到云枢记忆
    _save_conversation_record(
        user_input=user_input,
        response=response,
        mode=_Yunshu.get_behavior_mode().value,
        health_data=[r.to_dict() for r in _Yunshu.check_health()],
    )

    total_time = (time.time() - start_time) * 1000
    logs.append(f"[END] 请求处理完成 - 总耗时: {total_time:.2f}ms")
    
    # 打印日志摘要到控制台
    # [B2-a 2026-11-03] 不再逐条 print(logs)：logs 的条目含请求内容与上游错误文本
    #   （如语音合成失败原因），CodeQL 判为 py/clear-text-logging-sensitive-data 的 sink
    #   （plugins/chat.py:261）。诊断信息仍在两个不落明文到 stdout 的位置：
    #   ① 响应体的 `logs` 字段（同一批内容原样返回给发起方）；
    #   ② 服务日志 logger（异常已带 exc_info）。
    print("\n" + "="*80)
    print(_console_log_summary(logs))
    print("="*80 + "\n")

    # ── 本次读数（TASK-S11-03 R3：口径统一到「本请求会话 + 真实窗口上限」）──
    # 修复前（本文件 :294-330）三处口径缺陷：
    #   ① `_session_id_ctx = _get_current_session_id()` 取的是**全局当前会话**，
    #      而同一 handler 在 :149 是按**请求**解析 session_id 的
    #      ⇒ A 会话聊天可能报 B 会话的数字（读数串台）；
    #   ② `_token_limit = _cfg.get("memory", "token_limit", default=4096)`：
    #      【2026-10-03 更新】config.yaml 的 memory 段**现在有** token_limit 键了，
    #      但**没有任何运行时读取点**（config.py 不解析 YAML；见 lifecycle_manager.py:283-299），
    #      所以当时的分母恒为硬编码 4096，
    #      与真正用于组装上下文的编排窗口（内置默认 131072）差 32 倍；
    #   ③ 于是 `percentage = 累计/4096` 几轮必然 >100%，
    #      与 metadata.context_notice.pct（÷131072）在同一响应里自相矛盾。
    # 现：会话取**本请求**解析出的 `session_id`；分母取编排窗口的单一事实源
    #     `_Yunshu.context_limit_info()` 并**披露来源**；分母不可得时记 None
    #     （不以 4096 之类硬编码冒充，见 _context_limit_info）。
    _ctx_counter = _get_token_counter()
    _input_tokens = _ctx_counter.count(user_input)
    _output_tokens = _ctx_counter.count(response)

    # ── 单次发送**告警**（2026-10-02）：只告警，**不截断** ──
    # 【为什么不是截断】`memory.per_message_send_limit` 的界面文案写着"超限截断"，
    #   但它全仓**没有任何强制点**。本次把它变成**有意义的告警阈值**（产品决定）：
    #   静默丢弃用户粘进来的原文，比"提示一句"危险得多 —— 用户会以为发出去的就是全文。
    try:
        _send_limit = int(_cfg.get("memory", "per_message_send_limit",
                                   default=PER_MESSAGE_SEND_LIMIT_DEFAULT) or 0)
    except (TypeError, ValueError):
        _send_limit = 0
    _send_exceeded = bool(_send_limit and _input_tokens > _send_limit)
    if _send_exceeded:
        logger.warning(
            "[context] 单条消息超过「单次发送」告警阈值: %d > %d tokens"
            "（仅告警，未截断原文；阈值见 POST /api/context/config）",
            _input_tokens, _send_limit)

    # 会话累计 token（快速估算，仅统计 content 字段）——**本请求会话**，非全局会话。
    # limit=0 = 不截断，取该会话全部消息（含刚写入的本轮）。
    _all_msgs = _session_mgr.get_messages(session_id, limit=0)
    _session_total = sum(
        _ctx_counter.count((m.get("content") or ""))
        for m in _all_msgs
    )
    _limit_info = _context_limit_info(_Yunshu)
    _token_limit = _limit_info["limit_tokens"]
    _token_limit_source = _limit_info["limit_source"]
    if _token_limit is None:
        # 读数缺位必须**可见**：宁可是一个显式的 None + 告警，也不要一个像样的假分母
        logger.warning(
            "[context] 编排窗口上限不可得（_Yunshu.context_limit_info 缺位），"
            "context.token_limit 记 None —— 不以硬编码分母冒充"
        )

    # R5：读回本轮结构化元数据（含 S10-03 的 metadata.context_notice）并转发进
    # HTTP 响应。修复前本文件根本不转发 metadata ⇒ 新口径的告警在 Web 端看不到。
    # 只转发**可 JSON 序列化**的键：元数据由编排层装配，一旦混入不可序列化对象，
    # jsonify 会抛 TypeError 让整个 /api/chat 500 —— 读数通道不得拖垮主链路。
    _response_metadata, _metadata_dropped = _json_safe_metadata(
        _Yunshu.last_response_metadata(session_id))

    # 【2026-10-02 新增】对话业务指标 —— 供 /api/business/prometheus 及依赖它的告警使用。
    #   【为什么必须在这里补】此前唯一会记业务指标的聊天路径是 `agent/server_routes/routes_chat.py`，
    #   而那个模块**从未接线**（见 test_server_routes_registration_inventory 的 KNOWN_UNREGISTERED）⇒
    #   线上聊天**零埋点**，业务指标端点恒为空（实测样本行 0）。本插件是会话域的**活路径**。
    #   【单位】指标名是 yunshu_interaction_duration_seconds ⇒ 传**秒**，故把 ms 除以 1000。
    #   【失败隔离】埋点异常绝不影响对话响应（与本文件既有纪律一致）。
    try:
        from agent.monitoring.business_metrics import record_interaction
        record_interaction(
            "chat",
            str((llm_state or {}).get("provider") or "unknown"),
            _chat_ok,
            chat_time / 1000.0,
        )
    except Exception:  # noqa: BLE001 埋点失败绝不阻断主路径
        pass

    return jsonify({
        "response": response,
        "mode": _Yunshu.get_behavior_mode().value,
        "mode_label": _Yunshu._behavior.profile.label,
        "health": [r.to_dict() for r in _Yunshu.check_health()],
        "llm_state": llm_state,
        "logs": logs,
        "tool_steps": _turn_state["tool_steps"],
        "reasoning": _turn_state["reasoning"],
        "timing": {
            "total": total_time,
            "safety_check": safety_time,
            "chat_processing": chat_time,
            "voice_synthesis": voice_time,
        },
        "voice_result": voice_result,
        # 结构化系统提示（如 context_notice）随响应外发，**不**混进 response 正文
        # （TASK-S10-03 硬要求；TASK-S11-03 R5 接通到 HTTP）
        "metadata": _response_metadata,
        **({"metadata_omitted_keys": _metadata_dropped} if _metadata_dropped else {}),
        "context": {
            # ── 归属：本次读数属于哪个会话（= 本请求解析出的 session_id，可自查）
            "session_id": session_id,
            "session_message_count": len(_all_msgs),
            # ── 分子：来源分别为「本请求输入/输出」与「该会话全部消息的 content 估算」
            "input_tokens": _input_tokens,
            "output_tokens": _output_tokens,
            "session_total_tokens": _session_total,
            "session_total_source": (
                "session_manager:messages.jsonl 全量消息（仅 content 字段估算）"
            ),
            # ── 分母：编排窗口上限（单一事实源）+ 来源披露
            "token_limit": _token_limit,
            "token_limit_source": _token_limit_source,
            # ── percentage 的分母语义（**口径变更**：修复前是硬编码 4096）
            # 这是「会话累计占编排窗口的比例」，**不是**当前窗口占用率。
            "percentage": (round(_session_total / _token_limit * 100, 1)
                           if _token_limit else None),
            "percentage_semantics": "session_cumulative_share_of_window",
            # ── 单次发送告警（阈值 = memory.per_message_send_limit；**只告警不截断**）
            "send_limit": {
                "limit": _send_limit or None,
                "input_tokens": _input_tokens,
                "exceeded": _send_exceeded,
                "semantics": "warn_only",
                "note": "超限仅告警，绝不截断原文",
            },
            "percentage_note": (
                "= 会话累计 token ÷ token_limit（session_total_tokens / token_limit），"
                "**非**当前窗口占用率；窗口占用率见 metadata.context_notice 的 "
                "used_tokens / pct（其分母同为 token_limit，来自对话记忆装配结果）"
            ),
        },
    })


@bp.route("/api/chat/attachments", methods=["POST"])
@_require_token
def api_chat_attachment_upload():
    """聊天附件上传（E3-3）：把文件落到 data/uploads/<会话>/，回可读路径。

    【为什么只回路径、不把内容塞进对话】模型已有 read_file/read_spill 等读取能力，
    附件只需要一个**稳定、可复核的路径**；前端在消息里写一行 manifest（文件名 → 路径），
    模型按需读取。这样上传接口与对话链路解耦，出问题时不至于把聊天一起带下去。

    【安全边界（按顺序）】
      1. 鉴权：与本插件其它写端点同一条 @_require_token；
      2. 文件名：只取 basename + 白名单字符，长度截断 —— 绝不允许 `..` 或路径分隔符进入落盘路径；
      3. 落点：常量目录 + 会话子目录 + 随机前缀，**不接受调用方给路径**；
      4. 写围栏：与 write_file 同一道 fs_fence.check_write（workspace-write 档下越界即拒）；
      5. 体积：边写边计数，超限立即删掉半成品并入审计，不当"悄悄截断"；
      6. 可执行后缀（.exe/.bat/.ps1/.msi…）一律拒收 —— 这个目录是给人看/给模型读的，
         不是投放程序的地方（真正的执行边界在沙箱，但没必要在这里留台阶）。

    Returns:
        200 {ok, path, name, bytes, kind, mime, ocr?}；400/403/413 为结构化错误。
    """
    import os
    import re
    import uuid

    from flask import request as _rq
    from agent.api_envelope import ok as _ok, problem as _problem

    from app_server import _get_current_session_id, logger as _logger

    upload = _rq.files.get("file")
    if upload is None or not (upload.filename or "").strip():
        return _problem(400, detail="缺少文件（form 字段名 file）", type_slug="missing_file")

    raw_name = os.path.basename(str(upload.filename).replace("\\", "/"))
    safe_name = re.sub(r"[^0-9A-Za-z._\u4e00-\u9fff-]", "_", raw_name)[:80].lstrip(".")
    if not safe_name:
        return _problem(400, detail="文件名不可用（清洗后为空）", type_slug="bad_filename")

    ext = os.path.splitext(safe_name)[1].lower()
    if ext in ATTACHMENT_BLOCKED_EXTS:
        return _problem(403, detail=f"该类型不允许上传（{ext}）", type_slug="blocked_extension")

    session_id = str(_rq.form.get("session_id") or "").strip() or str(_get_current_session_id() or "")
    token_dir = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_")[:64] or "_default"
    directory = os.path.join(_attachments_root(), token_dir)
    target = os.path.join(directory, "%s__%s" % (uuid.uuid4().hex[:8], safe_name))

    try:
        from agent.sandbox.fs_fence import check_write as _check_write
        denied = _check_write(target, "write_file")
    except Exception:  # noqa: BLE001 围栏不可用 ⇒ fail-closed（宁可拒收，也不绕过写边界）
        return _problem(403, detail="写围栏不可用，拒收附件", type_slug="fence_unavailable")
    if denied:
        return _problem(403, detail="目标位置不在可写范围内（权限预设）", type_slug="sandbox_denied")

    written = 0
    try:
        os.makedirs(directory, exist_ok=True)
        with open(target, "wb") as fh:
            while True:
                chunk = upload.stream.read(ATTACHMENT_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > ATTACHMENT_MAX_BYTES:
                    fh.close()
                    os.remove(target)
                    _logger.warning("[附件] 超限拒收 size>%d name=%s", ATTACHMENT_MAX_BYTES, safe_name)
                    return _problem(413,
                                    detail="附件超过 %d MB 上限" % (ATTACHMENT_MAX_BYTES // (1024 * 1024)),
                                    type_slug="too_large")
                fh.write(chunk)
    except OSError as exc:
        try:
            if os.path.exists(target):
                os.remove(target)
        except OSError:
            pass
        _logger.warning("[附件] 落盘失败 %s", type(exc).__name__)
        return _problem(500, detail="附件写入失败（详见服务日志）", type_slug="write_failed")

    if written == 0:
        try:
            os.remove(target)
        except OSError:
            pass
        return _problem(400, detail="空文件", type_slug="empty_file")

    import mimetypes
    mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    kind = _attachment_kind(ext, mime)
    try:
        rel_path = os.path.relpath(target, _repo_root()).replace("\\", "/")
    except ValueError:
        # 【跨盘】（Windows 上仓库在 D:、附件根在 C: 之类）relpath 会抛 ValueError；
        # 回**绝对路径**仍是可读路径，别让"换个盘就 500"这种事发生在附件上传上。
        rel_path = target.replace("\\", "/")
    payload = {
        "ok": True,
        "path": rel_path,
        "name": safe_name,
        "bytes": written,
        "kind": kind,
        "mime": mime,
    }
    if kind == "image":
        # 图片对纯文本模型不可见 —— 尽力 OCR 一段文字随上传一起回（不可用就如实说不可用）
        try:
            from agent.context.image_offload import ocr_text as _ocr
            payload["ocr"] = _ocr(target)
        except Exception:  # noqa: BLE001 OCR 是旁路，失败不影响上传结果
            payload["ocr"] = {"available": False, "note": "OCR 不可用"}
    return _ok(payload)


def _repo_root() -> str:
    """仓库根（本文件在 plugins/ 下一层）"""
    import os
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _attachments_root() -> str:
    """附件落盘根：仓库 data/uploads（运行期、不入库）"""
    import os
    return os.path.join(_repo_root(), "data", "uploads")


def _attachment_kind(ext: str, mime: str) -> str:
    """附件类别（前端图标与模型提示共用同一判定，避免各写一套）"""
    if mime.startswith("image/") or ext in _ATTACHMENT_IMAGE_EXTS:
        return "image"
    if ext in (".pdf",) or mime.startswith("text/") or ext in (
            ".md", ".csv", ".json", ".yaml", ".yml", ".log", ".py", ".ts", ".tsx", ".js"):
        return "text"
    return "binary"


#: 单附件上限（20 MiB）：够放常规文档/截图，又不至于把磁盘吃穿
ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024
#: 分块写盘粒度（边写边计数，避免一次性读进内存）
ATTACHMENT_CHUNK_BYTES = 64 * 1024
#: 拒收的可执行后缀（这个目录不是投放程序的地方）
ATTACHMENT_BLOCKED_EXTS = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".psm1", ".scr", ".msi", ".dll", ".com", ".vbs", ".vbe",
    ".jse", ".wsf", ".wsh", ".cpl", ".hta", ".jar", ".lnk",
})
_ATTACHMENT_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})

@bp.route("/api/news", methods=["GET"])
def api_news():
    """新闻直通接口 — 搜索+翻译+格式化，绕过 LLM"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _Yunshu
    import time as _time
    topic = request.args.get("topic", "")
    max_results = min(int(request.args.get("max", 8)), 15)

    try:
        _searcher = _Yunshu._get_web_search()
        if not _searcher:
            return jsonify({"ok": False, "error": "搜索引擎不可用"})

        queries = ["latest world news today", "international breaking news"]
        if topic:
            queries = [f"latest {topic} news", f"{topic} today"]

        all_results = []
        seen = set()
        # 通过 SearchEngine 搜索获取新闻标题和摘要
        for q in queries:
            try:
                res = _searcher.search(q, num_results=max_results, timeout=12)
                if res and isinstance(res, dict) and res.get("ok") and res.get("results"):
                    for item in res["results"]:
                        url = (item.get("url") or "").strip()
                        if url and url not in seen:
                            seen.add(url)
                            all_results.append({
                                "title": (item.get("title") or "").strip(),
                                "url": url,
                                "source": _guess_source(url),
                                "content": (item.get("content") or item.get("snippet", "") or "").strip(),
                            })
            except Exception:
                pass
            if len(all_results) >= max_results:
                break

        if not all_results:
            return jsonify({"ok": True, "result": f"已获取到以下信息：\n  - 当前暂无搜索结果\n  - 时间: {_time.strftime('%Y-%m-%d %H:%M UTC')}", "count": 0})

        # 排序：权威媒体优先
        _PREFERRED = ["bbc.com", "cnn.com", "reuters.com", "apnews.com",
                       "theguardian.com", "nytimes.com", "wsj.com"]
        all_results.sort(key=lambda x: next((i for i, d in enumerate(_PREFERRED) if d in x["url"].lower()), len(_PREFERRED)))
        all_results = all_results[:max_results]

        now = _time.strftime("%Y-%m-%d %H:%M UTC")
        lines = [f"已获取到以下信息：", f"  - 找到 {len(all_results)} 条结果:"]
        for i, item in enumerate(all_results, 1):
            _detail = item.get("content", "")[:600]
            lines.append(f"")
            lines.append(f"...{i}. **{item['title']}**")
            lines.append(f"   - 来源: {item['source']}")
            lines.append(f"   - 时间: {now}")
            lines.append(f"   - 详情: {_detail}")
            lines.append(f"   - 链接: {item['url']}")

        return jsonify({"ok": True, "result": "\n".join(lines), "count": len(all_results)})

    except Exception as e:
        return jsonify({"ok": False, "error": "操作失败（详见服务日志）"})


def _guess_source(url):
    url = url.lower()
    sources = {"bbc.com":"BBC","cnn.com":"CNN","reuters.com":"Reuters","apnews.com":"AP News",
               "theguardian.com":"The Guardian","nytimes.com":"New York Times","wsj.com":"WSJ",
               "bloomberg.com":"Bloomberg","aljazeera.com":"Al Jazeera","npr.org":"NPR",
               "foxnews.com":"Fox News","economist.com":"The Economist","sohu.com":"搜狐",
               "sina.com":"新浪","163.com":"网易","thepaper.cn":"澎湃","xinhuanet.com":"新华网"}
    for k, v in sources.items():
        if k in url: return v
    return "新闻媒体"


# ════════════════════════════════════════════════════════════
#  多会话 API
# ════════════════════════════════════════════════════════════

@bp.route("/api/sessions", methods=["GET"])
def api_sessions_list():
    """获取会话列表"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    sessions = _session_mgr.list_sessions()
    # 【2026-12-29】给会话列表补 rollover 状态（旧会话→续接目标、目标是否已有内容 ⇒ 是否锁定）
    try:
        from agent.context import rollover as _rollover_meta
        for _s in sessions:
            if isinstance(_s, dict):
                _info = _rollover_meta.rollover_info(_s.get("id"), session_mgr=_session_mgr)
                if _info.get("rollover_to"):
                    _s.update(_info)
    except Exception:  # noqa: BLE001 读不到不影响会话列表
        pass
    current_id = _session_mgr.get_current_id()
    return jsonify({
        "sessions": sessions,
        "current_id": current_id,
    })


def _agent_exists(name: str) -> str | None:
    """校验分身存在：存在返回 None，否则返回错误文案（不抛）。

    【为什么提出来】创建会话与"设置会话智能体"两个入口都要校验，各写一份必然漂移。
    分身系统未启用时按"不可用"拒绝 —— 不放行一个注定跑不起来的绑定。
    """
    try:
        from app_server import _Yunshu
    except Exception as _e:  # noqa: BLE001
        return "核心系统不可用（详见服务日志）"
    mgr = getattr(_Yunshu, "_subagent_mgr", None)
    if mgr is None or not callable(getattr(mgr, "get", None)):
        return "分身系统未启用（subagent.enabled=False 或核心系统未初始化）"
    if mgr.get(name) is None:
        # 【P3】容器可能已回收 / 重启丢失：只要有落盘定义就允许绑定，
        #   聊天时会按定义就地恢复（见 SSE 路径）；否则才是真的不存在。
        try:
            from agent.subagent import persistence as _subagent_defs
            if _subagent_defs.load_definition(name) is not None:
                return None
        except Exception as _le:  # noqa: BLE001 读定义失败按不存在处理（不静默放行）
            logger.debug("[workbench] 分身定义读取失败 %s: %s", name, _le)
        return f"分身不存在: {name}"
    return None


@bp.route("/api/sessions", methods=["POST"])
@_require_token
def api_sessions_create():
    """创建新会话：body {title?, project_id?}（project_id 校验存在性）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _projects, logger
    data = request.get_json() or {}
    title = data.get("title", "")
    project_id = data.get("project_id") or None
    if project_id is not None and not _projects.get_project(project_id):
        return jsonify({"error": "项目不存在"}), 404
    agent = (data.get("agent") or "").strip() or None
    if agent is not None:
        _err = _agent_exists(agent)
        if _err:
            return jsonify({"error": _err}), 404
    # 【2026-12-12】会话级主线：新会话可绑定（null/空 = 跟随全局激活指针）
    line = (data.get("line") or "").strip() or None
    if line is not None:
        try:
            from agent.lines import get_line_registry as _get_lines
            _line_profile = _get_lines().load(line)
        except Exception:  # noqa: BLE001 档案读不到按不存在处理
            _line_profile = None
        if _line_profile is None or not getattr(_line_profile, "enabled", False):
            return jsonify({"error": "主线不存在或已停用"}), 404
    session = _session_mgr.create_session(title=title, project_id=project_id,
                                          agent=agent, line=line)
    logger.info("通过 Web 界面创建新会话: %s（项目 %s，智能体 %s）",
                session["id"], project_id or "无", agent or "母体")
    return jsonify(session), 201


@bp.route("/api/sessions/<session_id>", methods=["DELETE"])
@_require_token
def api_sessions_delete(session_id):
    """删除会话"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _session_groups, logger
    import app_server as _app_server  # _CHAT_HISTORY 共享缓存（同一对象）
    if _session_mgr.delete_session(session_id):
        # 清理分组归属（groups.json membership，幂等）
        try:
            _session_groups.remove_member(session_id)
        except Exception as _e:
            logger.warning("清理会话分组归属失败（忽略）: %s", _e)
        # 如果删除的是当前会话，清空历史缓存
        if session_id == _session_mgr.get_current_id():
            _app_server._CHAT_HISTORY.clear()
        return jsonify({"ok": True})
    return jsonify({"error": "会话不存在"}), 404


@bp.route("/api/sessions/<session_id>/rename", methods=["PUT"])
@_require_token
def api_sessions_rename(session_id):
    """重命名会话"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    data = request.get_json() or {}
    title = data.get("title", "")
    if not title:
        return jsonify({"error": "标题不能为空"}), 400
    if _session_mgr.rename_session(session_id, title):
        return jsonify({"ok": True})
    return jsonify({"error": "会话不存在"}), 404


@bp.route("/api/sessions/<session_id>/project", methods=["PUT"])
@_require_token
def api_sessions_set_project(session_id):
    """把会话归入/移出项目：body {project_id: string|null}；null = 未归属项目。

    会话的工作空间解析随之变化：未自绑 workspace_root 时会自动落到项目的工作空间
    （见 SessionManager.get_session_workspace_dir 的优先级）。
    """
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _projects, logger
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    data = request.get_json(silent=True) or {}
    project_id = data.get("project_id") or None
    if project_id is not None and not _projects.get_project(project_id):
        return jsonify({"error": "项目不存在"}), 404
    if not _session_mgr.set_session_project(session_id, project_id):
        return jsonify({"error": "会话不存在"}), 404
    logger.info("会话 %s 归属项目: %s", session_id, project_id or "无")
    return jsonify({"ok": True, "project_id": project_id})


@bp.route("/api/sessions/<session_id>/agent", methods=["PUT"])
@_require_token
def api_sessions_set_agent(session_id):
    """设置/清除会话级智能体：body {agent: string|null}；null/空 = 母体。

    【语义 A】整段会话都由该分身回答：模型与角色按 agent/subagent 的受控模板解析
    （见 _workbench_real_stream），不是"把某一条任务派给它"。
    """
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, logger
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    data = request.get_json(silent=True) or {}
    agent = (data.get("agent") or "").strip() or None
    if agent is not None:
        _err = _agent_exists(agent)
        if _err:
            return jsonify({"error": _err}), 404
    if not _session_mgr.set_session_agent(session_id, agent):
        return jsonify({"error": "会话不存在"}), 404
    logger.info("会话 %s 智能体: %s", session_id, agent or "母体")
    return jsonify({"ok": True, "agent": agent})


@bp.route("/api/sessions/<session_id>/line", methods=["PUT"])
@_require_token
def api_sessions_set_line(session_id):
    """设置/清除会话级主线：body {line: string|null}；null/空 = 跟随全局。

    【为什么只允许空会话改】主线改的是**装配口径**（prompt 片段 / 工具排序与上限 /
    记忆 topics / 窗口默认）：进行中换线会让「它突然不记得」「缓存前缀失效一次」这类
    变化无人解释 ⇒ 本版只在会话还没有消息时允许设置，要换线请新建会话。
    """
    from app_server import _session_mgr, logger
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    line = str((request.get_json(silent=True) or {}).get("line") or "").strip() or None
    if line is not None:
        try:
            from agent.lines import get_line_registry as _get_lines
            _line_profile = _get_lines().load(line)
        except Exception:  # noqa: BLE001 档案读不到按不存在处理
            _line_profile = None
        if _line_profile is None or not getattr(_line_profile, "enabled", False):
            return jsonify({"error": "主线不存在或已停用"}), 404
    try:
        _msgs = _session_mgr.get_messages(session_id, limit=1) or []
    except Exception:  # noqa: BLE001 读不到消息按空会话处理（不因读失败放开限制）
        _msgs = []
    if _msgs:
        return jsonify({"error": "会话已开始，不能改主线；请新建会话后选择",
                        "code": "session_started"}), 409
    if not _session_mgr.set_session_line(session_id, line):
        return jsonify({"error": "会话不存在"}), 404
    logger.info("会话 %s 主线: %s", session_id, line or "跟随全局")
    return jsonify({"ok": True, "line": line})


# ── 会话级模型 / 推理等级（2026-12-15，DSH 同款选择器）────────────────────
_SESSION_REASONING_EFFORTS = ("off", "low", "high", "max")


def _public_llm_instances(raw_config: dict) -> list:
    """给模型选择器用的实例投影（不含任何密钥 / base_url / api_key）。"""
    raw = raw_config or {}
    default_id = str(raw.get("default_llm_instance") or "").strip()
    out = []
    for inst in raw.get("llm_instances") or []:
        if not isinstance(inst, dict):
            continue
        iid = str(inst.get("id") or "").strip()
        if not iid:
            continue
        out.append({
            "id": iid,
            "name": str(inst.get("name") or iid),
            "provider": str(inst.get("provider") or ""),
            "model": str(inst.get("model") or ""),
            "enabled": bool(inst.get("enabled", True)),
            "is_default": iid == default_id,
        })
    return out


def _session_llm_payload(session_id: str) -> dict:
    """会话当前模型/推理选择 + 可选项 + 生效值（唯一读口径，GET/PUT 复用）。"""
    from app_server import _session_mgr, _network_config_mgr
    from agent.llm_default import resolve_default_llm, resolve_instance_llm

    meta = _session_mgr.get_session_metadata(session_id) or {}
    raw = _network_config_mgr.get_raw_config() or {}
    iid = str(meta.get("llm_instance_id") or "").strip() or None
    effort = str(meta.get("reasoning_effort") or "").strip().lower() or None
    default_cfg = resolve_default_llm(raw)
    picked = resolve_instance_llm(iid, raw) if iid else None
    effective = picked or default_cfg
    warning = ""
    if iid and picked is None:
        warning = "会话所选模型实例不可用，已回退默认"
    return {
        "ok": True,
        "session_id": session_id,
        "instance_id": iid,
        "reasoning_effort": effort,
        "effective": effective.to_public_dict(),
        "default_effective": default_cfg.to_public_dict(),
        "default_instance_id": default_cfg.instance_id or None,
        "instances": _public_llm_instances(raw),
        "effort_options": [
            {"id": None, "name": "默认", "hint": "跟随模型默认（当前 DeepSeek 默认 high）"},
            {"id": "low", "name": "低", "hint": "常规/延迟敏感任务"},
            {"id": "high", "name": "高", "hint": "大多数任务的默认平衡档"},
            {"id": "max", "name": "最大", "hint": "最难、质量优先的任务"},
            {"id": "off", "name": "关闭", "hint": "关闭思考模式（更省 token，适合简单任务）"},
        ],
        "warning": warning,
    }


@bp.route("/api/sessions/<session_id>/llm", methods=["GET"])
def api_sessions_get_llm(session_id):
    """读取本会话的模型实例 / 推理等级选择与可选模型列表。"""
    from app_server import _session_mgr
    if not _session_mgr.get_session(session_id):
        return jsonify({"ok": False, "error": "会话不存在"}), 404
    return jsonify(_session_llm_payload(session_id))


@bp.route("/api/sessions/<session_id>/llm", methods=["PUT"])
@_require_token
def api_sessions_set_llm(session_id):
    """设置会话级模型实例 / 推理等级（部分更新；null/空 = 跟随默认）。

    body: {instance_id?: string|null, reasoning_effort?: 'off'|'low'|'high'|'max'|null}
    落 session meta.json（llm_instance_id / reasoning_effort），下一次 /api/chat/stream
    请求现读生效；实例不存在/停用或推理等级非法 → 400/404 如实报错。
    """
    from app_server import _session_mgr, _network_config_mgr, logger
    if not _session_mgr.get_session(session_id):
        return jsonify({"ok": False, "error": "会话不存在"}), 404
    data = request.get_json(silent=True) or {}
    fields = {}
    if "instance_id" in data:
        iid = str(data.get("instance_id") or "").strip() or None
        if iid is not None:
            raw = _network_config_mgr.get_raw_config() or {}
            inst = next((i for i in raw.get("llm_instances") or []
                         if isinstance(i, dict) and str(i.get("id") or "") == iid), None)
            if inst is None:
                return jsonify({"ok": False, "error": "模型实例不存在"}), 404
            if not bool(inst.get("enabled", True)):
                return jsonify({"ok": False, "error": "模型实例已停用"}), 400
        fields["llm_instance_id"] = iid
    if "reasoning_effort" in data:
        effort = str(data.get("reasoning_effort") or "").strip().lower()
        if effort in ("", "default", "none"):
            effort = ""
        if effort and effort not in _SESSION_REASONING_EFFORTS:
            return jsonify({"ok": False,
                            "error": "推理等级只支持 off / low / high / max（或空=默认）"}), 400
        fields["reasoning_effort"] = effort or None
    if fields:
        _session_mgr.update_session_metadata(session_id, **fields)
    logger.info("会话 %s LLM 选择: %s", session_id, fields or "未改动")
    return jsonify(_session_llm_payload(session_id))


@bp.route("/api/sessions/current", methods=["POST"])
@_require_token
def api_sessions_set_current():
    """切换当前会话"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    import app_server as _app_server  # _CHAT_HISTORY 共享缓存（同一对象）
    data = request.get_json() or {}
    session_id = data.get("session_id", "")
    if not session_id:
        return jsonify({"error": "session_id 不能为空"}), 400
    if _session_mgr.set_current(session_id):
        # 切换会话时也更新 _CHAT_HISTORY 缓存
        messages = _session_mgr.get_messages(session_id, limit=50)
        _app_server._CHAT_HISTORY = []
        for i in range(0, len(messages), 2):
            user_msg = messages[i]
            assistant_msg = messages[i + 1] if i + 1 < len(messages) else {}
            if user_msg.get("role") == "user":
                _app_server._CHAT_HISTORY.append({
                    "user": user_msg.get("content", ""),
                    "Yunshu": assistant_msg.get("content", ""),
                    "mode": "normal",
                    "timestamp": user_msg.get("timestamp", ""),
                })
        return jsonify({"ok": True})
    return jsonify({"error": "会话不存在"}), 404


@bp.route("/api/sessions/<session_id>/messages", methods=["GET"])
def api_sessions_messages(session_id):
    """获取会话消息"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    limit = request.args.get("limit", 50, type=int)
    messages = _session_mgr.get_messages(session_id, limit=limit)
    return jsonify(messages)


@bp.route("/api/sessions/<session_id>/messages", methods=["DELETE"])
@_require_token
def api_sessions_messages_clear(session_id):
    """清空单个会话的消息（不删除会话本身；历史缓存由切换/刷新时重建）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    _session_mgr.clear_messages(session_id)
    return jsonify({"ok": True})


# ════════════════════════════════════════════════════════════
#  会话交接文档（救回孤儿路由，2026-10-01）
# ════════════════════════════════════════════════════════════

class _HandoffStateAdapter:
    """把 app_server 的两个模块级全局适配成 generate_handoff 期望的 state 形状。

    【为什么需要这个适配器】generate_handoff(state, ...) 的签名要求
     state.session_mgr 与 state.Yunshu（见 agent/handoff/handoff_generator.py:44-68），
    而它诞生时是从 routes_sessions.register_routes(app, state) 里调用的 —— 那里
    恰好握有 ServerState。迁到插件后没有 ServerState 可用，但 app_server 的两个
    模块级全局（_session_mgr / _Yunshu）正是同一批对象。
    【为什么不在插件顶层 import】循环导入红线（PLAN-1 §4）：本模块在 app_server
    导入中途被加载；故属性在这里**延迟**取（property），请求期 app_server 已完全加载。
    """

    @property
    def session_mgr(self):
        from app_server import _session_mgr
        return _session_mgr

    @property
    def Yunshu(self):
        from app_server import _Yunshu
        return _Yunshu


@bp.route("/api/handoff", methods=["POST"])
@_require_token
def api_handoff():
    """生成会话交接文档 —— LLM 把当前会话压缩成 Markdown，落盘到 OS 临时目录。

    【为什么这条曾经是 404】它原定义在 agent/server_routes/routes_sessions.py:247，
    而该模块**从未在 app_server 接线**（见 tests/unit/test_server_routes_registration_inventory.py
    的 KNOWN_UNREGISTERED：「会话 API 由 plugins/chat.py 提供」）。
    【为什么要救而不是删】generate_handoff 是**完整且有单测**的能力
    （tests/unit/test_handoff_generator.py，含三处脱敏 + llm.chat→llm.summarize→规则提取
    的降级链），而这条路由是它**唯一**的 HTTP 入口 —— 不接线就等于整条能力不可达。
    本插件是会话域的正式归属（/api/sessions/* 全在此），故迁入此处。
    【为什么不能直接接线 routes_sessions】该模块的 9 条会话路径与 plugins/chat.py
    重复，整体接线会造成同名路径重复注册（语义歧义），已被 test_陈旧模块集合未被接线 拦住。

    请求体（均可选）：
        session_id: 目标会话 ID，缺省取当前会话
        intent:     下一 session 用途描述，用于 skill 推荐

    【安全】保留原路由的 @require_token；会话内容会送 LLM，故必须认证。
    """
    from agent.handoff.handoff_generator import generate_handoff
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "请求体必须是 JSON 对象"}), 400
    try:
        result = generate_handoff(
            _HandoffStateAdapter(),
            session_id=data.get("session_id"),
            intent=data.get("intent"),
        )
        return jsonify(result)
    except ValueError as e:
        # 会话不存在 / 无消息 —— 调用方输入问题，非服务故障
        return jsonify({"error": "参数不合法（详见服务日志）"}), 400
    except Exception as e:  # noqa: BLE001 交接生成失败不得把端点打成未处理异常
        return jsonify({"error": "handoff 生成失败（详见服务日志）"}), 500


@bp.route("/api/sessions/from-handoff", methods=["POST"])
@_require_token
def api_sessions_from_handoff():
    """用交接文档开一个新会话（可选的续接入口）

    【为什么需要它】面板在 65% 提示"建议换会话"，但换过去之后新会话对上一段一无所知 ——
    用户只能手动复制交接文档。这里把"生成交接文档 + 建新会话 + 把文档作为首条消息"合成一步：
      · 不传 markdown：现场为 `session_id`（缺省当前会话）生成一份；
      · 传 markdown：直接用调用方已有的正文（避免重复一次 LLM 摘要）。
    新会话的首条消息是 **user 角色**：它必须像"用户的续接指令"一样出现在历史里，
    才能被上下文装配正常带上；system 角色会被装配层当成配置而不是对话。
    """
    from app_server import _session_mgr, logger
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "请求体必须是 JSON 对象"}), 400
    markdown = str(data.get("markdown") or "").strip()
    source_id = str(data.get("session_id") or "").strip() or None
    title = str(data.get("title") or "").strip()
    handoff_path = ""
    if not markdown:
        from agent.handoff.handoff_generator import generate_handoff
        try:
            generated = generate_handoff(
                _HandoffStateAdapter(),
                session_id=source_id,
                intent=str(data.get("intent") or "").strip() or None,
            )
        except ValueError:
            return jsonify({"error": "会话不存在或没有消息，无法生成交接文档"}), 400
        except Exception:  # noqa: BLE001 生成失败不得把端点打成未处理异常
            logger.exception("[handoff] 生成交接文档失败")
            return jsonify({"error": "交接文档生成失败（详见服务日志）"}), 500
        markdown = str((generated or {}).get("markdown") or "").strip()
        handoff_path = str((generated or {}).get("path") or "")
    if not markdown:
        return jsonify({"error": "交接文档为空，未创建会话"}), 400
    if not title:
        src = _session_mgr.get_session(source_id) if source_id else None
        base = (src or {}).get("title") or "上一会话"
        title = "续 · " + str(base)[:40]
    try:
        session = _session_mgr.create_session(title=title)
        _session_mgr.add_message(
            session["id"], "user",
            "【交接文档 · 续接】\n\n以下是上一段会话的交接文档，请据此继续；"
            "需要时可先用工具核实现状再动手。\n\n" + markdown,
        )
    except Exception:  # noqa: BLE001
        logger.exception("[handoff] 创建续接会话失败")
        return jsonify({"error": "创建会话失败（详见服务日志）"}), 500
    logger.info("[handoff] 已用交接文档创建会话 %s（%d 字符）",
                session["id"], len(markdown))
    return jsonify({"ok": True, "session": session, "seeded_chars": len(markdown),
                    "handoff_path": handoff_path}), 201


# ════════════════════════════════════════════════════════════
#  会话工作空间（任务工作目录）API
#  默认：data/sessions/{id}/workspace；可绑定自定义本地目录（仿 DSH 添加工作区）
# ════════════════════════════════════════════════════════════

@bp.route("/api/sessions/<session_id>/workspace")
def api_sessions_workspace(session_id):
    """列出会话工作空间文件树（会话不存在 404）

    默认工作空间目录缺失时惰性补齐；绑定目录缺失时如实返回 exists=False
    （前端提示修复/恢复默认）。
    """
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    meta = _session_mgr.get_session_metadata(session_id) or {}
    if not meta.get("workspace_root"):
        # 默认工作空间惰性补齐：历史会话升级前无 workspace 目录，首次查看即创建
        try:
            _session_mgr.ensure_workspace_path(session_id)
        except Exception as _e:
            return jsonify({"error": "工作空间初始化失败（详见服务日志）"}), 500
    result = _session_mgr.list_session_workspace(session_id)
    result["session_id"] = session_id
    return jsonify(result)


@bp.route("/api/sessions/<session_id>/workspace-root", methods=["PUT"])
@_require_token
def api_sessions_workspace_bind(session_id):
    """绑定/切换会话工作空间到本地绝对路径（仿 DSH 添加工作区）

    body: {"path": "C:\\...", "create": bool}
    path 为空 = 恢复默认工作空间。绑定成功自动登记到「已添加的工作区」。
    """
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _workspace_registry, logger as _log
    data = request.get_json(silent=True) or {}
    path = data.get("path", "")
    create = bool(data.get("create"))
    ok, payload = _session_mgr.bind_workspace_root(session_id, path, create=create)
    if not ok:
        return jsonify({"error": payload}), 400
    root = payload["root"]
    if "changed" not in payload:
        # 绑定了自定义目录 → 登记记忆，方便其它会话快速选择
        try:
            _workspace_registry.add_workspace(root)
        except Exception as _e:
            _log.warning("登记工作区记忆失败（忽略）: %s", _e)
    return jsonify({"ok": True, **payload})


@bp.route("/api/sessions/<session_id>/workspace-root", methods=["DELETE"])
@_require_token
def api_sessions_workspace_unbind(session_id):
    """恢复会话默认工作空间（移除自定义绑定）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr
    ok, payload = _session_mgr.clear_workspace_root(session_id)
    if not ok:
        return jsonify({"error": payload}), 404
    return jsonify({"ok": True, **payload})


@bp.route("/api/sessions/<session_id>/workspace/reveal", methods=["POST"])
@_require_token
def api_sessions_workspace_reveal(session_id):
    """在系统文件管理器中打开该会话的工作空间目录（本机桌面应用场景）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, logger as _log
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    meta = _session_mgr.get_session_metadata(session_id) or {}
    if meta.get("workspace_root"):
        # 绑定目录缺失时如实报错，不静默重建用户目录
        root = _session_mgr.workspace_path(session_id)
        if root is None:
            return jsonify({"error": "绑定的工作区目录不存在，请先修正路径或恢复默认"}), 400
    else:
        try:
            root = _session_mgr.ensure_workspace_path(session_id)
        except Exception as _e:
            return jsonify({"error": "工作空间初始化失败（详见服务日志）"}), 500
    import subprocess
    import sys as _sys
    try:
        if _sys.platform.startswith("win"):
            os.startfile(str(root))  # type: ignore[attr-defined]  # Windows only
        elif _sys.platform == "darwin":
            subprocess.Popen(["open", str(root)])
        else:
            subprocess.Popen(["xdg-open", str(root)])
        _log.info("[workspace] 已在文件管理器打开会话工作空间: %s", root)
        return jsonify({"ok": True, "root": str(root)})
    except Exception as _e:
        return jsonify({"ok": False, "error": "读取工作空间失败（详见服务日志）", "root": str(root)}), 500


# ════════════════════════════════════════════════════════════
#  「已添加的工作区」记忆 API（跨会话复用；workspaces.json）
# ════════════════════════════════════════════════════════════

def _resolve_workspace_dir(path: str, create: bool) -> tuple:
    """校验并归一化一个"工作空间目录"入参，返回 (resolved | None, error | None)。

    【单一口径】/api/workspaces 与 /api/projects 共用本函数 —— "绝对路径 / 目录不存在
    时是否自动创建 / 必须是文件夹"这套判定各写一份，迟早会漂移（本仓反复记录过这类
    两份口径的缺陷）。
    """
    import os as _os
    path = (path or "").strip().strip('"').strip("'")
    if not path:
        return None, "路径不能为空"
    if not _os.path.isabs(path):
        return None, "请输入本地绝对路径（例如 C:\\Users\\you\\myproject）"
    resolved = _os.path.normpath(path)
    if not _os.path.exists(resolved):
        if not create:
            return None, f"目录不存在：{resolved}（勾选“自动创建”可新建）"
        try:
            _os.makedirs(resolved, exist_ok=True)
        except OSError as _e:
            return None, "创建目录失败（详见服务日志）"
    if not _os.path.isdir(resolved):
        return None, f"路径不是文件夹：{resolved}"
    return resolved, None


@bp.route("/api/workspaces")
def api_workspaces_list():
    """列出已添加的工作区（路径/名称/添加时间）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _workspace_registry
    return jsonify({"workspaces": _workspace_registry.list_workspaces()})


@bp.route("/api/workspaces", methods=["POST"])
@_require_token
def api_workspaces_add():
    """登记一个工作区目录：body {path, create?}；路径须为本地绝对路径"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _workspace_registry
    data = request.get_json(silent=True) or {}
    resolved, err = _resolve_workspace_dir(data.get("path") or "", bool(data.get("create")))
    if err:
        return jsonify({"error": err}), 400
    entry = _workspace_registry.add_workspace(resolved)
    if entry is None:
        return jsonify({"error": "登记失败"}), 400
    return jsonify(entry), 201


@bp.route("/api/workspaces", methods=["DELETE"])
@_require_token
def api_workspaces_remove():
    """从记忆列表移除一个工作区（不影响目录本身）：body {path}"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _workspace_registry
    data = request.get_json(silent=True) or {}
    path = data.get("path") or ""
    removed = _workspace_registry.remove_workspace(path)
    return jsonify({"ok": removed})


# ════════════════════════════════════════════════════════════
#  项目 API（会话按项目归类；项目自带工作空间根目录；projects.json）
# ════════════════════════════════════════════════════════════

@bp.route("/api/projects")
def api_projects_list():
    """列出全部项目（id / name / workspace_root / created_at / updated_at）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _projects
    return jsonify({"projects": _projects.list_projects()})


@bp.route("/api/projects", methods=["POST"])
@_require_token
def api_projects_create():
    """新建项目：body {name, path|workspace_root, create?}

    工作空间目录的校验/自动创建与 /api/workspaces 同一套判定（_resolve_workspace_dir）；
    成功后同时登记到「已添加的工作区」记忆，方便其它会话快速选择。
    """
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _projects, _workspace_registry, logger
    data = request.get_json(silent=True) or {}
    resolved, err = _resolve_workspace_dir(
        data.get("path") or data.get("workspace_root") or "", bool(data.get("create"))
    )
    if err:
        return jsonify({"error": err}), 400
    project = _projects.create_project(name=data.get("name", ""), workspace_root=resolved)
    try:
        _workspace_registry.add_workspace(resolved)
    except Exception as _e:  # noqa: BLE001  记忆登记失败不影响项目本身
        logger.warning("登记工作区记忆失败（忽略）: %s", _e)
    logger.info("创建项目: %s — %s（工作空间 %s）", project["id"], project["name"], resolved)
    return jsonify(project), 201


@bp.route("/api/projects/<project_id>", methods=["PUT"])
@_require_token
def api_projects_update(project_id):
    """改名 / 改工作空间：body {name?, path|workspace_root?, create?}（只改传了的字段）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _projects, _workspace_registry, logger
    data = request.get_json(silent=True) or {}
    if not _projects.get_project(project_id):
        return jsonify({"error": "项目不存在"}), 404
    fields: dict = {}
    if "name" in data:
        fields["name"] = data.get("name", "")
    raw_path = data.get("path") if "path" in data else data.get("workspace_root")
    if raw_path is not None:
        resolved, err = _resolve_workspace_dir(raw_path, bool(data.get("create")))
        if err:
            return jsonify({"error": err}), 400
        fields["workspace_root"] = resolved
    project = _projects.update_project(project_id, **fields)
    if project is None:
        return jsonify({"error": "项目不存在"}), 404
    if "workspace_root" in fields:
        try:
            _workspace_registry.add_workspace(fields["workspace_root"])
        except Exception as _e:  # noqa: BLE001
            logger.warning("登记工作区记忆失败（忽略）: %s", _e)
    return jsonify(project)


@bp.route("/api/projects/<project_id>", methods=["DELETE"])
@_require_token
def api_projects_delete(project_id):
    """删除项目；项目内分组随项目删除、会话解除项目归属（会话本体都不删）。

    【级联口径】分组只在项目内有意义 ⇒ 随项目删除；会话只失去项目归属（消息与本
    体保留），未自绑 workspace_root 的会话其工作空间解析随之回落到默认目录。
    """
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _projects, _session_mgr, _session_groups, logger
    if not _projects.get_project(project_id):
        return jsonify({"error": "项目不存在"}), 404
    # 1) 会话解除项目归属（会话本体与消息都不删）
    detached = 0
    try:
        for s in _session_mgr.list_sessions(limit=100000):
            if s.get("project_id") == project_id and _session_mgr.set_session_project(s["id"], None):
                detached += 1
    except Exception as _e:  # noqa: BLE001  解绑失败不阻断项目删除
        logger.warning("解除会话项目归属失败（忽略）: %s", _e)
    # 2) 项目内分组随项目删除
    removed_groups = 0
    try:
        removed_groups = _session_groups.delete_groups_for_project(project_id)
    except Exception as _e:  # noqa: BLE001  分组清理失败不阻断项目删除
        logger.warning("清理项目内分组失败（忽略）: %s", _e)
    _projects.delete_project(project_id)
    logger.info("删除项目: %s（解除会话 %d 个，随之删除分组 %d 个）", project_id, detached, removed_groups)
    return jsonify({"ok": True, "detached_sessions": detached, "removed_groups": removed_groups})


# ════════════════════════════════════════════════════════════
#  会话分组 API（按项目/用途归类会话；存储 groups.json）
# ════════════════════════════════════════════════════════════

@bp.route("/api/session-groups")
def api_session_groups_list():
    """列出分组及 会话→分组 归属表；?project_id= 只返回该项目下的分组"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_groups
    project_id = request.args.get("project_id") or None
    return jsonify(_session_groups.list_groups(project_id=project_id))


@bp.route("/api/session-groups", methods=["POST"])
@_require_token
def api_session_groups_create():
    """新建分组：body {name?, project_id?}（分组归属项目；name 缺省「新分组」）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_groups, _projects, logger
    data = request.get_json(silent=True) or {}
    project_id = data.get("project_id") or None
    if project_id is not None and not _projects.get_project(project_id):
        return jsonify({"error": "项目不存在"}), 404
    group = _session_groups.create_group(name=data.get("name", ""), project_id=project_id)
    logger.info("创建会话分组: %s — %s（项目 %s）", group["id"], group["name"], project_id or "无")
    return jsonify(group), 201


@bp.route("/api/session-groups/<group_id>", methods=["PUT"])
@_require_token
def api_session_groups_rename(group_id):
    """重命名分组"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_groups
    data = request.get_json(silent=True) or {}
    title = data.get("name", "")
    if not title:
        return jsonify({"error": "分组名不能为空"}), 400
    if _session_groups.rename_group(group_id, title):
        return jsonify({"ok": True})
    return jsonify({"error": "分组不存在"}), 404


@bp.route("/api/session-groups/<group_id>", methods=["DELETE"])
@_require_token
def api_session_groups_delete(group_id):
    """删除分组（组内会话自动变为未分组，不删除会话）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_groups
    if _session_groups.delete_group(group_id):
        return jsonify({"ok": True})
    return jsonify({"error": "分组不存在"}), 404


@bp.route("/api/sessions/<session_id>/group", methods=["PUT"])
@_require_token
def api_sessions_set_group(session_id):
    """把会话移入/移出分组：body {group_id: string|null}；null = 未分组"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _session_groups
    if not _session_mgr.get_session(session_id):
        return jsonify({"error": "会话不存在"}), 404
    data = request.get_json(silent=True) or {}
    group_id = data.get("group_id") or None
    if group_id is not None and not _session_groups.get_group(group_id):
        return jsonify({"error": "分组不存在"}), 404
    _session_groups.assign(session_id, group_id)
    return jsonify({"ok": True})


@bp.route("/api/history")
@_log_request(show_response=False)
def api_history():
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _get_current_session_id
    session_id = request.args.get("session") or _get_current_session_id()
    messages = _session_mgr.get_messages(session_id, limit=50)
    result = []
    for i in range(0, len(messages), 2):
        user_msg = messages[i]
        assistant_msg = messages[i + 1] if i + 1 < len(messages) else {}
        if user_msg.get("role") == "user":
            result.append({
                "user": user_msg.get("content", ""),
                "Yunshu": assistant_msg.get("content", ""),
                "mode": "normal",
                "timestamp": user_msg.get("timestamp", ""),
                "_real_index": i // 2,
            })
    return jsonify(result)


@bp.route("/api/clear", methods=["POST"])
@_require_token
@_log_request()
def api_clear():
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _get_current_session_id
    import app_server as _app_server  # _CHAT_HISTORY 共享缓存（同一对象）
    session_id = request.args.get("session") or _get_current_session_id()
    _session_mgr.clear_messages(session_id)
    _app_server._CHAT_HISTORY.clear()
    return jsonify({"ok": True})


# ── 历史记录 API（只剩单条删除；全文搜索端点 /api/history/search 于 2026-10-20 删除）──
@bp.route("/api/history/<int:index>", methods=["DELETE"])
@_require_token
@_log_request()
def api_history_delete(index):
    """删除指定索引的历史记录（同时删除用户消息和助手回复）"""
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import _session_mgr, _get_current_session_id
    import app_server as _app_server  # _CHAT_HISTORY 共享缓存（同一对象）
    session_id = request.args.get("session") or _get_current_session_id()
    messages = _session_mgr.get_messages(session_id, limit=1000)
    # index 是消息对索引（一条记录 = 用户消息 + 助手回复）
    msg_idx = index * 2
    if msg_idx >= len(messages):
        return jsonify({"ok": False, "error": "索引超出范围"}), 404
    # 先删助手回复（索引靠后），再删用户消息
    if msg_idx + 1 < len(messages):
        messages.pop(msg_idx + 1)
    messages.pop(msg_idx)
    # 通过 SessionManager 的清空 + 逐条添加（线程安全）
    _session_mgr.clear_messages(session_id)
    for msg in messages:
        _session_mgr.add_message(
            session_id,
            msg.get("role", "user"),
            msg.get("content", ""),
            tool_calls=msg.get("tool_calls"),
        )
    # 同步更新 _CHAT_HISTORY 缓存
    if session_id == _session_mgr.get_current_id():
        new_messages = _session_mgr.get_messages(session_id, limit=50)
        _app_server._CHAT_HISTORY = []
        for i in range(0, len(new_messages), 2):
            user_msg = new_messages[i]
            assistant_msg = new_messages[i + 1] if i + 1 < len(new_messages) else {}
            if user_msg.get("role") == "user":
                _app_server._CHAT_HISTORY.append({
                    "user": user_msg.get("content", ""),
                    "Yunshu": assistant_msg.get("content", ""),
                    "mode": "normal",
                    "timestamp": user_msg.get("timestamp", ""),
                })
    return jsonify({"ok": True})


# ════════════════════════════════════════════════════════════════════════════
# [workbench] 云枢工作台 SSE 流式接口示例
# ----------------------------------------------------------------------------
# 路径: POST /api/chat/stream
# 事件契约（与前端 yunshu-ui/src/workbench/lib/sse.ts 保持一致）:
#   data: {"type":"thinking","id":"intent","title":"...","detail":"...","status":"running"}
#   data: {"type":"chunk","text":"...","seq":N}     # seq=分片序号，供前端乱序检测
#   data: {"type":"done"}
# 说明: 演示 SSE 协议本身（Content-Type / 事件节奏 / 客户端断开）。
#       接入真实 LLM 时仅需把 _workbench_demo_stream 替换为真实生成器，
#       事件结构保持不变（契约即【不易】约束）。
# ════════════════════════════════════════════════════════════════════════════

#: 步骤明细长度上限 / 步骤条数上限：推理文本可能很长，落盘需有界
_STEP_DETAIL_LIMIT = 4000
_STEP_MAX = 40


def merge_thinking_step(steps, evt):
    """把一条 SSE thinking 事件合并进「步骤列表」（与前端 mergeStepDetail 同规则）

    规则（前端 `useLayoutStore.mergeStepDetail` 的服务端镜像，两端口径必须一致）：
      - 同一 id 的事件合并为一条：阶段事件是 `running`（带 detail）→ `done`（不带 detail）；
      - **不带 detail 的后续事件不清空已累积内容** —— 这是"思考/工具先出现、
        回复完成后凭空消失"的根因，落盘口径同样不能踩；
      - 两次 `running` 视为流式增量，detail 拼接；
      - `running → done`（如工具调用 参数 → 结果）用新 detail 覆盖。

    Args:
        steps: 就地修改的步骤列表（[{id,title,detail,status,at}]）
        evt: SSE 事件字典（type=thinking）
    """
    sid = str(evt.get("id") or "")
    if not sid:
        return
    detail = evt.get("detail")
    detail = detail if isinstance(detail, str) else ""
    status = str(evt.get("status") or "")
    title = str(evt.get("title") or sid)

    existing = next((s for s in steps if s.get("id") == sid), None)
    if existing is None:
        steps.append({
            "id": sid,
            "title": title,
            "detail": detail[:_STEP_DETAIL_LIMIT],
            "status": status or "done",
            "at": time.time(),
        })
        return

    if detail:
        if str(existing.get("status") or "") == "running" and status == "running":
            existing["detail"] = (
                (existing.get("detail") or "") + detail
            )[:_STEP_DETAIL_LIMIT]
        else:
            existing["detail"] = detail[:_STEP_DETAIL_LIMIT]
    existing["status"] = status or existing.get("status") or "done"
    existing["title"] = title
    existing["at"] = time.time()


def finalized_steps(steps):
    """落盘前收尾：丢弃空步骤、只保留最近 _STEP_MAX 条（超长会话不无限增长）"""
    kept = [s for s in (steps or []) if s.get("id")]
    return kept[-_STEP_MAX:]


def key_usable(k) -> bool:
    """LLM key 是否"看起来可用"（工作台据此决定真实流式 vs 演示模式）

    【单一来源】实现位于 `agent/llm_key.py`（下层模块，可被 agent 侧诊断端点与
    plugins 侧对话流共用）。此处保留同名转发，避免历史调用点/测试漂移。
    """
    from agent.llm_key import key_usable as _key_usable

    return _key_usable(k)


#: 本会话历史的**软上限**（条数）。真正的裁剪按 token 预算做，这个数字只为防内存失控。
_HISTORY_SOFT_CAP = 400

#: 窗口**不可得**时的历史条数上限 = 改造前的原行为（`hist[-8:]`）。
#: 【为什么必须有】预算需要窗口；窗口拿不到时若"原样返回全部"，prompt 会从 8 条涨到最多 400 条 ——
#: 那不是"保持原行为"，而是**静默放大**（成本与超窗风险都上去）。见审计 P2-2。
_FALLBACK_HISTORY_MESSAGES = 8


def _app_server_or_none():
    """取**已加载**的 app_server 模块；没加载就返回 None

    【不易·为什么用 sys.modules 而不是 `import app_server`】后者会执行整套 app_server 装配
    （注册全部内建工具、拉起单例等）。生产里它**早已加载**，读个数是免费的；而在测试进程里
    那是一次真实副作用（本仓已为"import app_server 污染进程级工具注册表"写过专门夹具）。
    这里只是"顺便读个配置/窗口"，不该为此触发重量级导入。
    """
    import sys
    return sys.modules.get("app_server")


def _get_counter_or_none():
    """取 token 计数器；取不到返回 None（**不拿字符数换算冒充 token**）"""
    try:
        mod = _app_server_or_none()
        return mod._get_token_counter() if mod is not None else None
    except Exception:  # noqa: BLE001 计数不可用 ⇒ 调用方保持原行为
        return None


def _select_within_budget(messages, budget, counter, *, min_messages: int = 2):
    """按 **token 预算**从后往前保留消息（替代写死的"最近 8 条"）

    【为什么这样选】对话的"当前话题"永远在尾部：从最新往前累计，直到预算用尽。
    至少保留 ``min_messages`` 条 —— 否则连"接上上一句话"都做不到，预算再紧也不该退化到 1 条。

    Args:
        messages: 完整消息列表（末条是本轮用户输入）。
        budget: 历史预算（<= 0 或计数不可用 ⇒ **原样返回**，保持调用方原行为）。
        counter: token 计数器（需有 ``count(text) -> int``）。
        min_messages: 无论如何保留的条数。

    Returns:
        ``(kept, dropped_count, used_tokens_or_None)``。计数不可用时 used 为 None（"未测"）。
    """
    if not messages or budget <= 0 or counter is None:
        return list(messages), 0, None
    kept: list = []
    used = 0
    for msg in reversed(messages):
        try:
            cost = int(counter.count(str(msg.get("content") or "")))
        except Exception:  # noqa: BLE001 单条计数失败按 0 处理，不影响整体
            cost = 0
        if kept and len(kept) >= min_messages and used + cost > budget:
            break
        kept.append(msg)
        used += cost
    kept.reverse()
    return kept, len(messages) - len(kept), used


def _cfg_get(section, key, default=None):
    """读 app_server 的运行时配置（取不到就返回 default，绝不抛）"""
    try:
        mod = _app_server_or_none()
        if mod is None:
            return default
        return mod._cfg.get(section, key, default=default)
    except Exception:  # noqa: BLE001 配置读取失败不得打断对话
        return default


def _resolve_context_window() -> int:
    """真实编排窗口（``_memory_token_limit``）；不可得返回 0（调用方保持原行为）

    【不易】不可得时返回 0 而不是 4096/131072 之类的"看起来合理"的值 ——
    调用方据此**不做预算裁剪**（保持原行为），而不是拿着假窗口去砍用户的历史。
    """
    try:
        mod = _app_server_or_none()
        yunshu = getattr(mod, "_Yunshu", None) if mod is not None else None
        getter = getattr(yunshu, "context_limit_info", None)
        if callable(getter):
            info = getter() or {}
            limit = info.get("limit_tokens")
            if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
                return int(limit)
        raw = getattr(yunshu, "_memory_token_limit", 0)
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            return int(raw)
    except Exception:  # noqa: BLE001
        pass
    return 0


def _resolve_stream_max_tokens(model: str) -> int:
    """工作台流式路径的单次回复上限：与编排层**同一份口径**

    【为什么优先问编排器】``Orchestrator._resolve_max_output_tokens`` 是这条口径的既有实现，
    直接复用就不会出现"两个入口两个上限"（2026-10-02 实测工作台写死 2048 就是这么来的）。
    编排器不可用（桩/未初始化）时按同一规则自己算一遍 —— 规则本体在 agent/chat_limits.py。
    """
    from agent.chat_limits import resolve_max_output_tokens

    configured = _cfg_get("memory", "per_message_recv_limit", 0)
    try:
        mod = _app_server_or_none()
        resolver = getattr(getattr(mod, "_Yunshu", None), "_resolve_max_output_tokens", None)
        if callable(resolver):
            return int(resolver(model))
    except Exception:  # noqa: BLE001 拿不到编排器 ⇒ 用共享规则兜底
        pass
    return resolve_max_output_tokens(configured, model)


#: 支持的对话模式（与前端 useChatPrefsStore.CHAT_MODES 同名契约）
#:   plain     轻量：只用本会话历史（默认；1 次模型调用、真流式）
#:   retrieval 检索：轻量之上注入检索到的记忆/知识片段（仍是真流式）
#:   full      完整：委托编排器全链路（意图分层 + 检索 + 规划 + 工具）——**非流式**、可能多轮调用
#:   full_stream 完整·流式（2026-10-03 新增）：跑编排器的「回答前」能力（语义层技能命中 + 检索装配），
#:              回答仍由**工作台自己的流式工具循环**产出 ⇒ 保住首字延迟。**不**跑意图拒识/规划
#:              （那需要整套意图路由），也**不**委托非流式链路 —— 这一点在事件里如实声明。
#:   口径依据（实测，2026-10-03）：同一长答问题上 full 首字=完成=8.80s（全程无输出），
#:   而 plain 首字 2.61s / retrieval 2.94s ⇒ 差距全在"要等编排器整段跑完"。
#:   auto      自动（2026-10-20 新增）：按**输入本身**选档 —— 能本地直答就直答；
#:             任务型/长输入升到 full_stream；其余落 plain。**永不**选 full（最贵且非流式）。
CHAT_STREAM_MODES = ("plain", "retrieval", "full", "full_stream", "auto")

#: 档位中文名（事件文案用；与前端 CHAT_MODES 的 label 对齐）
_MODE_LABELS = {"plain": "轻量", "retrieval": "检索",
                "full": "完整", "full_stream": "完整·流式"}


#: 轻量档工具减法开关（**默认关** = 各档共用同一份 tools 段，换档不再重算前缀）
#: 置 1/true/yes/on ⇒ 恢复 2026-10-20 的 plain 减法（本线 boost 子集）。
_WORKBENCH_PLAIN_SUBSET_ENV = "CP_WORKBENCH_PLAIN_TOOL_SUBSET"
_TRUTHY_ENV_VALUES = ("1", "true", "yes", "on")


def _plain_subset_enabled() -> bool:
    """是否启用「轻量档工具减法」（默认否）。

    【为什么默认关】2026-11-08 实测：plain(17 个工具) → 检索(26 个) 那一次前缀命中
    只有 12.8%（miss≈6,946 = 整段 tools 段作废）；统一工具段的代价是 plain 每轮多带
    9 个工具（≈3.5k token，按命中价 10% 计）。自动档按问句长短来回切档 ⇒ 每次切都
    付一次 tools 段全价，不划算。
    """
    raw = os.environ.get(_WORKBENCH_PLAIN_SUBSET_ENV)
    if raw is None:
        return False
    return str(raw).strip().lower() in _TRUTHY_ENV_VALUES


def _plain_tool_subset(whitelist, boost):
    """轻量档工具减法：取「本线全量 ∩ 本线 boost（核心链路）」。

    【为什么取交集而不是另写白名单】boost 是主线档案自己的声明（改 YAML 即生效），
    另写一份名单会与档案漂移 —— 本仓已有"两份规则对齐而非共用"的前科。

    【空交集必须回退原样】若档案的 boost 全被 mute/平面 floors 剔掉，交集为空：
    此时保持原白名单。轻量档的定位是"少发一点"，不是"一个工具都不给"。
    """
    if not whitelist:
        return list(whitelist or [])
    allowed = set(boost or [])
    subset = [t for t in whitelist if t in allowed]
    return subset or list(whitelist)

#: 「自动」档的任务型线索：命中即升到 full_stream。
#: 刻意**窄**——宁可把复杂问题误判成轻量（用户还能手动切档），也不要让"自动"随手把成本抬上去。
_AUTO_TASK_RE = re.compile(
    r"(帮我|帮忙|请帮|分析|排查|诊断|重构|实现|写一个|写个|生成|修复|优化|设计|对比|"
    r"总结|提取|整理|迁移|部署|跑一遍|测试一下|评审)")


def _auto_route(question: str):
    """「自动」档选路：返回 (实际档位, 人读原因)。

    纯函数（零 IO / 零模型调用），规则刻意保守：
      - 含代码块或多行 ⇒ full_stream（多半是"看这段代码"类任务）；
      - 长输入（≥40 字）⇒ full_stream（短问答不需要语义层+检索）；
      - 命中任务型动词 ⇒ full_stream；
      - 其余（含问候/道谢/时间/日期）⇒ plain（随后由 fast_reply 本地直答）。
    `full` 永不自动选中：它非流式且最贵，必须由用户显式选择。
    """
    text = (question or "").strip()
    if not text:
        return "plain", "空输入"
    if "```" in text or text.count("\n") >= 3:
        return "full_stream", "含代码块或多行"
    if len(text) >= 40:
        return "full_stream", "长输入（≥40 字）"
    if _AUTO_TASK_RE.search(text):
        return "full_stream", "命中任务型动词"
    return "plain", "短问答"


#: 工具结果的"成功"判据（与 tool_gate / usage_log 同口径：显式 ok=False 或带 error_code 才算失败）
def _tool_result_ok(result_text: object) -> tuple:
    """把工具结果（JSON 字符串 / 任意对象）判成 (ok, error_code)。

    工具层返回的形状不统一（dict / JSON 字符串 / 纯文本），这里只在**能确定**时判失败：
    显式 `ok is False` 或带 `error_code`；其余一律按成功（不臆造失败）。
    """
    if not isinstance(result_text, str):
        return True, ""
    head = result_text.lstrip()[:1]
    if head != "{":
        return True, ""
    try:
        parsed = json.loads(result_text)
    except Exception:  # noqa: BLE001 不是合法 JSON ⇒ 当作普通文本结果
        return True, ""
    if not isinstance(parsed, dict):
        return True, ""
    ok = parsed.get("ok") is not False
    code = str(parsed.get("error_code") or parsed.get("error") or "")
    return ok, code[:120]


def _record_tool_usage(tool_name: str, result_text: object, latency_ms: float,
                       source: str = "workbench_chat", *, ok: object = None,
                       error_code: str = "") -> None:
    """把一次工具调用记进**统一使用台账**（stage=tool）—— 工具页「近 7 日调用」的唯一数据源。

    【为什么必须在这里记（2026-11-08，P1 `tool-usage-ledger-empty`）】
    台账的唯一写入点原本是 `ToolCalling._execute_safe`，但**本部署的对话链路不走它**：
    工作台 SSE 直接用 `agent.tools.call` 执行工具（见本文件工具循环）⇒ 台账自 2026-10-29
    上线以来 **stage=tool 一条都没有**，工具页那一列永远是 `-`，C-9 这类"看用量"的判据全部失效。
    故在真实执行点补一条；与 approval 的呈现面标记同一处收口。

    best-effort：观测失败绝不影响对话（异常全吞）。
    """
    try:
        from agent.skills_mgmt import usage_log
        # 【为什么允许调用方直接给 ok】工具**抛异常**时结果是
        # `"工具执行失败: …"` 这类纯文本，按"非 JSON ⇒ 成功"推导就会把崩溃记成成功。
        # 调用方知道真实终态时要能覆盖（见工具循环的 except 分支）。
        derived_ok, derived_code = _tool_result_ok(result_text)
        success = derived_ok if ok is None else bool(ok)
        code = str(error_code or (derived_code if ok is None else ""))[:120]
        usage_log.record_tool(str(tool_name or ""), success=success,
                              latency_ms=float(latency_ms or 0.0),
                              error_code=code, source=source)
        # 报警器埋点（2026-11-11）：`yunshu_tool_call_total{success}` —— alerts.yml 的
        # YunshuToolFailureRate 规则靠这一族算失败率。写在**同一个真实执行点**（台账旁边），
        # 而不是另起一处，避免"台账记了、指标没记"两套数字。
        from agent.monitoring import alarm_metrics as _alarm_metrics
        _alarm_metrics.record_tool_call(str(tool_name or ""), success,
                                        duration=float(latency_ms or 0.0) / 1000.0)
    except Exception:  # noqa: BLE001 观测失败不拖垮主链路
        pass


def _sse_event(evt: dict) -> str:
    """把一个事件编码成 SSE 帧（与 _workbench_real_stream 内部 _sse 同格式）"""
    return "data: " + json.dumps(evt, ensure_ascii=False) + "\n\n"


def _retrieve_context_extra(question: str) -> str:
    """「检索模式」要注入的上下文文本 —— 复用**编排器的同一份实现**；失败返回空串

    【为什么必须复用】编排器的 `_context_assembler_extra()` 已经装配了
    工作记忆 / 长期检索 / 程序性（技能+工作流）/ 经验库四层，并带注入防御、预算截断与
    指标埋点。在工作台另写一份检索 = 两套命中结果、两套预算 —— 正是本仓反复栽的坑。
    """
    try:
        mod = _app_server_or_none()
        yunshu = getattr(mod, "_Yunshu", None) if mod is not None else None
        getter = getattr(yunshu, "_context_assembler_extra", None)
        if not callable(getter):
            return ""
        return str(getter(question, mode="workbench") or "")
    except Exception as e:  # noqa: BLE001 检索失败 ⇒ 按轻量继续，绝不打断对话
        logging.getLogger("plugins.chat.stream").warning(
            "[workbench][SSE] 检索模式取上下文失败（按轻量继续）: %s", e)
        return ""


def _semantic_prestage(question: str):
    """跑编排器的**语义层**（回答前能力之一），命中则返回技能 instruction。

    【为什么只调用不复制】`Orchestrator._semantic_layer_match` 已实现 RRF 三路融合召回 +
    技能 instruction 加载 + 埋点，`DigitalLife` 直接继承它；在工作台另写一份 = 两套召回、两套阈值，
    正是本仓反复栽的坑（同一口径写两遍必然漂移）。

    Returns:
        (instruction, skill_id, score)：未命中/异常一律返回 ("", "", None) —— fail-soft，
        绝不让"回答前阶段"的失败打断对话。
    """
    try:
        mod = _app_server_or_none()
        yunshu = getattr(mod, "_Yunshu", None) if mod is not None else None
        matcher = getattr(yunshu, "_semantic_layer_match", None)
        if not callable(matcher):
            return "", "", None
        hit = matcher(question)
        if not isinstance(hit, dict):
            return "", "", None
        instruction = str(hit.get("output") or "")
        if not instruction:
            return "", "", None
        return instruction, str(hit.get("skill_id") or ""), hit.get("score")
    except Exception as e:  # noqa: BLE001 语义层失败 ⇒ 按轻量继续
        logging.getLogger("plugins.chat.stream").warning(
            "[workbench][SSE] 语义层前置失败（按轻量继续）: %s", e)
        return "", "", None

def _orch_step_to_event(step, state):
    """编排器步骤（agent/tool_calling.py 的 step dict）→ thinking SSE 事件

    容忍结构差异：认不出类型 ⇒ None（不发假事件）。tool_call/tool_result 用同一 id
    关联（前端 upsert：running → done/error），同一工具的多次调用按序号区分。
    """
    if not isinstance(step, dict):
        return None
    t = str(step.get("type") or "")
    tool = str(step.get("tool") or "")
    last = state.setdefault("last_tool_id", {})
    if t == "tool_call":
        state["n"] = int(state.get("n", 0)) + 1
        sid = "orch-tool-%s-%d" % (tool or "?", state["n"])
        last[tool] = sid
        return {"type": "thinking", "id": sid, "title": "工具调用：%s" % (tool or "?"),
                "detail": "参数: %s" % (str(step.get("args") or "")[:160]),
                "status": "running"}
    if t == "tool_result":
        sid = last.get(tool) or ("orch-tool-%s-%d" % (tool or "?", state.get("n", 0)))
        ok = str(step.get("status") or "") == "success"
        return {"type": "thinking", "id": sid, "title": "工具结果：%s" % (tool or "?"),
                "detail": str(step.get("summary") or "")[:200],
                "status": "done" if ok else "error"}
    if t == "text":
        state["n"] = int(state.get("n", 0)) + 1
        return {"type": "thinking", "id": "orch-text-%d" % state["n"],
                "title": "编排器", "detail": str(step.get("content") or "")[:200],
                "status": "done"}
    if t in ("aborted", "timed_out", "tool_stuck"):
        state["n"] = int(state.get("n", 0)) + 1
        title = {"aborted": "编排已中止", "timed_out": "编排超时",
                 "tool_stuck": "工具卡住"}[t]
        return {"type": "thinking", "id": "orch-%s-%d" % (t, state["n"]),
                "title": title, "detail": str(step.get("summary") or ""),
                "status": "error"}
    return None


def _full_pipeline_events(question: str, session_id: str):
    """「完整模式」：委托编排器全链路，把结果按 chunk 事件外发（**非流式**）

    【为什么委托而不是在流式里复刻】编排器链路是 async 且步骤多（意图分层 → 检索 →
    规划 → 工具 → 回答），复刻就是第二套实现；直接委托只有一套。
    代价是**非流式**（回答整段到达、再分段外发）——这一点已写在 UI 的选项说明里，不隐瞒。
    【记忆不重复写】编排器 `process()` 自己会写 `_memory`；本函数不写，
    由 `_persist_turn_side_effects(..., write_memory=False)` 保证工作台侧不重复写。
    """
    log = logging.getLogger("plugins.chat.stream")
    yield _sse_event({"type": "thinking", "id": "full-pipeline", "title": "完整链路",
                      "detail": "走编排器：意图分层 → 检索 → 规划 → 工具 → 回答",
                      "status": "running"})
    mod = _app_server_or_none()
    yunshu = getattr(mod, "_Yunshu", None) if mod is not None else None
    if yunshu is None or not callable(getattr(yunshu, "chat", None)):
        log.warning("[workbench][SSE] 完整模式不可用：编排器未就绪")
        yield _sse_event({"type": "thinking", "id": "full-pipeline", "title": "完整链路",
                          "detail": "编排器未就绪，未执行", "status": "error"})
        yield _sse_event({"type": "chunk", "seq": 1,
                          "text": "（完整模式不可用：编排器未就绪，请改用「轻量」或「检索」）"})
        yield _sse_event({"type": "done"})
        return

    session_mgr = getattr(mod, "_session_mgr", None)

    # ── P1：本档**复用编排器这一轮**，并把它内部的真实步骤外发 ──
    #   出口在当前线程设置；编排器 _call_llm_v2 的 on_step 既进本地列表、也进本出口
    #   （池线程通过 _run_llm_bounded 的上下文复制看到它）。步骤在回合结束后按真实
    #   类型转成 thinking 事件——本档本就是「非流式委托」，与既有语义一致；
    #   **不伪造**任何未跑过的阶段（认不出的步骤类型直接丢弃）。
    _orch_steps: list = []
    _sink_token = None
    try:
        from agent.orchestrator.orchestrator import (
            reset_turn_step_sink, set_turn_step_sink)
        _sink_token = set_turn_step_sink(_orch_steps.append)
    except Exception as _se:  # noqa: BLE001 出口不可用 ⇒ 退化为整段返回（既有行为）
        log.debug("[workbench][SSE] 编排步骤出口不可用: %s", _se)
        _sink_token = None
    try:
        answer = str(yunshu.chat(question, session_id=session_id or None,
                                 session_mgr=session_mgr) or "")
    except Exception as e:  # noqa: BLE001 编排器异常 ⇒ 明确告知，不静默返回空
        log.error("[workbench][SSE] 完整模式执行失败: %s", e)
        yield _sse_event({"type": "thinking", "id": "full-pipeline", "title": "完整链路",
                          "detail": f"执行失败：{e}", "status": "error"})
        yield _sse_event({"type": "chunk", "seq": 1,
                          "text": f"（完整模式执行失败：{e}）"})
        yield _sse_event({"type": "done"})
        return
    finally:
        if _sink_token is not None:
            try:
                reset_turn_step_sink(_sink_token)
            except Exception:  # noqa: BLE001
                pass

    # 编排器本轮**真实**步骤（工具调用/结果/文本/中断）→ thinking 事件
    _step_state: dict = {}
    for _step in _orch_steps:
        _evt = _orch_step_to_event(_step, _step_state)
        if _evt is not None:
            yield _sse_event(_evt)

    # 把编排层留存的**真实**上下文告警转成阶段事件（此前只在 /api/chat 的响应里可见）
    try:
        md = yunshu.last_response_metadata(session_id) or {}
        notice = md.get("context_notice") if isinstance(md, dict) else None
        if isinstance(notice, dict) and notice.get("level"):
            yield _sse_event({"type": "thinking", "id": "context-notice",
                              "title": "上下文提示",
                              "detail": str(notice.get("message") or notice.get("level")),
                              "status": "done"})
    except Exception as e:  # noqa: BLE001 元数据读不到不影响回答
        log.debug("[workbench][SSE] 读编排层元数据失败: %s", e)

    yield _sse_event({"type": "thinking", "id": "full-pipeline", "title": "完整链路",
                      "detail": "编排器已完成（结果整段返回，再分段外发）", "status": "done"})
    seq = 0
    for i in range(0, len(answer), 12):
        seq += 1
        yield _sse_event({"type": "chunk", "text": answer[i:i + 12], "seq": seq})
    yield _sse_event({"type": "done"})


#: 工作台流式对话「自动转向量」开关（2026-12-29）。
#: 值：逗号分隔的 plain / retrieval / full_stream（写 full/auto 另行兼容但无额外效果）；
#: 未设置或空 → 默认只开 retrieval,full_stream；0/off/false/none/disabled → 全关；
#: 1/true/on/yes/all → 对全部流式模式开。full 模式由编排器写（write_memory=False），
#: 这里永远不写，避免同一轮写两遍。
_CHAT_VECTOR_AUTO_ENV = "CP_CHAT_VECTOR_AUTO"
_CHAT_VECTOR_AUTO_DEFAULT_MODES = ("retrieval", "full_stream")
_CHAT_VECTOR_AUTO_STREAM_MODES = ("plain", "retrieval", "full_stream")
_CHAT_VECTOR_AUTO_ALL_TOKENS = _CHAT_VECTOR_AUTO_STREAM_MODES + ("full", "auto")
_CHAT_VECTOR_AUTO_OFF = ("0", "false", "off", "no", "none", "disabled")
_CHAT_VECTOR_AUTO_ON = ("1", "true", "on", "yes", "all")


def _chat_vector_auto_modes() -> set:
    """当前允许自动写向量记忆的流式模式集合（每次读 env，运行期可改）。"""
    raw = str(os.environ.get(_CHAT_VECTOR_AUTO_ENV, "") or "").strip().lower()
    if not raw:
        return set(_CHAT_VECTOR_AUTO_DEFAULT_MODES)
    if raw in _CHAT_VECTOR_AUTO_OFF:
        return set()
    if raw in _CHAT_VECTOR_AUTO_ON:
        return set(_CHAT_VECTOR_AUTO_STREAM_MODES)
    selected = {m.strip() for m in raw.split(",") if m.strip() in _CHAT_VECTOR_AUTO_ALL_TOKENS}
    return selected or set(_CHAT_VECTOR_AUTO_DEFAULT_MODES)


def _chat_vector_auto_enabled(mode: str) -> bool:
    """本轮（流式模式）是否允许把「用户+云枢」自动写进向量记忆。"""
    current = str(mode or "").strip().lower()
    if current not in _CHAT_VECTOR_AUTO_STREAM_MODES:
        return False
    return current in _chat_vector_auto_modes()

def _persist_turn_side_effects(session_id: str, question: str, answer: str,
                                 steps: list, *, write_memory: bool = True,
                                 memory_answer: Optional[str] = None,
                                 mode: str = "",
                                 write_turn_state: bool = True) -> None:
    """把工作台这一轮写进**全局记忆**与**本轮状态**（与编排器路径同口径；fail-soft）

    【为什么独立成函数】它不该影响对话本身：任何一步失败都只记日志。
      · 记忆写入 = 与 /api/chat 对齐（编排器在 orchestrator.py:1661-1662 写 user/assistant）；
      · turn_state 写入 = 与 /api/chat 的 _set_turn_state 对齐（tool_steps / reasoning）。
      · 向量记忆写入（2026-12-29）= 仅在 write_memory 且 mode 命中 CP_CHAT_VECTOR_AUTO
        （默认 retrieval/full_stream）时，把本轮「用户+云枢」写成 type=conversation；
        full 模式由编排器写、这里不会重复；模型兜底文案（memory_answer 空）不写。
    """
    try:
        log = logging.getLogger("plugins.chat.stream")
        mod = _app_server_or_none()
        yunshu = getattr(mod, "_Yunshu", None) if mod is not None else None
        if yunshu is None:
            return
        memory = getattr(yunshu, "_memory", None)
        # 【完整模式必须跳过】那条路是编排器自己写的记忆（orchestrator.process 末尾），
        # 这里再写一次就是同一条对话在记忆里出现两遍。
        # 【审计 P1-1】记忆里只写**模型真实产出**（memory_answer）：兜底文案（"LLM 调用失败"/
        #   "模型未返回内容"）已带 synthetic 标记并被排除；全部是兜底文案时**不写记忆**
        #   （会话存储照旧保留，用户刷新后仍能看到发生了什么）。
        # 【不易】必须区分"没传"（None ⇒ 用完整正文）与"传了空串"（=> 本轮没有模型真实产出，
        #   故不写记忆）。写成 `memory_answer or answer` 会让空串回落到完整正文 ——
        #   那正是审计 P1-1 要防的"把兜底文案写进记忆"（本文件首版就踩了这一步）。
        _mem_text = answer if memory_answer is None else memory_answer
        # 【Owner QuickNote #145，2026-12-26】把本轮工具/失败/检索信号交给 MemoryManager，
        # 供 window_policy 做「压缩 vs 换会话」多信号判定（轮次在 memory.add_message 里计）。
        # 无论本轮是否写记忆（full 模式写记忆在编排器）都记录信号；失败只记日志。
        if memory is not None and callable(getattr(memory, "note_turn_signals", None)):
            try:
                memory.note_turn_signals(session_id, steps=steps or [])
            except Exception as _sig_err:  # noqa: BLE001 信号失败不得影响回复
                log.debug("[workbench][SSE] 记录压缩多信号失败（不影响回复）: %s", _sig_err)
        if write_memory and _mem_text.strip() and memory is not None \
                and callable(getattr(memory, "add_message", None)):
            # 【2026-11-08】带上会话 id：压缩触发按会话分口径（与面板读数同源）
            memory.add_message("user", question, session_id=session_id)
            memory.add_message("assistant", _mem_text, session_id=session_id)
            log.info("[workbench][SSE] 已写入全局记忆（会话 %s，%d 字）",
                     session_id, len(_mem_text))
        elif write_memory and not _mem_text.strip():
            log.warning("[workbench][SSE] 本轮无模型真实产出（兜底文案），**不写长期记忆**"
                        "（避免污染压缩与召回）：会话 %s", session_id)
        # ── 2026-12-29：流式路径按 CP_CHAT_VECTOR_AUTO 自动向量化（默认 retrieval / full_stream）──
        # full 模式在编排器 process() 末尾已写（调用方传 write_memory=False），这里不会重复；
        # 只写模型真实产出（_mem_text 非空），兜底文案不写；失败只记日志、不影响回复。
        if write_memory and _mem_text.strip() and _chat_vector_auto_enabled(mode):
            vector_memory = getattr(yunshu, "_vector_memory", None)
            if vector_memory is not None:
                try:
                    from agent.memory.topic_policy import write_topic
                    item_id = vector_memory.add(
                        content=f"用户: {question}\n云枢: {_mem_text}",
                        metadata={
                            "type": "conversation",
                            "session_id": session_id,
                            "mode": str(mode or "").strip().lower(),
                            "origin": "workbench_stream",
                            "topic": write_topic(),
                        },
                    )
                    log.info("[workbench][SSE] 已写入向量记忆（mode=%s，会话 %s）: %s",
                             mode, session_id, item_id)
                except Exception as _vec_err:  # noqa: BLE001 向量写入失败不得影响回复
                    log.warning("[workbench][SSE] 写入向量记忆失败（不影响回复，mode=%s，会话 %s）: %s",
                                mode, session_id, _vec_err)
        setter = getattr(yunshu, "_set_turn_state", None)
        # 【审计 P1-3】完整模式下本轮状态的**权威写入方是编排器**（它已写入真实
        #   tool_steps/reasoning）。工作台再用空值调一次 _set_turn_state 会**覆盖**它 ——
        #   而该接口规定"显式传 None 必须真实落 None、禁止回退" ⇒ 后写直接抹掉。
        #   故完整模式跳过本轮状态写入。
        if write_turn_state and callable(setter):
            tool_steps = [s for s in (steps or [])
                          if str(s.get("id") or "").startswith("tool-real-")]
            reasoning = next((str(s.get("detail") or "") for s in (steps or [])
                              if s.get("id") == "reasoning"), "")
            # 显式传 None 也照写（该接口规定不得用 value-or-old 回退，见其 docstring）
            setter(session_id, tool_steps=tool_steps, reasoning=reasoning or None)
    except Exception as e:  # noqa: BLE001 记忆/状态写入失败不得影响已生成的回复
        log.warning("[workbench][SSE] 记忆/本轮状态写入失败（不影响回复）: %s", e)


#: 工作台系统提示词的兜底常量（模板不可用时**逐字**回到 2026-11-08 之前的行为）
_WORKBENCH_FALLBACK_SYSTEM_PROMPT = (
    "你是云枢（Yunshu），一个拥有完整感知-认知-行动闭环的数字生命体。"
    "请以简洁、自然的语言回答用户。需要时可以使用提供的工具获取实时信息或执行操作。"
)


def _tools_registry_summary() -> str:
    """部署级工具计数（**跨请求、跨档位稳定**）——给模板里的 tool_status 槽位一个稳定值。

    【为什么不列工具名】工作台按档位下发不同工具集（轻量 17 / 检索·完整 26），
    把名字写进 system prompt 就等于"每换一次档整段前缀失效"。工具清单的正确载体是
    请求体的 tools 字段（模型看得到），系统提示词里只留部署级数字。
    """
    try:
        from agent.tools import get_tool_defs
        n = len(get_tool_defs() or [])
    except Exception:  # noqa: BLE001 取不到就留空（空串同样是稳定字节）
        return ""
    if n <= 0:
        return ""
    return "本部署共 %d 个可调用工具（本轮实际下发哪些，以请求体的 tools 字段为准）。" % n


def _render_workbench_system_prompt() -> str:
    """工作台 system prompt：与「提示词实验室」**同源**（读 data/system_prompt.txt）。

    【为什么】实验室改的身份提示词此前只对编排器路径生效，主 UI 的工作台对话用的是
    硬编码 75 字常量 ⇒ 用户改了看不到效果（口径分裂，2026-11-08 实测确认）。

    【缓存口径】只填**跨请求稳定**的槽位：
      · skill_instructions 填 persona 技能片段（本线技能包 ∩ 全局启用，按线稳定）；
        semantic 命中的单条技能 instruction 与检索片段仍放在本轮**最后一条消息**
        （见 _workbench_real_stream 里易变上下文的处置），不进系统前缀；
      · memory_context 留空 —— 工作台的历史走 messages；
      · tool_status 用部署级计数，**不按档位列工具名**（换档会让前缀整段失效）；
      · current_date 填当天：跨天只损失一次前缀（一次全价），可接受；
      · body_status / mode_name / mode_description 留空（工作台没有这两层语义）。

    【降级】模板缺失 / 占位符不匹配（自定义模板里带裸花括号）/ 渲染为空
        ⇒ 回退 _WORKBENCH_FALLBACK_SYSTEM_PROMPT（逐字旧行为）。
    """
    try:
        from agent.system_prompt_manager import get_template
        tpl = get_template()
    except Exception:  # noqa: BLE001 读模板失败 = 旧行为，绝不让对话起不来
        return _WORKBENCH_FALLBACK_SYSTEM_PROMPT
    if not (tpl or "").strip():
        return _WORKBENCH_FALLBACK_SYSTEM_PROMPT
    try:
        rendered = tpl.format(
            current_date=datetime.datetime.now().strftime("%Y年%m月%d日"),
            body_status="",
            mode_name="",
            mode_description="",
            memory_context="",
            tool_status=_tools_registry_summary(),
            skill_instructions=_workbench_skill_instructions(),
        )
    except Exception:  # noqa: BLE001 自定义模板含裸花括号/未知占位符 ⇒ 不猜，回退
        return _WORKBENCH_FALLBACK_SYSTEM_PROMPT
    return (rendered or "").strip() or _WORKBENCH_FALLBACK_SYSTEM_PROMPT


_WORKBENCH_SKILL_HOST = None


def _workbench_skill_instructions() -> str:
    """工作台 system prompt 的技能指令槽位：与编排器同源的 persona 技能片段（稳定文本）。

    2026-12-17：此前这里恒为空，skill_instructions 节只在编排器生效。persona 片段由
    「本线技能包 ∩ 全局启用 ∩ _PERSONA_SKILL_IDS」决定（按线稳定；按线分键缓存在
    复用的轻量宿主上）。semantic 命中的单条技能 instruction 仍走易变尾簇，不放这里。
    """
    global _WORKBENCH_SKILL_HOST
    try:
        from agent.digital_life_persona import DigitalLifePersonaMixin
        host = _WORKBENCH_SKILL_HOST
        if host is None:
            host = object.__new__(DigitalLifePersonaMixin)
            host._cached_skill_instructions = None
            host._loaded_skill_ids = []
            host._warned_missing_persona = set()
            _WORKBENCH_SKILL_HOST = host
        return host._build_skill_instructions() or ""
    except Exception:  # noqa: BLE001 技能段失败不得阻断对话
        return ""


def _append_line_note(base: str) -> str:
    """把**生效主线**的 prompt_note 追加到工作台系统提示词末尾（口径 §33/§43）。

    【为什么追加在模板之后】data/system_prompt.txt 没有 line 槽位，改模板会动到
    「提示词实验室」的契约；编排器那边走的正是 system_tail_text（无槽位片段统一追加），
    这里与它**同形同源**（同一个 line_prompt_fragment），两条路径才说同一句话。

    【缓存】prompt_note 由「会话主线」决定（会话级常量）⇒ 同一会话内前缀稳定；
    只有换线那个会话付一次前缀全失效 —— 与「只允许空会话绑定」同一理由。

    未装线 / 主线停用 / prompt_note 为空 / 任何异常 ⇒ 原样返回（逐字旧行为）。
    """
    import logging as _logging
    _log = _logging.getLogger("plugins.chat.stream")
    try:
        from agent.orchestrator.prompt_builder import line_prompt_fragment, system_tail_text
        frag = line_prompt_fragment()
        if frag is None:
            return base
        tail = system_tail_text([frag]).strip()
        if not tail:
            return base
        _log.debug("[workbench][SSE] 已追加主线段落 %s（%d 字符）",
                   getattr(frag, "source", ""), len(tail))
        return base.rstrip() + "\n\n" + tail
    except Exception as e:  # noqa: BLE001 提示词追加失败绝不打断对话
        _log.debug("[workbench][SSE] 追加主线段落失败（保持原样）: %s", e)
        return base


def _build_workbench_messages(question, hist, resume_user_message=False):
    """把会话历史折成本轮 LLM 上下文，返回 (messages, echo_in_history)。

    【P3 P1 显式恢复】`resume_user_message=True` 表示这次是恢复上次中断的同一轮：
    历史末尾若已是**同一条用户消息**（上次中断前已落盘），就不再追加（也不二次落盘，
    调用方按 echo_in_history 跳过 add_message）；否则按普通新回合追加。
    历史为空/不是同一句时，行为与引入 resume 之前逐字一致。
    """
    messages = []
    if hist:
        recent = list(hist)[-_HISTORY_SOFT_CAP:]
        messages = [{"role": m.get("role", "user"), "content": m.get("content", "")}
                    for m in recent if isinstance(m, dict) and m.get("content")]
    if not messages:
        return [{"role": "user", "content": question}], False
    echo = bool(
        resume_user_message
        and str(messages[-1].get("role") or "") == "user"
        and str(messages[-1].get("content") or "") == question)
    if not echo:
        messages.append({"role": "user", "content": question})
    return messages, echo


def _task_cancel_requested() -> bool:
    """当前任务是否已被取消（任务台账关闭/无任务时恒 False；失败不阻断对话）。"""
    try:
        from agent.tasks import service as _tasks_svc
        if not _tasks_svc.enabled():
            return False
        tid = _tasks_svc.current_task_id()
        if not tid:
            return False
        task = _tasks_svc.get_service().get_task(tid)
        return str((task or {}).get("status") or "") in ("cancelling", "cancelled")
    except Exception:  # noqa: BLE001
        return False


def _workbench_real_stream(question, session_id="", mode="plain", resume_user_message=False):
    """真实 LLM 流式 SSE 生成器：thinking 事件 + 真实模型 chunk + done

    事件契约（与前端 yunshu-ui/src/lib/sse.ts 保持一致）：
      data: {"type":"thinking","id":"...","title":"...","detail":"...","status":"running"}
      data: {"type":"chunk","text":"...","seq":N}
      data: {"type":"done"}
    配置来源：**实例管理里设为默认的 LLM 实例**；没有启用实例时退回
    .env（LLM_PROVIDER / LLM_API_KEY / LLM_MODEL / LLM_BASE_URL）。判据在
    `agent.llm_default.resolve_default_llm`（唯一一份）。

    Args:
        mode: 对话模式（见 :data:`CHAT_STREAM_MODES`）。
            ``plain``（默认，与引入该开关之前逐字一致）/ ``retrieval``（+检索注入）/
            ``full``（委托编排器全链路，非流式）。未知值一律按 ``plain`` 处理并记日志。
        resume_user_message: P3 P1 显式恢复语义：该轮用户消息已在会话历史里（上次中断
            前已落盘），本次不再重复追加进上下文、也不再二次落盘（避免用户消息重复）。
    """
    import logging
    logger = logging.getLogger("plugins.chat.stream")

    def _sse(evt):
        return "data: " + json.dumps(evt, ensure_ascii=False) + "\n\n"

    # ── 「自动」档：按输入选路，并**如实告知选了哪档**（2026-10-20）──
    # 【为什么在函数最前面】选路决定后面跑哪条链路（本地直答 / 轻量 / 完整·流式），
    #   必须早于 LLM 客户端构造与检索；用户也要能在时间线上看到这次自动选了什么。
    if mode == "auto":
        _auto_mode, _auto_why = _auto_route(question)
        yield _sse({"type": "thinking", "id": "auto-mode", "title": "自动档",
                    "detail": "按「%s」选择「%s」"
                              % (_auto_why, _MODE_LABELS.get(_auto_mode, _auto_mode)),
                    "status": "done"})
        mode = _auto_mode

    # ── 从配置构建 LLMService（**实例优先，.env 兜底**；2026-12-01 Owner 口径）──
    # 【要解决什么】此前这里直接读 .env 的 LLM_*，于是「实例管理 → 设为默认」只改了一个
    #   network_config 字段，**没有任何消费者** —— 界面承诺的默认模型与实际跑的不是一个。
    # 【口径只有一份】判据在 agent.llm_default.resolve_default_llm：
    #   默认 LLM 实例（enabled）→ 第一个启用实例 → .env(LLM_*) → 无（如实报错，不猜模型）。
    from agent.llm_default import resolve_default_llm, resolve_instance_llm
    _raw_llm_cfg = {}
    try:
        from app_server import _network_config_mgr as _ncm
        _raw_llm_cfg = _ncm.get_raw_config()
    except Exception:  # noqa: BLE001 配置不可得 ⇒ 当"没有实例"，resolver 会回落 .env
        _raw_llm_cfg = {}
    _llm_cfg = resolve_default_llm(_raw_llm_cfg)
    # ── 会话级模型 / 推理等级（2026-12-15，DSH 同款选择器）──────────────────
    # 存在会话 meta 里（PUT /api/sessions/<id>/llm），每次请求现读：
    #   llm_instance_id → 指定实例（验证存在且启用；否则回退默认并记日志）
    #   reasoning_effort → off/low/high/max（透传给 DeepSeek Chat Completions）
    _session_llm_meta = {}
    if session_id:
        try:
            from app_server import _session_mgr as _sm_llm
            _session_llm_meta = _sm_llm.get_session_metadata(session_id) or {}
        except Exception as _sme:  # noqa: BLE001 读不到 meta 按默认模型
            logger.debug("[workbench][SSE] 会话模型选择读取失败（按默认）: %s", _sme)
            _session_llm_meta = {}
    _sel_instance_id = str(_session_llm_meta.get("llm_instance_id") or "").strip()
    _sel_reasoning = str(_session_llm_meta.get("reasoning_effort") or "").strip().lower()
    if _sel_reasoning not in ("off", "low", "high", "max"):
        _sel_reasoning = ""
    _sel_instance_applied = False
    if _sel_instance_id:
        _picked_llm = resolve_instance_llm(_sel_instance_id, _raw_llm_cfg)
        if _picked_llm is not None:
            _llm_cfg = _picked_llm
            _sel_instance_applied = True
        else:
            logger.warning("[workbench][SSE] 会话所选模型实例不可用（%s），回退默认 %s",
                           _sel_instance_id, _llm_cfg.describe())
    provider = (_llm_cfg.provider or "deepseek").strip().lower()
    api_key = _llm_cfg.api_key
    model = _llm_cfg.model or "deepseek-v4-flash"
    base_url = _llm_cfg.base_url
    logger.info("[workbench][SSE] 生效 LLM: %s（provider=%s model=%s%s%s）",
                _llm_cfg.describe(), provider, model,
                "; 会话实例选择" if _sel_instance_applied else "",
                "; 推理 %s" % _sel_reasoning if _sel_reasoning else "")

    from memory.llm_service import LLMService

    # ── 构造消息历史（若提供会话 ID，附带**本会话全部**历史） ──
    # 【2026-10-02 改：不再写死"最近 8 条"】原实现 `hist[-8:]` 与「上下文最大 Token」
    #   这个旋钮**完全无关** ⇒ 把窗口从 32768 调到 131072 对工作台毫无影响；反过来，
    #   8 条里的长工具输出又会把窗口吃光而无人过问。现在取本会话全部历史（软上限
    #   `_HISTORY_SOFT_CAP` 条只为防内存失控），真正的裁剪交给下面按 **token 预算**
    #   做的 `_select_within_budget()` —— 预算必须在"工具集/系统提示已知之后"才算得准。
    hist = []
    if session_id:
        try:
            from app_server import _session_mgr
            # limit=0 与 /api/chat 同口径：不截断，取该会话全部消息
            hist = _session_mgr.get_messages(session_id, limit=0) or []
        except Exception as _e:
            logger.debug("[workbench][SSE] 会话历史加载失败（忽略）: %s", _e)
    messages, _echo_in_history = _build_workbench_messages(
        question, hist, resume_user_message=resume_user_message)

    # ── 会话持久化（2026-09-07 修复：工作台 SSE 此前不落盘，刷新即丢）──
    # 用户消息在历史快照之后落盘（避免自身混入上下文）；首条消息自动命名会话。
    # 助手回复由路由层 gen() 在流结束时统一落盘（见 api_chat_stream）。
    if session_id and not _echo_in_history:
        try:
            from app_server import _session_mgr as _sm
            _meta = _sm.get_session(session_id)
            if _meta and not _meta.get("message_count") and question:
                try:
                    _sm.rename_session(session_id, question[:28] or "新会话")
                except Exception:
                    pass
            _sm.add_message(session_id, "user", question)
        except Exception as _e:
            logger.debug("[workbench][SSE] 用户消息落盘失败（忽略）: %s", _e)

    # ── 会话级智能体（语义 A：整段会话都由该分身回答）──────────────────
    # 绑定在该会话上的分身决定这次（以及之后每次）回答的**模型与角色**：与具名委派
    # 端点同源地用 resolve_subagent_llm / resolve_subagent_role，不另造一套"分身怎么
    # 选模型、怎么拼提示词"的口径。任何一步失败都**如实上屏并回退母体**——
    # 本仓纪律：换了模型必须看得见，绝不静默。
    agent_name = ""
    agent_role_prompt = ""
    agent_llm = None
    if session_id:
        try:
            from app_server import _session_mgr as _sm_agent
            agent_name = str((_sm_agent.get_session_metadata(session_id) or {}).get("agent") or "")
        except Exception as _e:
            logger.debug("[workbench][SSE] 会话智能体读取失败（按母体回答）: %s", _e)
            agent_name = ""
    if agent_name:
        try:
            from app_server import _Yunshu as _core
            _mgr = getattr(_core, "_subagent_mgr", None)
            _container = (
                _mgr.get(agent_name)
                if _mgr is not None and callable(getattr(_mgr, "get", None))
                else None
            )
            if _container is None and _mgr is not None:
                # 【P3】容器可能因重启 / 回收不在内存：按落盘定义就地恢复一个，
                #   而不是直接回退母体（这是"重启后会话智能体失效"的主因）。
                try:
                    from agent.subagent import persistence as _subagent_defs
                    _restored = _subagent_defs.restore_into(_mgr, agent_name)
                    if _restored:
                        _container = _restored[0]
                except Exception as _re:  # noqa: BLE001 恢复失败仍走下面的如实回退
                    logger.debug("[workbench][SSE] 会话智能体恢复失败 %s: %s", agent_name, _re)
            if _container is None:
                yield _sse({"type": "thinking", "id": "agent", "title": "会话智能体",
                            "detail": f"绑定的分身「{agent_name}」不存在，本次回退母体回答",
                            "status": "error"})
                agent_name = ""
            else:
                _cfg = getattr(_container, "config", None)
                from agent.subagent.role_templates import resolve_subagent_role
                from agent.subagent.llm_factory import resolve_subagent_llm

                _role = resolve_subagent_role(
                    getattr(_cfg, "role_template", ""),
                    getattr(_cfg, "role_text", ""),
                    getattr(_cfg, "role_mode", "template"))
                if _role.error:
                    yield _sse({"type": "thinking", "id": "agent", "title": "会话智能体",
                                "detail": f"角色配置无效：{_role.error}（本次仍用母体提示词）",
                                "status": "error"})
                else:
                    agent_role_prompt = _role.system_prompt or ""

                _resolution = resolve_subagent_llm(
                    getattr(_cfg, "model_id", ""),
                    parent_llm=getattr(_core, "_llm", None),
                    temperature=getattr(_cfg, "llm_temperature", None))
                if _resolution.source == "fallback-after-error":
                    yield _sse({"type": "thinking", "id": "agent", "title": "会话智能体",
                                "detail": f"指定模型未生效（已回退母体）：{_resolution.error}",
                                "status": "error"})
                agent_llm = _resolution.llm
                _detail = (f"由分身「{agent_name}」回答（模型 {_resolution.model or '未指定'}"
                           f"，来源 {_resolution.source}）")
                if agent_role_prompt:
                    _detail += "；角色模板已注入系统提示词"
                yield _sse({"type": "thinking", "id": "agent", "title": "会话智能体",
                            "detail": _detail, "status": "done"})
        except Exception as _e:  # noqa: BLE001  解析失败按母体回答，不阻断本轮
            logger.warning("[workbench][SSE] 会话智能体解析失败（按母体回答）: %s", _e)
            agent_name = ""
            agent_role_prompt = ""
            agent_llm = None

    # ── 完整模式：委托编排器全链路（意图分层 / 检索 / 规划 / 工具）──
    # 【2026-10-02】由用户在工具栏「对话模式」里选择。委托而非复刻：编排器那条路是 async
    #   且步骤多，复刻就是第二套实现。代价是**非流式**（已在 UI 选项说明里写明）。
    #   【为什么放在这里】用户消息刚落盘、还没构造本路径的 LLMService、更没向模型发请求 ⇒
    #   完整模式既不白建客户端，也不会走工作台自己的工具选择与预算（那些都是另一条链路的活）。
    if mode == "full":
        # 「完整」模式是用户显式选择的编排器链路，优先于会话智能体；两者同时设置时
        # 以 full 为准，并在时间线上如实标注（不让界面声称的与实际跑的对不上）。
        if agent_name:
            yield _sse({"type": "thinking", "id": "agent", "title": "会话智能体",
                        "detail": (f"当前为「完整」模式（显式委托编排器），本次不按分身"
                                   f"「{agent_name}」的模型/角色回答"),
                        "status": "done"})
        yield from _full_pipeline_events(question, session_id)
        return

    # ── 零 token 直答：与编排器**同一条**模板层（2026-10-20）──
    # 【解决什么】编排器的漏斗第一层（WorkflowEngine / IntentRouter 模板）此前只在「完整」
    #   模式生效：同一句「你好」，完整模式 0 次模型调用，轻量/检索却各发一次请求
    #   （检索档还会多注入约 3k token 的检索片段）。
    # 【口径只有一份】判断收敛在 agent.response_workflows.fast_reply()（整句白名单），
    #   本处只负责"命中就本地流式外发 + 如实标注未调用模型"。
    # 【为什么不直答带附加内容的问候】"你好，帮我写个脚本" 必须交给模型 ——
    #   IntentRouter 的 greeting 是前缀匹配，那类句子会命中；fast_reply 的整句白名单不会。
    # 【为什么绑定分身时不直答】模板里的"我是云枢 / 分时问候"是母体口径，
    #   会话绑了分身就该由分身回答（否则界面说的与答的对不上）。
    if not agent_name:
        try:
            from agent.response_workflows import fast_reply as _fast_reply
            _local_reply = _fast_reply(question)
        except Exception as _fe:  # noqa: BLE001 模板层故障 ⇒ 回落模型，不阻断对话
            _local_reply = None
            logger.debug("[workbench][SSE] 本地直答判定失败（回落模型）: %s", _fe)
        if _local_reply:
            yield _sse({"type": "thinking", "id": "local-reply", "title": "本地直答",
                        "detail": "命中零 token 模板（本轮未调用模型）",
                        "status": "done"})
            _lseq = 0
            for _i in range(0, len(_local_reply), 8):
                _lseq += 1
                yield _sse({"type": "chunk", "text": _local_reply[_i:_i + 8],
                            "seq": _lseq})
            yield _sse({"type": "done"})
            return

    # 会话显式选了模型实例 ⇒ 会话选择优先（分身角色仍由 agent_role_prompt 注入）；
    # 否则沿用原逻辑：绑定分身且解析成功用分身实例，未绑定按默认实例/.env 构建。
    if _sel_instance_applied:
        llm = LLMService(
            provider=provider, api_key=api_key, model=model,
            timeout=60, base_url=base_url,
        )
    else:
        llm = agent_llm or LLMService(
            provider=provider, api_key=api_key, model=model,
            timeout=60, base_url=base_url,
        )
    # 【2026-11-29】把会话挂到 LLM 实例上：LLM 监控的记录据此带 session_id，
    #   面板「Token 用量 / 输出速度」才能按选中会话算（此前记录恒为全局）。
    #   只用属性、不改 LLMService 签名（口径 §6：加参数要同步三处，这里不需要）。
    try:
        setattr(llm, "_active_session_id", str(session_id or ""))
    except Exception:  # noqa: BLE001 打标记失败不影响对话
        logger.debug("[workbench][SSE] 会话标记写入失败（统计会退回全局）")

    # ── 前置 thinking 事件 ──
    # 【2026-10-02：删掉四条**拟态**阶段】原实现依次外发"意图识别 / 知识检索 / 规划分解 /
    #   工具调用"四条**总是显示完成**的事件，而本路径**并没有**跑这些引擎（源码自称"轻量拟态"）。
    #   后果是用户看到一个"知识检索 ✓"却什么都没检索 —— 与"假分母""死旋钮"是同一类病：
    #   界面声称的与实际执行的对不上。真正的阶段（上下文装配 / 工具调用：<name> / 思考过程 /
    #   生成回复）本来就是**真实**事件，不需要用假的来"凑满"时间线；
    #   意图/检索/规划由编排器路径（/api/chat）负责，这里不假装跑过。
    yield _sse({"type": "thinking", "id": "prepare", "title": "对话准备",
                "detail": "装配本会话上下文与工具集（意图/检索/规划由编排器路径负责，此处不跑）",
                "status": "done"})

    # ── 真实流式生成（key 无效/缺失时自动降级为演示流） ──
    seq = 0
    emitted = False

    # 校验 key 是否可用（sk-test / sk-old / 空 → 判定为测试/无效 key）
    _key_usable = key_usable

    if not _key_usable(api_key):
        # [B2-a 2026-11-03] 连前缀也不能打：取 key 前几位仍被 CodeQL 判为明文泄漏，
        # 且真实 key 前缀足够用来识别租户。只留「有无 / 已脱敏」。
        logger.warning("[workbench][SSE] LLM_API_KEY 为测试/无效 key（已脱敏，不打印内容），降级为演示流")
        yield _sse({"type": "thinking", "id": "degrade", "title": "演示模式",
                    "detail": "未配置有效 LLM_API_KEY，当前为演示输出。在 .env 配置真实 key 后自动切换真实 LLM。",
                    "status": "running"})
        # 演示回复块
        blocks = [
            "## 已收到你的问题\n\n> **" + question + "**\n",
            "当前运行在**演示模式**（.env 未配置有效 `LLM_API_KEY`）。\n",
            "### 接入真实 LLM\n\n在 `.env` 中设置：\n",
            "```bash\nLLM_PROVIDER=deepseek\nLLM_API_KEY=sk-你的真实key\nLLM_MODEL=deepseek-chat\nLLM_BASE_URL=https://api.deepseek.com/v1\n```\n",
            "重启服务后，本接口将自动切换为真实模型流式输出（事件结构不变）。\n",
        ]
        for block in blocks:
            for i in range(0, len(block), 8):
                seq += 1
                yield _sse({"type": "chunk", "text": block[i:i + 8], "seq": seq})
        yield _sse({"type": "thinking", "id": "degrade", "title": "演示模式", "status": "done"})
        yield _sse({"type": "done"})
        return

    # ── 真实流式生成 + 工具执行循环（Agent Loop） ──
    # 循环：模型请求工具 → 后端执行 → 结果回传 → 模型继续，直到模型不再请求工具。
    # 上限 4 轮工具循环（防死循环）；工具定义从 agent.tools 注册表生成。
    yield _sse({"type": "thinking", "id": "generate", "title": "生成回复",
                "detail": "模型流式输出中…", "status": "running"})

    # 【2026-11-08】系统提示词与「提示词实验室」同源：读 data/system_prompt.txt 渲染；
    #   模板不可用/占位符不匹配才回退硬编码兜底（= 旧行为）。实验室 apply 后下一次请求生效，
    #   代价是那一次前缀全失效（身份字变了，缓存必然断），之后恢复。
    SYSTEM_PROMPT = _append_line_note(_render_workbench_system_prompt())

    # 会话级智能体（语义 A）：把该分身的受控角色模板注入系统提示词。模板正文来自
    # role_templates.resolve_subagent_role（与委派端点同一口径），此处不拼自由文本。
    if agent_role_prompt:
        SYSTEM_PROMPT = agent_role_prompt + "\n\n" + SYSTEM_PROMPT

    # ── 检索模式：注入检索到的记忆/知识片段（2026-10-02，用户在工具栏「对话模式」里选）──
    # 口径只有一份：直接调编排器的 `_context_assembler_extra()`（见其 docstring）。
    _retrieval_text = ""
    _retrieval_tokens = 0
    #: 本轮**易变**上下文（技能 instruction / 检索片段）。**不进 system prompt**：
    #: 它含「工作记忆·会话摘要+最近消息」（ContextAssembler 截 500 字），每轮都会变，
    #: 进 system prompt 等于把整条请求的前缀钉在易变块上。实测（2026-11-08，
    #: scripts/probe_compress_vs_cache.py）：该块起点只到第 102 字 / 80 token，
    #: 块一变，其后 99.87% 的 prompt（含 7k token 的 tools 段与全部历史）全部 miss。
    #: 处置与编排器 F3-1（agent/system_prompt_manager.split_volatile_tail）同一条原则：
    #: **稳定前缀 + 易变尾部**（尾部本来就是新的，不指望命中）。
    _volatile_parts: list = []
    #: 本轮开始时刻（time.time() 口径）：E0-4① 每步时钟用它算「本轮已进行多久」
    _turn_started_at = time.time()

    # ── 完整·流式：先跑编排器的「回答前」能力（2026-10-03 新增）──
    #   为什么需要这一档：full 档委托编排器 ⇒ **首字 = 完成**（实测长答 8.80s 全程无输出），
    #   而编排器真正"贵"的是回答生成那一步；意图/检索这类前置步骤很便宜。
    #   本档把前置能力（语义层技能命中 + 检索装配）借过来，回答仍交给下面**已有的**流式工具循环，
    #   于是既有"编排器的智能前段"、又不牺牲逐字输出。
    #   边界（如实声明，不假装跑过）：意图拒识 / 规划 / 编排器自己的工具循环在**本档不跑**。
    if mode == "full_stream":
        yield _sse_event({
            "type": "thinking", "id": "prestage", "title": "编排前段（流式档）",
            "detail": "跑编排器的语义层（技能命中）与检索装配；回答走本工作台的流式工具循环。"
                      "不跑意图拒识/规划（那会退回非流式整段返回）。",
            "status": "running"})
        _kw_instruction, _kw_skill, _kw_score = _semantic_prestage(question)
        if _kw_instruction:
            # 2026-11-08：技能 instruction 是**随问题变**的易变内容，不进系统前缀
            _volatile_parts.append(_kw_instruction)
            yield _sse_event({
                "type": "thinking", "id": "semantic", "title": "语义层命中技能",
                "detail": "技能 %s（score=%s）的 instruction 已随本轮消息下发（不进系统前缀）" % (
                    _kw_skill or "(未命名)", _kw_score),
                "status": "done"})
        else:
            yield _sse_event({
                "type": "thinking", "id": "semantic", "title": "语义层未命中",
                "detail": "无技能 instruction 注入，按检索档继续", "status": "done"})

    if mode in ("retrieval", "full_stream"):
        _retrieval_text = _retrieve_context_extra(question)
        if _retrieval_text:
            _volatile_parts.append(_retrieval_text)
            try:
                _cnt = _get_counter_or_none()
                _retrieval_tokens = int(_cnt.count(_retrieval_text)) if _cnt else 0
            except Exception:  # noqa: BLE001 计不上就记 0（预算略保守）
                _retrieval_tokens = 0
        logger.info("[workbench][SSE] 检索模式：注入 %d 字符 / %d token（命中=%s）",
                    len(_retrieval_text), _retrieval_tokens, bool(_retrieval_text))
        yield _sse_event({
            "type": "thinking", "id": "retrieval", "title": "记忆/知识检索",
            "detail": ("命中并注入 %d token 的检索片段（工作记忆 / 长期检索 / 技能与工作流 / 经验库）"
                       % _retrieval_tokens) if _retrieval_text else
                      "本次未命中任何片段（或该能力未启用）——按轻量继续",
            "status": "done"})

    # ── E0-4① 每步时钟：顺着**同一条**易变尾簇下发（不另开注入点）────────────
    # 【为什么放这里】时间每轮都变，放 system prompt 会把整条请求的缓存前缀钉死；
    #   易变尾簇本来就是「每轮新的一段」，且只有这一处装配点（口径：一处 helper）。
    # 【默认关】CP_TIME_CONTEXT 未设置 = 不注入（见 agent/time_context.py 的边界说明）。
    try:
        from agent.time_context import tail_text as _time_tail_text
        _time_tail = _time_tail_text(started_at=_turn_started_at)
        if _time_tail:
            _volatile_parts.append(_time_tail)
    except Exception as _tc_err:  # noqa: BLE001 时钟提示失败绝不影响对话
        logger.debug("[workbench][SSE] 时间上下文跳过: %s", _tc_err)

    # ── DSH ↔ 云枢 协作状态（2026-12-15）：共享台账未读 + git/CI 共同认知 ──
    #   易变块（每轮生成，不进系统前缀）；台账/git 读不到时返回空串，绝不影响对话。
    try:
        from agent.collab.context_block import prompt_block_for_workbench as _collab_block
        _collab_tail = _collab_block()
        if _collab_tail:
            _volatile_parts.append(_collab_tail)
    except Exception as _collab_err:  # noqa: BLE001 协作块失败绝不影响对话
        logger.debug("[workbench][SSE] 协作状态块跳过: %s", _collab_err)

    # ── 易变上下文落到「请求最后一条消息」（2026-11-08）──────────────────────
    # 【为什么】system prompt 从缓存前缀的第 0 个 token 起；把每轮都变的检索/技能片段塞进去，
    #   等于让**整条请求**（含 tools 段与全部历史）每轮重算。挪到最后一条用户消息后，
    #   稳定前缀（身份 + 工具 schema + 历史）可整段命中，只有尾部这条新消息付全价。
    # 【回滚】YUNSHU_PROMPT_VOLATILE_TAIL=0 ⇒ 回到「拼进 system prompt」的旧顺序
    #   （与编排器 F3-1 共用同一个开关，不另造一个）。
    _volatile_ctx = "\n\n".join(p for p in _volatile_parts if p)
    if _volatile_ctx:
        try:
            from agent.system_prompt_manager import volatile_tail_move_enabled as _vt_enabled
            _vt_on = bool(_vt_enabled())
        except Exception:  # noqa: BLE001 读不到开关 ⇒ 保持新顺序（与编排器默认一致）
            _vt_on = True
        if _vt_on and messages:
            _last_q = str((messages[-1] or {}).get("content") or "")
            messages[-1] = {"role": "user",
                            "content": _volatile_ctx + "\n\n" + _last_q}
            logger.info("[workbench][SSE] 易变上下文 %d 字符随最后一条消息下发（不进系统前缀）",
                        len(_volatile_ctx))
        else:
            SYSTEM_PROMPT = SYSTEM_PROMPT + "\n\n" + _volatile_ctx
            logger.info("[workbench][SSE] 易变上下文 %d 字符拼回 system prompt（逃生开关关闭）",
                        len(_volatile_ctx))
    # 🔴 DSML 根因防线（见 `agent/tools_prompt_guard.py` 模块 docstring 的实测对照）：
    #   本函数上面那句 SYSTEM_PROMPT 里的「可以使用提供的工具」是**无条件的**工具宣传，
    #   而下方的工具加载 `except` 分支（工具定义加载失败）会让 `tool_defs` 保持 None。
    #   两者同时成立 ⇒ 提示词宣传了工具、请求却不带 tools ⇒ 上游退回 DSML 文本协议。
    #   实测：清空提示词里的工具宣传段后，同一 prompt 上游改为纯文本推辞，不再吐标记。
    #   ⇒ 提示词必须在**知道本轮是否有工具之后**再定稿；下方工具加载完会调用
    #     `align_system_prompt_with_tools` 做这一次定稿。
    # ── 工具选择（P5 统一入口，2026-09-17）─────────────────────────────
    # 【原先的问题】这里直接 `get_tool_defs()`（**无白名单**）⇒ 把注册表里**全部**工具
    #   schema 发给模型（与用户说什么无关），并且**完全绕过**编排器路径的路由、
    #   Schema 裁剪与工具闸门/审批 —— 同一次对话"换个入口就换一套工具集与一套治理"。
    #   这也是评估报告 §4.2 的头号口径分裂。
    #
    # 【口径更正 · B1】本段注释原先写"实测 91 个 ≈ 13k token/轮"，两个数都不成立，
    #   已按实测改写（复算脚本见 docs/audit_skill_governance/Q2_tool_skill_pool.md §7.1）：
    #     · "91"= `data/tool_definitions/*.yaml` 的**文件数**，不是下发数。运行实例上
    #       主线 `engineering` 白名单实际下发 **26** 个（本文件下方日志逐轮打印）。
    #     · "13k" 只对「字符÷3」粗口径成立（13,416）；对真实 BPE 是低估：
    #       全量 91 个未裁剪 = 43,997 字符 / **18,311** token(cl100k)，
    #       按 .env 的 SCHEMA_DESC_MAX_LEN=100 / SCHEMA_PROP_DESC_MAX_LEN=80 裁剪后
    #       = 40,250 字符 / **16,261** token（低估 20%；未裁剪低估 29%）。
    #   ⇒ 工具集的 token 数一律以 `count_tool_defs_tokens()`（tiktoken cl100k_base）
    #     实测值打印，不再用字符数换算。
    #
    # 【现在的做法】复用与编排器**同一条**选择链：
    #   ① 有激活主线 → 主线装配器（身份层做 effect/mute/平面减法）；
    #   ② 否则 → hybrid/关键词智能选择（若开启）；
    #   ③ 都不可用 → 退回全量（保持向后兼容，不让本改动把工作台弄坏）。
    #   再统一做 Schema 裁剪，最后交给 get_tool_defs(whitelist=...)。
    #
    # 【不易】整段失败必须**退回全量**而不是"零工具"：工作台是主 UI 路径，
    #   选择链出故障时"多给工具"远比"用户发不出任何工具调用"可接受。
    tool_defs = None
    _sel_note = "全量(回退)"
    _line_assembled = False
    # 【2026-11-29 shadow】Schema 裁剪的账目（预算"只看不裁"时由 pruner 回填），
    #   供下面的「本轮装配」把"若按预算会裁谁"记进 context_breakdown。
    _prune_ctx: dict = {}
    try:
        from agent.tools import get_tool_defs as _get_defs
        _whitelist = None
        try:
            from agent.lines import line_whitelist as _line_wl
            _line_tools, _line_res = _line_wl(None)
            if _line_tools:
                _whitelist = _line_tools
                _line_assembled = True
                _sel_note = f"主线:{_line_res.line_id}({len(_line_tools)})"
        except Exception as _le:  # noqa: BLE001 主线不可用不影响后续选择
            logger.debug("[workbench][SSE] 主线装配不可用: %s", _le)

        if _whitelist is None and _workbench_smart_tool_selection_enabled():
            try:
                from agent.orchestrator.orchestrator import Orchestrator  # noqa: F401
            except Exception:
                pass
            try:
                from agent.tool_router_hybrid import hybrid_select_tools
                from agent.tool_router import get_tools_for_input
                _smart = hybrid_select_tools(question) or get_tools_for_input(question)
                if _smart:
                    _whitelist = _smart
                    _sel_note = f"智能选择({len(_smart)})"
            except Exception as _se:  # noqa: BLE001
                logger.debug("[workbench][SSE] 智能工具选择不可用: %s", _se)

        # ── 轻量档工具集减法（2026-10-20；**2026-11-08 默认关闭**）──────────
        # 旧行为：plain 收敛到本线 boost 子集（engineering 实测 17 个 / 3,799 token，
        # 比全量 26 个 / 6,889 token 少 45%）。
        # 【为什么默认关掉】2026-11-08 实测：plain(17) → 检索(26) 那一次命中只有 12.8%
        #   （miss≈6,946 —— 整段 tools 段作废），而"统一工具段"的代价只是 plain 每轮
        #   多带 9 个工具（≈3.5k token，且按命中价 10% 计）。自动档会按问句长短在两个
        #   档位间来回切 ⇒ 每次都付一次 tools 段全价，明显不划算。
        # 【回滚】CP_WORKBENCH_PLAIN_TOOL_SUBSET=1 ⇒ 恢复减法（逐字回到 2026-10-20 行为）。
        # 减法失败一律保持原样（宁可多下发，不静默剥夺能力）。
        if mode == "plain" and _plain_subset_enabled() and _line_assembled and _whitelist:
            try:
                from agent.lines.integration import resolve_line_id as _resolve_lid
                from agent.lines.registry import get_line_registry as _get_lines
                _prof = _get_lines().load(_resolve_lid(None))
                _boost = list(getattr(_prof, "boost", None) or [])
                _sub = _plain_tool_subset(_whitelist, _boost)
                if len(_sub) < len(_whitelist):
                    _sel_note += "→轻量档boost(%d)" % len(_sub)
                    _whitelist = _sub
            except Exception as _pe:  # noqa: BLE001 减法失败保持原样
                logger.debug("[workbench][SSE] 轻量档工具减法不可用: %s", _pe)

        # 【E1-3a 修补】交互原语（ask/present）必须**永远在场**：
        #   上一步若走的是「主线装配」（identity 减过一次），得到的白名单里没有这两个
        #   交互面 —— 实测默认主线 engineering 下，模型直接回「可用工具里没有
        #   ask_user_question」，提问/交付卡在工作台里等于不存在。
        #   所以统一在白名单算完之后并上 META_ALWAYS_TOOLS（与 `get_tools_for_input` /
        #   `hybrid_select_tools` 的"截断后追加"同一口径，只是这条路径没有截断）。
        if _whitelist:
            _merged, _added = merge_meta_tools(_whitelist)
            if _added:
                _whitelist = _merged
                _sel_note += "+交互原语(%d)" % _added

        tool_defs = _get_defs(whitelist=_whitelist)
        try:
            from agent.tool_schema_pruner import prune_tool_defs
            # budget_order = 主线装配顺序（越靠后越先裁）：传入顺序是注册表顺序，
            # 不是重要性顺序 —— 不传就会裁掉"注册得晚"的工具，而不是"这一轮用不到"的。
            # 【2026-12-14 会话上下文重构】L0 工具 schema 预算（CP_L0_TOOL_BUDGET=1 才生效）：
            # 小窗口线（assistant 16K：工具 5.3K = 34%）先做预算化，再谈压缩阈值。
            _budget_tokens = None
            try:
                from agent.context import l0_budget as _l0_budget
                if _l0_budget.enabled():
                    _w_l0 = _resolve_context_window()
                    if _w_l0:
                        _budget_tokens = _l0_budget.tool_budget_for_window(_w_l0)
            except Exception:  # noqa: BLE001 预算不可用 ⇒ 不裁（保持旧行为）
                _budget_tokens = None
            tool_defs = prune_tool_defs(
                tool_defs, _prune_ctx, budget_tokens=_budget_tokens,
                budget_order=_whitelist) or tool_defs
        except Exception:  # noqa: BLE001 裁剪失败用未裁剪版
            pass
        _chars = sum(len(str(d)) for d in (tool_defs or []))
        # token 数**实测**（tiktoken cl100k_base，与 `LLMMonitor.estimate_tokens`、
        # 与审计报告同一口径）：不再用「字符÷3」估算 —— 那个口径会把主线 26 个工具
        # 的真实 6,757 token 说成 ~5.2k。测不了（缺 tiktoken）就明说"未测"，
        # 绝不退回另一种口径冒充同一个数字。
        _tokens = None
        try:
            from agent.tools_prompt_guard import count_tool_defs_tokens as _count_tok
            _tokens = _count_tok(tool_defs)
        except Exception as _te:  # noqa: BLE001 计量失败不影响工具集本身
            logger.debug("[workbench][SSE] 工具集 token 实测不可用: %s", _te)
        logger.info("[workbench][SSE] 工具集: %s -> %d 个, %d 字符, %s",
                    _sel_note, len(tool_defs or []), _chars,
                    ("%d token(cl100k)" % _tokens) if _tokens is not None
                    else "token 未实测（缺 tiktoken）")
    except Exception as _e:
        logger.debug("[workbench][SSE] 工具定义加载失败（无工具可用）: %s", _e)

    # ── DSML 根因防线：提示词宣传 与 tools 下发 对齐（唯一收口）──
    # 走到这里 `tool_defs` 才最终确定（可能是 None：加载失败 / 主线返回空白名单）。
    # `tools_prompt_guard` 会把"宣传了工具但本轮不发 tools"就地中和，并记
    # `event=tools_prompt_mismatch`；两侧口径从此由同一个函数保证。
    try:
        from agent.tools_prompt_guard import align_system_prompt_with_tools as _align_sp
        SYSTEM_PROMPT, _ = _align_sp(
            SYSTEM_PROMPT, bool(tool_defs),
            site="plugins.chat.workbench_sse",
            tools_count=len(tool_defs or []),
        )
    except Exception as _ge:  # noqa: BLE001 守卫异常不得弄坏工作台
        logger.debug("[workbench][SSE] 工具一致性守卫异常（按原样继续）: %s", _ge)

    # ── E1-1 计划模式：稳定块前置（跨轮不变，不进易变尾簇）──
    # 只追加"只读调研、先出计划"的工作方式约束；权限/审批/沙箱**不因它改变**。
    try:
        from agent.context.plan_mode import system_directive as _plan_directive
        _plan_block = _plan_directive(session_id)
        if _plan_block:
            SYSTEM_PROMPT = _plan_block + "\n\n" + SYSTEM_PROMPT
    except Exception as _pe2:  # noqa: BLE001 计划提示注入失败不影响对话
        logger.debug("[workbench][SSE] 计划模式提示注入失败: %s", _pe2)

    # ── E1-2b 目标：稳定块追加（与计划模式同一位置；active 才注入）──
    try:
        from agent.context.goal import system_directive as _goal_directive
        _goal_block = _goal_directive(session_id)
        if _goal_block:
            SYSTEM_PROMPT = SYSTEM_PROMPT + "\n\n" + _goal_block
    except Exception as _ge2:  # noqa: BLE001 目标提示注入失败不影响对话
        logger.debug("[workbench][SSE] 目标提示注入失败: %s", _ge2)

    # ── 2026-12-27 #149 工作模式（自动）：稳定块追加（仅 auto 注入）──
    try:
        from agent.context.work_mode import system_directive as _wm_directive
        _wm_block = _wm_directive(session_id)
        if _wm_block:
            SYSTEM_PROMPT = SYSTEM_PROMPT + "\n\n" + _wm_block
    except Exception as _wme2:  # noqa: BLE001 工作模式提示注入失败不影响对话
        logger.debug("[workbench][SSE] 工作模式提示注入失败: %s", _wme2)

    # ══════════════════════════════════════════════════════════════════════
    #  上下文预算与单次回复上限（2026-10-02：让工作台真正吃到面板上的旋钮）
    # ══════════════════════════════════════════════════════════════════════
    # 【此前的问题】本路径把 `max_tokens=2048` **写死**在请求里、历史写死"最近 8 条"：
    #   面板上把「单次回复」调到 16384、「上下文最大 Token」调到 131072，对**主 UI 的
    #   对话链路**毫无作用（那条路才是用户天天在用的）。实测：回复被卡在模型的 1/192。
    # 【现在】两个数字都从同一份口径推出来（agent/chat_limits.py）：
    #   max_tokens = 配置优先 + 模型档位下限 + 硬上限收敛；
    #   历史预算   = 窗口 − 系统提示 − 工具 schema − max_tokens − 余量。
    # 【为什么在这里算】工具 schema 是窗口里最大的一块（实测主线 26 个 ≈ 6.7k token），
    #   必须等它确定后再算预算，否则预算是假的。
    from agent.chat_limits import resolve_context_budget as _resolve_ctx_budget

    _stream_max_tokens = _resolve_stream_max_tokens(model)
    _window_tokens = _resolve_context_window()
    _system_tokens = 0
    _counter_for_budget = None
    try:
        _counter_for_budget = _get_counter_or_none()
        if _counter_for_budget is not None:
            _system_tokens = int(_counter_for_budget.count(SYSTEM_PROMPT))
    except Exception:  # noqa: BLE001 系统提示计量失败按 0 计（预算略保守）
        _system_tokens = 0
    # 固定开销 = 工具 schema + 系统提示。
    # 【2026-11-08】检索/技能片段**不再算固定开销**：它已随最后一条用户消息下发，
    #   由下面的 _select_within_budget 按消息计（再算一遍 = 同一段文字占两次预算）。
    _overhead = int(_tokens or 0) + _system_tokens
    _budget = _resolve_ctx_budget(
        _window_tokens, overhead_tokens=_overhead, max_output_tokens=_stream_max_tokens)
    loop_messages, _dropped, _used = _select_within_budget(
        messages, _budget, _get_counter_or_none())
    # 【2026-10-03 审计 P2-2】窗口不可得（budget=0）时 _select_within_budget 会**原样返回**，
    #   而 messages 现在是"全会话（软上限 400 条）" ⇒ 实际行为从"8 条"变成"最多 400 条"，
    #   与注释里"保持原行为"不符，且可能超窗/推高成本。故显式回落到原行为的条数上限。
    if _budget <= 0 and len(loop_messages) > _FALLBACK_HISTORY_MESSAGES:
        loop_messages = loop_messages[-_FALLBACK_HISTORY_MESSAGES:]
        _dropped = len(messages) - len(loop_messages)
        logger.info("[workbench][SSE] 窗口不可得：回落原行为（最近 %d 条），丢弃 %d 条",
                    _FALLBACK_HISTORY_MESSAGES, _dropped)
    # 【E0-2④ · 2026-11-26】把"这次真的装了多少 token"交给 token-meter
    #   （memory/token_meter.py）：压缩触发与 /api/context/status 读的是**同一份读数**，
    #   不再靠"记忆池最近 200 条"去猜真实装配量。只在装配量可得时记（宁缺不造）。
    if _window_tokens and _used is not None:
        try:
            from memory import token_meter as _token_meter
            _token_meter.record(
                session_id,
                prompt_tokens=(int(_system_tokens) + int(_tokens or 0) + int(_used)),
                window_tokens=_window_tokens,
                source="chat",
                overhead_tokens=int(_system_tokens) + int(_tokens or 0),
                history_tokens=int(_used))
        except Exception as _tm_e:  # noqa: BLE001 读数失败绝不影响对话
            logger.debug("[workbench][SSE] token-meter 记录失败: %s", _tm_e)
    logger.info(
        "[workbench][SSE] 上下文预算: 窗口=%s 系统提示=%d 工具=%s 回复上限=%d ⇒ 历史预算=%d；"
        "保留 %d/%d 条（丢弃 %d 条，%s token）",
        _window_tokens or "不可得", _system_tokens,
        ("%d token" % _tokens) if _tokens is not None else "未测",
        _stream_max_tokens, _budget, len(loop_messages), len(messages), _dropped,
        ("%d" % _used) if _used is not None else "未测")
    # 把"这次到底带了多少上下文"变成**可见的**一步（此前完全不可观测，
    # 用户只能靠猜"为什么它忘了我刚说的话"）
    yield _sse({
        "type": "thinking", "id": "context-budget", "title": "上下文装配",
        "detail": ("窗口 %s · 系统提示 %d tok · 工具 %s · 回复上限 %d ⇒ 历史预算 %d；"
                   "带入 %d 条（丢弃 %d 条%s）") % (
            _window_tokens or "不可得", _system_tokens,
            ("%d tok" % _tokens) if _tokens is not None else "未测",
            _stream_max_tokens, _budget, len(loop_messages), _dropped,
            ("，%d tok" % _used) if _used is not None else ""),
        "status": "done",
        # 【2026-10-14 对齐 DSH】结构化读数：上下文面板的「上下文已用」三档
        # （系统提示词 / 工具定义 / 对话消息）直接取这里，避免前端解析 detail 文本。
        "meta": {
            "window_tokens": _window_tokens or None,
            "system_tokens": _system_tokens,
            "tools_tokens": int(_tokens) if _tokens is not None else None,
            "history_tokens": int(_used) if _used is not None else None,
            "budget_tokens": _budget,
            "kept": len(loop_messages),
            "dropped": _dropped,
        }})

    # ── 单次发送**告警**（只告警不截断，与 /api/chat 同一产品决定）──
    try:
        _send_limit = int(_cfg_get("memory", "per_message_send_limit", 8192) or 0)
    except Exception:  # noqa: BLE001 配置读不到 ⇒ 不告警（不是错误）
        _send_limit = 0
    _input_tokens_est = None
    if _send_limit and _counter_for_budget is not None:
        try:
            _input_tokens_est = int(_counter_for_budget.count(question))
        except Exception:  # noqa: BLE001
            _input_tokens_est = None
    if _input_tokens_est is not None and _input_tokens_est > _send_limit:
        logger.warning(
            "[workbench][SSE] 单条消息超过「单次发送」告警阈值: %d > %d tokens"
            "（仅告警，未截断原文）", _input_tokens_est, _send_limit)
        yield _sse({
            "type": "thinking", "id": "send-limit", "title": "消息超过告警阈值",
            "detail": ("本条 %d tok > 阈值 %d tok —— **未截断**，原文已完整发出；"
                       "阈值可在「上下文」面板调整") % (_input_tokens_est, _send_limit),
            "status": "done"})

    # ── 响应缓存（可选；默认关）───────────────────────────────────────
    # 【为什么默认关】这是"同一问题重复问"的加速器，不是正确性机制：只有
    #   「轻量档 + 单轮无历史 + 未注入检索 + 本轮没有工具调用」的纯文本答案才会被
    #   写入；命中时整轮跳过模型调用。其余路径（检索 / 完整 / 多轮 / 带工具）一律
    #   不读不写 —— 它们的结果依赖会话状态，缓存即错答。
    #   缓存是进程级、TTL 1h，跨测试会互相污染，故必须显式 CHAT_RESPONSE_CACHE=1。
    _cache_key = None
    _cache_hit_text = None
    try:
        _cache_on = str(os.environ.get("CHAT_RESPONSE_CACHE", "0")).strip().lower() in (
            "1", "true", "yes", "on")
    except Exception:  # noqa: BLE001 环境变量异常按关闭处理
        _cache_on = False
    if _cache_on and mode == "plain" and len(loop_messages) == 1 and not _retrieval_text:
        try:
            import hashlib as _hl
            _sp_digest = _hl.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:8]
            # 键含：模式 / 模型 / 系统提示指纹 / 工具集大小 / 问题原文。
            # 工具集大小进键：同一问题在不同工具集下答案可能不同（模型会据此决定是否调工具）。
            _cache_key = "workbench|%s|%s|%s|%d|%s|%s" % (
                mode, model, _sp_digest, len(tool_defs or []),
                _sel_reasoning or "default", question.strip())
        except Exception:  # noqa: BLE001 键构造失败 ⇒ 不缓存（不影响对话）
            _cache_key = None

    # 【2026-10-13】原为 4、后 8：大任务（如"修评估集"）往往要十几轮只读勘察才动手，
    #   8 轮仍是"做一半被硬停"，用户看到的就是"继续不下去"。参照 DSH：**做够为止**，
    #   只保留一个很高的安全上限 + 墙钟预算（见下），不再用个小数字卡住真任务。
    max_tool_rounds = 40
    emitted = False
    seq = 0
    #: 最后一轮是否还在发工具调用（= 因轮次上限退出，而非自然结束）
    _last_round_had_tools = False
    #: 最后一轮外发的可见正文字符数（=0 表示这一轮没有可读产出）
    _last_round_text_chars = 0
    # ── 异常 B 证据链（TASK-01 §3 修复 B）：本轮流式的可诊断状态 ──
    # 修复前这些信息**一个都没留**，只有一句"（模型未返回内容）"文案。
    _stream_started = time.time()
    #: 【2026-10-14 对齐 DSH】会话统计三读数（本轮流内累计）
    #:   模型用时 = 各轮 LLM 流式调用耗时之和；工具调用用时 = 各次工具执行耗时之和；
    #:   首 token 平均 = 本轮**第一次** LLM 调用收到首个非空文本片段的耗时。
    _model_ms = 0.0
    _tool_ms = 0.0
    _ttft_ms = None
    _last_finish_reason = ""
    _saw_tool_calls = False
    #: 本轮**真实执行过**的工具名（2026-12-05：与预算 shadow 的 would_drop 对拍，
    #: 让"被裁的永远用不到"从人眼观察变成可判读的裁决字段）。
    _used_tools: set[str] = set()
    _saw_any_payload = ""
    _stream_error = False
    #: 本轮墙钟预算（秒）：到点即不再发起新的工具轮，转为收束。
    #  DSH 式"做够为止"不能真的无界：长任务十几~几十轮是正常的，但必须有个上限兜住
    #  失控/上游卡死。15 分钟对工作台一次对话足够，超了会明确告知而不是静默中断。
    _turn_budget_s = 900.0
    _turn_deadline = _stream_started + _turn_budget_s

    # on_reasoning 是 chat_stream 的**新增可选回调**（思考过程外发）。老实现 / 测试替身
    # 可能没有该形参，直接传会 TypeError 打断对话主链路 → 先探测签名，不支持就退化为
    # 「只发工具/阶段事件」（与本次改动前行为一致）。
    def _supports_stream_param(fn, name: str) -> bool:
        try:
            import inspect
            params = inspect.signature(fn).parameters
            if name in params:
                return True
            return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            return False

    _reasoning_supported = _supports_stream_param(getattr(llm, "chat_stream", None), "on_reasoning")
    _effort_supported = _supports_stream_param(getattr(llm, "chat_stream", None), "reasoning_effort")
    _extra_body_supported = _supports_stream_param(getattr(llm, "chat_stream", None), "extra_body")

    _ask_raised = False   # 跨轮：ask 一提就终止（见工具循环里的同名判断）
    # ── 轮内工具结果累计预算（2026-12-15；agent/context/in_turn_budget.py）──
    #   开关 CP_IN_TURN_TOOL_BUDGET=off(默认)/shadow/on；阈值复用 window_policy 的 L1。
    #   每轮工具结果回传后检查一次：超阈值就把较早的 tool 结果折叠成占位，保留最近几 条。
    _in_turn_mode = "off"
    _in_turn_threshold = 0
    _in_turn_trigger = 0
    try:
        from agent.context import in_turn_budget as _in_turn_budget
        _in_turn_mode = _in_turn_budget.mode()
        if _in_turn_mode != "off":
            _in_turn_threshold = _in_turn_budget.threshold_for(
                _window_tokens, _stream_max_tokens)      # 折叠目标（L1）
            _in_turn_trigger = _in_turn_budget.trigger_threshold_for(
                _window_tokens, _stream_max_tokens)      # 触发线（L2，缓存友好）
    except Exception as _itb_setup_e:  # noqa: BLE001 预算不可用 ⇒ 保持旧行为
        logger.debug("[workbench][SSE] 轮内预算初始化跳过: %s", _itb_setup_e)
        _in_turn_mode = "off"
        _in_turn_threshold = 0
        _in_turn_trigger = 0
    try:
        for round_idx in range(max_tool_rounds + 1):
            if _task_cancel_requested():
                yield _sse({"type": "thinking", "id": "task-cancel", "title": "任务已取消",
                            "detail": "任务被取消，停止继续调用模型与工具", "status": "done"})
                break
            # 墙钟预算到点：不再开新一轮工具，直接转入收束（_last_round_had_tools=True）
            if time.time() > _turn_deadline:
                logger.warning(
                    "[workbench][SSE] 本轮已达 %.0fs 墙钟预算，停止再调工具并收束",
                    _turn_budget_s)
                _last_round_had_tools = True
                break
            # 本轮收集到的工具调用（name, args_json, reasoning_content）
            collected_tools = []
            _last_round_text_chars = 0
            _round_text_parts: list = []

            def _on_tool_call(tool_name, args_json, reasoning_content=""):
                logger.info("[workbench][SSE] 模型工具调用: %s %s", tool_name, args_json[:120])
                collected_tools.append((tool_name, args_json, reasoning_content))

            # 思考过程（DeepSeek reasoning_content）实时外发：累积增量按分片
            # 推成 thinking 事件，前端「思考过程」开关打开时即可逐段看到推理。
            reasoning_parts: list = []
            reasoning_sent = 0

            def _on_reasoning(piece):
                if piece:
                    reasoning_parts.append(piece)

            # 流式请求 LLM（每轮都带工具定义，工具结果已回传到 loop_messages）
            #
            # 🔴 DSML 根因防线：原实现是 `tools=tool_defs if round_idx == 0 else None`
            #   —— 第 1 轮起就不再下发 tools，但提示词（SYSTEM_PROMPT）从第 1 轮起
            #   完全没变，仍然向模型宣告"有工具"。实测该不一致会让上游退回 DSML
            #   文本协议（标记被当正文返回）。而且这在语义上也是缺陷：本循环声明
            #   "上限 4 轮工具循环（防死循环）"，只首轮带 tools 会让第 2~4 轮
            #   **永远不可能**发起工具调用，那个循环等于废掉。
            #   现在每轮都带：既恢复多轮工具能力，也让"提示词宣传与 tools 下发"
            #   在每个轮次都一致。轮数上限仍由 max_tool_rounds 兜住，不会死循环。
            stream_kwargs = dict(
                messages=loop_messages,
                system_prompt=SYSTEM_PROMPT,
                # 【2026-10-02】原先写死 2048：面板上的「单次回复」对主 UI 无效，
                # 回复被卡在模型的 1/192。现与编排层同一份口径（配置驱动）。
                max_tokens=_stream_max_tokens,
                temperature=0.7,
                on_tool_call=_on_tool_call,
                tools=tool_defs,
            )
            if _reasoning_supported:
                stream_kwargs["on_reasoning"] = _on_reasoning
            # 会话级推理等级（DSH 同款按钮）：off = thinking disabled；low/high/max 走
            # DeepSeek Chat Completions 的 reasoning_effort + 显式 thinking.enabled。
            if _sel_reasoning and _effort_supported:
                if _sel_reasoning == "off":
                    if _extra_body_supported:
                        stream_kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
                else:
                    stream_kwargs["reasoning_effort"] = _sel_reasoning
                    if _extra_body_supported:
                        stream_kwargs["extra_body"] = {"thinking": {"type": "enabled"}}
            _llm_t0 = time.time()
            _llm_first_piece_at = None
            # 命中缓存 ⇒ 整轮不调模型，把缓存文本按片外发（下游事件/落库流程不变）
            _cache_used = False
            if _cache_key and round_idx == 0:
                try:
                    from agent.llm_response_cache import llm_cache as _llm_cache
                    _cached_text = _llm_cache.get(_cache_key)
                except Exception as _ce:  # noqa: BLE001 缓存故障不得挡住对话
                    _cached_text = None
                    logger.debug("[workbench][SSE] 响应缓存读取失败: %s", _ce)
                if _cached_text:
                    _cache_hit_text = _cached_text
                    _cache_used = True
                    yield _sse({
                        "type": "thinking", "id": "cache",
                        "title": "命中本地响应缓存",
                        "detail": ("同一问题（轻量档 / 单轮 / 无检索 / 无工具）此前已答过，"
                                   "本轮未调用模型"),
                        "status": "done"})
            if _cache_used:
                _pieces = (_cache_hit_text[i:i + 80]
                           for i in range(0, len(_cache_hit_text), 80))
            else:
                # 【2026-11-08 · 复用对话前缀】把**这一轮真正发出去的前缀**登记一份，供压缩
                #   侧复用（agent/chat_prefix.py）。开关关闭 ⇒ 不登记，零行为变化。
                #   必须登记 stream_kwargs 的那两个活对象：工具循环后几轮 messages 还会 append，
                #   而 record() 内部会复制快照，所以后一轮登记会覆盖成"最后真正发出去的那一份"。
                try:
                    from agent import chat_prefix as _chat_prefix
                    if _chat_prefix.enabled():
                        _chat_prefix.record(
                            session_id, SYSTEM_PROMPT, tool_defs, loop_messages,
                            window_tokens=_window_tokens or 0,
                            model=str(getattr(llm, "model", model) or ""))
                except Exception as _pe:  # noqa: BLE001 登记失败不得影响对话主链路
                    logger.debug("[workbench][SSE] 对话前缀登记失败: %s", _pe)
                try:
                    from agent.tasks import hooks as _task_hooks
                    _pieces = _task_hooks.trace_llm_stream(
                        lambda: llm.chat_stream(**stream_kwargs), round_idx,
                        str(getattr(llm, "model", model) or ""))
                except Exception:  # noqa: BLE001
                    _pieces = llm.chat_stream(**stream_kwargs)
            for text_piece in _pieces:
                if _task_cancel_requested():
                    break
                if text_piece and _llm_first_piece_at is None:
                    _llm_first_piece_at = time.time()
                # 先把新增的推理增量作为 thinking 事件推给前端（思考过程可见）
                if len(reasoning_parts) > reasoning_sent:
                    delta_reasoning = "".join(reasoning_parts[reasoning_sent:])
                    reasoning_sent = len(reasoning_parts)
                    yield _sse({"type": "thinking", "id": "reasoning",
                                "title": "思考过程", "detail": delta_reasoning,
                                "status": "running"})
                if not text_piece:
                    continue
                # ── 兜底消毒闸（防御性第二道防线，不是主要修法）──
                # 主要修法在解析层（agent/dsml_adapter，把标记变成结构化 tool_calls）；
                # 这里只保证"万一还有残留"，用户可见出口不留标记。
                # 注意局限：本闸按 chunk 判定，**跨 chunk 被切开的标记**由
                # memory/llm_service.py::chat_stream 里的 DSMLStreamGuard 负责。
                if len(_saw_any_payload) < 200:
                    _saw_any_payload += text_piece[: 200 - len(_saw_any_payload)]
                try:
                    from agent.dsml_adapter import sanitize_visible_text as _sanitize
                    text_piece, _n_leak = _sanitize(text_piece)
                    if _n_leak:
                        logger.warning(
                            "event=dsml_leak_blocked source=workbench_sse stripped=%d", _n_leak)
                except Exception as _san_e:  # noqa: BLE001 消毒闸异常不得打断流
                    logger.debug("[workbench][SSE] 兜底消毒闸异常: %s", _san_e)
                if not text_piece:
                    continue
                seq += 1
                emitted = True
                _last_round_text_chars += len(text_piece)
                _round_text_parts.append(text_piece)
                yield _sse({"type": "chunk", "text": text_piece, "seq": seq})

            _model_ms += (time.time() - _llm_t0) * 1000.0
            if _ttft_ms is None and _llm_first_piece_at is not None:
                _ttft_ms = (_llm_first_piece_at - _llm_t0) * 1000.0

            # 收尾：本轮推理已全部外发 → 标记思考过程完成
            if reasoning_sent:
                yield _sse({"type": "thinking", "id": "reasoning",
                            "title": "思考过程", "detail": "", "status": "done"})
                reasoning_parts, reasoning_sent = [], 0

            # 无工具调用 → 生成完成，退出循环
            if not collected_tools:
                _last_round_had_tools = False
                # 写缓存：只有「首轮就自然结束」的纯文本答案值得存（有工具调用的轮次
                # 结果依赖工具当时返回什么，缓存它会给出过期事实）。
                if (_cache_key and not _cache_used and round_idx == 0
                        and "".join(_round_text_parts).strip()):
                    try:
                        from agent.llm_response_cache import llm_cache as _llm_cache
                        _llm_cache.put(_cache_key, "".join(_round_text_parts))
                    except Exception as _ce:  # noqa: BLE001 缓存写入失败不影响回答
                        logger.debug("[workbench][SSE] 响应缓存写入失败: %s", _ce)
                break
            _last_round_had_tools = True
            _saw_tool_calls = True

            # ── 执行工具并回传结果 ──
            # 【2026-10-13 修「反复重调同一批工具 / 没两句就断」】OpenAI/DeepSeek 的消息结构要求：
            #   **一条** assistant 消息承载本轮**全部** tool_calls，随后每个 tool_call_id 各一条
            #   tool 消息。原实现把每个工具拆成 "assistant(只含该工具)+tool" 成对追加 —— 多工具
            #   轮次的消息序列不合法，模型据此**反复重发同一批工具调用**，轮次耗尽后只留下残句。
            from agent.tools import call as _tool_call
            _tool_calls_msg: list = []
            _tool_results: list = []
            _tool_reasoning = ""
            for _ti, (tname, targs_json, reasoning) in enumerate(collected_tools):
                if _task_cancel_requested():
                    yield _sse({"type": "thinking", "id": "task-cancel",
                                "title": "任务已取消", "detail": "取消后不再执行剩余工具",
                                "status": "done"})
                    break
                seq += 1
                emitted = True
                _used_tools.add(str(tname))
                yield _sse({"type": "thinking", "id": f"tool-real-{tname}", "title": f"工具调用：{tname}",
                            "detail": f"参数: {targs_json[:120]}", "status": "running"})
                # 解析参数并执行
                tool_result = ""
                _tool_ok = True          # 终态：异常/失败在下面显式翻转（别让崩溃被记成成功）
                _tool_err = ""
                _tool_t0 = time.time()
                try:
                    import json as _json
                    targs = _json.loads(targs_json) if targs_json else {}
                    if not isinstance(targs, dict):
                        targs = {"args": targs}
                    # 【2026-11-08 Operator 要求】对话里触发的审批**在对话内弹窗裁决**，
                    # 不进审批收件箱待办：这段里挂的单会被标成 origin=inline_chat
                    # （见 agent/approval_surface），/api/approval/pending 默认不列它们。
                    from agent.approval_surface import inline_surface
                    with inline_surface():
                        tool_result = _tool_call(tname, **targs)
                    # 统一序列化结果（dict → json 字符串）
                    if isinstance(tool_result, (dict, list)):
                        tool_result = _json.dumps(tool_result, ensure_ascii=False, default=str)
                    else:
                        tool_result = str(tool_result)
                except Exception as _te:
                    logger.error("[workbench][SSE] 工具执行失败 %s: %s", tname, _te)
                    _tool_ok = False
                    _tool_err = type(_te).__name__
                    tool_result = f"工具执行失败: {_te}"
                finally:
                    _elapsed_ms = (time.time() - _tool_t0) * 1000.0
                    _tool_ms += _elapsed_ms
                    # 【P1 tool-usage-ledger-empty】真实执行点补记台账（stage=tool）：
                    # 对话链路不走 ToolCalling，不在这记就永远没有工具用量。
                    _record_tool_usage(tname, tool_result, _elapsed_ms,
                                       ok=_tool_ok, error_code=_tool_err)
                # 【P0-A 2026-10-12】人工审批边界：把『等待审批 / 被否决』从**工具结果 JSON**
                #   提升为**独立 SSE 事件**。此前它只藏在回传给模型的 result 里 ⇒ 界面既不显示
                #   "等待人工审批"、也不显示"审批超时/被否决"，用户看到的是"模型答到一半不动了"。
                #   这里只做**识别与上报**，不改变工具结果本身（模型仍按原口径收到 guidance）。
                # 交互边界（审批/提问/交付）：统一提升为独立 SSE 事件
                for _side_evt in tool_side_events(tool_result, tname):
                    if _side_evt.get("type") == "ask":
                        _ask_raised = True
                    yield _sse(_side_evt)
                _call_id = f"call_{tname}_{_ti}"
                _tool_calls_msg.append({
                    "id": _call_id,
                    "type": "function",
                    "function": {"name": tname, "arguments": targs_json},
                })
                _tool_results.append((_call_id, tool_result))
                if reasoning and not _tool_reasoning:
                    _tool_reasoning = reasoning
                # 展示工具完成状态（含结果摘要）
                yield _sse({"type": "thinking", "id": f"tool-real-{tname}", "title": f"工具调用：{tname}",
                            "detail": f"结果: {tool_result[:100]}", "status": "done"})
            # 本轮全部工具执行完 ⇒ 按合法结构一次性回传：
            #   一条 assistant(tool_calls=全部) + 每个 tool_call_id 一条 tool。
            if _tool_calls_msg:
                _assistant_tool_msg = {
                    "role": "assistant",
                    # 本轮模型在调工具前外发的正文也要一并回传（否则历史失真、模型重复解释）
                    "content": "".join(_round_text_parts),
                    "tool_calls": _tool_calls_msg,
                    # 【2026-10-13 线上实测 400】DeepSeek thinking 模式**强制**要求带 tool_calls 的
                    # assistant 消息回传 reasoning_content：缺键时下一轮直接
                    # 400 'The reasoning_content in the thinking mode must be passed back to the API'。
                    # 这就是「调一次工具后就再也接不下去、只留一句残句」的根因 —— 必须**始终带键**
                    # （本轮确实没有推理内容时也带空串，而不是省略）。
                    "reasoning_content": _tool_reasoning,
                }
                loop_messages.append(_assistant_tool_msg)
                for _call_id, _res in _tool_results:
                    loop_messages.append({
                        "role": "tool",
                        "tool_call_id": _call_id,
                        "content": _res[:4000],
                    })
                # 【2027-01-01 任务台账 Phase 2】每批工具结束写消息检查点（旁路；失败不影响对话）
                try:
                    from agent.tasks import hooks as _task_hooks
                    _task_hooks.write_llm_checkpoint(round_idx, loop_messages)
                except Exception:  # noqa: BLE001
                    pass
                # ── 轮内工具结果累计预算检查（默认关；shadow 只观测）──
                if _in_turn_mode != "off" and _in_turn_threshold > 0:
                    try:
                        _folded_msgs, _itb_info = _in_turn_budget.fold_tool_results(
                            loop_messages, base_tokens=_overhead,
                            threshold_tokens=_in_turn_threshold,
                            trigger_tokens=_in_turn_trigger,
                            keep_recent_n=_in_turn_budget.keep_recent(),
                            mode=_in_turn_mode)
                        _itb_n = int(_itb_info.get("folded") or 0)
                        _itb_would = int(_itb_info.get("would_fold") or 0)
                        if _in_turn_mode == "on" and _itb_n:
                            loop_messages = _folded_msgs
                        if _itb_n or (_in_turn_mode == "shadow" and _itb_would):
                            logger.info(
                                "[workbench][SSE] 轮内工具预算 %s: 第 %d 轮折叠 %d 条"
                                "（would=%d），估算 %d -> %d token（触发 L2=%d，目标 L1=%d，保留最近 %d 条）",
                                _in_turn_mode, round_idx, _itb_n, _itb_would,
                                int(_itb_info.get("estimated_before") or 0),
                                int(_itb_info.get("estimated_after") or 0),
                                int(_itb_info.get("trigger_tokens") or _in_turn_trigger),
                                _in_turn_threshold, int(_itb_info.get("keep_recent") or 0))
                            yield _sse({
                                "type": "thinking", "id": "in-turn-budget",
                                "title": ("轮内工具结果折叠" if _in_turn_mode == "on"
                                          else "轮内工具结果预算（shadow）"),
                                "detail": ("第 %d 轮：估算 %d token 超 L2 触发线=%d，%s %d 条较早工具结果"
                                           "（折到 ≤ L1=%d，保留最近 %d 条）" % (
                                               round_idx,
                                               int(_itb_info.get("estimated_before") or 0),
                                               int(_itb_info.get("trigger_tokens") or _in_turn_trigger),
                                               "折叠" if _in_turn_mode == "on" else "计划折叠",
                                               (_itb_n if _in_turn_mode == "on" else _itb_would),
                                               _in_turn_threshold,
                                               int(_itb_info.get("keep_recent") or 0))),
                                "status": "done"})
                    except Exception as _itb_e:  # noqa: BLE001 预算失败不得打断对话
                        logger.debug("[workbench][SSE] 轮内工具预算跳过: %s", _itb_e)
            # ask 已提出 ⇒ 本轮到此结束：不再开下一轮模型，也不做"收束"补话
            # （补话会让用户看到「我已经问你了…」这种与卡片重复的正文）。
            if _ask_raised:
                logger.info("[workbench][SSE] 结构化提问已提出，本轮结束等待回答")
                break
    except Exception as _e:
        _stream_error = True
        logger.error("[workbench][SSE] LLM 流式生成异常: %s", _e)
        err_text = f"\n\n> ⚠️ LLM 调用失败：{_e}\n> 请检查 .env 中 LLM_API_KEY / LLM_MODEL 配置。"
        seq += 1
        emitted = True
        # 【2026-10-03 审计 P1-1】兜底文案**不是模型产出**，必须打标记：
        #   路由层据此把它排除在"长期记忆"之外 —— 否则一条"LLM 调用失败"会进记忆、
        #   参与后续压缩与召回（实测探针：错误文案确实被写进 _memory）。
        yield _sse({"type": "chunk", "text": err_text, "seq": seq, "synthetic": True})

    # ── 收束：轮次用尽仍在调工具 / 最后一轮没有可见正文 ⇒ 强制一次「无工具收束」──
    #   【2026-10-13 修「只回一句就不继续」】此前循环退出后直接结束：若模型把可见
    #   正文都用在第一轮（"明白，先做只读勘察"），之后每轮只发工具调用，用户看到的
    #   就只有那句开头、且没有任何"为什么停"的交代。这里补一次**不带 tools** 的收束，
    #   让最后一屏总有模型对当前进度的结论与下一步；收束仍为空则交给既有兜底文案。
    if (not _stream_error and not _ask_raised and not _task_cancel_requested()
            and (_last_round_had_tools or _last_round_text_chars == 0)):
        if _last_round_had_tools:
            yield _sse({"type": "thinking", "id": "tool-round-cap",
                        "title": "工具轮次已达上限",
                        "detail": ("已用满 %d 轮工具调用，正在让模型收束当前结论与下一步"
                                   "（可回复「继续」接着做）") % max_tool_rounds,
                        "status": "done"})
        _synth_emitted = False
        # 收束时明确要"用正文回答、不要工具标记"：不加这句时模型常在收尾处又吐一个
        # 文本协议工具标记（可见正文以 '<' 断尾，实测两次），用户看到的仍像"断掉"。
        _synth_messages = list(loop_messages) + [{
            "role": "user",
            "content": "（系统提示）请直接用中文给出你目前的结论与下一步计划，"
                       "不要再调用工具，也不要输出任何工具调用标记。",
        }]
        try:
            for _synth_piece in llm.chat_stream(
                    messages=_synth_messages, system_prompt=SYSTEM_PROMPT,
                    max_tokens=_stream_max_tokens, temperature=0.7):
                if not _synth_piece:
                    continue
                # 同一道兜底消毒闸：可见出口不留 DSML 标记
                try:
                    from agent.dsml_adapter import sanitize_visible_text as _sanitize2
                    _synth_piece, _ = _sanitize2(_synth_piece)
                except Exception:  # noqa: BLE001
                    pass
                if not _synth_piece:
                    continue
                seq += 1
                emitted = True
                _synth_emitted = True
                yield _sse({"type": "chunk", "text": _synth_piece, "seq": seq})
        except Exception as _se:  # noqa: BLE001 收束失败不吞掉已有输出
            logger.error("[workbench][SSE] 收束请求失败: %s", _se)
        if not _synth_emitted and _last_round_had_tools:
            seq += 1
            emitted = True
            yield _sse({"type": "chunk",
                        "text": "\n\n（已达工具轮次上限，本轮未再产出正文；回复「继续」可接着做。）",
                        "seq": seq, "synthetic": True})

    # 【2026-10-14 对齐 DSH】把本轮读数累计进会话暂存区
    # （/api/context/status 的 session_stats / context_breakdown 读这里）
    #
    # 【2026-11-29 · 「本轮装配」摘要】上面四个 token 数只说明"多大"，不说明"装了什么"：
    #   本轮**真的下发**了几个工具（裁剪后）、历史被预算丢了几条、技能走的是哪一档 ——
    #   这三个事实只有装配方自己知道，所以在这里一并记下；面板只查表，不再自己算一遍
    #   （再算一遍就是 2026-11-08 修过的"两套统计"分裂）。
    #   注意：只记**已发生**的事实（宁缺不造）；编排链路不写这份读数，面板如实显示 —。
    _skill_layer_mode, _skill_layer_canary = "full", 0
    try:
        from agent.skills_mgmt import layered as _layered
        _skill_layer_mode = _layered.layer_mode()
        if _skill_layer_mode == "l1":
            _skill_layer_canary = len(_layered.canary_ids())
    except Exception as _sl_e:  # noqa: BLE001 读数失败绝不影响对话
        logger.debug("[workbench][SSE] 技能层读数失败: %s", _sl_e)
    # 【2026-11-29 shadow】预算"只看不裁"的账目：有就记，没有就是 None（面板/排障可查）。
    #   只在 pruner 真的回了 shadow plan 时才出现，避免把"没配预算"显示成"预算没裁"。
    _shadow_plan = (_prune_ctx.get("prune_plan") or {}) if isinstance(_prune_ctx, dict) else {}
    _tools_budget_shadow = None
    if isinstance(_shadow_plan, dict) and _shadow_plan.get("shadow"):
        _would_drop = list(_shadow_plan.get("dropped") or [])
        _tools_budget_shadow = {
            "budget": int(_shadow_plan.get("budget_tokens") or 0),
            "would_drop": _would_drop,
            "would_drop_count": len(_would_drop),
            "protected_kept": len(_shadow_plan.get("protected_kept") or []),
            "used_tokens": int(_shadow_plan.get("used_tokens") or 0),
            "applied": False,
        }
        # 【2026-12-05】判据机器化：把「会裁谁」与「本轮真用了谁」对拍。
        #   交集非空 ⇒ 这一轮就是反例（置 SHADOW=0 会让该轮直接失去能力）。
        _verdict = None
        try:
            from agent.capregistry.pruning import shadow_verdict as _shadow_verdict
            _verdict = _shadow_verdict(_would_drop, _used_tools)
            _tools_budget_shadow.update(_verdict)
            if _verdict["verdict"] == "counterexample":
                logger.warning(
                    "[workbench][SSE] 预算 shadow **反例**：本轮用了会被裁的工具 %s"
                    "（预算 %d，would_drop=%s）—— 置 SHADOW=0 前必须先保护它们",
                    _verdict["used_dropped"], _tools_budget_shadow["budget"], _would_drop)
        except Exception as _sv_e:  # noqa: BLE001 裁决失败不影响对话
            logger.debug("[workbench][SSE] shadow 裁决失败: %s", _sv_e)
        # 【2026-12-10】把本轮观测落进台账（一行一轮 JSONL，落 data/monitoring/）。
        #   为什么不能只靠上面那份 context_stats：它是纯内存、进程重启即清空 ⇒
        #   每次部署都把"累计"清零，Owner 定的「继续 shadow 攒一周」在实现上攒不住
        #   （实测 907 个部署日志里只捞到 9 轮观测）。台账是旁路：写失败只 debug。
        try:
            from agent.capregistry.pruning import record_shadow_observation as _rec_shadow
            _rec_shadow(
                budget=int(_tools_budget_shadow.get("budget") or 0),
                tool_count=len(tool_defs or []),
                would_drop=_would_drop,
                used_tools=_used_tools,
                used_tokens=int(_tools_budget_shadow.get("used_tokens") or 0),
                verdict=_verdict if isinstance(_verdict, dict) else None,
                source="chat",
            )
        except Exception as _ral_e:  # noqa: BLE001 台账写入失败绝不影响对话
            logger.debug("[workbench][SSE] shadow 台账写入失败: %s", _ral_e)
    try:
        from agent.context_stats import record_turn as _record_turn
        _record_turn(
            session_id, model_ms=_model_ms, tool_ms=_tool_ms, ttft_ms=_ttft_ms,
            breakdown={
                "window_tokens": _window_tokens or None,
                "system_tokens": _system_tokens,
                "tools_tokens": int(_tokens) if _tokens is not None else None,
                "history_tokens": int(_used) if _used is not None else None,
                "tool_count": len(tool_defs or []),
                "dropped_messages": int(_dropped or 0),
                "skill_layer_mode": _skill_layer_mode,
                "skill_layer_canary": _skill_layer_canary,
                "tools_budget_shadow": _tools_budget_shadow,
            })
    except Exception as _rs_e:  # noqa: BLE001 读数暂存失败绝不影响对话
        logger.debug("[workbench][SSE] 会话读数暂存失败: %s", _rs_e)

    yield _sse({"type": "thinking", "id": "session-stats", "title": "会话统计",
                "detail": "", "status": "done",
                "meta": {"model_ms": round(_model_ms, 1),
                         "tool_ms": round(_tool_ms, 1),
                         "ttft_ms": (round(_ttft_ms, 1) if _ttft_ms is not None else None)}})

    yield _sse({"type": "thinking", "id": "generate", "title": "生成回复", "status": "done"})

    if not emitted:
        # 空输出兜底（异常 B）。
        # 修复前这里只有文案、**没有任何结构化证据**，线上无法判断是上游空
        # choices、finish_reason=tool_calls 却没带 tool_calls，还是超时降级。
        # 现在：统一有效性判定口径 + event=llm_empty_response 结构化日志 + 明确降级文案。
        try:
            from agent.llm_response_guard import (
                is_valid_response, log_empty_response, degraded_text)
            if not is_valid_response(None, None, None):
                log_empty_response(
                    source="plugins/chat.py::_chat_stream_generator",
                    provider=str(getattr(llm, "provider", "") or ""),
                    model=str(getattr(llm, "model", "") or ""),
                    finish_reason=str(
                        getattr(llm, "_last_stream_finish_reason", "")
                        or _last_finish_reason or ""),
                    has_tool_calls=bool(_saw_tool_calls),
                    elapsed_ms=(time.time() - _stream_started) * 1000.0,
                    request_id=str(locals().get("session_id", "") or ""),
                    raw_prefix=str(_saw_any_payload),
                )
            _empty_text = degraded_text(finish_reason=str(_last_finish_reason or ""))
        except Exception as _guard_e:  # noqa: BLE001 守卫异常不得吞掉兜底文案
            logger.warning("[workbench][SSE] 空返回判定失败（使用默认文案）: %s", _guard_e)
            _empty_text = "（模型未返回内容）"
        seq += 1
        # 同上：这是"模型没返回内容"的占位文案，不是模型产出 ⇒ 不进长期记忆
        yield _sse({"type": "chunk", "text": _empty_text, "seq": seq, "synthetic": True})

    yield _sse({"type": "done"})


@bp.route("/api/prompt-lab/llm-preview", methods=["POST"])
@_require_token
def api_prompt_lab_llm_preview():
    """提示词实验室「真实接口」的后端代理（2026-10-14 修 404）。

    【为什么必须走后端】前端原先**直接 fetch 用户在面板里填的 Endpoint**：
      ① 不填就没有可用地址（面板默认值是空串，只能靠人手填）；
      ② 填成外部域名会被浏览器 CORS 挡（返回体为空 ⇒ 界面只显示 "HTTP 404："）；
      ③ 填错路径（少 /v1 之类）同样是 404 且看不出原因。
    本端点用云枢**自己已配置**的 LLM（与工作台对话同一条 .env 来源）生成，
    前端默认走它；自定义 Endpoint 仍保留给「想验证别的网关」的场景。

    请求体：{prompt, systemPrompt?, model?, maxTokens?, temperature?, topP?}
    返回：统一信封，data = {text, model, provider, temperature, topP, maxTokens, elapsedMs}

    【2026-12-17】此前只读 maxTokens：界面上的 temperature / top_p 滑块在默认
    「云枢默认 LLM」路径下完全不生效。现在三项都校验后交给 LLMService.chat；
    top_p 走 OpenAI SDK 的 extra_body 透传。model 省略时用服务端 .env 当前模型。
    """
    from flask import request as _rq
    from agent.api_envelope import ok as _ok

    data = _rq.get_json(silent=True) or {}
    system_prompt = str(data.get("systemPrompt") or "")
    prompt = str(data.get("prompt") or "")
    if not prompt.strip():
        return _ok({"text": ""}, message="缺少 prompt", status=400)
    try:
        _raw_temperature = data.get("temperature", 0.7)
        if isinstance(_raw_temperature, bool):
            raise ValueError
        _temperature = float(_raw_temperature)
        if not (0.0 <= _temperature <= 2.0):
            raise ValueError
    except (TypeError, ValueError):
        return _ok({"text": ""}, message="temperature 必须是 0–2 之间的数字", status=400)
    _raw_top_p = data.get("topP", data.get("top_p"))
    if _raw_top_p is None:
        _top_p = None
    else:
        try:
            if isinstance(_raw_top_p, bool):
                raise ValueError
            _top_p = float(_raw_top_p)
            if not (0.0 <= _top_p <= 1.0):
                raise ValueError
        except (TypeError, ValueError):
            return _ok({"text": ""}, message="topP 必须是 0–1 之间的数字", status=400)
    _preview_model = str(data.get("model") or os.environ.get("LLM_MODEL", "deepseek-v4-flash"))
    try:
        _raw_max_tokens = data.get("maxTokens")
        if _raw_max_tokens is None or _raw_max_tokens == "":
            # 缺省值走工作台同一条统一口径（配置优先 + 模型启发式 + 硬上限），
            # 不在对话/试跑入口再写死一个输出上限字面量（test_context_limits_alignment 守）。
            _max_tokens = _resolve_stream_max_tokens(_preview_model)
        elif isinstance(_raw_max_tokens, bool):
            raise ValueError
        else:
            _max_tokens = int(_raw_max_tokens)
        if not (1 <= _max_tokens <= 32768):
            raise ValueError
    except (TypeError, ValueError):
        return _ok({"text": ""}, message="maxTokens 必须是 1–32768 之间的整数", status=400)
    try:
        from memory.llm_service import LLMService
        _provider = os.environ.get("LLM_PROVIDER", "deepseek").strip().lower()
        _api_key = os.environ.get("LLM_API_KEY", "") or os.environ.get("DEEPSEEK_API_KEY", "")
        _model = _preview_model
        _base_url = (os.environ.get("LLM_BASE_URL", "")
                     or os.environ.get("DEEPSEEK_BASE_URL", ""))
        _svc = LLMService(provider=_provider, api_key=_api_key, model=_model,
                          base_url=_base_url or "")
        _started = time.perf_counter()
        # top_p 是 OpenAI 兼容请求体的顶层字段；LLMService.chat 没有单独形参，用它既有的 extra_body 口透传。
        _extra_body = {"top_p": _top_p} if _top_p is not None else None
        _text = _svc.chat([{"role": "user", "content": prompt}],
                          system_prompt=system_prompt,
                          max_tokens=_max_tokens,
                          temperature=_temperature,
                          extra_body=_extra_body)
        _elapsed_ms = int(round((time.perf_counter() - _started) * 1000))
        return _ok({"text": _text or "", "model": _model, "provider": _provider,
                    "temperature": _temperature, "topP": _top_p,
                    "maxTokens": _max_tokens, "elapsedMs": _elapsed_ms})
    except Exception as _e:  # noqa: BLE001 代理失败如实回报，前端据此给出可读错误
        _log.error("[prompt-lab][llm-preview] 代理调用失败: %s", _e)
        # 【C-6】message 会原样进响应信封；原文只进上面的 logger.error。
        return _ok({"text": ""}, message=f"{type(_e).__name__}（详见服务日志）", status=502)


def _plan_payload(session_id: str) -> dict:
    """计划模式状态 → SSE ``plan`` 事件载荷（与 /api/plan-mode/* 同一口径）"""
    try:
        from agent.context.plan_mode import get_state
        st = get_state(session_id)
    except Exception:  # noqa: BLE001 计划状态读失败不阻断对话
        st = {}
    return {
        "session_id": st.get("session_id", session_id),
        "plan_mode": bool(st.get("plan_mode")),
        "status": st.get("status", "idle"),
        "version": int(st.get("version") or 0),
        "plan": st.get("plan", ""),
        "revisions": st.get("revisions", []),
        "feedback": st.get("feedback", []),
    }


def _parse_plan_command(question: str):
    """解析 ``/plan`` 命令族；不是命令返回 ``None``，是命令返回 ``(action, arg)``

    命令刻意**不新增模型工具**（详见设计页 §2）：进入/退出/批准/拒绝/反馈都是
    确定性状态操作，走命令不会出现"模型忘了调用工具"的失败模式。
    """
    text = (question or "").strip()
    m = re.match(r"^/plan(?:\s+([\s\S]*))?$", text, re.IGNORECASE)
    if not m:
        return None
    rest = (m.group(1) or "").strip()
    if not rest:
        return ("enter", "")
    parts = rest.split(None, 1)
    sub = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("exit", "off", "quit", "leave"):
        return ("exit", arg)
    if sub in ("approve", "ok", "yes", "y"):
        return ("approve", arg)
    if sub in ("reject", "no", "n"):
        return ("reject", arg)
    if sub in ("feedback", "note", "revise"):
        return ("feedback", arg)
    if sub in ("submit", "save"):
        return ("submit", arg)
    if sub in ("rollback", "revert"):
        return ("rollback", arg)
    if sub in ("status", "state"):
        return ("status", arg)
    return ("unknown", rest)


def _last_assistant_text(session_id: str) -> str:
    """当前会话最后一条**有正文**的助手消息（``/plan submit`` 兜底路径用）"""
    try:
        from app_server import _session_mgr
        for msg in reversed(_session_mgr.get_messages(session_id, limit=0) or []):
            if msg.get("role") == "assistant" and str(msg.get("content") or "").strip():
                return str(msg["content"]).strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _plan_reply_response(session_id: str, question: str, reply: str):
    """纯状态命令的 SSE 响应：落盘一轮问答 + 回复正文 + ``plan`` 事件 + ``done``"""
    from flask import Response, stream_with_context
    try:
        from app_server import _session_mgr as _sm
        _sm.add_message(session_id, "user", question)
        _sm.add_message(session_id, "assistant", reply)
    except Exception:  # noqa: BLE001 落盘失败不影响命令结果
        pass

    def _gen():
        for i in range(0, len(reply), 8):
            yield _sse_event({"type": "chunk", "text": reply[i:i + 8]})
        yield _sse_event({"type": "plan", "plan": _plan_payload(session_id)})
        yield _sse_event({"type": "done"})

    resp = Response(stream_with_context(_gen()), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


def _record_plan_turn(session_id: str, text: str):
    """计划模式下把本轮助手回复记为一个计划版本；返回可外发的 plan 载荷或 None"""
    try:
        from agent.context.plan_mode import get_state, record_turn_plan
        if not get_state(session_id).get("plan_mode"):
            return None
        record_turn_plan(session_id, text)
        return _plan_payload(session_id)
    except Exception:  # noqa: BLE001 计划记录失败不阻断本轮回复
        return None


def _goal_payload(session_id: str) -> dict:
    """目标状态 → SSE ``goal`` 事件载荷（与 agent.context.goal 投影同口径）"""
    try:
        from agent.context.goal import get_state
        st = get_state(session_id)
    except Exception:  # noqa: BLE001 目标状态读失败不阻断对话
        st = {}
    return {
        "session_id": st.get("session_id", session_id),
        "goal_id": st.get("goal_id", ""),
        "title": st.get("title", ""),
        "why": st.get("why", ""),
        "acceptance": st.get("acceptance", []),
        "state": st.get("state", "idle"),
        "round": int(st.get("round") or 0),
        "max_rounds": int(st.get("max_rounds") or 0),
        "blocked": st.get("blocked"),
        "evidence": st.get("evidence", ""),
        "recent_events": st.get("recent_events", []),
    }


def _record_goal_turn(session_id: str, turn_id: str):
    """E1-2c：一轮收尾时记目标轮次，并给出 driver 载荷（不 active 返回 None）

    - 仅 active 目标计数；``turn_id`` 相同 ⇒ 幂等（重连/重发不重复计）；
    - 未到上限 ⇒ 带 ``auto_continue`` 与 ``next_prompt``，由前端用普通 ``sendMessage`` 续跑
      （与用户手打同一条链路：记忆/审计/权限/预算一套口径）；
    - 到上限 ⇒ ``record_round`` 已写 budget 阻塞，这里不再续跑。
    """
    try:
        from agent.context.goal import get_state, next_prompt, record_round
        st = get_state(session_id)
        if not st.get("goal_id"):
            return None
        if st.get("state") == "active":
            st = record_round(session_id, turn_id)
        payload = _goal_payload(session_id)
        if payload["state"] == "active" and payload["round"] < payload["max_rounds"]:
            payload["auto_continue"] = True
            payload["next_prompt"] = next_prompt(session_id)
        return payload
    except Exception:  # noqa: BLE001 driver 故障不阻断本轮回复
        return None


def _goal_status_line(st: dict) -> str:
    """目标状态的一行人读摘要（``/goal`` 命令回复用）"""
    if not st.get("goal_id"):
        return "当前会话没有目标。用 /goal set <标题> 或让模型调用 goal 工具创建。"
    line = "目标「%s」：%s · 轮次 %d/%d" % (
        st.get("title", ""), st.get("state", "idle"),
        int(st.get("round") or 0), int(st.get("max_rounds") or 0))
    if st.get("acceptance"):
        line += " · 验收 %d 条" % len(st["acceptance"])
    blocked = st.get("blocked") or {}
    if blocked:
        line += " · 阻塞 %s：%s" % (blocked.get("code", ""), blocked.get("reason", ""))
    return line


def merge_meta_tools(whitelist):
    """把交互原语（ask/present）并进工具白名单。

    【为什么单独一层】主线装配（`agent.lines`）是"按身份做减法"：它给出的白名单
    里没有交互面。交互原语不是身份工具，任何线上都必须可用，所以在**白名单算完
    之后**统一并进来（与 `get_tools_for_input` / `hybrid_select_tools` 的
    "截断后追加"同一口径，只是这条路径没有截断）。

    Returns:
        (新列表, 追加个数)：已存在的不重复追加；入参为空/异常时原样返回、个数 0。
    """
    try:
        names = list(whitelist or [])
    except TypeError:
        return whitelist, 0
    if not names:
        return whitelist, 0
    try:
        from agent.tool_router import META_ALWAYS_TOOLS as _META
    except Exception:  # noqa: BLE001 导入失败保持原样（宁可少补，不影响对话）
        return names, 0
    missing = [t for t in _META if t not in names]
    if not missing:
        return names, 0
    return names + missing, len(missing)


def tool_side_events(tool_result, tool_name: str = "") -> list:
    """把工具结果里的“交互边界”提升为独立 SSE 事件（**不改变结果本身**）。

    目前三类：approval（等待/被拒审批）、ask（结构化提问）、present（交付声明）。
    纯函数，便于单测；顺序与工具执行顺序一致。
    """
    if not isinstance(tool_result, str) or not tool_result.lstrip().startswith("{"):
        return []
    try:
        r = json.loads(tool_result)
    except Exception:
        return []
    if not isinstance(r, dict):
        return []
    out = []
    code = str(r.get("error_code") or "")
    if code in ("APPROVAL_REQUIRED", "APPROVAL_REJECTED"):
        out.append({
            "type": "approval",
            "tool": str(r.get("tool") or tool_name or ""),
            "status": ("pending" if code == "APPROVAL_REQUIRED" else "rejected"),
            "approvalId": str(r.get("approval_id") or ""),
            "message": str(r.get("error") or "")[:400],
        })
    elif code == "USER_INPUT_REQUIRED":
        out.append({
            "type": "ask",
            "ask": {
                "question_id": str(r.get("question_id") or ""),
                "question": str(r.get("question") or ""),
                "options": r.get("options") or [],
                "allow_multiple": bool(r.get("allow_multiple")),
                "allow_custom": bool(r.get("allow_custom", True)),
                "context": str(r.get("context") or ""),
            },
        })
    elif isinstance(r.get("presented"), list):
        out.append({
            "type": "present",
            "files": r.get("presented") or [],
            "note": str(r.get("note") or ""),
        })
    return out


def _parse_goal_command(question: str):
    """解析 ``/goal`` 命令族；不是命令返回 ``None``，是命令返回 ``(action, arg)``

    与 ``/plan`` 同构：纯状态命令不进 LLM。``set/create`` 让用户也能自己立目标
    （与模型工具共用同一状态机，见设计页 §5）。
    """
    text = (question or "").strip()
    m = re.match(r"^/goal(?:\s+([\s\S]*))?$", text, re.IGNORECASE)
    if not m:
        return None
    rest = (m.group(1) or "").strip()
    if not rest:
        return ("status", "")
    parts = rest.split(None, 1)
    sub = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("status", "state"):
        return ("status", arg)
    if sub in ("set", "create", "new"):
        return ("set", arg)
    if sub in ("pause", "stop"):
        return ("pause", arg)
    if sub in ("resume", "continue", "go"):
        return ("resume", arg)
    if sub in ("clear", "delete", "remove"):
        return ("clear", arg)
    if sub in ("accept", "criterion", "add"):
        return ("accept", arg)
    return ("unknown", rest)


def _goal_reply_response(session_id: str, question: str, reply: str):
    """目标命令的 SSE 响应：落盘一轮问答 + ``goal`` 事件 + ``done``"""
    from flask import Response, stream_with_context
    try:
        from app_server import _session_mgr as _sm
        _sm.add_message(session_id, "user", question)
        _sm.add_message(session_id, "assistant", reply)
    except Exception:  # noqa: BLE001 落盘失败不影响命令结果
        pass

    def _gen():
        for i in range(0, len(reply), 8):
            yield _sse_event({"type": "chunk", "text": reply[i:i + 8]})
        yield _sse_event({"type": "goal", "goal": _goal_payload(session_id)})
        yield _sse_event({"type": "done"})

    resp = Response(stream_with_context(_gen()), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


def workbench_turn_stream(question, session_id="", mode="plain", raw_perm="", plan_prefix=None,
                          turn_id="", resume_user_message=False, task_kind="", resume_task_id=""):
    # -*- coding: utf-8 -*-
    """可复用的一轮工作台会话（B0 会话回合入口；SSE 事件生成器）

    【为什么单独成函数】HTTP 入口 `/api/chat/stream` 与后台计划任务（agent_prompt，见
    `agent/agent_prompt_tasks.py`）必须跑**同一条**会话链路：会话装配 → LLM/工具循环 →
    消息落盘 → 计划/目标/换会话收尾。此前这些收尾逻辑都写在 route 的 `gen()` 闭包里，
    后台调用方无法复用；抽到这里后 route 只是 `yield from workbench_turn_stream(...)`。
    权限档位 / 目标会话 / 会话主线等 request 级 ContextVar 仍在本函数内绑定并 finally 复位。
    """
    try:
        from app_server import logger as _turn_log
    except Exception:  # noqa: BLE001 取不到宿主 logger 时退回模块 logger
        _turn_log = _log

    # 【2026-12-24 QuickNote 126】把本轮真实提问带进 LLM 监控记录（与 /api/chat 同口径）
    try:
        from agent.llm_monitor import set_question_context as _set_q_ctx
        _set_q_ctx(question)
    except Exception:  # noqa: BLE001 标记失败只影响监控展示，不影响对话
        pass

    # 【2026-12-29】旧会话锁定兜底（HTTP 路由 / 计划任务 / 收件箱共用）：续接会话已有内容 ⇒ 拒绝输入
    try:
        from agent.context import rollover as _rollover_input
        _block_msg = _rollover_input.input_block_message(session_id)
    except Exception:  # noqa: BLE001
        _block_msg = ""
    if _block_msg:
        yield _sse_event({"type": "error", "message": _block_msg})
        yield _sse_event({"type": "done"})
        return

    # 【2026-11-20】LLM 禁用时段：在开流前直接回一条 error + done，
    # 避免把整个对话链路（含 LLM 调用）跑起来后才在 SDK 层抛错。
    try:
        from agent.llm_idle_gate import blocked_state as _llm_blocked_state
        _idle_gate_state = _llm_blocked_state()
    except Exception:  # noqa: BLE001 闸门自身异常不得击穿流式入口（fail-open）
        _idle_gate_state = None
    if _idle_gate_state:
        yield _sse_event({"type": "error", "message": _idle_gate_state["message"]})
        yield _sse_event({"type": "done"})
        return

    # 累积流式 chunk 文本，流结束时落盘为 assistant 消息（会话持久化；
    # 客户端中途断开时 finally 仍会保存已生成的部分回复）。
    # 同时累积 thinking 步骤（思考过程 / 工具调用）：随同一条 assistant 消息落盘，
    # 使**刷新页面 / 切换会话后仍能恢复内联显示**。
    acc_parts = []
    acc_real_parts = []
    acc_steps = []
    completed = False
    # 权限档位（contextvar）：在生成器所在执行上下文里设置，工具闸门即时可见。
    _perm_token = None
    if raw_perm:
        try:
            from agent.tool_gate import set_permission_mode as _set_perm
            _perm_token = _set_perm(raw_perm)
        except Exception as _pe:  # noqa: BLE001 档位设置失败 ⇒ 回落默认，不阻断对话
            _turn_log.debug("[workbench][SSE] 设置权限档位失败（按默认 auto）: %s", _pe)
    # E1-2c：本轮 id（goal_round 幂等去重；同一流重发不会重复计数）
    _turn_id = str(turn_id or "").strip() or uuid.uuid4().hex
    # 目标工具（E1-2b）：把本次请求绑定到会话，工具据此定位"当前会话"
    _goal_session_token = None
    try:
        from agent.context.goal import bind_session as _bind_goal_session
        _goal_session_token = _bind_goal_session(session_id)
    except Exception as _gbe:  # noqa: BLE001 绑定失败不阻断对话（工具会回 ok=False）
        _turn_log.debug("[workbench][SSE] 目标会话绑定失败: %s", _gbe)
    # 计划模式命令的即时状态（如 /plan approve）：先让卡片更新，再跑本轮。
    if plan_prefix:
        yield _sse_event({"type": "plan", "plan": plan_prefix})
    # ── 会话级主线：与 Orchestrator.chat() 同一口径（口径 §33 / §43）──────────
    _line_token = None
    try:
        from agent.lines import bind_session_line as _bind_line
        from app_server import _session_mgr as _sm_line
        _line_token = _bind_line(session_id, _sm_line)
    except Exception as _le:  # noqa: BLE001 绑不上就跟随全局，不阻断对话
        _turn_log.debug("[workbench][SSE] 会话主线绑定失败（跟随全局）: %s", _le)
    # 【2026-12-27 #149】todo_write 的会话键：工作台路径没有 TraceContext ⇒
    #   显式绑定请求级会话键，避免所有会话的清单都落到 default 共享槽位。
    _todo_session_token = None
    try:
        from agent.tools import plan_tools as _plan_tools
        _todo_session_token = _plan_tools.bind_session(session_id)
    except Exception as _pte:  # noqa: BLE001 绑定失败退回默认键，不阻断对话
        _turn_log.debug("[workbench][SSE] todo 会话键绑定失败: %s", _pte)
    # ── 【2027-01-01 任务台账 Phase 1】工作台回合 = 一个任务 ──────────────
    # 默认关（CP_TASK_LEDGER_ENABLED）；开启后 create -> start -> 步骤挂钩（tools.call /
    # chat_with_steps）-> finally 收口（complete/cancel/fail）。任何台账故障 fail-soft：
    # 不中断流式输出、不改回答内容、不改变任何既有 SSE 事件。
    _task_ctx = {}
    try:
        from agent.tasks import hooks as _task_hooks
        if resume_task_id:
            _task_ctx = _task_hooks.attach_workbench_task(str(resume_task_id), session_id) or {}
        else:
            _task_ctx = _task_hooks.begin_workbench_task(
                session_id, _turn_id, question, kind=str(task_kind or "").strip()) or {}
    except Exception as _tke:  # noqa: BLE001
        _turn_log.debug("[workbench][SSE] 任务台账开始失败（不影响对话）: %s", _tke)
        _task_ctx = {}
    # ── 2026-12-19 L3 换会话接线：本轮收尾持久化要在 done 之前做 ──
    _turn_finalized = False

    def _finalize_turn_effects(_was_completed):
        nonlocal _turn_finalized
        if _turn_finalized:
            return
        _turn_finalized = True
        if session_id and (acc_parts or acc_steps):
            try:
                from app_server import _session_mgr as _sm_persist
                _sm_persist.add_message(
                    session_id, "assistant", "".join(acc_parts),
                    steps=finalized_steps(acc_steps),
                )
            except Exception as _e2:
                _turn_log.warning("[workbench][SSE] 回复落盘失败: %s", _e2)
            if _was_completed and "".join(acc_parts):
                _persist_turn_side_effects(
                    session_id, question, "".join(acc_parts), acc_steps,
                    mode=mode,
                    write_memory=(mode != "full"),
                    memory_answer="".join(acc_real_parts),
                    write_turn_state=(mode != "full"))
        if session_id and _was_completed:
            try:
                from agent.context import session_title as _session_title
                _session_title.maybe_schedule(session_id)
            except Exception as _tle:  # noqa: BLE001 标题是旁路
                _turn_log.debug("[workbench][SSE] 会话标题排入失败: %s", _tle)
    # 【2026-12-25 B3】会话活动标记：this_session 收件箱 drainer 只在本会话空闲时投递
    _inbox_activity = False
    try:
        from agent.session_inbox import begin_turn as _inbox_begin
        _inbox_begin(session_id)
        _inbox_activity = True
    except Exception:  # noqa: BLE001 标记失败不影响本轮
        pass
    # 【2026-12-25 P3 P0】会话回合台账（默认关）：started 落盘；结束/失败在 finally 写终态
    _turn_journal_id = ""
    _turn_journal_error = ""
    try:
        from agent import session_turns as _session_turns
        if _session_turns.enabled():
            _journal_line = ""
            try:
                from agent.lines import resolve_line_id as _resolve_journal_line
                _journal_line = str(_resolve_journal_line() or "")
            except Exception:  # noqa: BLE001 主线解析失败只影响台账字段
                _journal_line = ""
            _turn_journal_id = _session_turns.begin_turn(
                session_id, _turn_id, prompt=question, mode=mode,
                line_id=_journal_line)
    except Exception as _jte:  # noqa: BLE001 台账失败不影响对话
        _turn_log.debug("[workbench][SSE] 回合台账开始记录失败: %s", _jte)
    try:
        _real_kw = {}
        if resume_user_message:
            _real_kw["resume_user_message"] = True
        for _evt in _workbench_real_stream(question, session_id, mode, **_real_kw):
            _payload = _evt[len("data:"):].strip() if _evt.startswith("data:") else ""
            if _payload:
                try:
                    _obj = json.loads(_payload)
                    if isinstance(_obj, dict) and _obj.get("type") == "chunk":
                        acc_parts.append(str(_obj.get("text") or ""))
                        if not _obj.get("synthetic"):
                            acc_real_parts.append(str(_obj.get("text") or ""))
                    elif isinstance(_obj, dict) and _obj.get("type") == "thinking":
                        merge_thinking_step(acc_steps, _obj)
                    if isinstance(_obj, dict) and _obj.get("type") == "done":
                        # 【顺序不能反】前端收到 done 即 break；plan 事件必须**先**发。
                        _plan_state = _record_plan_turn(
                            session_id, "".join(acc_real_parts))
                        if _plan_state:
                            yield _sse_event({"type": "plan", "plan": _plan_state})
                        # E1-2c：目标轮次 + driver 事件（仍在 done 之前）
                        _goal_state = _record_goal_turn(session_id, _turn_id)
                        if _goal_state:
                            yield _sse_event({"type": "goal", "goal": _goal_state})
                        # 【2026-12-27 #149】工作模式（自动）driver 事件（先于 done）
                        try:
                            from agent.context import work_mode as _work_mode
                            _wm_payload = _work_mode.after_turn(
                                session_id, _turn_id,
                                goal_auto_continue=bool(
                                    isinstance(_goal_state, dict)
                                    and _goal_state.get("auto_continue")),
                            )
                            if _wm_payload:
                                yield _sse_event({"type": "work_mode", "work_mode": _wm_payload})
                        except Exception as _wme:  # noqa: BLE001 驱动故障不阻断本轮回复
                            _turn_log.warning("[workbench][SSE] 自动工作模式 driver 失败（不影响回复）: %s", _wme)
                        # 【2026-12-19 L3 换会话】收尾持久化（完成后才判 l3）→ 发 rollover 事件
                        completed = True
                        _finalize_turn_effects(True)
                        _rollover_payload = None
                        try:
                            from agent.context import rollover as _rollover_mod
                            _mem_obj = None
                            try:
                                _app_mod = _app_server_or_none()
                                _ys_obj = getattr(_app_mod, "_Yunshu", None) if _app_mod else None
                                _mem_obj = getattr(_ys_obj, "_memory", None)
                            except Exception:
                                _mem_obj = None
                            _ltf = getattr(_mem_obj, "last_compression_trigger", None)
                            _tdetail = _ltf() if callable(_ltf) else {}
                            _ro = _rollover_mod.maybe_auto_rollover(session_id, _tdetail)
                            if _ro and _ro.get("ok"):
                                _new_sess = _ro.get("session") or {}
                                _rollover_payload = {
                                    "from_session_id": _ro.get("from_session_id") or session_id,
                                    "to_session_id": _ro.get("to_session_id") or "",
                                    "title": _new_sess.get("title") or "",
                                    "handoff_version": _ro.get("handoff_version"),
                                    "deduped": bool(_ro.get("deduped")),
                                }
                        except Exception as _roe:  # noqa: BLE001 换会话失败绝不影响本轮回复
                            _turn_log.warning("[workbench][SSE] L3 换会话失败（不影响回复）: %s", _roe)
                        if _rollover_payload and _rollover_payload.get("to_session_id"):
                            yield _sse_event({"type": "rollover", "rollover": _rollover_payload})
                    elif isinstance(_obj, dict) and _obj.get("type") == "error":
                        _turn_journal_error = str(_obj.get("message") or "stream_error")
                except Exception:
                    pass
            yield _evt
        completed = True
    except GeneratorExit:
        # 客户端提前断开 / 后台调用方超时关闭
        _turn_log.info("[workbench][SSE] 客户端断开，终止生成")
        _turn_journal_error = "client_disconnected"
    except Exception as _e:
        # 【P0-B 2026-10-12】异常分支**必须显式收尾**：补发 error 与 done。
        _turn_log.error("[workbench][SSE] 生成器异常: %s", _e, exc_info=True)
        _turn_journal_error = "exception:" + type(_e).__name__
        try:
            yield _sse_event({"type": "error",
                              "message": f"生成过程中断：{type(_e).__name__}: {_e}"})
        except Exception:  # noqa: BLE001
            pass
        try:
            yield _sse_event({"type": "done"})
        except Exception:  # noqa: BLE001
            pass
    finally:
        _finalize_turn_effects(completed)
        if _turn_journal_id:
            try:
                from agent import session_turns as _session_turns
                _journal_status = "finished" if (completed and not _turn_journal_error) else "failed"
                _session_turns.end_turn(
                    session_id, _turn_journal_id, status=_journal_status,
                    error=("" if _journal_status == "finished"
                           else (_turn_journal_error or "turn_incomplete")))
            except Exception as _jte2:  # noqa: BLE001
                _turn_log.debug("[workbench][SSE] 回合台账结束记录失败: %s", _jte2)
        if _perm_token is not None:
            try:
                from agent.tool_gate import reset_permission_mode as _reset_perm
                _reset_perm(_perm_token)
            except Exception:  # noqa: BLE001
                pass
        if _goal_session_token is not None:
            try:
                from agent.context.goal import reset_session as _reset_goal_session
                _reset_goal_session(_goal_session_token)
            except Exception:  # noqa: BLE001
                pass
        if _line_token is not None:
            try:
                from agent.lines import reset_session_line as _reset_line
                _reset_line(_line_token)
            except Exception:  # noqa: BLE001 复位失败不影响响应
                pass
        if _todo_session_token is not None:
            try:
                from agent.tools import plan_tools as _plan_tools_reset
                _plan_tools_reset.reset_session(_todo_session_token)
            except Exception:  # noqa: BLE001 复位失败不影响响应
                pass
        try:
            from agent.tasks import hooks as _task_hooks
            _task_hooks.end_workbench_task(
                _task_ctx, completed=completed, error=_turn_journal_error,
                answer="".join(acc_parts))
        except Exception:  # noqa: BLE001
            pass
        if _inbox_activity:
            try:
                from agent.session_inbox import end_turn as _inbox_end
                _inbox_end(session_id)
            except Exception:  # noqa: BLE001
                pass


def run_workbench_turn(question, session_id="", mode="auto", raw_perm="", max_seconds=None, title="",
                       turn_id="", resume_user_message=False, task_kind="", resume_task_id=""):
    """同步执行一轮工作台会话（B0）：消费工作台回合事件并返回结构化结果。

    HTTP 流式入口与后台调用方（agent_prompt 计划任务）共用 `workbench_turn_stream` 这一份
    回合实现：这里只做"把事件流消费完 + 汇总 answer/错误/换会话目标"，不另起 chat 链。
    `max_seconds` 到期后主动关闭生成器（finally 仍会把已生成部分落盘）。
    """
    mod = _app_server_or_none()
    mgr = getattr(mod, "_session_mgr", None) if mod is not None else None
    if not session_id:
        if mgr is None or not callable(getattr(mgr, "create_session", None)):
            return {"ok": False, "session_id": "", "answer": "",
                    "error": "session_manager_unavailable", "done": False}
        try:
            info = mgr.create_session(title=(title or question or "新会话")[:28])
            session_id = str((info or {}).get("id") or "")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "session_id": "", "answer": "",
                    "error": "session_create_failed:" + type(e).__name__, "done": False}
        if not session_id:
            return {"ok": False, "session_id": "", "answer": "",
                    "error": "session_create_failed:empty", "done": False}
    # 摘要等读侧取「当前会话」：本轮期间必须指向本会话；结束后尽力恢复（不劫持人机界面指针）
    _prev_current = None
    try:
        if mgr is not None:
            if callable(getattr(mgr, "get_current_id", None)):
                _prev_current = mgr.get_current_id()
            mgr.set_current(session_id)
    except Exception:  # noqa: BLE001
        pass
    try:
        from agent.llm_monitor import set_session_context as _set_sess_ctx
        _set_sess_ctx(session_id)
    except Exception:  # noqa: BLE001
        pass
    parts = []
    steps = []
    error = ""
    done = False
    rollover_to = ""
    deadline = (time.monotonic() + float(max_seconds)) if max_seconds else None
    gen = None
    try:
        _stream_kw = {"mode": mode, "raw_perm": raw_perm}
        if turn_id:
            _stream_kw["turn_id"] = turn_id
        if resume_user_message:
            _stream_kw["resume_user_message"] = True
        if task_kind:
            _stream_kw["task_kind"] = task_kind
        if resume_task_id:
            _stream_kw["resume_task_id"] = resume_task_id
        gen = workbench_turn_stream(question, session_id, **_stream_kw)
        for evt in gen:
            payload = evt[len("data:"):].strip() if isinstance(evt, str) and evt.startswith("data:") else ""
            if payload:
                try:
                    obj = json.loads(payload)
                except Exception:  # noqa: BLE001
                    obj = None
                if isinstance(obj, dict):
                    _tp = obj.get("type")
                    if _tp == "chunk":
                        parts.append(str(obj.get("text") or ""))
                    elif _tp == "thinking":
                        merge_thinking_step(steps, obj)
                    elif _tp == "error":
                        error = str(obj.get("message") or error or "stream_error")
                    elif _tp == "done":
                        done = True
                    elif _tp == "rollover":
                        rollover_to = str((obj.get("rollover") or {}).get("to_session_id") or "")
            if deadline is not None and time.monotonic() > deadline:
                error = error or "turn_timeout"
                break
    except Exception as e:  # noqa: BLE001
        error = error or ("turn_exception:" + type(e).__name__)
    finally:
        if gen is not None:
            try:
                gen.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            from agent.llm_monitor import clear_session_context as _clear_sess_ctx
            _clear_sess_ctx()
        except Exception:  # noqa: BLE001
            pass
        try:
            if mgr is not None and _prev_current and _prev_current != session_id:
                mgr.set_current(_prev_current)
        except Exception:  # noqa: BLE001
            pass
    return {
        "ok": bool(done and not error),
        "session_id": session_id,
        "answer": "".join(parts),
        "error": error,
        "done": done,
        "steps": finalized_steps(steps),
        "rollover_to": rollover_to,
    }


def prepare_agent_prompt_session(task):
    """为 agent_prompt 计划任务新建一次投递会话（B1）；失败抛异常由调度器记 failed。"""
    from app_server import _session_mgr as _sm
    task = task if isinstance(task, dict) else {}
    # 【2026-12-25 B3】this_session：不新建会话，校验目标存在后直接投回它（收件箱 drainer 接管）
    if str(task.get("target") or "new_session").strip().lower() == "this_session":
        sid = str(task.get("target_session_id") or "").strip()
        if not sid:
            raise ValueError("this_session 需要 target_session_id")
        try:
            exists = bool(_sm.get_session(sid))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("target_session_lookup_failed") from exc
        if not exists:
            raise RuntimeError("target_session_missing")
        return sid
    name = str(task.get("name") or "计划任务").strip() or "计划任务"
    kw = {}
    if str(task.get("agent") or "").strip():
        kw["agent"] = str(task["agent"]).strip()
    if str(task.get("line") or "").strip():
        kw["line"] = str(task["line"]).strip()
    _prev = None
    try:
        if callable(getattr(_sm, "get_current_id", None)):
            _prev = _sm.get_current_id()
    except Exception:  # noqa: BLE001
        _prev = None
    info = _sm.create_session(title=("计划任务·" + name)[:40], **kw)
    sid = str((info or {}).get("id") or "")
    try:
        # create_session 会把全局当前会话指向新会话；后台投递不劫持人机界面指针
        if _prev and sid and _prev != sid:
            _sm.set_current(_prev)
    except Exception:  # noqa: BLE001
        pass
    if sid:
        try:
            _sm.update_session_metadata(
                sid, source="scheduled",
                scheduled_task_id=str(task.get("task_id") or ""),
                scheduled_task_name=name)
        except Exception:  # noqa: BLE001 标记失败不影响投递
            pass
    return sid


def run_agent_prompt_task(task, session_id):
    """执行一条 agent_prompt 任务的会话回合（在调度器工作线程里调用）。"""
    task = task if isinstance(task, dict) else {}
    if str(task.get("target") or "new_session").strip().lower() == "this_session":
        return _deliver_this_session(task, session_id)
    prompt = str(task.get("prompt") or "")
    mode = str(task.get("mode") or "auto").strip().lower()
    if mode not in CHAT_STREAM_MODES:
        mode = "auto"
    try:
        timeout_sec = int(task.get("timeout_sec") or 900)
    except (TypeError, ValueError):
        timeout_sec = 900
    timeout_sec = max(30, min(timeout_sec, 7200))
    perm = str(task.get("permission_mode") or "").strip().lower()
    if perm not in ("read_only", "workspace", "auto", "full"):
        perm = ""
    from agent.tasks import service as _task_service
    _task_kind_token = _task_service.bind_kind("scheduled")
    try:
        res = run_workbench_turn(
            prompt, session_id=session_id, mode=mode, raw_perm=perm,
            max_seconds=timeout_sec, title=str(task.get("name") or ""),
        )
    finally:
        _task_service.reset_kind(_task_kind_token)
    if res.get("ok"):
        return {"ok": True, "session_id": res.get("session_id") or session_id,
                "answer": res.get("answer") or "",
                "rollover_to": res.get("rollover_to") or ""}
    return {"ok": False, "session_id": res.get("session_id") or session_id,
            "answer": res.get("answer") or "",
            "error": res.get("error") or "turn_failed"}


def _deliver_this_session(task, session_id):
    """把 this_session 计划任务的 prompt 投进目标会话收件箱并等它执行完（B3，2026-12-25）。

    收件箱由 agent.session_inbox 持久化；drainer（同一进程）在会话空闲时用
    `_run_session_inbox_item` 跑一轮。等不到结果（例如会话一直忙）→ 撤下未开始的条目并回 inbox_timeout。
    """
    from agent import session_inbox
    task = task if isinstance(task, dict) else {}
    sid = str(session_id or task.get("target_session_id") or "").strip()
    prompt = str(task.get("prompt") or "")
    if not sid or not prompt.strip():
        return {"ok": False, "session_id": sid, "error": "inbox_invalid_item"}
    try:
        timeout_sec = int(task.get("timeout_sec") or 900)
    except (TypeError, ValueError):
        timeout_sec = 900
    timeout_sec = max(30, min(timeout_sec, 7200))
    try:
        item = session_inbox.enqueue(sid, {
            "prompt": prompt,
            "mode": str(task.get("mode") or "auto"),
            "raw_perm": str(task.get("permission_mode") or ""),
            "timeout_sec": timeout_sec,
            "task_id": str(task.get("task_id") or ""),
            "task_name": str(task.get("name") or ""),
        })
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "session_id": sid,
                "error": "inbox_enqueue_failed:" + type(exc).__name__}
    res = session_inbox.wait_result(item["id"], timeout_sec + 30)
    if res is None:
        session_inbox.cancel(sid, item["id"])
        return {"ok": False, "session_id": sid, "error": "inbox_timeout"}
    if res.get("ok"):
        return {"ok": True, "session_id": res.get("session_id") or sid,
                "answer": res.get("answer") or "",
                "rollover_to": res.get("rollover_to") or ""}
    return {"ok": False, "session_id": res.get("session_id") or sid,
            "answer": res.get("answer") or "",
            "error": res.get("error") or "turn_failed"}


def _run_session_inbox_item(item):
    """收件箱 drainer 的 runner：用工作台回合入口跑一条 this_session 投递（B3）。"""
    item = item if isinstance(item, dict) else {}
    prompt = str(item.get("prompt") or "")
    sid = str(item.get("session_id") or "")
    mode = str(item.get("mode") or "auto").strip().lower()
    if mode not in CHAT_STREAM_MODES:
        mode = "auto"
    try:
        timeout_sec = int(item.get("timeout_sec") or 900)
    except (TypeError, ValueError):
        timeout_sec = 900
    timeout_sec = max(30, min(timeout_sec, 7200))
    perm = str(item.get("raw_perm") or "").strip().lower()
    if perm not in ("read_only", "workspace", "auto", "full"):
        perm = ""
    # 【2027-01-01 任务台账 Phase 3】drainer 已在校验空闲后先 start 预建任务再 pop 条目；
    # 这里绑定既有任务（不新建），收口仍由工作台端 end_workbench_task 完成。
    ledger_tid = str(item.get("ledger_task_id") or "")
    from agent.tasks import service as _task_service
    _task_kind_token = _task_service.bind_kind("inbox")
    try:
        res = run_workbench_turn(
            prompt, session_id=sid, mode=mode, raw_perm=perm,
            max_seconds=timeout_sec, title=str(item.get("task_name") or ""),
            resume_task_id=ledger_tid,
        )
    finally:
        _task_service.reset_kind(_task_kind_token)
    _finalize_inbox_task_ledger(ledger_tid, res)
    if res.get("ok"):
        return {"ok": True, "session_id": res.get("session_id") or sid,
                "answer": res.get("answer") or "",
                "rollover_to": res.get("rollover_to") or ""}
    return {"ok": False, "session_id": res.get("session_id") or sid,
            "answer": res.get("answer") or "",
            "error": res.get("error") or "turn_failed"}


def _finalize_inbox_task_ledger(task_id: str, res: dict) -> None:
    """收件箱预启动任务的兜底收口（正常路径已由工作台 end_workbench_task 收口）。

    工作台入口的旧会话锁定 / LLM 禁用闸门在挂接任务前就会返回，此时收件箱预启动的
    任务仍是 running；这里按本轮结果补一次 complete / fail / finish_cancel（fail-soft）。
    """
    if not task_id:
        return
    try:
        from agent.tasks import service as _ts
        if not _ts.enabled():
            return
        svc = _ts.get_service()
        cur = svc.get_task(str(task_id)) or {}
        status = str(cur.get("status") or "")
        if status not in ("running", "cancelling"):
            return
        payload = res if isinstance(res, dict) else {}
        answer = str(payload.get("answer") or "")
        if status == "cancelling":
            svc.finish_cancel(str(task_id), summary=answer[:500], actor="runner")
        elif payload.get("ok"):
            svc.complete(str(task_id), delivered=bool(answer.strip()), summary=answer[:500])
        else:
            err = str(payload.get("error") or "inbox_turn_failed")
            svc.fail(str(task_id), code=err[:64], message=err[:300], actor="runner")
    except Exception:  # noqa: BLE001
        pass


def _run_session_turn_resume(session_id, prompt, turn_id):
    """P3 P1 显式恢复的 runner（由 agent.session_turns.launch_resume 在后台线程调用）。

    语义：沿用工作台同一条回合链路，但 `resume_user_message=True` 表示该用户消息已在
    会话历史里（上次中断前落盘），本轮不重复追加/落盘；权限/审批/主线/工具集全部按
    **当前**环境重算（不接受调用方传权限档位）；新 turn_id 由 resume_turn 预分配，
    便于旧回合的 resumed_to / 幂等重放一一对应。
    """
    from agent.tasks import service as _task_service
    _task_kind_token = _task_service.bind_kind("resume")
    try:
        return run_workbench_turn(
            prompt, session_id=str(session_id or ""), mode="auto", raw_perm="",
            turn_id=str(turn_id or ""), resume_user_message=True)
    finally:
        _task_service.reset_kind(_task_kind_token)


def _run_task_resume(task_id, session_id, prompt, turn_id=""):
    """任务台账显式恢复的 runner（agent 层注册；绑定既有任务，不新建任务）。"""
    from agent.tasks import service as _task_service
    token = _task_service.bind_kind("resume")
    try:
        return run_workbench_turn(
            prompt, session_id=str(session_id or ""), mode="auto", raw_perm="",
            turn_id=str(turn_id or ""), resume_task_id=str(task_id or ""))
    finally:
        _task_service.reset_kind(token)


def register_agent_prompt_scheduler(scheduler):
    """把持久化的 agent_prompt 计划任务注册进 TaskScheduler（B1；app_server 启动时调用）。"""
    from agent.agent_prompt_tasks import register_agent_prompt_tasks
    n = register_agent_prompt_tasks(
        scheduler, runner=run_agent_prompt_task,
        prepare=prepare_agent_prompt_session)
    # 【2026-12-25 B3】this_session 收件箱 drainer：runner 注入 + 启动扫描（含重启后遗留条目）
    try:
        from agent import session_inbox as _inbox
        _inbox.register_runner(_run_session_inbox_item)
        _inbox.ensure_worker()
    except Exception as _ibe:  # noqa: BLE001 收件箱起不来不得阻断调度器注册
        _log.warning("[workbench] this_session 收件箱 drainer 启动失败（不影响其它计划任务）: %s", _ibe)
    # 【2026-12-25 P3 P0/P1】会话回合台账的显式恢复 runner（agent 层不反向 import plugins）
    try:
        from agent import session_turns as _turns
        _turns.register_resume_runner(_run_session_turn_resume)
    except Exception as _rre:  # noqa: BLE001 恢复 runner 注册失败不阻断调度器注册
        _log.warning("[workbench] session_turns resume runner 注册失败: %s", _rre)
    # 【2027-01-01 任务台账 Phase 2】显式恢复 runner（同一工作台回合链路，绑定既有任务）
    try:
        from agent.tasks import service as _task_service
        _task_service.register_resume_runner(_run_task_resume)
    except Exception as _tre:  # noqa: BLE001 恢复 runner 注册失败不阻断调度器注册
        _log.warning("[workbench] task resume runner 注册失败: %s", _tre)
    return n


def _chat_session_busy_response(session_id: str):
    """同会话串行开关（CP_TASK_SESSION_SERIAL=1，默认关）开启时的直接输入预检。

    同会话已有 running/cancelling 的非子代理任务 → 返回 409 session_busy 载荷（附当前 task_id）；
    开关关闭 / 台账关闭 / 查询失败一律返回 None（不改变既有对话行为，fail-open）。
    """
    try:
        from agent.tasks import service as _ts
        if not _ts.enabled():
            return None
        svc = _ts.get_service()
        if not bool(getattr(svc, "serialize_sessions", False)):
            return None
        busy = str(svc.active_task_id(str(session_id or "")) or "")
        if not busy:
            return None
        return {"ok": False, "code": "session_busy",
                "error": "同会话已有运行中的任务（%s），请等待完成或先取消后再发送" % busy,
                "task_id": busy, "current_task_id": busy}
    except Exception:  # noqa: BLE001 台账故障不阻断对话
        return None


@bp.route("/api/chat/stream", methods=["POST"])
@_require_token
def api_chat_stream():
    from flask import Response, stream_with_context
    # 共享依赖：函数内延迟 import（避免循环导入，见 PLAN-1 §4）
    from app_server import logger

    data = request.get_json(silent=True) or {}
    question = (data.get("message") or data.get("question") or "").strip()
    raw_session_id = data.get("session_id", "") or data.get("sessionId", "") or ""
    if not question:
        return jsonify({"error": "消息不能为空"}), 400

    # ── 对话模式（2026-10-02）──────────────────────────────────────────
    # 非法/缺失一律按默认 plain 处理（与引入该开关之前逐字一致），并把非法值记进日志 ——
    # 前端传错不该让对话失败，但也不该静默变成别的模式。
    raw_mode = str(data.get("mode") or "").strip().lower()
    if raw_mode and raw_mode not in CHAT_STREAM_MODES:
        logger.warning("[workbench][SSE] 未知对话模式 %r，按 plain 处理（可选：%s）",
                       raw_mode, "/".join(CHAT_STREAM_MODES))
    mode = raw_mode if raw_mode in CHAT_STREAM_MODES else "plain"

    # ── 权限档位（2026-10-13，对齐 DSH）─────────────────────────────────
    # 请求体带 permission_mode ⇒ 本次请求生效（contextvar，工具闸门即时读）；
    # 非法/缺失 ⇒ 空串，闸门回落 env/覆盖层/默认 auto。
    raw_perm = str(data.get("permission_mode") or data.get("permissionMode") or "").strip().lower()
    if raw_perm and raw_perm not in ("read_only", "workspace", "auto", "full"):
        logger.warning("[workbench][SSE] 未知权限档位 %r，按默认 auto 处理", raw_perm)
        raw_perm = ""

    # ── 会话解析（2026-09-07 修复） ──
    # 与 /api/chat 对齐：请求显式传了会话 ID 但后端不存在时自动创建
    # （外部调用方/旧前端可能持有过期 ID）；否则回退全局当前会话。
    # 非法 ID（路径穿越/保留名/超长）回退默认会话，不因外部参数崩掉请求。
    session_id = raw_session_id
    if session_id:
        try:
            from app_server import _session_mgr as _sm_resolve
            if not _sm_resolve.get_session(session_id):
                try:
                    created = _sm_resolve.create_session(
                        session_id=session_id,
                        title=f"会话 {session_id[:24]}",
                    )
                    session_id = created["id"]
                except (ValueError, OSError):
                    logger.warning("[workbench][SSE] 会话 ID 非法，回退默认会话: %s", session_id)
                    session_id = ""
        except Exception as _e:
            logger.warning("[workbench][SSE] 会话解析失败，回退默认会话: %s", _e)
            session_id = ""
    if not session_id:
        from app_server import _get_current_session_id as _gcid
        session_id = _gcid()
    # 【2026-12-29】续接会话已有内容 ⇒ 旧会话不允许再输入（以 SSE error 提示；正常 UI 会先禁用输入）
    try:
        from agent.context import rollover as _rollover_input
        _block_msg = _rollover_input.input_block_message(session_id)
    except Exception:  # noqa: BLE001
        _block_msg = ""
    if _block_msg:
        def _blocked_stream():
            yield "data: " + json.dumps({"type": "error", "message": _block_msg}, ensure_ascii=False) + "\n\n"
            yield "data: " + json.dumps({"type": "done"}, ensure_ascii=False) + "\n\n"
        logger.info("[workbench][SSE] 旧会话已锁定，拒绝输入（会话 %s）", session_id)
        return Response(stream_with_context(_blocked_stream()), mimetype="text/event-stream")
    _busy_payload = _chat_session_busy_response(session_id)
    if _busy_payload:
        logger.info("[workbench][SSE] 同会话已有运行中的任务（%s），拒绝新输入", _busy_payload.get("task_id"))
        return jsonify(_busy_payload), 409
    logger.info("[workbench][SSE] 开始流式响应（会话 %s）: %s", session_id, question[:60])
    # 【2026-11-09】同上：让「当前会话」跟着真正在聊的会话走（摘要分家的读侧依赖它）。
    try:
        from app_server import _session_mgr as _sm_now
        _sm_now.set_current(session_id)
    except Exception as _ce:  # noqa: BLE001 指针失败不影响对话
        logger.debug("[workbench][SSE] 更新当前会话失败: %s", _ce)
    # 【2026-11-29】LLM 记录按会话归集（请求级上下文；teardown 清空，见模块底部）
    try:
        from agent.llm_monitor import set_session_context as _set_sess_ctx
        _set_sess_ctx(session_id)
    except Exception:  # noqa: BLE001 标记失败只影响统计归属，不影响对话
        pass

    # ── 计划模式命令（E1-1）──────────────────────────────────────────
    # 纯状态命令（/plan、/plan exit、/plan status、/plan submit）不进 LLM；
    # 批准/拒绝/反馈把命令参数翻译成普通用户消息后继续走**同一条**对话链路
    # （不造"服务端自己发起模型轮"的第二条通道）。
    _plan_prefix = None
    _plan_cmd = _parse_plan_command(question)
    if _plan_cmd is not None:
        from agent.context import plan_mode as _pm
        _action, _arg = _plan_cmd
        _plan_reply = None
        try:
            if _action == "enter":
                _pm.enter(session_id)
                _plan_reply = ("已进入计划模式：接下来的回复只做只读调研，并产出一份计划；"
                               "计划批准后才执行。发送 /plan exit 可退出。")
            elif _action == "exit":
                _pm.exit(session_id)
                _plan_reply = "已退出计划模式（计划文件与历史保留）。"
            elif _action == "status":
                _st = _pm.get_state(session_id)
                _plan_reply = "计划模式：%s；状态：%s；版本：v%d" % (
                    "开" if _st.get("plan_mode") else "关",
                    _st.get("status"), int(_st.get("version") or 0))
            elif _action == "submit":
                _last = _last_assistant_text(session_id)
                if not _last:
                    _plan_reply = "当前会话还没有助手回复，无法提交为计划。"
                else:
                    _pm.enter(session_id)
                    _st = _pm.record_turn_plan(session_id, _last)
                    _plan_reply = ("已把上一条回复提交为计划 v%d，等待批准。"
                                   % int((_st or {}).get("version") or 0))
            elif _action == "rollback":
                try:
                    _ver = int(_arg)
                except (TypeError, ValueError):
                    _ver = 0
                if _ver <= 0:
                    _plan_reply = "用法：/plan rollback <版本号>（版本号见计划卡）"
                else:
                    _st = _pm.decide(session_id, "rollback", version=_ver)
                    _plan_reply = ("已回滚到 v%d，生成新版本 v%d，等待批准。"
                                   % (_ver, int(_st.get("version") or 0)))
            elif _action in ("approve", "reject", "feedback"):
                if _action == "feedback" and not _arg:
                    _plan_reply = "反馈内容不能为空：/plan feedback <意见>"
                else:
                    _pm.decide(session_id, _action, feedback=_arg or None)
                    if _action == "approve":
                        question = "计划已批准，开始按计划执行。"
                    else:
                        question = ("计划未通过。请根据以下意见继续规划：\n" + _arg) if _arg \
                            else "计划未通过，请重新规划。"
            else:
                _plan_reply = ("未知计划命令。可用：/plan、/plan exit、/plan status、/plan submit、"
                               "/plan rollback <版本号>、/plan approve、/plan reject [意见]、"
                               "/plan feedback <意见>")
        except _pm.PlanModeError as _pe:
            _plan_reply = "命令未生效：%s" % _pe.message
        if _plan_reply is not None:
            return _plan_reply_response(session_id, question, _plan_reply)
        _plan_prefix = _plan_payload(session_id)

    # ── 目标命令（E1-2a）────────────────────────────────────────────
    # 纯状态命令不进 LLM；``/goal set`` 只是让用户也能自己立目标（与模型工具同一状态机）。
    _goal_cmd = _parse_goal_command(question)
    if _goal_cmd is not None:
        from agent.context import goal as _gm
        _gaction, _garg = _goal_cmd
        try:
            if _gaction == "set":
                if not _garg:
                    _greply = "用法：/goal set <标题>（可再 /goal accept <验收条件>）"
                else:
                    _st = _gm.create(session_id, _garg)
                    _greply = "已创建目标「%s」，轮次 0/%d。" % (
                        _st.get("title", ""), int(_st.get("max_rounds") or 0))
            elif _gaction == "pause":
                _gm.pause(session_id, _garg)
                _greply = "目标已暂停。" + _goal_status_line(_gm.get_state(session_id))
            elif _gaction == "resume":
                _gm.resume(session_id)
                _greply = "目标已恢复。" + _goal_status_line(_gm.get_state(session_id))
            elif _gaction == "clear":
                _gm.clear(session_id)
                _greply = "目标已清除（事件流保留，可回放）。"
            elif _gaction == "accept":
                _gm.accept(session_id, _garg)
                _greply = "已补充验收条件：" + _garg
            elif _gaction == "status":
                _greply = _goal_status_line(_gm.get_state(session_id))
            else:
                _greply = ("未知目标命令。可用：/goal、/goal set <标题>、/goal pause [原因]、"
                           "/goal resume、/goal clear、/goal accept <验收条件>")
        except _gm.GoalError as _ge:
            _greply = "命令未生效：%s" % _ge.message
        return _goal_reply_response(session_id, question, _greply)

    def gen():
        # 【B0】会话回合入口已抽成模块级 workbench_turn_stream（与后台 agent_prompt 计划任务共用）。
        yield from workbench_turn_stream(
            question, session_id, mode=mode, raw_perm=raw_perm, plan_prefix=_plan_prefix)

    resp = Response(stream_with_context(gen()), mimetype="text/event-stream")
    # SSE 关键响应头；after_request 会再补 no-store，对 SSE 无碍
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


PLUGIN = register_plugin(Plugin(
    name="chat",
    version="1.0.0",
    description="对话、会话、历史记录",
    blueprint=bp,
))
