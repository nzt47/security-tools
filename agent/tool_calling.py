"""ToolCallingService — LLM 工具调用编排引擎

接收 LLM 返回的 tool_calls，执行对应工具，将结果回注给 LLM，
在 LLM 返回纯文本时终止循环。
"""

import json
import os
import uuid
import logging
import re
import threading
import time
from typing import Any
from agent.logging_utils import log_dict


# 模块级导入（便于测试 patch 'agent.tool_calling.get_rate_limiter' / 'get_circuit_breaker'）
try:
    from agent.rate_limiter import get_rate_limiter
except ImportError:
    def get_rate_limiter(name: str = "default", **kwargs):
        return None

try:
    from agent.circuit_breaker import get_circuit_breaker
except ImportError:
    def get_circuit_breaker(name: str = "default", **kwargs):
        return None


# ── TASK-S3-01（消费 S2-01 遗留 #1）：工具名 → capability_id 落账键改写 ──────


def resolve_tool_capability_id(func_name: str) -> str:
    """工具级统一 Trace 的落账键：工具名 → canonical ``capability_id``。

    S2-01 期工具级 Trace 直接以工具名落账，join 留给 registry 侧事后匹配；
    S3-01 把改写提前到落账点，使 trace 与 `data/descriptors.json` 台账同键可 join
    （``UnifiedTraceStore.list_by_capability(capability_id)``）。**best-effort**：
    descriptors 层不可用时回退工具名原文，绝不影响轨迹落账（守【不易】）。
    """
    try:
        from agent.descriptors.bridge import resolve_capability_id
        return resolve_capability_id(func_name)["capability_id"] or func_name
    except Exception:  # noqa: BLE001  改写失败 → 回退原文，不丢轨迹
        return func_name


def _clean_for_json(obj, _seen=None):
    """递归清理对象，将 bytes 转为字符串，确保 JSON 可序列化

    工具执行结果中可能包含 bytes（如 HTTP 原始响应体），
    json.dumps 无法序列化 bytes，需要提前转换。

    处理类型：bytes, dict, list, tuple, set, frozenset, datetime, date, time, range, complex
    """
    # 处理循环引用
    if _seen is None:
        _seen = set()
    obj_id = id(obj)
    if obj_id in _seen:
        logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] 检测到循环引用，跳过'}))
        return "<循环引用>"
    _seen.add(obj_id)

    try:
        if isinstance(obj, bytes):
            result = obj.decode("utf-8", errors="replace")
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] bytes -> str (长度: %d)' % len(result)}))
            return result
        if isinstance(obj, dict):
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] dict -> 递归处理 (%d 个key)' % len(obj)}))
            return {str(k) if k is not None else None: _clean_for_json(v, _seen)
                    for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] list/tuple -> 递归处理 (%d 个元素)' % len(obj)}))
            return [_clean_for_json(v, _seen) for v in obj]
        if isinstance(obj, set):
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] set -> 转为list (%d 个元素)' % len(obj)}))
            return [_clean_for_json(v, _seen) for v in obj]
        if isinstance(obj, frozenset):
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] frozenset -> 转为list (%d 个元素)' % len(obj)}))
            return [_clean_for_json(v, _seen) for v in obj]
        # 处理常见不可序列化类型
        if isinstance(obj, (int, float, str, bool, type(None))):
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] 基本类型直接返回: %s' % type(obj).__name__}))
            return obj
        # datetime 系列
        if hasattr(obj, 'isoformat'):
            result = obj.isoformat()
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] datetime -> str: %s' % result}))
            return result
        if hasattr(obj, '__str__'):
            result = str(obj)
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] 其他类型 -> str: %s' % type(obj).__name__}))
            return result
        logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] 未知类型，返回类型名称: %s' % type(obj).__name__}))
        return str(type(obj).__name__)
    except Exception as e:
        logger.error(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[_clean_for_json] 异常: %s, 对象类型: %s' % (e, type(obj).__name__)}))
        return str(obj)

from agent import tools

logger = logging.getLogger(__name__)

def _trace_id():
    """生成 trace_id"""
    return uuid.uuid4().hex[:16]



class ToolCallError(Exception):
    """工具调用异常"""
    pass


def _validate_output_with_schema(response: str, max_retries: int = 3) -> dict:
    """用输出 Schema 校验 LLM 响应

    校验 response 是否为合法 JSON 且包含 output_type 和 content 字段。

    Args:
        response: LLM 返回的响应文本（JSON 字符串）
        max_retries: 最大重试次数（用于返回 retry_count）

    Returns:
        dict: {"valid": bool, "content": str, "retry_count": int}
    """
    import json as _json

    for attempt in range(max_retries + 1):
        try:
            data = _json.loads(response)
            if isinstance(data, dict) and "output_type" in data and "content" in data:
                return {"valid": True, "content": data["content"], "retry_count": attempt}
        except (ValueError, TypeError):
            pass

    return {"valid": False, "content": response, "retry_count": max_retries}


# ════════════════════════════════════════════════════════════
#  单次 run 的控制块（修 C-1.2：abort / timeout 的跨会话串扰）
# ════════════════════════════════════════════════════════════
# 【改动前的真实缺陷（不是理论风险）】
#   abort / timeout 信号此前是 **ToolCallingService 实例上的两个共享 Event**：
#       self._abort_event = threading.Event()      # __init__
#       self._timeout_event = threading.Event()    # __init__
#   abort() 一置位，就终止**该实例上所有并发 run** 的工具循环；
#   更糟的是每次新 run 开始时都会 `self._abort_event.clear()`，
#   把另一个会话**尚未消费的中止信号**直接抹掉。
#   ⇒ 现象是「甲会话点了停止，乙会话被一起掐断 / 停止键失灵」，
#     且两个方向的症状都不是崩溃，而是**行为随机**，极难归因。
#
# 【修法】每个 run 开一份 _RunControl，循环内只读自己那一份；
#   abort() 默认打**当前活动 run**（保持既有单会话调用方的语义不变），
#   也接受 run_id 精确指定。
#
# 【向后兼容】`_abort_event` / `_timeout_event` 改由 property 暴露：
#   无活动 run 时落到 _detached_control（仍是一个 threading.Event），
#   故 tests/{boundary,integration,unit} 里 4 个文件对
#   `isinstance(svc._abort_event, threading.Event)` 与 `svc.abort()` 后
#   `is_set()` 的既有断言**全部继续成立**。
class _RunControl:
    """单次 run 的中止/超时信号（每 run 一份，互不干扰）"""

    __slots__ = ("run_id", "abort_event", "timeout_event", "started_at")

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.abort_event = threading.Event()
        self.timeout_event = threading.Event()
        self.started_at = time.time()


class ToolCallingService:
    """LLM 工具调用编排引擎（支持多模型路由）"""

    def __init__(self, llm_service, max_rounds: int = None, tool_timeout: int = None,
                 task_timeout: int = None, model_router=None):
        self._primary_llm = llm_service
        self._upgrade_llm = None  # 升级后的 LLM
        self._model_router = model_router  # 模型路由器（可选）
        self._model_upgraded = False  # 是否已升级过模型

        # 从配置系统读取 max_rounds、tool_timeout 和 task_timeout
        from config import Config
        try:
            global_config = Config()
            if max_rounds is None:
                max_rounds = global_config.get("tool_calling", "max_rounds", default=20)
            if tool_timeout is None:
                tool_timeout = global_config.get("behavior", "tool_timeout", default=120)
            if task_timeout is None:
                task_timeout = global_config.get("tool_calling", "task_timeout", default=600)
        except Exception:
            if max_rounds is None:
                max_rounds = 20
            if tool_timeout is None:
                tool_timeout = 120
            if task_timeout is None:
                task_timeout = 600
            logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[工具调用] 无法从配置系统获取设置，使用默认值 max_rounds=%d, tool_timeout=%d' % (max_rounds, tool_timeout)}))
        self._max_rounds = max_rounds
        self._tool_timeout = tool_timeout
        self._task_timeout = task_timeout

        self.last_steps: list[dict] = []

        # ── 每 run 一份的中止/超时控制（见 _RunControl 的说明）──
        self._runs: "dict[str, _RunControl]" = {}
        self._run_stack: "list[str]" = []          # 栈顶 = 当前活动 run（支持嵌套）
        self._runs_lock = threading.RLock()
        #: 无活动 run 时的落点：让 `svc.abort()` / `svc._abort_event` 在
        #: 「尚未 chat 就中止」这种既有用法下仍然可用（向后兼容，见 _RunControl）。
        self._detached_control = _RunControl(run_id="")

        # 【该删的已删】此处原有 `self._circuit_breaker = CircuitBreaker(...)`，
        #   全仓实测：赋值后**再无任何引用**（死字段）⇒ 工具分发路径实际**没有熔断**。
        #   保留一个不生效的字段会让人以为"已有熔断保护"，比没有更危险。
        #   故删除该字段；"工具路径无熔断"作为登记缺口保留在审计报告 §3.4 高严重度项，
        #   接线时应在 agent/tools/__init__.py 的 call() 收口处做，而不是在这里挂一个孤儿实例。

        # Schema 验证配置（P1 输出 Schema 验证能力）
        try:
            self._schema_validation_enabled = global_config.get("verification", "schema_validation", default=False)
            self._schema_max_retries = global_config.get("verification", "schema_max_retries", default=3)
        except Exception:
            self._schema_validation_enabled = False
            self._schema_max_retries = 3

    @property
    def _current_llm(self):
        """获取当前活跃的 LLM（如已升级则返回升级后的）"""
        return self._upgrade_llm or self._primary_llm

    def _try_upgrade_model(self, steps: list[dict]) -> bool:
        """尝试升级到更强模型（支持多轮 tool calling）

        当当前模型只支持单轮 tool calling，且已经成功执行过工具后，
        自动升级到支持多轮的模型继续处理。

        Returns:
            True 如果升级成功
        """
        if self._model_upgraded:
            return False

        if not self._model_router:
            logger.warning(log_dict({'module_name': 'tool_calling', 'action': '_try_upgrade_model', 'msg': '[ToolCalling] ⬆ 跳过升级: model_router 为空 (primary=%s)' % (self._primary_llm.model if hasattr(self, '_primary_llm') else 'N/A')}))
            return False

        has_done_tools = any(
            s.get("type") == "tool_result" and s.get("status") == "success"
            for s in steps
        )
        if not has_done_tools:
            step_types = [s.get("type") for s in steps[-5:]]
            step_statuses = [s.get("status") for s in steps[-5:]]
            logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⬆ 跳过升级: 无成功工具结果 (steps=%s, statuses=%s)' % (step_types, step_statuses)}))
            return False

        # 查找当前模型名称在路由器中的注册名
        current_name = None
        for cfg_name, cfg in self._model_router._models.items():
            if cfg.model == self._primary_llm.model:
                current_name = cfg_name
                break

        if not current_name:
            logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⬆ 无法匹配当前模型 %s 到路由器' % self._primary_llm.model}))
            return False

        upgrade_cfg = self._model_router.get_upgrade(current_name)
        if not upgrade_cfg:
            # 当前已是多轮模型或没有可升级的目标
            return False

        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⬆ 升级: %s → %s' % (self._primary_llm.model, upgrade_cfg.model)}))
        try:
            from memory.llm_service import LLMService
            new_llm = LLMService(**upgrade_cfg.to_llm_kwargs())
            new_llm._get_client()
            self._upgrade_llm = new_llm
            self._model_upgraded = True
            logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⬆ 升级成功: %s' % upgrade_cfg.model}))
            return True
        except Exception as e:
            logger.error(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⬆ 升级失败: %s' % e}))
            return False

    # ── 运行期控制块：每 run 一份（见 _RunControl 的说明）─────────────────

    def _active_control(self) -> "_RunControl":
        """当前活动 run 的控制块；无活动 run 时返回 _detached_control。"""
        with self._runs_lock:
            if self._run_stack:
                ctl = self._runs.get(self._run_stack[-1])
                if ctl is not None:
                    return ctl
            return self._detached_control

    def _begin_run(self) -> "_RunControl":
        """为一个新 run 建立**独立**控制块并压栈（支持嵌套 run）。"""
        try:
            from agent.capregistry.identity import new_run_id
            _rid = new_run_id()
        except Exception:  # noqa: BLE001  身份模块不可用 ⇒ 退化为本地 id（不阻断）
            _rid = "run_" + uuid.uuid4().hex
        ctl = _RunControl(run_id=_rid)
        with self._runs_lock:
            self._runs[_rid] = ctl
            self._run_stack.append(_rid)
        return ctl

    def _end_run(self, run_id: str) -> None:
        """注销 run 的控制块（幂等；run_id 不存在时静默返回）。"""
        if not run_id:
            return
        with self._runs_lock:
            self._runs.pop(run_id, None)
            try:
                self._run_stack.remove(run_id)
            except ValueError:
                pass

    @property
    def _abort_event(self) -> threading.Event:
        """当前活动 run 的中止信号（**向后兼容属性**）。

        改动前它是实例字段；改为属性后，
        `isinstance(svc._abort_event, threading.Event)` 与无活动 run 时的
        `svc.abort(); svc._abort_event.is_set()` 两种既有用法都继续成立。
        """
        return self._active_control().abort_event

    @_abort_event.setter
    def _abort_event(self, value: threading.Event) -> None:
        self._active_control().abort_event = value

    @property
    def _timeout_event(self) -> threading.Event:
        """当前活动 run 的超时信号（向后兼容属性，语义同 _abort_event）。"""
        return self._active_control().timeout_event

    @_timeout_event.setter
    def _timeout_event(self, value: threading.Event) -> None:
        self._active_control().timeout_event = value

    def abort(self, run_id: "str | None" = None) -> bool:
        """中止工具调用循环。

        Args:
            run_id: 精确指定要中止的 run。None（默认）⇒ 中止**当前活动 run**，
                    无活动 run 时落到 _detached_control（保持既有单会话调用方语义）。

        Returns:
            True 表示已置位；False 表示指定的 run_id 不存在（**不静默**，会告警）。

        【为什么接受 run_id】改动前一次 abort 会掐断该实例上**所有**并发 run
        （见 _RunControl 记录的真实缺陷）。并发场景下调用方需要能只停自己那一个。
        """
        with self._runs_lock:
            if run_id:
                target = self._runs.get(run_id)
            elif self._run_stack:
                target = self._runs.get(self._run_stack[-1]) or self._detached_control
            else:
                target = self._detached_control
        if target is None:
            logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'abort',
                                     'msg': '[ToolCalling] ⏹ 中止失败：run_id=%s 不存在（可能已结束）' % run_id}))
            return False
        target.abort_event.set()
        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'abort',
                              'msg': '[ToolCalling] ⏹ 手动中止已触发 (run_id=%s)' % (target.run_id or '<detached>')}))
        # ── 落 `run.cancelled` 事件（V2.0 §4.9 / INV-14）────────────────────
        # 【为什么必须落】审计实测这三个事件在全仓 **0 命中** ⇒ 取消即使发生也
        #   无处可记，事后无法回答"那次取消波及了哪些调用"。
        # 【best-effort】事件出口自身失败绝不能影响中止动作（emit 本身已吞异常，
        #   这里再兜一层，避免 import 期的意外把中止路径带崩）。
        try:
            from agent.observability.events import emit_run_cancelled
            emit_run_cancelled(
                run_id=target.run_id or "",
                reason="operator_abort",
                cancelled_calls=[c for c in self.active_run_ids()],
                actor="human")
        except Exception as _ev_err:  # noqa: BLE001
            logger.debug("run.cancelled 事件未落（不影响中止）: %s", _ev_err)
        return True

    def active_run_ids(self) -> "list[str]":
        """当前在跑的 run_id 列表（供 /health 面板与并发问题排查）。"""
        with self._runs_lock:
            return list(self._run_stack)

    def chat(self, messages: list[dict], system_prompt: str = "",
             max_tokens: int = 8192, temperature: float = 0.7,
             tools_whitelist: list[str] | None = None) -> str:
        """带工具调用的对话（返回纯文本，向后兼容）"""
        result = self.chat_with_steps(
            messages, system_prompt, max_tokens, temperature, tools_whitelist
        )
        return result["text"]

    def chat_with_steps(self, messages: list[dict], system_prompt: str = "",
                        max_tokens: int = 8192, temperature: float = 0.7,
                        tools_whitelist: list[str] | None = None,
                        on_step: callable = None) -> dict:
        """带工具调用的对话，返回文本和步骤

        Args:
            on_step: 可选回调，每步调用时触发 on_step(step_dict)，用于实时流式推送

        Returns:
            {"text": str, "steps": [{"type": str, ...}]}
        """
        # 【2026-11-20】LLM 禁用时段闸门：在工具循环/重试之前快速失败，避免禁用
        # 时段按 3 次退避 + 降级链路反复撞闸门（SDK 层仍会兜底）。
        from agent.llm_idle_gate import guard as _llm_idle_guard
        _llm_idle_guard(source="tool_calling.chat_with_steps")

        # 【2026-11-20 Owner 第三点】把"距禁用时段还剩多久"写进 system prompt：
        # 让模型**一开始就按剩余时间规划步骤**，而不是做到一半被掐断。
        _wrapup_sent = False
        try:
            from agent.llm_idle_gate import planning_note as _planning_note
            _budget_note = _planning_note()
        except Exception:  # noqa: BLE001 时间预算不可用不得阻断对话
            _budget_note = {"text": "", "wrapup": False}
        _budget_text = str(_budget_note.get("text") or "")
        # 已在提前量内 ⇒ system prompt 里已是"立即收尾"，循环里不再重复插一条
        _wrapup_sent = bool(_budget_note.get("wrapup"))
        if _budget_text:
            system_prompt = (_budget_text + "\n\n" + (system_prompt or "")).strip()
            logger.info(log_dict({'module_name': 'tool_calling', 'action': 'llm_gate.budget',
                                   'msg': '[ToolCalling] 已注入时间预算：%s' % _budget_text[:120]}))

        tool_defs = tools.get_tool_defs(whitelist=tools_whitelist)
        steps = []
        self.last_steps = steps
        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'chat_with_steps', 'msg': '[ToolCalling] chat() 开始，工具定义数: %d, 消息数: %d' % (len(tool_defs), len(messages))}))
        working_messages = list(messages)

        # 连续失败检测：记录每个工具连续返回错误的次数
        _consecutive_failures: dict[str, int] = {}

        # ── 本次 run 专属的控制块（修 C-1.2：abort/timeout 的跨会话串扰）────
        # 改动前这里是 `self._abort_event.clear()` —— 实例共享字段，
        # 于是「新会话开始」会抹掉**另一个会话尚未消费**的中止信号。
        # 现在每个 run 拿自己的 Event，既不互相 clear，也不互相中止。
        _ctl = self._begin_run()
        _run_id = _ctl.run_id
        _abort_evt = _ctl.abort_event
        _timeout_evt = _ctl.timeout_event
        # 【2027-01-01 任务台账 Phase 1】把本 run 的中止函数挂到当前任务（无任务/开关关时 no-op）
        _task_abort_token = None
        try:
            from agent.tasks import hooks as _task_hooks
            _task_abort_token = _task_hooks.register_run_abort(lambda: self.abort(_run_id))
        except Exception:  # noqa: BLE001
            _task_abort_token = None

        # ── 任务级重试预算（TASK-08 子工作流 D / E1e · E1e2）────────────────
        # 【为什么需要它】改动前重试在**三层**各自为政地放大：
        #     · 本文件每轮 LLM 调用重试 3 次（`range(3)`，无抖动）
        #     · `error_handler.execute_with_retry` 又重试 `max_retries+1` 次
        #       （本文件首轮失败后的降级分支经 `llm_service.chat()` 落到这里）
        #     · `mcp_client.retry_on_failure` 再重试 N 次
        #   每一层都以为自己是唯一重试者 ⇒ 相乘。本预算把「总重试次数」
        #   提升为**任务级不变量**，与层数解耦。
        #
        # 【为什么预算是"重试"而不是"尝试"】只计重试 ⇒ 21 轮各成功一次的正常
        #   路径消耗 0，不会被预算误伤（不改变既有多轮行为，D2）。
        #
        # 【降级】预算模块不可用 ⇒ 退回 `consume_retry` 恒 True（= 旧行为）。
        # 【为什么不无条件新建预算】若调用方（任务入口/更外层编排）已经建立了
        # 预算，这里再建一份就会把外层预算**顶掉** —— 层级之间又变回"各管各的"，
        # 正是本任务要消灭的形态。故只在**当前无预算**时新建；已有则共用，
        # 这样嵌套调用共享同一份额度，"总重试次数"才是任务级不变量。
        _budget_token = None
        try:
            from agent.timeout_budget import RetryBudget, current_budget, use_budget
            _budget = current_budget()
            if _budget is None:
                _budget = RetryBudget()
                _budget_token = use_budget(_budget)
                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'retry_budget',
                                      'msg': '[ToolCalling] 新建重试预算: max_retries=%d, deadline=%.1fs'
                                             % (_budget.max_retries, _budget.deadline_sec)}))
            else:
                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'retry_budget',
                                      'msg': '[ToolCalling] 复用外层重试预算: max_retries=%d, used=%d'
                                             % (_budget.max_retries, _budget.used)}))
        except Exception as _be:  # noqa: BLE001  预算机制故障不得阻断对话主链路
            _budget = None
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'retry_budget',
                                   'msg': '重试预算不可用（按旧行为继续）: %s' % (_be,)}))

        # ── run 级 deadline 传播（V2.0 §5.3 / §5.8.2）──────────────────
        # 【为什么在这里设】本函数就是「一次 run」的边界。把 task_timeout 注入
        #   deadline 后，下游全部 handler 上界会被 resolve_tool_handler_timeout
        #   自动收敛到 remaining*0.7，**无需逐个改调用方**（D2 友好）。
        # 【为什么必须 reset】ContextVar 在同一线程内会残留；不 reset 会让下一次
        #   run 继承上一次的（可能已过期的）deadline —— 那比没有更坏。
        _deadline_token = None
        try:
            from agent.timeout_budget import RESERVE_RATIO, set_run_deadline
            _deadline_token = set_run_deadline(self._task_timeout)
            if _deadline_token is not None:
                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'run_deadline',
                                      'msg': '[ToolCalling] run deadline 已设置: %ds（下游 handler 上界收敛到 remaining*%.1f）'
                                             % (self._task_timeout, 1.0 - RESERVE_RATIO)}))
        except Exception as _dl_err:  # noqa: BLE001  deadline 不可用不得阻断主链路
            _deadline_token = None
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'run_deadline',
                                   'msg': 'run deadline 不可用（按旧行为继续）: %s' % _dl_err}))

        # 启动任务级超时定时器（默认 600s = 10 分钟）
        _timeout_timer = None
        if self._task_timeout > 0:
            _timeout_timer = threading.Timer(self._task_timeout, _timeout_evt.set)
            _timeout_timer.daemon = True
            _timeout_timer.start()
            logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] 任务超时保护已启用: %d 秒' % self._task_timeout}))

        response = None  # 安全初始值
        try:
            for round_idx in range(self._max_rounds + 1):
                # 检查手动中止信号（只读**本 run** 的信号，不再读实例共享字段）
                if _abort_evt.is_set():
                    logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⏹ 检测到中止信号，终止工具循环'}))
                    steps.append({"type": "aborted", "summary": "⏹ 用户手动中止"})
                    if on_step: on_step(steps[-1])
                    result = {"text": self._get_last_assistant_text(working_messages) or "（已中止）", "steps": steps}
                    return result

                # 检查任务超时（同上，只读本 run）
                if _timeout_evt.is_set():
                    logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⏰ 任务执行超时（%d 秒），终止工具循环' % self._task_timeout}))
                    steps.append({"type": "timed_out", "summary": f"⏰ 任务执行超时（{self._task_timeout} 秒）"})
                    if on_step: on_step(steps[-1])
                    result = {"text": self._get_last_assistant_text(working_messages) or "（任务超时）", "steps": steps}
                    return result

                need_tools = tool_defs if round_idx < self._max_rounds else None

                # 【2026-11-20】临近禁用时段：插一条收尾指令并停止新的工具调用，
                # 让本轮在闸门落下前给出可交付结论（只做一次）。
                try:
                    from agent.llm_idle_gate import wrapup_directive as _wrapup_directive
                    _wrapup_text = _wrapup_directive()
                except Exception:  # noqa: BLE001
                    _wrapup_text = ""
                if _wrapup_text and not _wrapup_sent:
                    working_messages.append({"role": "system", "content": _wrapup_text})
                    _wrapup_sent = True
                    need_tools = None
                    logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'llm_gate.wrapup',
                                             'msg': '[ToolCalling] 进入收尾：%s' % _wrapup_text[:120]}))
                elif _wrapup_sent:
                    need_tools = None

                # LLM 调用增加指数退避重试，应对瞬时网络波动
                llm_last_exc = None
                for retry_attempt in range(3):
                    if _abort_evt.is_set():
                        break
                    _llm_step = ""
                    try:
                        from agent.tasks import hooks as _task_hooks
                        _llm_model = ""
                        try:
                            _llm_model = str(getattr(getattr(self, "_primary_llm", None), "model", "") or "")
                        except Exception:  # noqa: BLE001
                            _llm_model = ""
                        _llm_step = _task_hooks.llm_step_begin(round_idx, retry_attempt + 1, _llm_model)
                    except Exception:  # noqa: BLE001
                        _llm_step = ""
                    try:
                        has_tools = need_tools is not None and len(need_tools) > 0
                        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] 第 %d 轮 LLM 调用（尝试 %d/3），%s工具' % (round_idx, retry_attempt + 1, f'带 {len(need_tools)} 个' if has_tools else '无')}))
                        response = self._call_llm_with_tools(
                            working_messages, system_prompt,
                            max_tokens, temperature, need_tools
                        )
                        try:
                            from agent.tasks import hooks as _task_hooks
                            _task_hooks.llm_step_finish(_llm_step, ok=True)
                        except Exception:  # noqa: BLE001
                            pass
                        llm_last_exc = None  # 成功，清除异常
                        break
                    except Exception as e:
                        llm_last_exc = e
                        try:
                            from agent.tasks import hooks as _task_hooks
                            from agent.tasks import model as _task_model
                            _ti = _task_model.classify_exception(e)
                            _task_hooks.llm_step_finish(
                                _llm_step, ok=False, error_code=_ti["error_code"],
                                error_message=str(e), error_class=_ti["error_class"])
                        except Exception:  # noqa: BLE001
                            pass
                        if retry_attempt < 2:  # 前两次失败才重试
                            # 【TASK-08 D / E1e2】预算闸门：跨层共享的重试额度耗尽
                            # 即**放弃本层剩余重试**，不再自行放大。
                            # 注意：本文件**绕过** `LLMService._chat_with_retry`
                            # 直打 SDK（`_call_llm_openai` → `client.chat.completions.create`），
                            # 所以这条循环就是工具路径上唯一的 LLM 重试层 ——
                            # 它必须接入预算，否则预算管不住真正的放大源。
                            _allowed = True
                            try:
                                from agent.timeout_budget import consume_retry
                                _allowed = bool(consume_retry("llm_http"))
                            except Exception:  # noqa: BLE001  预算不可用 ⇒ 旧行为
                                _allowed = True
                            if not _allowed:
                                logger.error(log_dict({'module_name': 'tool_calling', 'action': 'retry_budget',
                                                       'msg': '[ToolCalling] 重试预算已耗尽（第 %d 轮）→ deadline_exceeded，放弃剩余重试' % round_idx}))
                                break
                            # 【抖动】原实现 `delay = 2 ** retry_attempt` 是确定性退避，
                            # 多个失败调用会同相位重试。此处补去相关抖动，系数与
                            # LLM 主链路（error_handler jitter_factor=0.1）一致。
                            _base_delay = 2 ** retry_attempt  # 指数退避: 1s, 2s
                            try:
                                from agent.timeout_budget import jittered_delay
                                delay = jittered_delay(_base_delay)
                            except Exception:  # noqa: BLE001  抖动不可用 ⇒ 确定性退避
                                delay = _base_delay
                            logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] LLM 调用失败（第 %d 轮，尝试 %d/3）: %s，%.1fs 后重试' % (round_idx, retry_attempt + 1, e, delay)}))
                            time.sleep(delay)
                        else:
                            logger.error(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] LLM 调用失败（第 %d 轮，3 次尝试均失败）: %s' % (round_idx, e)}))

                if llm_last_exc is not None:
                    logger.error(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': 'LLM 调用失败（第 %d 轮，已重试 3 次）: %s' % (round_idx, llm_last_exc)}))
                    if round_idx == 0:
                        logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'llm', 'msg': '[ToolCalling] 首轮失败，降级为纯文本 LLM 调用'}))
                        try:
                            text = self._current_llm.chat(
                                messages, system_prompt=system_prompt,
                                max_tokens=max_tokens, temperature=temperature
                            )
                            steps.append({"type": "text", "content": "（使用基础对话模式）"})
                            if on_step: on_step(steps[-1])
                            return {"text": text, "steps": steps}
                        except Exception as fallback_e:
                            raise ToolCallError(
                                f"LLM 调用失败（已降级）: {fallback_e}"
                            ) from fallback_e
                    return {"text": self._get_last_assistant_text(working_messages), "steps": steps}

                tool_calls = self._extract_tool_calls(response)
                text_preview = self._extract_text(response)
                reasoning = self._extract_reasoning(response)

                if not tool_calls:
                    logger.info(log_dict({'module_name': 'tool_calling', 'action': 'llm', 'msg': '[ToolCalling] LLM 返回纯文本'}))

                    # ⬆ 文本协议工具调用检测（XML / DSML，DeepSeek 模型有时输出标记而非 JSON tool_calls）
                    # 同一入口顺带返回「剥离标记后的正文」——若继续用未剥离的原文当正文，
                    # 标记会随 final_text 一路泄漏给用户（这正是本次修复的漏点）。
                    text_preview, _xml_tools, _dsml_res = self._prepare_text_and_tool_calls(text_preview)
                    if _xml_tools:
                        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] 检测到 XML 格式工具调用: %d 个' % len(_xml_tools)}))
                        # 执行 XML 工具，然后用结果摘要直接回复（不返回模型循环，防止死循环）
                        _summaries = []
                        for _xc in _xml_tools:
                            _fn = _xc["function"]["name"]
                            _fa = json.loads(_xc["function"]["arguments"])
                            _xr = self._execute_safe(_fn, _fa)
                            _xok = _xr.get("ok", False)
                            _sum = _summarize_tool_result(_fn, _xr)
                            if on_step:
                                on_step({"type": "tool_call", "tool": _fn, "args": _fa, "status": "running"})
                                on_step({"type": "tool_result", "tool": _fn, "status": "success" if _xok else "error", "summary": _sum})
                            steps.append({"type": "tool_call", "tool": _fn, "args": _fa, "status": "running"})
                            steps.append({"type": "tool_result", "tool": _fn, "status": "success" if _xok else "error", "summary": _sum})
                            if _sum:
                                _summaries.append(_sum)
                        final_text = "已执行操作：\n" + "\n".join(f"• {s}" for s in _summaries) if _summaries else "操作已完成。"
                        result = {"text": final_text, "steps": steps}
                        if reasoning:
                            result["reasoning"] = reasoning
                        return result
                    else:
                        # 识别到了文本协议工具调用标记，但**一个都没解析成功**
                        # （典型：未知工具名 / 参数类型还原失败 / 标记未闭合）。
                        # 此时必须给明确降级文案：既不能泄漏标记，也不能静默执行。
                        if _dsml_res is not None and _dsml_res.found:
                            try:
                                _deg = dsml_adapter_module().degraded_message(_dsml_res)
                            except Exception:  # noqa: BLE001
                                _deg = ""
                            if _deg:
                                logger.warning(log_dict({
                                    'module_name': 'tool_calling', 'action': 'dsml',
                                    'msg': '文本协议工具调用全部解析失败，已降级: %s' % (
                                        json.dumps(_dsml_res.log_fields(), ensure_ascii=False),)}))
                                _deg_result = {"text": _deg, "steps": steps}
                                if reasoning:
                                    _deg_result["reasoning"] = reasoning
                                return _deg_result

                        # ⬆ 模型升级检测
                        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] notool round=%d router=%s upgraded=%s' % (round_idx, self._model_router is not None, self._model_upgraded)}))
                        if not self._model_upgraded and self._model_router:
                            _has = any(s.get("type")=="tool_result" and s.get("status")=="success" for s in steps)
                            logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] has_tools=%s' % _has}))
                            if _has:
                                _cn = next((cn for cn,cc in self._model_router._models.items()
                                            if cc.model == self._primary_llm.model), None)
                                _uc = self._model_router.get_upgrade(_cn) if _cn else None
                                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] cn=%s uc=%s' % (_cn, _uc.model if _uc else None)}))
                                if _uc:
                                    try:
                                        from memory.llm_service import LLMService
                                        _nu = LLMService(**_uc.to_llm_kwargs())
                                        _nu._get_client()
                                        self._upgrade_llm = _nu
                                        self._model_upgraded = True
                                        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] ⬆ 已切换到更强模型，继续执行'}))
                                        continue
                                    except Exception as _e:
                                        logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] ❌ 失败: %s' % _e}))

                    # 最终文本降级链：模型文本 > reasoning > 历史助手消息 > 工具步骤摘要
                    final_text = text_preview
                    if not final_text and reasoning:
                        final_text = reasoning
                    if not final_text:
                        final_text = self._get_last_assistant_text(working_messages)
                    if not final_text:
                        tool_summary = self._summarize_tool_steps(steps)
                        final_text = tool_summary or "（无法生成回复）"
                    result = {"text": final_text, "steps": steps}
                    if reasoning:
                        result["reasoning"] = reasoning
                    return result

                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] LLM 返回 %d 个工具调用: %s' % (len(tool_calls), [tc.get('function', {}).get('name', '') for tc in tool_calls])}))

                assistant_msg = {"role": "assistant", "content": None, "tool_calls": []}
                tool_results = []
                for tc in tool_calls:
                    tc_id = tc.get("id", "")
                    func_name = tc.get("function", {}).get("name", "")
                    raw_args = tc.get("function", {}).get("arguments", "{}")
                    if isinstance(raw_args, str):
                        try:
                            raw_args = json.loads(raw_args)
                        except json.JSONDecodeError:
                            logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] %s 参数 JSON 解析失败，原始参数: %s' % (func_name, raw_args[:200])}))
                            # 尝试修复 LLM 常见的 JSON 格式错误
                            fixed = raw_args.strip()
                            # 单引号 → 双引号（LLM 经常用单引号代替双引号）
                            fixed = fixed.replace("'", '"')
                            # 未引号的 key → 加双引号: {key: → {"key":
                            fixed = re.sub(r'([\{,])\s*([a-zA-Z_]\w*)\s*:', r'\1"\2":', fixed)
                            # Python 布尔值/None → JSON 小写
                            fixed = fixed.replace("True", "true").replace("False", "false").replace("None", "null")
                            # 尾随逗号
                            fixed = re.sub(r",\s*([}\]])", r"\1", fixed)
                            try:
                                raw_args = json.loads(fixed)
                                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] %s 参数已通过修复解析成功: %s' % (func_name, raw_args)}))
                            except json.JSONDecodeError:
                                logger.error(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] %s 参数修复后仍然无法解析: %s' % (func_name, fixed[:200])}))
                                raw_args = {}

                    logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] LLM 调用工具: %s, 参数: %s' % (func_name, raw_args)}))

                    tc_entry = {
                        "id": tc_id,
                        "type": "function",
                        "function": {"name": func_name, "arguments": json.dumps(raw_args)},
                    }
                    assistant_msg["tool_calls"].append(tc_entry)

                    # 记录步骤：开始调用工具
                    steps.append({
                        "type": "tool_call",
                        "tool": func_name,
                        "args": raw_args,
                        "status": "running",
                    })
                    if on_step: on_step(steps[-1])

                    result = self._execute_safe(func_name, raw_args)

                    # 连续失败检测：同一工具连续出错则递增计数
                    result_ok = result.get("ok", False)
                    if result_ok or result.get("blocked"):
                        _consecutive_failures[func_name] = 0
                    elif not raw_args or not any(raw_args.values()):
                        # 工具被调用但参数为空或全空 → 可能是 LLM 工具调用缺陷
                        _consecutive_failures[func_name] = _consecutive_failures.get(func_name, 0) + 1
                        if _consecutive_failures[func_name] >= 2:
                            logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] %s 连续 %d 次空参数调用失败，终止工具循环' % (func_name, _consecutive_failures[func_name])}))

                    # 记录步骤：工具返回结果
                    result_ok = result.get("ok", False)
                    result_summary = _summarize_tool_result(func_name, result)
                    steps.append({
                        "type": "tool_result",
                        "tool": func_name,
                        "status": "success" if result_ok else "error",
                        "summary": result_summary,
                    })
                    if on_step: on_step(steps[-1])

                    tool_results.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        # 限制工具结果大小，防止撑爆上下文限制（超过 8000 字符截断）
                        "content": self._truncate_tool_content(
                            json.dumps(_clean_for_json(result), ensure_ascii=False)
                        ),
                    })

                # 先添加 assistant 消息（含 tool_calls），再添加工具结果（OpenAI API 要求顺序）
                working_messages.append(assistant_msg)
                working_messages.extend(tool_results)

                # ⬆ 在多轮调用工具后升级模型（模型每轮返回 JSON tool_calls，不会触发
                # if not tool_calls 分支，所以必须在此处检查）
                if not self._model_upgraded and self._model_router:
                    _has = any(s.get("type")=="tool_result" and s.get("status")=="success" for s in steps)
                    logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] upgraded=%s has=%s router_models=%d' % (self._model_upgraded, _has, len(self._model_router._models))}))
                    if _has:
                        _cn = next((cn for cn,cc in self._model_router._models.items()
                                    if cc.model == self._primary_llm.model), None)
                        _uc = self._model_router.get_upgrade(_cn) if _cn else None
                        logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] cn=%s uc=%s' % (_cn, _uc.model if _uc else None)}))
                        if _uc:
                            try:
                                from memory.llm_service import LLMService
                                _nu = LLMService(**_uc.to_llm_kwargs())
                                _nu._get_client()
                                self._upgrade_llm = _nu
                                self._model_upgraded = True
                                logger.info(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] ✅ 升级: %s -> %s' % (self._primary_llm.model, _uc.model)}))
                            except Exception as _e:
                                logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[UPGRADE] ❌ 失败: %s' % _e}))

                # 检测连续空参数失败：某个工具连续 2+ 次被 LLM 以空参数调用
                # 不再直接终止循环，而是清除计数让 LLM 重新尝试，避免一次失败就放弃
                stuck_tools = [name for name, count in _consecutive_failures.items() if count >= 2]
                if stuck_tools:
                    logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '[ToolCalling] 以下工具连续空参数调用失败: %s，清除计数继续重试' % stuck_tools}))
                    # 记录提示步骤但不终止循环
                    steps.append({
                        "type": "tool_stuck",
                        "tools": stuck_tools,
                        "summary": f"工具 {stuck_tools} 空参数调用失败，已重置计数继续尝试",
                    })
                    if on_step: on_step(steps[-1])
                    # 清除失败计数，给 LLM 再次尝试的机会
                    for name in stuck_tools:
                        _consecutive_failures[name] = 0

            steps.append({"type": "text", "content": "（达到最大工具调用轮次）"})
            if on_step: on_step(steps[-1])
            final_text = self._get_last_assistant_text(working_messages)
            if not final_text:
                tool_summary = self._summarize_tool_steps(steps)
                final_text = tool_summary or "（无法生成回复）"
            result = {"text": final_text, "steps": steps}
            # 尝试从最后响应中提取 reasoning
            if response and hasattr(response, "reasoning_content") and response.reasoning_content:
                result["reasoning"] = response.reasoning_content
            return result
        finally:
            # 注销本 run 的控制块（否则 _runs 会随会话数无界增长）
            self._end_run(_run_id)
            try:
                from agent.tasks import hooks as _task_hooks
                _task_hooks.unregister_run_abort(_task_abort_token)
            except Exception:  # noqa: BLE001
                pass
            # 释放 run deadline（否则会沿线程残留到下一次 run）
            if _deadline_token is not None:
                try:
                    from agent.timeout_budget import reset_run_deadline
                    reset_run_deadline(_deadline_token)
                except Exception:  # noqa: BLE001  释放失败不得影响返回结果
                    pass
            # 取消超时定时器（防止定时器在任务完成后触发）
            if _timeout_timer:
                _timeout_timer.cancel()
            # 释放任务级重试预算（必须 reset，否则预算会沿线程继续泄漏到下一次任务）
            if _budget_token is not None:
                try:
                    from agent.timeout_budget import reset_budget
                    reset_budget(_budget_token)
                except Exception:  # noqa: BLE001  释放失败不得影响返回结果
                    pass
                if _budget is not None:
                    _snap = _budget.snapshot()
                    logger.info(log_dict({'module_name': 'tool_calling', 'action': 'retry_budget',
                                          'msg': '[ToolCalling] 重试预算结算: used=%d denied=%d elapsed=%.2fs'
                                                 % (_snap['used'], _snap['denied'], _snap['elapsed_sec'])}))

    def _call_llm_with_tools(self, messages, system_prompt,
                              max_tokens, temperature, tool_defs):
        """调用 LLM（带工具定义）

        【DSML 根因防线】本方法是 `chat_with_steps` 工具循环里**唯一**出网口，
        而 `tool_defs` 会在最后一轮被置空（`chat_with_steps` 里
        `need_tools = tool_defs if round_idx < self._max_rounds else None`）。
        提示词却是循环开始前渲染好的、不会跟着变 —— 于是"提示词宣告有工具、
        请求却不带 tools"，上游只能退回 DSML 文本协议 ⇒ 用户可见泄漏。
        实测对照见 `agent/tools_prompt_guard.py` 模块 docstring。

        把一致性收在这一处（而不是每个丢弃 tools 的分支各修一次）：
        无论哪条分支把 tool_defs 变成空，提示词都会被就地中和并记
        `event=tools_prompt_mismatch`。
        """
        try:
            from agent.tools_prompt_guard import align_system_prompt_with_tools
            system_prompt, messages = align_system_prompt_with_tools(
                system_prompt, bool(tool_defs),
                site="tool_calling._call_llm_with_tools",
                messages=messages,
                tools_count=len(tool_defs or []),
            )
        except Exception as _g_e:  # noqa: BLE001 守卫异常不得击穿对话主链路
            logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'tools_prompt_guard',
                                   'msg': '一致性守卫异常（按原样继续）: %s' % (_g_e,)}))

        client = self._current_llm._get_client()

        if self._current_llm._is_openai_compat():
            return self._call_llm_openai(client, messages, system_prompt,
                                          max_tokens, temperature, tool_defs)
        else:
            return self._call_llm_anthropic(client, messages, system_prompt,
                                             max_tokens, temperature, tool_defs)

    def _call_llm_openai(self, client, messages, system_prompt,
                          max_tokens, temperature, tool_defs):
        """OpenAI 兼容格式的 LLM 调用"""
        api_messages = []
        if system_prompt:
            api_messages.append({"role": "system", "content": system_prompt})
        api_messages.extend(messages)

        kwargs = {
            "model": self._current_llm.model,
            "messages": api_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tool_defs:
            kwargs["tools"] = tool_defs

        response = client.chat.completions.create(**kwargs)
        return response.choices[0].message

    def _call_llm_anthropic(self, client, messages, system_prompt,
                             max_tokens, temperature, tool_defs):
        """Anthropic Messages API 调用（含工具）"""
        # 1. 转换工具定义：OpenAI → Anthropic
        anthropic_tools = []
        for td in (tool_defs or []):
            fn = td.get("function", td)
            anthropic_tools.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            })

        # 2. 转换消息格式
        anthropic_messages = []
        merged_system = system_prompt

        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content")
            tool_calls = msg.get("tool_calls")

            if role == "system":
                merged_system = (merged_system or "") + "\n" + (content or "")
                continue
            elif role == "tool":
                tc_id = msg.get("tool_call_id", "")
                anthropic_messages.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": tc_id,
                        "content": content or "",
                    }]
                })
            elif role == "assistant" and tool_calls:
                blocks = []
                if content:
                    blocks.append({"type": "text", "text": content})
                for tc in tool_calls:
                    tc_id = tc.get("id", "")
                    func = tc.get("function", {})
                    raw_args = func.get("arguments", "{}")
                    if isinstance(raw_args, str):
                        try:
                            raw_args = json.loads(raw_args)
                        except json.JSONDecodeError:
                            raw_args = {}
                    blocks.append({
                        "type": "tool_use",
                        "id": tc_id,
                        "name": func.get("name", ""),
                        "input": raw_args,
                    })
                anthropic_messages.append({"role": "assistant", "content": blocks})
            else:
                anthropic_messages.append({"role": role, "content": content})

        # 3. 调用 API
        kwargs = {
            "model": self._current_llm.model,
            "messages": anthropic_messages,
            "max_tokens": max(2048, max_tokens),
            "temperature": temperature,
        }
        if merged_system:
            # [TLM-L1] Provider 缓存 - Anthropic prompt caching
            # Why: 把 system 转为带 cache_control 的 list[dict],固定区末尾标记 ephemeral,
            #      缓存命中可降低 ~90% 输入成本。条件分支:环境变量可关闭(向后兼容旧测试)。
            #      本层为纯转发层,只标记缓存不组装消息顺序。
            cache_enabled = os.environ.get("LLM_CACHE_CONTROL_ENABLED", "true").lower() == "true"
            _sys_len = len(merged_system or "")
            if cache_enabled:
                try:
                    kwargs["system"] = [{
                        "type": "text",
                        "text": merged_system,
                        "cache_control": {"type": "ephemeral"},
                    }]
                    # [CacheControl] 注入成功埋点(每次调用记录,debug 避免噪音)
                    logger.debug(log_dict({
                        'module_name': 'tool_calling',
                        'action': '_call_llm_anthropic.cache_control.injected',
                        'msg': '[CacheControl] injected ephemeral at fixed-region end '
                               '(system_len=%d, mark=list[dict])' % _sys_len,
                        'system_len': _sys_len,
                        'cache_control_type': 'ephemeral',
                        'system_form': 'list_dict',
                    }))
                except Exception as _inj_e:
                    # 兜底降级:provider SDK 不支持 cache_control 字段时静默降级为字符串
                    kwargs["system"] = merged_system
                    logger.warning(log_dict({
                        'module_name': 'tool_calling',
                        'action': '_call_llm_anthropic.cache_control.fallback',
                        'msg': '[CacheControl] inject failed, fallback to string: %s' % (_inj_e,),
                        'system_len': _sys_len,
                        'system_form': 'string',
                        'error': str(_inj_e),
                    }))
            else:
                kwargs["system"] = merged_system  # 向后兼容(旧测试断言字符串)
                logger.debug(log_dict({
                    'module_name': 'tool_calling',
                    'action': '_call_llm_anthropic.cache_control.disabled',
                    'msg': '[CacheControl] disabled by env (LLM_CACHE_CONTROL_ENABLED=false)',
                    'system_len': _sys_len,
                    'system_form': 'string',
                }))
        if anthropic_tools:
            kwargs["tools"] = anthropic_tools

        response = client.messages.create(**kwargs)

        # [TLM-L1] Provider 缓存埋点 - 提取 usage 记录命中指标
        # Why: response.usage.cache_read_input_tokens 表示命中数,cache_creation_input_tokens
        #      表示创建数。失败兜底不阻塞主路径(纯转发层职责)。
        try:
            usage = getattr(response, "usage", None)
            if usage:
                cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
                cache_creation = getattr(usage, "cache_creation_input_tokens", 0) or 0
                input_tokens = getattr(usage, "input_tokens", 0) or 0
                output_tokens = getattr(usage, "output_tokens", 0) or 0
                if cache_read or cache_creation or input_tokens:
                    # [CacheControl] 命中回写埋点(每次调用记录实际命中值)
                    logger.debug(log_dict({
                        'module_name': 'tool_calling',
                        'action': '_call_llm_anthropic.cache_control.hit',
                        'msg': '[CacheControl] usage: cache_read=%d cache_creation=%d '
                               'input=%d output=%d' % (
                                   cache_read, cache_creation, input_tokens, output_tokens),
                        'cache_read_tokens': cache_read,
                        'cache_creation_tokens': cache_creation,
                        'input_tokens': input_tokens,
                        'output_tokens': output_tokens,
                    }))
        except Exception as _usage_e:
            logger.debug(log_dict({
                'module_name': 'tool_calling',
                'action': '_call_llm_anthropic.cache_control.usage_failed',
                'msg': '[CacheControl] usage 提取降级忽略: %s' % (_usage_e,),
            }))

        # 4. 转换响应回统一格式
        return self._anthropic_to_openai(response)

    def _anthropic_to_openai(self, response):
        """将 Anthropic Message 响应包装为 OpenAI 兼容格式

        Anthropic 的 content 包含 text + tool_use 块，
        转为 OpenAI message 的 tool_calls 对象列表格式。
        """
        from types import SimpleNamespace

        text_parts = []
        tool_call_objs = []

        for block in getattr(response, "content", []):
            btype = getattr(block, "type", "")
            if btype == "text":
                text_parts.append(getattr(block, "text", ""))
            elif btype == "tool_use":
                # 构造与 OpenAI tool_call 对象兼容的结构
                fn = SimpleNamespace()
                fn.name = getattr(block, "name", "")
                fn.arguments = json.dumps(getattr(block, "input", {}))
                tc = SimpleNamespace()
                tc.id = getattr(block, "id", "")
                tc.type = "function"
                tc.function = fn
                tool_call_objs.append(tc)

        wrapper = SimpleNamespace()
        wrapper.content = "".join(text_parts)
        wrapper.tool_calls = tool_call_objs if tool_call_objs else None
        wrapper.role = "assistant"
        return wrapper

    def _extract_tool_calls(self, response) -> list[dict]:
        """从 LLM 响应中提取 tool_calls"""
        if hasattr(response, "tool_calls"):
            calls = response.tool_calls
            if calls:
                return [
                    {
                        "id": c.id,
                        "function": {
                            "name": c.function.name,
                            "arguments": c.function.arguments,
                        },
                    }
                    for c in calls
                ]
        if isinstance(response, dict):
            return response.get("tool_calls") or []
        return []

    def _extract_reasoning(self, response) -> str | None:
        """从 LLM 响应中提取推理过程（reasoning_content），如 DeepSeek-R1 等模型提供"""
        if hasattr(response, "reasoning_content"):
            return response.reasoning_content or None
        if isinstance(response, dict):
            return response.get("reasoning_content") or response.get("reasoning") or None
        return None

    def _extract_text(self, response) -> str:
        """从 LLM 响应中提取文本内容"""
        if hasattr(response, "content"):
            return response.content or ""
        if isinstance(response, dict):
            return response.get("content", "") or response.get("text", "")
        return str(response)

    def _execute_safe_core(self, func_name: str, args: dict) -> dict:
        """执行工具核心逻辑（可被 mock 替换以便测试）

        Why: 分离核心执行与 trace/retry 包装，便于单元测试 mock 此方法
            验证 _execute_safe 的 trace 记录行为。
        """
        result = tools.call(func_name, **args)
        if not isinstance(result, dict):
            result = {"ok": True, "result": str(result)}
        if "ok" not in result:
            result["ok"] = True
        return result

    def _record_unified_tool_trace(self, func_name: str, args: dict,
                                   result: dict, started_mono: float) -> None:
        """工具级统一 Trace 记录（TASK-S2-01 透传 + TASK-S3-01 capability_id 改写）。

        仅在存在任务级 TraceContext（由 orchestrator/TraceFacade.start 注入）时记录；
        否则跳过——不单独为无上下文工具调用新建统一 Trace（避免污染共享台账）。
        任何异常都不影响工具执行主路径。

        TASK-S3-01（消费 S2-01 遗留 #1）：落账键由**工具名**改为 canonical
        ``capability_id``（``cp.<source>.<name>``），使工具级 Trace 与
        `data/descriptors.json` 台账用**同一个键**直接 join
        （``UnifiedTraceStore.list_by_capability(capability_id)``），
        不再依赖 registry 侧事后匹配。改写失败时回退工具名原文——**不丢轨迹**。

        【2026-10-02 新增：业务指标埋点，刻意放在 TraceContext 早退**之前**】
        本方法原先只做统一 Trace，而统一 Trace 需要任务级 TraceContext、没有就直接 return。
        业务指标**不需要**该前提，若放到早退之后，则"没有任务级上下文"的工具调用
        （恰恰是绝大多数）又会变成零埋点 —— 那正是本次要修的病灶（见交付报告 §9.18）。
        本方法是 `_execute_safe` 的**唯一收口**：成功、ToolError、未捕获异常、重试耗尽
        四条终态路径**都会**调用它 ⇒ 一次调用恰好记一条，不会重复也不会漏。
        """
        # ── 业务指标（tool_call_total / tool_call_duration_seconds）──────────
        #   失败绝不影响工具执行主路径（与既有 Trace 同一纪律）。
        try:
            from agent.monitoring.business_metrics import record_tool_call
            _ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
            # 分类取自既有 canonical id（cp.<source>.<name>）的中段，不新造真相源
            _cap_parts = str(resolve_tool_capability_id(func_name) or "").split(".")
            _category = _cap_parts[1] if len(_cap_parts) >= 3 else "unknown"
            # 注意单位：指标名是 ..._duration_seconds ⇒ 传**秒**（perf_counter 差值本就是秒）
            record_tool_call(func_name, _category, _ok, time.perf_counter() - started_mono)
        except Exception:  # noqa: BLE001 埋点失败绝不阻断工具执行
            pass

        # ── 工具使用台账（stage=tool，2026-10-29）─────────────────────
        #  为什么在这里：本方法是四条终态（成功 / ToolError / 未捕获异常 / 重试耗尽）的
        #  唯一收口，所以「工具被调用几次、成功率多少、慢在哪」只需一条写入点，
        #  不会重复也不会漏。与技能台账同一份文件（agent/skills_mgmt/usage_log.py），
        #  查询见 GET /api/skills-mgmt/usage/stats 的 tools 段。
        try:
            from agent.skills_mgmt import usage_log
            _ok_tool = bool(result.get("ok", True)) if isinstance(result, dict) else True
            _err_tool = ""
            if not _ok_tool and isinstance(result, dict):
                _err_tool = str(result.get("error_code") or result.get("error") or "")
            usage_log.record_tool(
                func_name,
                success=_ok_tool,
                latency_ms=(time.perf_counter() - started_mono) * 1000,
                error_code=_err_tool,
            )
        except Exception:  # noqa: BLE001 观测失败绝不阻断工具执行
            pass

        try:
            from agent.observability.trace_v2 import TraceContext, TraceFacade
            if TraceContext.current() is None:
                return
            ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
            status = "success" if ok else "error"
            error_code = ""
            if not ok and isinstance(result, dict):
                error_code = result.get("error_code") or result.get("error") or "ToolError"
            TraceFacade.instance().record(
                resolve_tool_capability_id(func_name), args=args, output=result,
                status=status, error_code=error_code,
                duration_ms=(time.perf_counter() - started_mono) * 1000,
            )
        except Exception:  # noqa: BLE001  统一 Trace 失败绝不阻断工具执行
            pass

    def _execute_safe(self, func_name: str, args: dict) -> dict:
        """安全执行工具（集成 trace 记录 + 错误恢复 + 结果后处理）"""
        _unified_start = time.perf_counter()
        # trace 记录（安全降级：recorder 不可用时不影响工具执行）
        recorder = None
        ctx = None
        try:
            from agent.observability.tool_trace import ToolTraceRecorder
            recorder = ToolTraceRecorder.instance()
            ctx = recorder.start_trace(func_name, args)
        except Exception:
            pass

        # ── 调用身份：**编排层在发出前预分配** call_id（V2.0 INV-04）──────────
        # 【为什么必须在这里预分配】审计实测：agent/ 全域 call_id = 0 命中，
        #   调用身份由 20+ 处在**执行体内部**现场自造 12 位 id
        #   （tools/__init__.py:494、permission_system.py:644、llm_monitor.py:158 …）。
        #   后果是审计链 / 统一 Trace / 成本台账没有共同主键 ⇒ 无法归位。
        # 【为什么一个 id 覆盖全部重试】V2.0 §3.11 定义 idempotency_key = call_id，
        #   而幂等的前提正是「重试不换 id」。故在**重试循环之外**分配一次。
        from agent.capregistry.identity import call_scope, new_call_id
        _call_id = new_call_id()

        # 工具后果等级（read/write/execute/extend）—— 决定「能否重试」。
        # 取不到 ⇒ 空串 ⇒ 视为后果未知 ⇒ 不重试（fail-closed，见 ErrorRecovery）。
        from agent.response_workflows import resolve_tool_effect
        _tool_effect = resolve_tool_effect(func_name)

        # 工具错误恢复工作流（V2.0 §3.6 七分类 + INV-09 幂等闸门）
        # 【为什么这里不再静默吞 ImportError】改动前导入的
        #   ErrorRecovery / ToolResultProcessor **在本仓从来不存在**（实测类定义数 0），
        #   该 ImportError 被吞掉的后果是：工具失败**永不重试**、
        #   compress_verbose **永不执行**（上下文压缩形同虚设），且全程无声。
        #   这违反 INV-08（禁止静默降级），故失败必须**显式告警**并声明本次不重试。
        try:
            from agent.response_workflows import ErrorRecovery, ToolResultProcessor
            has_workflow = True
        except ImportError as _wf_err:  # pragma: no cover - 仅当依赖被删除时触发
            has_workflow = False
            logger.error(log_dict({'module_name': 'tool_calling', 'action': 'error_recovery',
                                   'msg': '[ToolCalling] 工具错误恢复工作流不可用'
                                          '（工具失败将不重试、结果不压缩）: %s' % _wf_err}))

        for attempt in range(3):
            try:
                # call_id 覆盖本次调用（含其全部重试）——执行体只读不建
                with call_scope(_call_id):
                    result = self._execute_safe_core(func_name, args)

                # 后处理：格式化 + 压缩（V2.0 §4.5 token 预算一等公民）
                if has_workflow and result.get("ok"):
                    try:
                        _cr = ToolResultProcessor.compress_verbose(result)
                        if _cr.get("compressed"):
                            logger.info(log_dict({
                                'module_name': 'tool_calling', 'action': 'result_compress',
                                'msg': '[ToolCalling] 工具 %s 结果已压缩: 字段=%s, 省下 %d 字符'
                                       % (func_name, _cr.get("fields"), _cr.get("saved_chars"))}))
                    except Exception as _compress_err:  # noqa: BLE001  压缩失败不影响结果
                        logger.debug(log_dict({'module_name': 'tool_calling', 'action': 'result_compress',
                                               'msg': '结果压缩失败（原样返回）: %s' % _compress_err}))

                if recorder is not None and ctx is not None:
                    recorder.finish_trace(ctx, result, None)
                self._record_unified_tool_trace(func_name, args, result, _unified_start)
                return result
            except tools.ToolError as e:
                error_msg = str(e)
                # 用错误恢复工作流决定是否重试（含 INV-09 幂等闸门与 run 级预算）
                if has_workflow:
                    plan = ErrorRecovery.get_recovery_plan(
                        error_msg, attempt, tool_name=func_name, effect=_tool_effect)
                    if plan["should_retry"]:
                        logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'error_recovery',
                                                'msg': '[恢复] call_id=%s %s (尝试 %d/%d, %.1fs 后重试)'
                                                       % (_call_id, plan['message'], attempt + 1,
                                                          ErrorRecovery.MAX_ATTEMPTS, plan['delay'])}))
                        time.sleep(plan["delay"])
                        continue
                    # 【为什么不重试也必须留痕】INV-08：判定结果必须可归因，
                    #   否则"没重试"与"代码路径到不了"在事后无法区分
                    #   —— 这正是本次改动要修的病灶本身。
                    logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'error_recovery',
                                            'msg': '[恢复] call_id=%s 工具 %s 不重试: %s'
                                                   % (_call_id, func_name, plan['reason'])}))
                result = {"ok": False, "error": error_msg}
                if recorder is not None and ctx is not None:
                    recorder.finish_trace(ctx, result, e)
                self._record_unified_tool_trace(func_name, args, result, _unified_start)
                return result
            except Exception as e:
                logger.error(log_dict({'module_name': 'tool_calling', 'action': 'log', 'msg': '工具 %s 执行异常: %s' % (func_name, e)}))
                if has_workflow:
                    plan = ErrorRecovery.get_recovery_plan(
                        str(e), attempt, tool_name=func_name, effect=_tool_effect)
                    if plan["should_retry"]:
                        logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'error_recovery',
                                                'msg': '[恢复] call_id=%s %s (尝试 %d/%d, %.1fs 后重试)'
                                                       % (_call_id, plan['message'], attempt + 1,
                                                          ErrorRecovery.MAX_ATTEMPTS, plan['delay'])}))
                        time.sleep(plan["delay"])
                        continue
                    logger.warning(log_dict({'module_name': 'tool_calling', 'action': 'error_recovery',
                                            'msg': '[恢复] call_id=%s 工具 %s 不重试: %s'
                                                   % (_call_id, func_name, plan['reason'])}))
                result = {"ok": False, "error": f"工具执行异常: {e}"}
                if recorder is not None and ctx is not None:
                    recorder.finish_trace(ctx, result, e)
                self._record_unified_tool_trace(func_name, args, result, _unified_start)
                return result

        result = {"ok": False, "error": f"工具 {func_name} 执行失败（已重试 3 次）"}
        if recorder is not None and ctx is not None:
            recorder.finish_trace(ctx, result, None)
        self._record_unified_tool_trace(func_name, args, result, _unified_start)
        return result

    def _get_last_assistant_text(self, messages: list) -> str:
        """从消息列表中获取最后一条助手文本"""
        for msg in reversed(messages):
            if msg.get("role") == "assistant" and msg.get("content"):
                return msg["content"]
        return ""

    @staticmethod
    def _summarize_tool_steps(steps: list[dict]) -> str:
        """从工具执行步骤中生成摘要（当模型未返回文本时的备用回复）"""
        tool_calls_done = [s for s in steps if s.get("type") == "tool_result" and s.get("status") == "success"]
        if not tool_calls_done:
            return ""
        lines = ["以下是执行结果："]
        for s in tool_calls_done:
            tool_name = s.get("tool", "")
            summary = s.get("summary", "")
            if summary:
                lines.append(f"  • {tool_name}: {summary}")
        return "\n".join(lines)

    @staticmethod
    def _extract_xml_tool_calls(text: str) -> list[dict]:
        """从模型输出文本中提取 XML / DSML 格式的工具调用（解析层**唯一**入口）

        为什么这里收敛到 ``agent/dsml_adapter``（而不是在本函数里再加一套正则）：
        实测上游在「模型知道自己有工具、但请求未走结构化 tools 通路」时，会把
        **DSML**（DeepSeek 原生 agent 标记）当纯文本塞进 ``content``，
        同时 ``finish_reason="stop"`` / ``tool_calls=None``。而本函数原先的正则
        对这一形态**完全失配**，三层原因叠加：

        1. 分隔符是**全角竖线 U+FF5C**（实测全仓 393 处 / 4 文件；半角 0 处），
           而原正则要求半角冒号的命名空间前缀；
        2. 外层标签是 **``calls``**（实测含 ``calls``=True、含 ``tool_calls``=False），
           而原正则只认 ``tool_calls``；
        3. 全仓 ``git grep DSML -- "*.py"`` 零命中 ⇒ 平台从未实现过 DSML 适配器。

        因此把适配器抽到 ``agent/dsml_adapter.py``（**纯函数、可单测、无重依赖**），
        本函数与 ``orchestrator`` 的 XML 分支共用它 —— 避免"两处各写一套正则"
        这种第二真相源。

        兼容性：返回结构与 JSON ``tool_calls`` 同构，既有的
        ``<tool_calls>`` / ``<dsml:tool_calls>`` 形态行为不变（id 前缀仍为 ``xml_``）。
        新增能力：全角/半角分隔符、``calls``/``tool_calls`` 标签、按目标工具
        JSON Schema 做参数类型还原、未闭合标记有界处理。

        Returns:
            list[dict]: 与 JSON tool_calls 兼容的格式；解析失败或工具未知时返回 ``[]``
                        （**不猜、不改名**，失败详情走 ``event=dsml_parse_error`` 日志）
        """
        return _parse_text_tool_calls(text, id_prefix="xml")[1]

    @staticmethod
    def _prepare_text_and_tool_calls(text: str):
        """解析层唯一入口的**完整**形态：``(剥离标记后的正文, 工具调用, 解析结果)``

        调用方需要"正文"（不只是工具调用）时必须用这个：
        ``_extract_xml_tool_calls`` 只返回工具调用，若调用方继续拿**未剥离**的原文
        当正文，标记照样会泄漏给用户。
        """
        return _parse_text_tool_calls(text, id_prefix="xml")

    @staticmethod
    def _truncate_tool_content(content: str, max_chars: int = 3000) -> str:
        """截断过长的工具结果内容，防止撑爆 LLM 上下文窗口"""
        if len(content) <= max_chars:
            return content
        truncated = content[:max_chars]
        truncated += f'\n\n...（结果过长，已截断至 {max_chars} 字符）'
        return truncated


def _summarize_tool_result(tool_name: str, result) -> str:
    """生成工具执行结果的简短摘要"""
    # 防御：工具可能返回字符串而非 dict（如 _remember 校验失败）
    if not isinstance(result, dict):
        return str(result)[:200]
    if result.get("ok") is False:
        # 支持 error 和 message 两种键名（ExtensionManager 等使用 message）
        err_msg = result.get("error") or result.get("message") or ""
        if not err_msg:
            # 没有 error 信息时，尝试从 exit_code 推断
            exit_code = result.get("exit_code", result.get("code"))
            if exit_code is not None:
                err_msg = f"命令退出 (exit_code={exit_code})"
            else:
                err_msg = "未知错误"
        return f"执行失败: {err_msg}"
    if tool_name == "web_search":
        results_list = result.get("results", [])
        if results_list:
            items = []
            for r in results_list[:3]:  # 最多取3条
                title = r.get("title", "")
                snippet = r.get("snippet", "") or r.get("body", "") or ""
                item_parts = []
                if title:
                    item_parts.append(title[:60])
                if snippet:
                    item_parts.append(snippet[:120])
                if item_parts:
                    items.append(" · ".join(item_parts))
            if items:
                return f"找到 {len(results_list)} 条结果:\n" + "\n---\n".join(items)
            return f"找到 {len(results_list)} 条结果"
        return "未找到相关结果"
    if tool_name == "web_get":
        text = result.get("text", "")
        title = result.get("title") or result.get("parsed", {}).get("title", "")
        if title:
            return f"已获取页面: {title[:60]}"
        return f"已获取页面 ({len(text)} 字符)"
    if tool_name == "read_file":
        content = result.get("content", "") or result.get("result", "")
        return f"已读取文件 ({len(str(content))} 字符)"
    if result.get("result"):
        return str(result["result"])[:60]
    return f"执行成功"


def summarize_tool_result(tool_name: str, result) -> str:
    """公共入口:生成工具执行结果摘要(供 scripts/ 等外部模块 import)

    Why: _summarize_tool_result 为内部实现,scripts/export_sft_dataset.py
         需构造 SFT 五元组的 assistant_response,通过公共入口保持向后兼容。
    """
    return _summarize_tool_result(tool_name, result)


def dsml_adapter_module():
    """惰性取 ``agent.dsml_adapter`` 模块（导入失败时抛，由调用方兜）

    做成函数是为了：解析层其它位置（如降级文案）不必在模块顶层 import，
    避免"适配器本身出问题"时把整个 ``tool_calling`` 模块拖到导不进来。
    """
    from agent import dsml_adapter
    return dsml_adapter


def _parse_text_tool_calls(text, id_prefix: str = "xml"):
    r"""解析层唯一入口：``(剥离标记后的正文, 工具调用列表, 解析结果)``

    把 ``agent/dsml_adapter`` 的调用包一次，集中做三件事：

    1. **门控**：用适配器的 ``has_marker`` 判否，替换原先只认 ``tool_calls``
       的失配正则（``<(?:\w+:)?tool_calls[\s>]``）；
    2. **结构化日志**：解析失败必须留证据，**不允许** ``except: pass`` 吞掉
       —— 适配器本身不抛异常，这里只补日志；
    3. **异常隔离**：解析层任何意外都不得击穿主链路（降级为"无工具调用 + 原文"），
       但异常本身要记 error 日志。

    Returns:
        ``(content, tool_calls, result)``。``result`` 在"无标记"时为 ``None``。
    """
    if not text or not isinstance(text, str):
        return text, [], None
    try:
        dsml_adapter = dsml_adapter_module()
    except Exception as _imp_e:  # noqa: BLE001 适配器缺失不得击穿主链路
        logger.error(log_dict({
            'module_name': 'tool_calling', 'action': 'dsml',
            'msg': 'DSML 适配器导入失败，本次跳过文本协议解析: %s' % (_imp_e,)}))
        return text, [], None

    try:
        if not dsml_adapter.has_marker(text):
            return text, [], None
        res = dsml_adapter.extract(text, id_prefix=id_prefix)
    except Exception as _e:  # noqa: BLE001
        logger.error(log_dict({
            'module_name': 'tool_calling', 'action': 'dsml',
            'msg': 'DSML/XML 文本协议解析异常（已降级为无工具调用）: %s' % (_e,)}))
        return text, [], None

    if res.errors or res.unclosed or res.truncated:
        fields = res.log_fields()
        logger.warning(log_dict({
            'module_name': 'tool_calling', 'action': 'dsml',
            'msg': '文本协议工具调用解析未完全成功: %s' % (json.dumps(fields, ensure_ascii=False),)}))
    elif res.tool_calls:
        logger.info(log_dict({
            'module_name': 'tool_calling', 'action': 'dsml',
            'msg': '[ToolCalling] 检测到文本协议工具调用: %d 个 %s' % (
                len(res.tool_calls),
                [t["function"]["name"] for t in res.tool_calls])}))
    return res.content, res.tool_calls, res
