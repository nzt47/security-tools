"""LifecycleManager — 云枢生命周期管理器

职责:
- 系统初始化（组件组装、模块加载）
- start/stop/restart 生命周期
- 自主维护循环（健康检查、压缩、修剪、摘要）
- 扩展管理器与搜索引擎延迟初始化
- LLM 配置与模型管理

依赖注入（DI）模式
-------------------
为避免与子模块形成强耦合（特别是循环依赖），本类支持通过 ``__init__``
的可选 ``*_factory`` 参数注入工厂函数。每个工厂对应一个原本通过方法体
内延迟导入创建的子组件：

- ``tool_calling_service_factory`` → 替代 ``from agent.tool_calling import ToolCallingService``
- ``workflow_engine_factory``       → 替代 ``WorkflowEngine`` + ``register_builtin_rules``
- ``subagent_manager_factory``      → 替代 ``from agent.subagent.lifecycle import SubagentLifecycleManager``
- ``search_engine_factory``        → 替代 ``from agent.web import SearchEngine``
- ``extension_manager_factory``     → 替代 ``from agent.extensions.manager import ExtensionManager``
- ``llm_service_factory``          → 替代 ``from memory.llm_service import LLMService``

未注入时回落到延迟导入，保持 100% 向后兼容。
"""

import logging
import os
import json
import threading
import time
import sys as _sys
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Tuple
from agent.logging_utils import log_dict

# TASK-S9-01: 会话级「本轮 tool_steps / reasoning」存储（替代全局实例属性）
from agent.orchestrator.turn_state import TurnStateStore

# digital_life 符号延迟到文件末尾导入，避免与 digital_life.py:369 形成模块级循环导入.
# 不变量(不易): 这些符号仅在方法/函数内使用(运行时解析), 模块加载完成时已就绪.
# 循环链(修复前): lifecycle_manager.py:38→digital_life.py:369→agent.orchestrator.LifecycleManager
#   →lifecycle_manager.py(未完成, LifecycleManager 类未定义) → ImportError.
# 修复后: LifecycleManager 类先定义, digital_life.py:369 经 __getattr__ 获取
#   LifecycleManager 时类已就绪; 本文件末尾的 digital_life import 此时 digital_life
#   在 sys.modules 中部分初始化, 但所需符号(369 行前已定义)可被安全获取.
import uuid

# 导入 set_trace_id 用于后台线程设置专属 trace_id
# 注意：digital_life.py 的公共接口未导出 set_trace_id，故此处直接从 tracing 模块导入
from agent.monitoring.tracing import set_trace_id

logger = logging.getLogger(__name__)

# 【2026-10-03 审计 P1-4/P2-5】窗口默认值取同一份常量；config.yaml **不参与**运行时配置合成
# （来源标注见下方 _initialize_core_systems 里的注释与实测）。
from config import MEMORY_TOKEN_LIMIT_DEFAULT as _MEMORY_TOKEN_LIMIT_DEFAULT  # noqa: E402



def _trace_id():
    """获取 trace_id，优先复用上下文，无则生成临时 ID（结构化日志用）"""
    try:
        _tid = get_trace_id()
        if _tid:
            return _tid
    except Exception:
        pass
    return uuid.uuid4().hex[:16]
class LifecycleManager:
    """云枢生命周期管理

    处理系统启动、初始化、组件组装、维护循环和资源释放。
    DigitalLife 继承此类以获取生命周期能力。
    """

    def __init__(
        self,
        config: Optional[dict] = None,
        *,
        tool_calling_service_factory: Optional[Callable] = None,
        workflow_engine_factory: Optional[Callable] = None,
        subagent_manager_factory: Optional[Callable] = None,
        search_engine_factory: Optional[Callable] = None,
        extension_manager_factory: Optional[Callable] = None,
        llm_service_factory: Optional[Callable] = None,
        short_term_memory_factory: Optional[Callable] = None,
        memory_reviewer_factory: Optional[Callable] = None,
    ):
        """
        初始化数字生命——唤醒云枢

        初始化顺序：身体 → 思维 → 记忆 → 行为 → 权限

        Args:
            config: 配置字典，结构与 Config.DEFAULT 一致
            tool_calling_service_factory: 可选工厂 ``Callable[[LLMService, dict], ToolCallingService]``
                返回 ``ToolCallingService`` 实例。未注入时延迟导入 ``agent.tool_calling.ToolCallingService``。
            workflow_engine_factory: 可选工厂 ``Callable[[], Tuple[WorkflowEngine, Callable]]``
                返回 ``(engine, register_builtin_rules_fn)``。未注入时延迟导入。
            subagent_manager_factory: 可选工厂 ``Callable[[int], SubagentLifecycleManager]``
                接收 ``max_subagents`` 参数。未注入时延迟导入。
            search_engine_factory: 可选工厂 ``Callable[[dict], SearchEngine]``
                接收配置字典。未注入时延迟导入 ``agent.web.SearchEngine``。
            extension_manager_factory: 可选工厂 ``Callable[[], ExtensionManager]``
                返回完全初始化的 ``ExtensionManager``。未注入时延迟导入并执行完整装配流程。
            llm_service_factory: 可选工厂 ``Callable[..., LLMService]``
                接收 ``**kwargs`` 透传。未注入时延迟导入 ``memory.llm_service.LLMService``。
        """
        config = config or {}
        self._config = config

        # 【修复】预导入 sentence_transformers，规避 Windows 上 0xC0000005 崩溃
        # 根因：DigitalLife 构造时 VectorStore._get_shared_encoder 首次 import
        #       sentence_transformers，其内部 datasets/pyarrow(native) 与已加载
        #       的库冲突导致 ACCESS_VIOLATION。在构造早期(相对干净环境)完成包导入，
        #       后续 _get_shared_encoder 直接复用 sys.modules 不再走崩溃路径。
        # 失败仅降级日志，不阻断启动（VectorStore 回退 JSON/BM25，守【不易】主链路稳定）。
        # 【日志埋点】记录预导入耗时/是否命中缓存/异常明细，便于 0xC0000005 复现排查
        _st_t0 = time.time()
        _st_in_cache = "sentence_transformers" in _sys.modules
        try:
            import sentence_transformers  # noqa: F401
            logger.info(log_dict({
                "module_name": "lifecycle_manager",
                "action": "lifecycle_manager.pre_import_sentence_transformers.ok",
                "message": "[修复埋点] sentence_transformers 预导入成功(耗时 %.1fms, 预缓存=%s)，"
                           "后续 VectorStore 将复用 sys.modules 避开崩溃路径"
                           % ((time.time() - _st_t0) * 1000, _st_in_cache),
                "elapsed_ms": round((time.time() - _st_t0) * 1000, 1),
                "cached": _st_in_cache,
            }))
        except Exception as _st_e:
            logger.warning(log_dict({
                "module_name": "lifecycle_manager",
                "action": "lifecycle_manager.pre_import_sentence_transformers.failed",
                "message": "[修复埋点] sentence_transformers 预导入失败(耗时 %.1fms)，"
                           "向量检索将降级（不阻断启动）: %s"
                           % ((time.time() - _st_t0) * 1000, _st_e),
                "error": "%s: %s" % (type(_st_e).__name__, _st_e),
                "elapsed_ms": round((time.time() - _st_t0) * 1000, 1),
            }))

        # 【兼容补丁】Python 3.12 + multiprocess resource_tracker 的 _recursion_count
        # site-packages 手工补丁会在 pip 重装 multiprocess 后丢失，此处由应用层注入兜底：
        # 给 threading.RLock 补回 3.12 移除的 _recursion_count（语义与 3.11 一致），
        # 消除 shutdown 时 "Exception ignored" 告警。失败仅降级，不阻断启动。
        try:
            from agent.utils.compatibility import apply_multiprocess_compat_patch
            if apply_multiprocess_compat_patch():
                logger.info(log_dict({
                    "module_name": "lifecycle_manager",
                    "action": "lifecycle_manager.apply_multiprocess_compat_patch.ok",
                    "message": "[兼容补丁] 已注入 threading.RLock._recursion_count "
                               "(Python 3.12 + multiprocess 兼容)",
                }))
        except Exception:
            pass  # 补丁失败仅降级，不阻断启动

        # 后台自主循环线程专属 trace_id（解决 ContextVar 不自动继承到子线程问题）
        # 子线程在 _autonomous_loop 入口调用 set_trace_id(self._lifecycle_trace_id) 显式注入
        self._lifecycle_trace_id = f"lifecycle-{uuid.uuid4().hex[:16]}"

        # 依赖注入：保存工厂引用，供后续延迟初始化使用
        # 未注入（None）时回落到原有的延迟导入路径，保持向后兼容
        self._tool_calling_service_factory = tool_calling_service_factory
        self._workflow_engine_factory = workflow_engine_factory
        self._subagent_manager_factory = subagent_manager_factory
        self._search_engine_factory = search_engine_factory
        self._extension_manager_factory = extension_manager_factory
        self._llm_service_factory = llm_service_factory
        self._short_term_memory_factory = short_term_memory_factory
        self._memory_reviewer_factory = memory_reviewer_factory

        self._log_initialization_start()
        self._check_module_availability()
        self._configure_v2_features()
        self._initialize_core_systems()
        self._initialize_optional_systems()
        self._log_initialization_summary()

    # ════════════════════════════════════════════════════════════════════
    #  初始化子步骤
    # ════════════════════════════════════════════════════════════════════

    def _log_initialization_start(self):
        """输出初始化启动日志"""
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_start.log', 'message': '=' * 80}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_start.ok', 'message': '[OK] 云枢初始化开始'}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_start.log', 'message': '=' * 80}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_start.orchestrator', 'message': '(采用 P1 模块化架构: orchestrator/LifecycleManager)'}))

    def _check_module_availability(self):
        """检查并记录各模块可用性状态"""
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._check_module_availability.log', 'message': '[模块] 模块可用性检查:'}))
        modules = [
            ("LifeTrace", _LIFETRACE_AVAILABLE),
            ("Persona", _PERSONA_AVAILABLE),
            ("Planning", _PLANNING_AVAILABLE),
            ("Vector Memory", _MEMORY_AVAILABLE),
            ("Monitoring", _MONITORING_AVAILABLE),
            ("Voice", _VOICE_AVAILABLE),
            ("OCR", _OCR_AVAILABLE),
            ("P6 Snapshot", _P6_SNAPSHOT_AVAILABLE),
        ]
        for name, available in modules:
            status = "[OK] 可用" if available else "[FAIL] 不可用"
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._check_module_availability.log', 'message': '   - %s: %s' % (name, status)}))

    def _configure_v2_features(self):
        """配置 V2 功能开关

        综合三个条件决定 V2 功能是否启用：
        1. 用户配置请求（features.v2_xxx）
        2. 模块可用性（_LIFETRACE_AVAILABLE / _PERSONA_AVAILABLE）
        3. UI 配置节开关（is_section_enabled，配置模块异常时默认启用）
        """
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._configure_v2_features.v2', 'message': '[V2] V2 功能配置:'}))
        features = self._config.get("features", {})
        requested_lifetrace = features.get("v2_lifetrace", False)
        requested_persona = features.get("v2_persona", False)
        requested_distillation = features.get("v2_distillation", False)

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._configure_v2_features.v2_lifetrace', 'message': '  请求: v2_lifetrace=%s, v2_persona=%s, v2_distillation=%s' % (requested_lifetrace, requested_persona, requested_distillation)}))

        # 查询 UI 配置节开关；配置模块异常时默认启用（不阻塞 V2 功能）
        try:
            from agent.system_prompt_config import is_section_enabled
            lifetrace_section_enabled = is_section_enabled("lifetrace", default=True)
            persona_section_enabled = is_section_enabled("persona", default=True)
            distillation_section_enabled = is_section_enabled("distillation", default=True)
        except Exception:
            lifetrace_section_enabled = True
            persona_section_enabled = True
            distillation_section_enabled = True

        self._v2_lifetrace = requested_lifetrace and _LIFETRACE_AVAILABLE and lifetrace_section_enabled
        self._v2_persona = requested_persona and _PERSONA_AVAILABLE and persona_section_enabled
        self._v2_distillation = requested_distillation and _PERSONA_AVAILABLE and distillation_section_enabled

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._configure_v2_features.v2_lifetrace', 'message': '  实际: v2_lifetrace=%s, v2_persona=%s, v2_distillation=%s' % (self._v2_lifetrace, self._v2_persona, self._v2_distillation)}))

        if requested_lifetrace and not _LIFETRACE_AVAILABLE:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._configure_v2_features.warn', 'message': '[WARN] v2_lifetrace 请求启用但模块不可用，已禁用'}))
        if requested_persona and not _PERSONA_AVAILABLE:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._configure_v2_features.warn', 'message': '[WARN] v2_persona 请求启用但模块不可用，已禁用'}))
        if requested_distillation and not _PERSONA_AVAILABLE:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._configure_v2_features.warn', 'message': '[WARN] v2_distillation 请求启用但模块不可用，已禁用'}))

    def _initialize_core_systems(self):
        """初始化核心系统：身体、思维、记忆、行为、权限"""
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.log', 'message': '\n%s' % ('=' * 80,)}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.log', 'message': '开始初始化各子系统'}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.log', 'message': '%s' % ('=' * 80,)}))

        # ── 1. 我的身体：感知层 ──
        # 【2026-11-12 修正：watch_dirs 此前是死键】`self._config` 是 Config 的合并字典，
        #   而 Config **从不解析 config.yaml**（见 config.py 顶部与其中 _load_from_env 的
        #   实测注释），sensor.watch_dirs 的默认值又恒为 None ⇒ 在 config.yaml 里配监听目录
        #   也不会被读到，FileWatcher 永不启动（"感知侧学习开了但近乎空转"的直接原因）。
        #   现在按本仓惯例走 `agent/sensor_config.resolve_watch_dirs`：
        #   env SENSOR_WATCH_DIRS > Config overrides > config.yaml: sensor.watch_dirs > 默认。
        #   该函数还会剔除 data/learning（监听学习产物 = 自激）并去重/展开。
        sensor_cfg = self._config.get("sensor", {})
        from agent.sensor_config import resolve_watch_dirs
        watch_dirs = resolve_watch_dirs(sensor_cfg)
        self.body = BodySensor(
            watch_dirs=watch_dirs or None,
            enable_change_detection=sensor_cfg.get("enable_change_detection", True),
            enable_event_monitor=sensor_cfg.get("enable_event_monitor", True),
        )
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.bodysensor', 'message': '[ok] 身体（BodySensor）已激活；文件监听目录 %d 个: %s' % (len(watch_dirs), ', '.join(watch_dirs) or '（未配置，FileWatcher 不启动）')}))

        # TASK-06 学习钩子旁路挂载（默认观察模式零副作用；挂载失败仅日志，不影响感知初始化）
        try:
            from agent.learning.novelty_hooks import wire_body_sensor
            wire_body_sensor(self.body)
        except Exception as e:  # noqa: BLE001 挂载失败不阻断
            logger.warning("学习钩子挂载失败（感知不受影响）: %s", e)

        # ── 2. 我的思维：元认知层 ──
        cognitive_cfg = self._config.get("cognitive", {})
        prompt_config = PromptConfig(config_path=cognitive_cfg.get("config_path"))
        self._injector = PromptInjector(config=prompt_config)
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.promptinjector', 'message': '[ok] 思维（PromptInjector）已激活'}))

        # ── 3. 我的记忆：记忆层 ──
        memory_cfg = self._config.get("memory", {})
        self._memory = MemoryManager(memory_cfg)
        # TASK-S10-03：上下文窗口上限的**单一事实源 + 来源披露**
        # 【不易】告警的百分比分母必须与「真正用于组装上下文的那个上限」一致，
        #         且必须能说清它从哪来（详见 docs/zh/真用前置_模型凭证核查_20260913.md §八 D4）。
        #
        # 【2026-10-03 审计 P1-4 修正：来源标注此前**是假的**】
        #   原实现是「memory_cfg 里有该键 ⇒ 标注 config.yaml:memory.token_limit」，
        #   但 Config 从来不读 config.yaml（config.py 只有 DEFAULT→环境变量→overrides），
        #   而 DEFAULT **恒含**该键 ⇒ 标签永远是 config.yaml:…，builtin_default 分支
        #   在生产不可达。实测：把 config.yaml 的 token_limit 临时改成 65536，
        #   Config().get("memory")["token_limit"] 仍然是常量默认值 —— 即"按面板提示改
        #   config.yaml 就会生效"是**误导**：用户改了不生效，却看不出为什么。
        #   现在按"值与常量默认值是否相等"如实标注，把"config.yaml 未被加载"显式写进来源。
        _configured_token_limit = memory_cfg.get("token_limit")
        _default_token_limit = _MEMORY_TOKEN_LIMIT_DEFAULT
        # 【2026-11-15】按主线分窗：优先级 = 运行时覆盖 > 主线档案的 context_window_tokens > 内置默认。
        # 运行时覆盖只认"与内置默认不同"的值（DEFAULT 恒含该键 —— 见上面的审计注释）。
        _override = None
        if _configured_token_limit and int(_configured_token_limit) != int(_default_token_limit):
            _override = int(_configured_token_limit)
        from agent.lines.context_window import resolve_window as _resolve_window
        self._memory_token_limit, self._memory_token_limit_source = _resolve_window(
            _override, _default_token_limit)
        if _override:
            # 保留原来的来源文案（"config.yaml 未被运行时加载"这句要留下，见上面注释）
            self._memory_token_limit_source = (
                "runtime_override(config/env, %d)｜注意 config.yaml 未被运行时加载" % _override)
        self._memory_token_limit_override = bool(_override)
        # 压缩阈值按同一窗口算（两套账会在"面板说 50%、实际按 100% 触发"时打架）
        try:
            if hasattr(self._memory, "_token_limit"):
                self._memory._token_limit = int(self._memory_token_limit)
        except Exception:   # noqa: BLE001 记忆层还没就绪时忽略（下面 _memory 已建好，正常不会走到）
            pass
        self._llm = self._memory._llm_service
        self._llm_pro = None  # 深度模型（由模型调度器加载）
        self._tool_calling_service = None
        self._model_router = None  # 模型路由器（启动后从网络配置加载）
        self._current_tool_steps = []  # 实时工具步骤（用于前端轮询展示）
        self._thinking_mode = {"mode": "idle", "label": ""}  # 思考状态
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.memorymanager', 'message': '[ok] 记忆（MemoryManager）已激活'}))

        # P5 懒加载标志
        self._lifetrace_initialized = False
        self._persona_initialized = False
        self._distillation_initialized = False

        # 懒加载：搜索引擎
        self._web_search = None
        self._web_search_lock = threading.Lock()
        self._search_engine_config = None
        self._engine_health = {}
        self._engine_retry_timer = 0

        # 懒加载：扩展管理器
        self._ext_manager = None
        self._ext_manager_lock = threading.Lock()
        self._discovery_service = None

        # P5 日志：显示 V2 功能配置
        if self._v2_lifetrace:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.lifetrace', 'message': '[P5] LifeTrace 配置为懒加载模式，将在首次访问时初始化'}))
        if self._v2_persona:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.persona', 'message': '[P5] Persona 配置为懒加载模式，将在首次访问时初始化'}))
        if self._v2_distillation:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.distillation', 'message': '[P5] Distillation 配置为懒加载模式，将在首次访问时初始化'}))

        # ── 3.5 TLM L1: 短期记忆（纯内存+LRU+TTL）──
        try:
            if self._short_term_memory_factory is not None:
                self._short_term_memory = self._short_term_memory_factory()
            else:
                from agent.memory.short_term_memory import ShortTermMemory
                stm_cfg = memory_cfg.get("short_term", {})
                self._short_term_memory = ShortTermMemory(
                    max_size=stm_cfg.get("max_size", 100),
                    default_ttl=stm_cfg.get("default_ttl", 300),
                    cleanup_interval=stm_cfg.get("cleanup_interval", 60),
                )
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.shorttermmemory', 'message': '[ok] 短期记忆（ShortTermMemory）已激活'}))
        except Exception as e:
            self._short_term_memory = None
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.shorttermmemory.fail', 'message': '[WARN] 短期记忆初始化失败: %s' % (e,), 'error': str(e)}))

        # ── 3.6 TLM 记忆审查器（依赖 LongTermMemory）──
        self._long_term_memory = None
        self._memory_reviewer = None
        try:
            if self._memory_reviewer_factory is not None:
                self._memory_reviewer = self._memory_reviewer_factory()
            else:
                from agent.memory.long_term_memory import LongTermMemory
                from agent.memory.reviewer import MemoryReviewer
                ltm_cfg = memory_cfg.get("long_term", {})
                self._long_term_memory = LongTermMemory(
                    db_path=ltm_cfg.get("db_path", "./data/memory/long_term.db"),
                )
                reviewer_cfg = memory_cfg.get("reviewer", {})
                self._memory_reviewer = MemoryReviewer(
                    long_term_memory=self._long_term_memory,
                    stale_threshold_days=reviewer_cfg.get("stale_threshold_days", 30),
                    similarity_threshold=reviewer_cfg.get("similarity_threshold", 0.85),
                )
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.memoryreviewer', 'message': '[ok] 记忆审查器（MemoryReviewer）已激活'}))
        except Exception as e:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.memoryreviewer.fail', 'message': '[WARN] 记忆审查器初始化失败: %s' % (e,), 'error': str(e)}))

        # ── 3.7 TLM L5: MemoryRouter 三层路由（L1/L2/L3）──
        self._memory_router = None
        try:
            from agent.memory.router import MemoryRouter
            self._memory_router = MemoryRouter()
            # 注册三层适配器（STM→L1, HolographicAdapter→L2, LTM→L3）
            if self._short_term_memory is not None:
                self._memory_router.register_tier("L1", self._short_term_memory)
            # L2 复用 router 的默认适配器（HolographicAdapter）
            self._memory_router.register_tier("L2", self._memory_router.default)
            if self._long_term_memory is not None:
                self._memory_router.register_tier("L3", self._long_term_memory)
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.memoryrouter', 'message': '[ok] 记忆路由器（MemoryRouter）已激活，已注册 L1/L2/L3 三层适配器'}))
        except Exception as e:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.memoryrouter.fail', 'message': '[WARN] 记忆路由器初始化失败: %s' % (e,), 'error': str(e)}))

        # ── 4. 我的本能：行为控制 ──
        self._behavior = BehaviorController()
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.behaviorcontroller', 'message': '[ok] 本能（BehaviorController）已激活'}))

        # ── 5. 我的道德：权限系统 ──
        self._permission = PermissionSystem(
            backup_dir=self._config.get("backup_dir", "./.backups"),
        )
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.permissionsystem', 'message': '[ok] 道德（PermissionSystem）已激活'}))

        # ── 6. 注册内置工具 ──
        self._register_builtin_tools()
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.tool', 'message': '[ok] 工具（Tool System）已激活'}))

        # ── 7. 联网能力：工具调用引擎 ──
        tc_cfg = self._config.get("tool_calling", {})
        if tc_cfg.get("enabled", True) and self._llm:
            # 依赖注入：优先使用注入的工厂，避免对 agent.tool_calling 的强依赖
            if self._tool_calling_service_factory is not None:
                self._tool_calling_service = self._tool_calling_service_factory(
                    self._llm, tc_cfg,
                )
            else:
                # 延迟导入保持向后兼容（不破坏现有调用方）
                from agent.tool_calling import ToolCallingService
                self._tool_calling_service = ToolCallingService(
                    llm_service=self._llm,
                    max_rounds=tc_cfg.get("max_rounds", 20),
                    tool_timeout=tc_cfg.get("tool_timeout", 60),
                )
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.toolcallingservice', 'message': '[ok] 联网引擎（ToolCallingService）已激活，最大工具轮次: %d' % (self._tool_calling_service._max_rounds,)}))
        else:
            self._tool_calling_service = None
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.skip', 'message': '[skip] 联网引擎未启用（tool_calling.enabled=False 或 LLM 不可用）'}))

        # ── 8. 规划引擎 ──
        self._initialize_planning_engine()

        # ── 9. 工作流引擎：本地确定性规则匹配（0 Token 消耗）──
        #    在 LLM 调用之前优先尝试匹配本地工作流规则
        if self._workflow_engine_factory is not None:
            # 依赖注入：工厂返回 (engine, register_builtin_rules_fn)
            self._workflow_engine, register_fn = self._workflow_engine_factory()
            register_fn(self._workflow_engine.registry)
        else:
            # 延迟导入保持向后兼容
            from agent.workflow_engine.engine import WorkflowEngine
            from agent.workflow_engine.builtin_rules import register_builtin_rules
            self._workflow_engine = WorkflowEngine()
            register_builtin_rules(self._workflow_engine.registry)
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.workflowengine', 'message': '[ok] 工作流引擎（WorkflowEngine）已激活，规则数: %d' % (self._workflow_engine.registry.count(),)}))

        # ── 10. 分身系统：Subagent 生命周期管理（P4 新特性）──
        subagent_cfg = self._config.get("subagent", {})
        self._subagent_mgr = None
        if subagent_cfg.get("enabled", True):
            if self._subagent_manager_factory is not None:
                # 依赖注入：工厂接收 max_subagents 参数
                self._subagent_mgr = self._subagent_manager_factory(
                    subagent_cfg.get("max_subagents", 20),
                )
            else:
                # 延迟导入保持向后兼容
                from agent.subagent.lifecycle import SubagentLifecycleManager
                self._subagent_mgr = SubagentLifecycleManager(
                    max_subagents=subagent_cfg.get("max_subagents", 20),
                )
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.subagentlifecyclemanager', 'message': '[ok] 分身系统（SubagentLifecycleManager）已激活，最大分身数: %d' % (self._subagent_mgr._max_subagents,)}))
            # 【P3 持久化】把显式创建（ttl=0）的分身定义恢复成容器：否则重启后
            #   会话绑定的智能体全部"分身不存在"，只能回退母体。由
            #   subagent.persist_definitions 门控（默认关；config.yaml 打开）。
            #   best-effort：恢复失败不阻断启动。
            if subagent_cfg.get("persist_definitions", False):
                try:
                    from agent.subagent import persistence as _subagent_defs
                    _subagent_defs.restore_into(self._subagent_mgr)
                except Exception as _re:  # noqa: BLE001
                    logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'subagent_defs.restore', 'message': '[warn] 分身定义恢复失败: %s' % _re}))
        else:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.skip', 'message': '[skip] 分身系统未启用（subagent.enabled=False）'}))

        # ── 运行状态 ──
        self._running = False
        self._current_mode = BehaviorMode.NORMAL
        self._last_health_check = 0.0
        self._health_check_interval = self._config.get("behavior", {}).get("check_interval", 30)
        self._session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._interaction_count = 0
        # 与 orchestrator.process 的 _interaction_count 递增配套：锁内仅内存整数
        # 递增（持锁纪律），防多线程并发 process() 丢更新
        self._interaction_lock = threading.Lock()
        self._reflection_history = []
        # TASK-S9-01: 「本轮 tool_steps / reasoning」由 TurnStateStore 按会话隔离持有；
        # 原全局实例属性 _last_tool_steps / _last_reasoning 已下线（跨轮串台根因）。
        self._turn_state_store = TurnStateStore()
        self._last_context_warning = None
        # [2026-08-15 并发修复] 上下文使用率检查节流时间戳（process() 入口
        # 按 CONTEXT_USAGE_CHECK_INTERVAL 间隔执行，避免每请求全量组装）
        self._ctx_usage_last_check = None
        self._last_was_template = False
        self._started_at = None

        # ── 自主维护循环 ──
        self._stop_event = threading.Event()
        self._loop_thread = None
        self._last_compress_time = 0.0
        self._last_summary_time = 0.0
        self._last_health_time = 0.0
        self._last_prune_time = 0.0
        maint_cfg = self._config.get("maintenance", {}).get("intervals", {})
        self._maint_interval_health = maint_cfg.get("health", 30)
        self._maint_interval_compress = maint_cfg.get("compress", 60)
        self._maint_interval_prune = maint_cfg.get("prune", 120)
        self._maint_interval_summary = maint_cfg.get("summary", 300)

        # ── 工作流技能自动升格（自动闭环 v1）──
        # 达标工作流（success_count>=5 / confidence>=0.7 / ACTIVE / 未转换过）
        # 定时自动 convert_to_skill 注册为 Agent Skill
        # 配置来源: self._config（agent/config.py::Config 的 DEFAULT + 环境变量覆盖），
        #   **不是** config.yaml —— Config.DEFAULT 里没有 workflow_learning 键，
        #   故下面的 _au_cfg 恒为 {}，enabled / interval_seconds 只能取代码默认值（True / 300）。
        # env: WF_SKILL_AUTO_UPGRADE_ENABLED 覆盖 enabled
        # 【L7 · 2026-09-25 更正】原注释写「配置: config.yaml workflow_learning.auto_upgrade.{enabled,interval_seconds}」，
        #   与实现不符（该层从未接上 config.yaml ⇒ 那一层是死代码）。
        #   若要真的接上 config.yaml，属**行为变更**（WF_SKILL_AUTO_UPGRADE_ENABLED 的生效值会被配置改写），
        #   须按开关纪律逐键取证后另立项 —— 见 docs/closeout/遗留问题立项_20260922.md 的 L7。
        _au_cfg = self._config.get("workflow_learning", {}).get("auto_upgrade", {}) or {}
        self._maint_interval_wf_upgrade = int(_au_cfg.get("interval_seconds", 300))
        self._last_wf_upgrade_time = 0.0
        _au_env = os.environ.get("WF_SKILL_AUTO_UPGRADE_ENABLED")
        if _au_env is not None and _au_env.strip():
            self._wf_auto_upgrade_enabled = _au_env.strip().lower() in ("true", "1", "yes")
        else:
            self._wf_auto_upgrade_enabled = bool(_au_cfg.get("enabled", True))

        # ── 9. 安全监控器 ──
        self._safety_monitor = get_safety_monitor()
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_core_systems.ok', 'message': '[ok] 安全监控器已激活'}))

    def _initialize_planning_engine(self):
        """初始化规划引擎（可选）

        D6/D7 灰度开关（PLANNING_ENABLED 环境变量覆盖 config，三重保险）：
          1. 模块不可用（_PLANNING_AVAILABLE=False）→ 强制禁用，复杂度阈值固定 1.0
          2. PLANNING_ENABLED=true/1/yes → 强制启用；false/0/no → 强制禁用；
             非法值/未设置 → 回退 config.planning.enabled（不误伤配置）
          3. complexity_threshold 从 config 参数化下发（D6）
        """
        if not _PLANNING_AVAILABLE:
            # 模块不可用：强制禁用（不可信路径不启用），阈值固定默认 1.0
            self._planner = None
            self._react_loop = None
            self._planning_enabled = False
            self._complexity_threshold = 1.0
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_planning_engine.unavailable', 'message': '[ok] 规划引擎不可用，强制禁用（阈值默认 1.0）'}))
            return

        planning_cfg = self._config.get("planning", {})
        self._planning_tools = ToolRegistry()
        self._register_planning_tools()

        self._planner = PlanningCore(
            llm_service=self._llm,
            tool_registry=self._planning_tools,
            memory_manager=self._memory,
            config=planning_cfg,
        )

        self._react_loop = ReActLoop(
            planner=self._planner,
            reflector=self._planner.reflector,
            max_iterations=planning_cfg.get("max_iterations", 10),
        )

        # PLANNING_ENABLED 环境变量覆盖（true/1/yes 启用，false/0/no 禁用，其它回退 config）
        env_val = os.environ.get("PLANNING_ENABLED", "").strip().lower()
        if env_val in ("true", "1", "yes"):
            cfg_enabled = True
        elif env_val in ("false", "0", "no"):
            cfg_enabled = False
        else:
            cfg_enabled = planning_cfg.get("enabled", True)

        self._planning_enabled = cfg_enabled
        self._complexity_threshold = planning_cfg.get("complexity_threshold", 1.0)
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_planning_engine.planningcore', 'message': '[ok] 规划引擎（PlanningCore）已激活', 'planning_enabled': cfg_enabled, 'complexity_threshold': self._complexity_threshold}))

    def _initialize_optional_systems(self):
        """初始化可选系统：向量记忆、错误上报、语音、OCR、快照"""
        # ── 向量记忆系统 ──
        if _MEMORY_AVAILABLE:
            try:
                memory_config = self._config.get("vector_memory", {})
                self._vector_memory = VectorStore(
                    collection_name=memory_config.get("collection_name", "agent_memory"),
                    persist_dir=memory_config.get("persist_dir", "./data/memory"),
                )
                self._knowledge_base = KnowledgeBase(self._vector_memory)
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.ok', 'message': '[ok] 向量记忆系统已激活'}))
            except Exception as e:
                logger.error(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.log', 'message': '初始化向量记忆系统失败: %s' % (e,), 'error': str(e)}))
                self._vector_memory = None
                self._knowledge_base = None
        else:
            self._vector_memory = None
            self._knowledge_base = None

        # ── 错误上报系统 ──
        if _MONITORING_AVAILABLE:
            try:
                error_reporting_config = self._config.get("error_reporting", _ERROR_REPORTING_CONFIG)
                if error_reporting_config:
                    self._error_reporter = get_error_reporter(error_reporting_config)
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.ok', 'message': '[ok] 错误上报系统已激活'}))
                else:
                    self._error_reporter = None
            except Exception as e:
                logger.error(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.log', 'message': '初始化错误上报系统失败: %s' % (e,), 'error': str(e)}))
                self._error_reporter = None
        else:
            self._error_reporter = None

        # ── 语音管理器 ──
        if _VOICE_AVAILABLE:
            try:
                voice_config = self._config.get("voice", {})
                self._voice_manager = VoiceManager(
                    tts_engine=voice_config.get("tts_engine", "pyttsx3"),
                    audio_dir=voice_config.get("audio_dir", "./data/audio"),
                    non_blocking=voice_config.get("non_blocking", True),
                )
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.ok', 'message': '[ok] 语音管理器已激活'}))
            except Exception as e:
                logger.error(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.log', 'message': '初始化语音管理器失败: %s' % (e,), 'error': str(e)}))
                self._voice_manager = None
        else:
            self._voice_manager = None

        # ── OCR 传感器 ──
        if _OCR_AVAILABLE:
            try:
                self._ocr_sensor = OcrSensor()
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.ocr', 'message': '[ok] OCR传感器已激活'}))
            except Exception as e:
                logger.error(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.ocr', 'message': '初始化OCR传感器失败: %s' % (e,), 'error': str(e)}))
                self._ocr_sensor = None
        else:
            self._ocr_sensor = None

        # ── P6 快照管理器 ──
        if _P6_SNAPSHOT_AVAILABLE:
            try:
                snapshot_config = self._config.get("p6_snapshot", {})
                self._snapshot_manager = StateSnapshotManager(
                    snapshot_dir=snapshot_config.get("snapshot_dir", "./.p6_snapshots"),
                    enable_compression=snapshot_config.get("enable_compression", True),
                )
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.ok', 'message': '[ok] P6快照管理器已激活'}))
            except Exception as e:
                logger.error(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._initialize_optional_systems.log', 'message': '初始化P6快照管理器失败: %s' % (e,), 'error': str(e)}))
                self._snapshot_manager = None
        else:
            self._snapshot_manager = None

        # ── 初始化 LifeTrace（如果 v2_lifetrace 已启用）──
        if self._v2_lifetrace:
            self._ensure_lifetrace()

    def _log_initialization_summary(self):
        """输出初始化完成总结日志"""
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '\n%s' % ('=' * 80,)}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.ok', 'message': '[OK] 云枢初始化完成！'}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '%s' % ('=' * 80,)}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.info', 'message': '\n[INFO] 最终配置总结:'}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '  ────────────────────────────────────────────────────────'}))

        llm_provider = self._llm.provider if self._llm else "未配置"
        llm_model = self._llm.model if self._llm else "N/A"
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.llm', 'message': '  • LLM:         %s' % (llm_provider,)}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.model', 'message': '  • Model:       %s' % (llm_model,)}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.session', 'message': '  • Session ID:  %s' % (self._session_id,)}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '  ────────────────────────────────────────────────────────'}))

        v2_status = []
        if self._v2_lifetrace:
            v2_status.append("[OK] LifeTrace")
        if self._v2_persona:
            v2_status.append("[OK] Persona")
        if self._v2_distillation:
            v2_status.append("[OK] Distillation")

        if v2_status:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.features', 'message': '  • V2 Features: %s' % (', '.join(v2_status),)}))
        else:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.features', 'message': '  • V2 Features: 未启用任何 V2 功能'}))

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '  ────────────────────────────────────────────────────────'}))

        other_features = []
        if self._voice_manager:
            other_features.append("[OK] 语音")
        if self._ocr_sensor:
            other_features.append("[OK] OCR")
        if self._planning_enabled:
            other_features.append("[OK] 规划引擎")
        if self._vector_memory:
            other_features.append("[OK] 向量记忆")
        if self._snapshot_manager:
            other_features.append("[OK] P6快照")

        if other_features:
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.other', 'message': '  • Other:       %s' % (', '.join(other_features),)}))

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '  ────────────────────────────────────────────────────────'}))

        # P5 懒加载性能汇总
        if _MONITORING_AVAILABLE:
            try:
                perf_recorder = get_performance_recorder()
                perf_summary = perf_recorder.get_summary()
                if perf_summary and isinstance(perf_summary, dict):
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.p5', 'message': '\n[P5] 懒加载模块加载性能:'}))
                    for key, stats in perf_summary.items():
                        if isinstance(stats, dict):
                            avg = stats.get("avg", 0)
                            min_val = stats.get("min", 0)
                            max_val = stats.get("max", 0)
                            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.fms', 'message': '   • %s: 平均=%.2fms, 最小=%.2fms, 最大=%.2fms' % (key, avg, min_val, max_val)}))
            except Exception:
                pass

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._log_initialization_summary.log', 'message': '\n%s' % ('=' * 80,)}))

    # ════════════════════════════════════════════════════════════════════
    #  生命周期
    # ════════════════════════════════════════════════════════════════════

    def start(self):
        """唤醒云枢——启动数字生命"""
        self._running = True
        self._started_at = datetime.now(timezone.utc).isoformat()
        self.body.establish_baseline()

        # 启动自主维护循环（守护线程）
        self._stop_event.clear()
        self._loop_thread = threading.Thread(target=self._autonomous_loop, daemon=True)
        self._loop_thread.start()

        if self._v2_lifetrace and self._trace_recorder:
            self._trace_recorder.record_chat(
                role="system",
                content=f"云枢已觉醒！会话开始：{self._session_id}",
                metadata={"event": "system_start"},
            )

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.start.log', 'message': '* 云枢已觉醒！感知神经全面激活。'}))
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.start.log', 'message': '[维护] 自主循环已启动（健康=%ds, 压缩=%ds, 修剪=%ds, 摘要=%ds）' % (self._maint_interval_health, self._maint_interval_compress, self._maint_interval_prune, self._maint_interval_summary)}))

    def stop(self):
        """让云枢休眠——停止数字生命"""
        self._running = False
        self._stop_event.set()

        # 执行最终维护
        try:
            self._memory.generate_summary_levels()
        except Exception:
            pass

        if self._v2_lifetrace and self._trace_recorder:
            self._trace_recorder.record_chat(
                role="system",
                content=f"云枢进入休眠状态。会话结束：{self._session_id}",
                metadata={"event": "system_stop"},
            )

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.stop.log', 'message': '* 云枢正在休眠...'}))

    @property
    def is_running(self) -> bool:
        """我是否正在运行"""
        return self._running

    # ════════════════════════════════════════════════════════════════════
    #  ⚠️ __del__ 已由 DigitalLifeStateMixin 提供，此处不重复定义
    # ════════════════════════════════════════════════════════════════════
    #  自主维护循环（守护线程）
    # ════════════════════════════════════════════════════════════════════

    def _autonomous_loop(self):
        """自主维护事件循环（守护线程）

        周期性任务：
        - 健康检查: 默认每 30s
        - 压缩检查: 默认每 60s
        - 智能修剪: 默认每 120s
        - 多层摘要: 默认每 300s
        """
        # 设置后台线程 trace_id（ContextVar 不自动继承到子线程）
        # 必须在子线程入口处显式调用 set_trace_id，否则 _trace_id() 会回落到随机 uuid
        set_trace_id(self._lifecycle_trace_id)
        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._autonomous_loop.log', 'message': '[维护] 自主循环已启动'}))
        while not self._stop_event.is_set():
            now = time.time()

            if now - self._last_health_time >= self._maint_interval_health:
                self._run_maint_health()
                self._last_health_time = now

            if now - self._last_compress_time >= self._maint_interval_compress:
                self._run_maint_compress()
                self._last_compress_time = now

            if now - self._last_prune_time >= self._maint_interval_prune:
                self._run_maint_prune()
                self._last_prune_time = now

            if now - self._last_summary_time >= self._maint_interval_summary:
                self._run_maint_summary()
                self._last_summary_time = now

            if (self._wf_auto_upgrade_enabled
                    and now - self._last_wf_upgrade_time >= self._maint_interval_wf_upgrade):
                self._run_maint_workflow_skill_upgrade()
                self._last_wf_upgrade_time = now

            self._stop_event.wait(5)

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._autonomous_loop.log', 'message': '[维护] 自主循环已停止'}))

    def _run_maint_workflow_skill_upgrade(self):
        """工作流技能自动升格（自动闭环 v1）

        定时检查达标工作流（success_count>=5 / confidence>=0.7 / priority 达标 /
        ACTIVE / 未转换过），自动 convert_to_skill 注册为 Agent Skill。
        【不易】守质量门控（不传 force）；逐条 try/except，单条失败不影响其他；
                整体异常只记日志，不影响自主维护循环。
        """
        try:
            from agent.state_manager import get_workflow_learning_service
            svc = get_workflow_learning_service()
            if svc is None:
                return
            candidates = svc.list_convertible_workflows()
            if not candidates:
                return
            converted, failed = 0, 0
            for c in candidates:
                try:
                    res = svc.convert_to_skill(c["workflow_id"])
                    converted += 1
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.wf_upgrade.ok',
                        'message': '[自动升格] wf=%s → skill=%s (%s)' % (
                            c["workflow_id"], res.get("skill_id"), res.get("action"))}))
                except Exception as e:
                    failed += 1
                    logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.wf_upgrade.failed',
                        'message': '[自动升格] 转换失败: wf=%s err=%s' % (c["workflow_id"], str(e)[:200])}))
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.wf_upgrade.done',
                'message': '[自动升格] 本轮完成: 候选=%d 成功=%d 失败=%d' % (len(candidates), converted, failed)}))
        except Exception as e:
            logger.debug(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.wf_upgrade.error',
                'message': '[自动升格] 检查失败（不影响主循环）: %s' % (e,)}))

    def _run_maint_health(self):
        """健康自检"""
        try:
            readings = self.check_health()
            significant = [r for r in readings if r.severity in ("warning", "critical")]
            if significant:
                for r in significant:
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_health.log', 'message': '[自检] %s: %s %.1f%s' % (r.sensor_name, r.label, r.value, r.unit)}))
        except Exception as e:
            logger.debug(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_health.log', 'message': '[自检] 健康检查失败: %s' % (e,)}))

    def _run_maint_compress(self):
        """压缩检查"""
        try:
            if hasattr(self, '_memory') and self._memory:
                recent = self._memory._storage.load_recent_messages(limit=200)
                limit = getattr(self._memory, "_token_limit", 0) or 0
                total = self._memory._token_counter.count_messages(recent)
                # 【2026-10-03 审计 P2-1】此处原先自行 count_messages + should_compress，
                #   绕过了 memory_manager 的**单一口径**（工具结果单独计量）。维护线程一旦
                #   触发，就会把"一次大工具输出 = 一次压缩"重新带回来 ⇒ 改调同一实现；
                #   拿不到新实现时退回旧算法（保证旧内存管理器仍可用）。
                check = getattr(self._memory, "_should_compress_now", None)
                pick = getattr(self._memory, "_recent_messages", None)
                if callable(check) and callable(pick):
                    # 【2026-11-08 · 按会话口径】全局池（全库最近 200 条）**不是一个会话的
                    #   上下文窗口**：拿窗口阈值去压它，就是"会话才 3% 却在压缩"的来源。
                    #   维护线程没有会话上下文 ⇒ 取窗口里**最新一条消息**的 session_id 当作
                    #   当前会话；没有（历史遗留/手动记忆）就跳过，不拿全局池冒充某个会话。
                    tail = list(getattr(self._memory, "_message_window", []) or [])
                    sid = str((tail[-1] or {}).get("session_id") or "") if tail else ""
                    if not sid:
                        return
                    should = bool(check(pick(sid), sid))
                    if should:
                        try:
                            self._memory._pending_session = sid   # 压缩器按这个会话选输入切片
                        except Exception:  # noqa: BLE001 老实现没有该属性不影响判定
                            pass
                elif callable(check):
                    should = bool(check(recent))
                else:
                    should = bool(self._memory._summarizer.should_compress(
                        total, limit, self._memory._compress_threshold))
                if should:
                    pct = (total / limit * 100) if limit > 0 else 0.0
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_compress.log', 'message': '[维护] 触发自动压缩 (%.1f%%)' % (pct,)}))
                    self._memory._need_compress = True
        except Exception as e:
            logger.debug(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_compress.log', 'message': '[维护] 压缩检查失败: %s' % (e,)}))

    def _run_maint_prune(self):
        """智能修剪"""
        try:
            if hasattr(self, '_memory') and self._memory:
                self._memory.smart_prune()
        except Exception as e:
            logger.debug(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_prune.log', 'message': '[维护] 智能修剪失败: %s' % (e,)}))

    def _run_maint_summary(self):
        """刷新多层摘要"""
        try:
            if hasattr(self, '_memory') and self._memory:
                self._memory.generate_summary_levels()
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_summary.log', 'message': '[维护] 周期性多层摘要已刷新'}))
        except Exception as e:
            logger.debug(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._run_maint_summary.log', 'message': '[维护] 摘要刷新失败: %s' % (e,)}))

    # ════════════════════════════════════════════════════════════════════
    #  搜索引擎延迟初始化
    # ════════════════════════════════════════════════════════════════════

    def _get_web_search(self):
        """获取搜索引擎实例（延迟初始化，线程安全）

        首次访问时才创建 SearchEngine 实例，避免启动时因单个引擎不可用而整体降级。
        使用双重检查锁定确保线程安全。

        依赖注入：若 ``search_engine_factory`` 已注入，则优先使用工厂创建实例，
        避免对 ``agent.web`` 模块的强依赖。工厂返回 None 时视为搜索引擎不可用，
        保留 None 状态供下次重试。
        """
        if self._web_search is None:
            with self._web_search_lock:
                if self._web_search is None:
                    config = self._search_engine_config or {}
                    if self._search_engine_factory is not None:
                        se = self._search_engine_factory(config)
                    else:
                        # 延迟导入保持向后兼容
                        from agent.web import SearchEngine as _SE
                        se = _SE(config)
                    # 工厂可能返回 None（搜索引擎不可用），跳过后续装配
                    if se is None:
                        return None
                    se.set_http_client(self._web_http)
                    self._web_search = se
                    self._engine_health = {}
                    for eng_info in se.get_available_engines():
                        self._engine_health[eng_info["name"]] = True
                    self._engine_retry_timer = time.time()
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_web_search.searchengine', 'message': '[搜索] SearchEngine 已延迟初始化 (引擎数: %d)' % (len(self._engine_health),)}))
        return self._web_search

    def _check_engine_health(self):
        """检查引擎健康状态，定期重试失败的引擎"""
        if self._web_search is None:
            return
        now = time.time()
        if now - self._engine_retry_timer < 300:
            return
        self._engine_retry_timer = now
        se = self._web_search
        available = se.get_available_engines()
        for eng_info in available:
            name = eng_info["name"]
            if not self._engine_health.get(name, True):
                if eng_info.get("configured", False) and eng_info.get("enabled", True):
                    self._engine_health[name] = True
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._check_engine_health.log', 'message': "[搜索] 引擎 '%s' 已恢复健康" % (name,)}))

    def _mark_engine_unhealthy(self, engine_name: str):
        """标记某个引擎为不健康状态"""
        if engine_name:
            self._engine_health[engine_name] = False
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._mark_engine_unhealthy.log', 'message': "[搜索] 引擎 '%s' 标记为不健康，将在 5 分钟后重试" % (engine_name,)}))

    def _get_engine_health_status(self) -> dict:
        """获取引擎健康状态摘要"""
        if self._web_search is None:
            return {"initialized": False, "engines": {}}
        healthy = sum(1 for v in self._engine_health.values() if v)
        unhealthy = sum(1 for v in self._engine_health.values() if not v)
        return {
            "initialized": True,
            "total": len(self._engine_health),
            "healthy": healthy,
            "unhealthy": unhealthy,
            "engines": dict(self._engine_health),
        }

    # ════════════════════════════════════════════════════════════════════
    #  扩展管理器
    # ════════════════════════════════════════════════════════════════════

    def _get_ext_manager(self):
        """获取扩展管理器实例（单例模式，线程安全）

        依赖注入：若 ``extension_manager_factory`` 已注入，则优先使用工厂创建
        并完成装配的 ``ExtensionManager`` 实例，避免对 ``agent.extensions`` /
        ``agent.network_config`` / ``agent.tools.discovery_service`` 等模块的强依赖。
        工厂应返回完全装配好的 ExtensionManager（已连接工具注册表、已初始化发现服务）。
        """
        if self._ext_manager is None:
            with self._ext_manager_lock:
                if self._ext_manager is None:
                    if self._extension_manager_factory is not None:
                        # 依赖注入：工厂负责完整装配（工具注册表、持久化、发现服务）
                        self._ext_manager = self._extension_manager_factory()
                    else:
                        self._ext_manager = self._build_default_ext_manager()

                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_ext_manager.extensionmanager', 'message': '[扩展] ExtensionManager 单例已初始化'}))
        return self._ext_manager

    def _build_default_ext_manager(self):
        """默认装配流程：延迟导入并组装 ExtensionManager（向后兼容路径）

        当未注入 ``extension_manager_factory`` 时调用。包含原有的全部装配步骤：
        - 创建 ExtensionManager + NetworkConfigManager
        - 连接工具注册表
        - 初始化动态工具持久化
        - 初始化工具发现服务
        """
        try:
            from agent.extensions.manager import ExtensionManager
            from agent.network_config import NetworkConfigManager
            # 【P2 已清理】SecureConfigManager 已移除，敏感数据统一由 .env 单一数据源管理
            ncm = NetworkConfigManager()
            ext_manager = ExtensionManager(network_config_mgr=ncm)
        except Exception:
            from agent.extensions.manager import ExtensionManager
            ext_manager = ExtensionManager()

        # 连接工具注册表
        try:
            from agent import tools as _treg
            ext_manager.connect_tool_registry(
                register_fn=lambda name, desc, handler, schema, source, sid:
                    _treg.register_dynamic(
                        name, desc, handler=handler,
                        schema=schema, source=source, source_id=sid,
                    ),
                unregister_fn=lambda source, sid:
                    _treg.unregister_by_source(source=source, source_id=sid),
            )
        except Exception as _treg_e:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_ext_manager.log', 'message': '[扩展] 工具注册表桥接失败: %s' % (_treg_e,)}))

        # 初始化动态工具持久化
        try:
            from agent import tools as _tpersist
            # 注意：本文件在 agent/orchestrator/ 下，仓库根的 data/ 要上溯两级。
            # 原写法（只上溯一级）会指向 agent/data/dynamic_tools.json —— 一旦扩展工具
            # 触发加载，台账被写到另一个目录，与 registration 写的那份分叉。
            _data_dir = os.path.join(os.path.dirname(__file__), "..", "..", "data")
            _tpersist.init_dynamic_tools_persistence(
                os.path.abspath(os.path.join(_data_dir, "dynamic_tools.json"))
            )
            _loaded = _tpersist.load_dynamic_tools()
            if _loaded:
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_ext_manager.log', 'message': '[扩展] 已加载 %d 个持久化工具元数据' % (_loaded,)}))
        except Exception as _persist_e:
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_ext_manager.log', 'message': '[扩展] 动态工具持久化初始化失败: %s' % (_persist_e,)}))

        # 初始化工具发现服务
        try:
            from agent.tools.discovery_service import ToolDiscoveryService
            from agent.extensions.market import ExtensionMarket
            self._discovery_service = ToolDiscoveryService(
                extension_manager=ext_manager,
                market=ExtensionMarket(),
            )
            from agent import tools as _treg2
            _treg2.set_discovery_service(self._discovery_service)
            try:
                from agent import tool_router as _router
                _router.set_discovery_service(self._discovery_service)
            except Exception:
                pass
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_ext_manager.log', 'message': '[扩展] 工具发现服务已初始化'}))
        except Exception as _disc_e:
            self._discovery_service = None
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._get_ext_manager.log', 'message': '[扩展] 工具发现服务初始化失败: %s' % (_disc_e,)}))

        return ext_manager

    def _register_builtin_tools(self):
        """注册所有内置工具（模块化加载）"""
        from agent.tools.core_tools import register_all as reg_core
        from agent.tools.file_tools_reg import register_all as reg_file
        from agent.tools.web_tools import register_all as reg_web
        from agent.tools.ext_tools import register_all as reg_ext
        from agent.tools.pdf_tools import register_all as reg_pdf
        # ── software_* 4 个工具已注销（2026-09-17）──────────────────────
        # 原因：agent/software_manager.py 与 agent/software_backends.py 是机器生成的
        #   空壳（生成脚本 scripts/create_software_manager.py）——SoftwareManager 没有
        #   register_backend/search 等方法，而 install()/uninstall() 的实现就是
        #   `return True`、_installed_software 从不写入。结果 software_install
        #   **返回成功却什么都没装**、software_list 恒为空 ⇒ 对用户谎报成功，
        #   比直接报错更危险。判据见 docs/工具集评估与重分类报告.md §4.4a。
        # 范围：已删 agent/tools/software_tools.py 与 4 个 tool_definitions YAML，
        #   并从 tool_router 的 software 分类剔除 ⇒ 模型完全看不到这 4 个工具。
        #   同时修正了 system_prompt_manager 里"你拥有软件管理能力…必须调用
        #   software_search/install/list/uninstall"的旧提示词（否则模型会去调不存在的工具）。
        # 【2026-09-18 收口】连**空壳本体**与**生成脚本**一并删除：
        #   agent/software_manager.py、agent/software_backends.py、
        #   scripts/create_software_manager.py、scripts/create_module.py。
        #   留着它们只有坏处：无人引用却随时可能被再次接线（恢复成"谎报成功"的工具），
        #   且 `tests/unit/test_import_smoke.py` 曾把"模块可导入"当成覆盖。
        # 恢复：`git log --diff-filter=D -- agent/software_manager.py` 取回，
        #   但**必须先补齐真实的后端注册与安装/卸载实现**再接线。
        # 【2026-11-05 重新接线：**新**的受控通道，不是旧空壳】
        #   agent/tools/software_tools.py 只做两件事：software_probe（只读登记表）与
        #   software_install（白名单 + confirm + 退出码 + 事后探测四道闸，默认 enabled:false）。
        #   旧的那种"install() 恒返回 True"的 SoftwareManager 并没有回来 —— 见模块文档与
        #   docs/proposals/软件安装通道_2026-11-05.md。
        from agent.tools.software_tools import register_all as reg_software
        from agent.tools.system_tools import register_all as reg_system
        from agent.tools.code_tools import register_all as reg_code
        from agent.tools.search_tools import register_all as reg_search
        from agent.tools.subagent_tools import register_all as reg_subagent
        # 并行多线委派（一次调用把 N 个任务并发派给 N 个子代理，各按主线档案装配工具集）
        from agent.tools.fan_out_tools import register_all as reg_fan_out
        from agent.tools.plan_tools import register_all as reg_plan
        # P2 2027-01-01：会话级计划模式切换（enter_plan_mode / exit_plan_mode；与 /api/plan-mode 同一状态机）
        from agent.tools.plan_mode_tools import register_all as reg_plan_mode
        # E1-2b：会话级持续目标工具（goal，8 动作；与 /goal 命令族共用同一状态机）
        from agent.tools.goal_tools import register_all as reg_goal
        # E1-3a：交互工具（结构化提问 / 交付声明）
        from agent.tools.ask_tools import register_all as reg_ask
        # E1-4d：会话检索工具（session_search / session_trace，读本机索引与消息）
        from agent.tools.session_tools import register_all as reg_session_tools
        # E2-1：运行中子代理控制（list/send/interrupt/inbox）
        from agent.tools.subagent_control import register_all as reg_subagent_control
        # 补登记（沙盒/剪贴板/浏览器/工作区/PDF表格/MCP清单/屏幕OCR/周报）
        from agent.tools.extra_tools import register_all as reg_extra
        # 工程闭环三件套（git / run_tests / apply_patch）
        from agent.tools.git_tools import register_all as reg_git
        # P2 2027-01-01：git worktree 模型工具（worktree 单工具 action=list/create/commit；YAML 默认停用）
        from agent.tools.worktree_tools import register_all as reg_worktree_tools
        # P2 2027-01-01：翻译封装（translate）与深度研究编排模板（deep_research）
        from agent.tools.translate_research_tools import register_all as reg_translate_research
        from agent.tools.test_tools import register_all as reg_test
        # B 档能力补全（docs/工具能力补全路线.md）：
        #   notify       —— 主动通知/提醒（schedule_task 是"周期重复执行"，不是"到点提醒"）
        #   sqlite_query —— 只读查询本地 sqlite（此前 Agent 查不到自己的运行数据）
        #   run_lint     —— 代码静态检查/类型检查（此前只有文风检测与数据格式识别）
        from agent.tools.notify_tools import register_all as reg_notify
        from agent.tools.db_tools import register_all as reg_db
        from agent.tools.lint_tools import register_all as reg_lint
        # UI 规范守卫（只读；2026-11-19 Owner 决定进模型可见集）
        from agent.tools.ui_guard_tools import register_all as reg_ui_guard
        # E3-1：持久终端（PTY）。默认停用（CP_TERMINAL_ENABLED=0）且受限档一律拒绝，
        # 所以接线本身不改变现网行为；工具会先看开关与权限预设再决定是否可用。
        from agent.tools.terminal_tools import register_all as reg_terminal
        # E3-2 纯库路线：.docx/.xlsx/.pptx 正文与表格抽取（标准库 zip + OOXML，无外部依赖）
        from agent.tools.docx_tools import register_all as reg_docx
        from agent.tools.xlsx_tools import register_all as reg_xlsx
        from agent.tools.pptx_tools import register_all as reg_pptx
        # 2026-12-31 QuickNote 167：Office 写出（docx/xlsx/pptx）+ read_image（对标 DSH/WorkBuddy/豆包/Cherry Studio）
        from agent.tools.office_write_tools import register_all as reg_office_write
        from agent.tools.image_read_tools import register_all as reg_read_image
        # E4-1 脚本编排：独立 node 子进程 + 宿主执行工具。默认关（CP_ORCH_SCRIPT_ENABLED=0）
        # 且受限权限预设一律拒绝 ⇒ 接线本身不改变现网行为。
        from agent.tools.orchestration_tools import register_all as reg_orchestration
        # E4-3 MCP resources/prompts：只读读取已连接服务器声明的资源与提示词模板。
        # YAML 默认 enabled:false（停用观察）⇒ 接线本身不改变模型可见集。
        from agent.tools.mcp_resource_tools import register_all as reg_mcp_resource
        # 技能脚本执行（L3）：补「带脚本技能」的显式执行点（2026-11-09，
        # 此前 SkillExecutor 只挂在 REST 手动端点与评估器上，聊天链路一条都没有）。
        # 默认停用（YAML enabled: false），观察期由 Owner 显式打开。
        from agent.tools.skill_tools import register_all as reg_skill_script
        # 技能 Node 资产受控试运行（assets .mjs/.cjs/.js；YAML 默认停用）
        from agent.tools.skill_node_tools import register_all as reg_skill_node
        # DSH ↔ 云枢 协作台账写入（2026-12-15，作者固定 yunshu；engineering 线 boost 可见）
        from agent.tools.collab_tools import register_all as reg_collab
        # E5-2 会话级工作目录/依赖信息（只读；YAML 默认停用）
        from agent.tools.workspace_env_tools import register_all as reg_workspace_env
        # A1 共享任务板模型工具（只在主会话；YAML 默认停用，开观察后由操作者启用）
        from agent.tools.team_task_tools import register_all as reg_team_task
        # B2 计划任务模型工具（schedule_create/list/view/edit；YAML 默认停用，操作者启用后模型可见）
        from agent.tools.schedule_tools import register_all as reg_schedule_tools
        # P2 跨会话消息（session_send_message；YAML 默认停用，操作者启用后模型可见）
        from agent.tools.session_message_tools import register_all as reg_session_message
        # 过程蒸馏工具（知识库 → 可复现步骤 → workflow/skill 固化）
        # 失败仅记日志，不影响其余内置工具注册（守主链路稳定）
        try:
            from agent.process_distill.tools import register_distill_tools
            register_distill_tools()
        except Exception as _pd_e:  # noqa: BLE001
            logger.warning("[lifecycle] 过程蒸馏工具注册失败（跳过）: %s", _pd_e)

        # 知识库工具（kb_*：素材入库 → 提炼 → 讨论 → 产卡 → 巡检 → 检索）
        # 历史问题：这 6 个工具此前只有测试与开发脚本调用 register_knowledge_tools()，
        # 生产链路从未接线 ⇒ 整个知识能力在生产中不存在（见评估报告 §1.5-D）。
        try:
            from agent.knowledge.tools import register_knowledge_tools
            _kb_n = register_knowledge_tools()
            logger.info("[lifecycle] 知识库工具注册完成: %d 个", _kb_n)
        except Exception as _kb_e:  # noqa: BLE001
            logger.warning("[lifecycle] 知识库工具注册失败（跳过）: %s", _kb_e)

        reg_core(self)
        reg_file(self)
        reg_web(self)
        reg_ext(self)
        reg_pdf(self)
        reg_software(self)   # 新的受控通道（probe 默认可用 / install 默认停用）
        reg_system(self)
        reg_code(self)
        reg_search(self)
        reg_subagent(self)
        reg_fan_out(self)
        reg_plan(self)
        reg_plan_mode()
        reg_goal(self)
        reg_ask(self)
        reg_session_tools(self)
        reg_subagent_control(self)
        reg_extra(self)
        reg_git(self)
        reg_worktree_tools()
        reg_translate_research()
        reg_test(self)
        reg_notify(self)
        reg_db(self)
        reg_lint(self)
        reg_skill_script(self)
        reg_skill_node(self)
        reg_collab(self)
        reg_workspace_env(self)
        reg_team_task(self)
        reg_schedule_tools(self)
        reg_session_message(self)
        reg_ui_guard(self)
        reg_terminal(self)
        reg_docx(self)
        reg_xlsx(self)
        reg_pptx(self)
        reg_office_write(self)
        reg_read_image(self)
        reg_orchestration(self)
        reg_mcp_resource(self)

        # 动态工具（吞噬登记的自生成工具）属于工具集的一部分，必须随启动加载。
        # 【为什么放在这里】此前只有 `_get_ext_manager` 会调 load_dynamic_tools，而它只被
        # ext_tools / notify_tools 触发 ⇒ 重启后 /api/tools/config 少 3 个工具、工具页整行消失，
        # 直到模型恰好调用一次扩展工具才"回来"（实测 2026-10-27：91 vs 94）。
        try:
            from agent import tools as _tpersist
            _data_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
            _tpersist.init_dynamic_tools_persistence(os.path.join(_data_dir, "dynamic_tools.json"))
            _n = _tpersist.load_dynamic_tools()
            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._register_builtin_tools.log', 'message': '[动态工具] 启动加载 %d 个（已含内置工具之后再注册）' % (_n,)}))
        except Exception as _dyn_e:  # noqa: BLE001 单点失败不得阻断内置工具
            logger.warning(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._register_builtin_tools.log', 'message': '[动态工具] 启动加载失败: %s' % (_dyn_e,)}))

        logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager._register_builtin_tools.log', 'message': '全部内置工具注册完成（模块化加载）'}))

    def _register_planning_tools(self):
        """为规划引擎注册工具（模块化加载）"""
        if not _PLANNING_AVAILABLE:
            return
        from agent.tools.core_tools import register_planning_tools
        register_planning_tools(self)

    # ════════════════════════════════════════════════════════════════════
    #  LLM 配置
    # ════════════════════════════════════════════════════════════════════

    def configure_llm(self, provider: str = "", api_key: str = "",
                      model: str = "", base_url: str = "", model_router=None,
                      prefer_env: bool = True):
        """动态配置 LLM 连接

        同时从路由器加载"深度模型"（如 pro）用于复杂任务。

        加载优先级（分层配置）:
        1. 显式传入的参数（UI 提交）
        2. 环境变量（.env 文件: LLM_PROVIDER/LLM_API_KEY/LLM_MODEL/LLM_BASE_URL）
        3. 默认值

        同步策略（`prefer_env` 决定谁优先）:
        - `prefer_env=True`（默认，兼容既有调用方）：.env 有值即优先（部署级权威）；
        - `prefer_env=False`：**调用方优先、.env 只补缺** —— 专给"默认 LLM 实例"用：
          实例管理里设为默认的实例是产品级配置，`.env` 只该兜底（2026-12-01 Owner 口径）；
        - 都为空时，报错

        Args:
            model_router: 模型路由器（可选），提供多模型调度能力
        """
        # 【分层配置】.env 是部署级权威：**有值即优先**（与本方法 docstring 的既定策略一致）
        # 【不易·2026-09-19 实测缺陷】此前实现是"参数为空才读 env"，于是调用方传入的
        #   模板遗留值会盖掉 .env：`agent/data/network_config.json` 里 llm.model 仍是
        #   `gpt-4`（provider=openai），启动时 network_config.apply_to_app →
        #   configure_llm(provider="openai", model="gpt-4") ⇒ `Yunshu._llm` 变成 gpt-4，
        #   而工作台对话（plugins/chat.py）直接读 .env 用 deepseek。
        #   同一次部署里两条链路两个模型，子代理真委派必然失败，上游原文：
        #   `The supported API model names are deepseek-flash, deepseek-v4-pro, but you passed gpt-4`.
        #   此类"模型名对不上"的报错极易被误判成模型服务故障，故按 docstring 收敛为 env 优先。
        _env_provider = os.getenv("LLM_PROVIDER", "").strip()
        _env_api_key = (os.getenv("LLM_API_KEY", "")
                        or os.getenv("OPENAI_API_KEY", "")).strip()
        _env_model = os.getenv("LLM_MODEL", "").strip()
        _env_base_url = os.getenv("LLM_BASE_URL", "").strip()
        _override_fields = []   # .env 覆盖调用方（prefer_env=True 时的真冲突）
        _fill_fields = []       # 调用方为空、由 .env 补缺
        _instance_wins = []     # 实例覆盖 .env（prefer_env=False 时的真冲突）
        for _name, _caller, _env in (("provider", provider, _env_provider),
                                     ("model", model, _env_model),
                                     ("base_url", base_url, _env_base_url)):
            _caller_s = str(_caller or "").strip()
            _env_s = str(_env or "").strip()
            if not _env_s or _env_s == _caller_s:
                continue
            # 双方都有值且不同 = 真冲突（按优先级点名）；调用方为空 = .env 补缺（debug 即可）
            if not _caller_s:
                _fill_fields.append(f"{_name}:(空)→{_env_s}")
            elif prefer_env:
                _override_fields.append(f"{_name}:{_caller_s}→{_env_s}")
            else:
                _instance_wins.append(f"{_name}:{_env_s}→{_caller_s}")
        if prefer_env:
            provider = _env_provider or provider
            api_key = _env_api_key or api_key
            model = _env_model or model
            base_url = _env_base_url or base_url
        else:
            # 【实例优先】调用方给的是默认实例的值 ⇒ 实例赢，.env 只补缺（2026-12-01）
            provider = provider or _env_provider
            api_key = api_key or _env_api_key
            model = model or _env_model
            base_url = base_url or _env_base_url
        # provider 归一化（与 LLMService.__init__ 同一规则）：日志/返回值/schema 三处口径一致
        provider = (provider or "").strip().lower()
        if _fill_fields:
            logger.debug("[配置] .env(LLM_*) 补齐调用方未配置项: %s", "; ".join(_fill_fields))
        if _override_fields:
            logger.warning(log_dict({
                'module_name': 'lifecycle_manager',
                'action': 'lifecycle_manager.configure_llm.env_override',
                'message': '[配置] .env(LLM_*) 覆盖调用方传入的 LLM 配置（部署级权威）: %s'
                           % "; ".join(_override_fields)}))
        if _instance_wins:
            logger.info("[配置] 默认 LLM 实例覆盖 .env(LLM_*)（实例优先口径）: %s",
                        "; ".join(_instance_wins))

        if not api_key:
            return {"ok": False, "error": "缺少 API Key（请在 .env 文件中配置 LLM_API_KEY，或通过 UI 提交）"}

        try:
            # 依赖注入：优先使用注入的工厂创建 LLMService
            if self._llm_service_factory is not None:
                def _make_llm(**kwargs):
                    return self._llm_service_factory(**kwargs)
            else:
                # 延迟导入保持向后兼容
                from memory.llm_service import LLMService
                def _make_llm(**kwargs):
                    return LLMService(**kwargs)

            self._llm_pro = None
            self._model_router = model_router

            if model_router and len(model_router.list_models()) > 1:
                _flash_cfg = model_router.select('simple')
                _pro_cfg = model_router.select('complex')
                if _flash_cfg and _pro_cfg:
                    _standby = _make_llm(**_flash_cfg.to_llm_kwargs())
                    _standby._get_client()
                    self._llm = _standby
                    self._memory._llm_service = _standby
                    self._memory._summarizer._llm = _standby
                    self._llm_pro = _make_llm(**_pro_cfg.to_llm_kwargs())
                    self._llm_pro._get_client()
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.configure_llm.log', 'message': '[调度] 待命模型: %s | 深度模型: %s' % (_flash_cfg.model, _pro_cfg.model)}))
                else:
                    _fallback = _make_llm(
                        provider=provider or "openai", api_key=api_key,
                        model=model or "gpt-4", base_url=base_url,
                    )
                    self._llm = _fallback
                    self._memory._llm_service = _fallback
                    self._memory._summarizer._llm = _fallback
                    logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.configure_llm.log', 'message': '[调度] 路由器配置不全，回退到单一模型: %s' % (model,)}))
            else:
                _single = _make_llm(
                    provider=provider or "openai", api_key=api_key,
                    model=model or "gpt-4", base_url=base_url,
                )
                self._llm = _single
                self._memory._llm_service = _single
                self._memory._summarizer._llm = _single
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.configure_llm.log', 'message': '[调度] 无路由器，单一模型: %s' % (model,)}))

            # 重建 ToolCallingService（依赖注入：复用工厂或延迟导入）
            tc_cfg = self._config.get("tool_calling", {})
            if tc_cfg.get("enabled", True):
                if self._tool_calling_service_factory is not None:
                    self._tool_calling_service = self._tool_calling_service_factory(
                        self._llm, tc_cfg,
                    )
                    # 工厂模式可能不支持 model_router 参数；若需要，通过属性设置
                    if hasattr(self._tool_calling_service, 'set_model_router') and self._model_router is not None:
                        self._tool_calling_service.set_model_router(self._model_router)
                else:
                    # 延迟导入保持向后兼容
                    from agent.tool_calling import ToolCallingService
                    self._tool_calling_service = ToolCallingService(
                        llm_service=self._llm,
                        max_rounds=tc_cfg.get("max_rounds", 20),
                        tool_timeout=tc_cfg.get("tool_timeout", 60),
                        model_router=self._model_router,
                    )
                logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.configure_llm.ok', 'message': '[ok] 联网引擎已激活（待命模型: %s）' % (self._llm.model,)}))
            else:
                self._tool_calling_service = None

            # 【2026-11-29】切模型 / 重建 LLM 只需要丢掉**进程内**缓存：
            #   原实现调 clear_memory() 会清空 data/messages.jsonl（每次重启都删一次持久对话）。
            #   新方法只清消息窗口 + 摘要缓存；落盘消息/摘要一律保留。
            #   旧替身没有这个方法 ⇒ **跳过**（绝不回退到 clear_memory 删数据）。
            _reset_cache = getattr(self._memory, "reset_runtime_cache", None)
            if callable(_reset_cache):
                _reset_cache()
            else:
                logger.warning(log_dict({
                    'module_name': 'lifecycle_manager',
                    'action': 'lifecycle_manager.configure_llm.reset_cache',
                    'message': '记忆对象没有 reset_runtime_cache ⇒ 跳过缓存清理（不删落盘消息）'}))
            self._reflection_history.clear()

            logger.info(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.configure_llm.llm', 'message': 'LLM 已重新配置'}))
            return {"ok": True, "provider": provider, "model": model}
        except Exception as e:
            logger.error(log_dict({'module_name': 'lifecycle_manager', 'action': 'lifecycle_manager.configure_llm.llm', 'message': 'LLM 配置失败: %s' % (e,), 'error': str(e)}))
            return {"ok": False, "error": str(e)}

    def get_config(self) -> dict:
        """获取当前 LLM 配置状态"""
        if self._llm:
            return {
                "configured": True,
                "provider": self._llm.provider,
                "model": self._llm.model,
                "api_key_set": bool(self._llm.api_key),
            }
        return {
            "configured": False,
            "provider": "",
            "model": "",
            "api_key_set": False,
        }

    def get_planning_status(self) -> dict:
        """获取规划引擎状态"""
        if not _PLANNING_AVAILABLE or not self._planner:
            return {
                "enabled": False,
                "available": False,
                "reason": "规划引擎未加载",
            }
        return {
            "enabled": self._planning_enabled,
            "available": True,
            "stats": self._planner.get_stats() if self._planner else {},
            "complexity_threshold": self._complexity_threshold,
        }

    def get_v2_features(self) -> dict:
        """获取 V2 功能启用状态"""
        return {
            "v2_lifetrace": self._v2_lifetrace,
            "v2_persona": self._v2_persona,
            "v2_distillation": self._v2_distillation,
            "available": {
                "lifetrace": _LIFETRACE_AVAILABLE,
                "persona": _PERSONA_AVAILABLE,
            },
        }

    def get_performance_report(self) -> dict:
        """获取 V2 模块性能报告"""
        perf_recorder = get_performance_recorder()
        return {
            "performance_summary": perf_recorder.get_summary(),
            "v2_modules": {
                "lifetrace": self._v2_lifetrace,
                "persona": self._v2_persona,
                "distillation": self._v2_distillation,
            },
        }


# ════════════════════════════════════════════════════════════════════════════
#  延迟导入: digital_life 符号（放在 LifecycleManager 类定义之后）
# ════════════════════════════════════════════════════════════════════════════
# Why: digital_life.py:369 `from agent.orchestrator import ...LifecycleManager`
#   需在本类定义完成后才能解析. 本块所有符号仅被方法体引用(运行时), 类定义级别零依赖
#   (已用 AST 校验: 51 个符号无一用于基类/类属性/默认参数/装饰器/类型注解).
# 向后兼容: 模块完全加载后, 这些符号进入 globals(), 所有方法运行时正常访问.
from agent.digital_life import (
    _LIFETRACE_AVAILABLE, _PERSONA_AVAILABLE, _PLANNING_AVAILABLE,
    _MEMORY_AVAILABLE, _MONITORING_AVAILABLE, _VOICE_AVAILABLE,
    _OCR_AVAILABLE, _P6_SNAPSHOT_AVAILABLE,
    BodySensor, SensorReading, PromptInjector, PromptConfig,
    MemoryManager, BlackBox, LLMService, LLMServiceError,
    BehaviorController, BehaviorMode,
    PermissionSystem, PermissionResult,
    get_safety_monitor, AgentSafetyMonitor,
    tools,
    Timer, log_module_load_time, get_performance_recorder,
    PlanningCore, ToolRegistry, ReActLoop, PlanningError,
    TraceRecorder, MemoryRetriever,
    PersonaModel, PersonaInjector, PersonalityPreferenceExtractor,
    VectorStore, KnowledgeBase,
    TraceContext, get_metrics_collector, get_trace_id,
    get_error_reporter, AlertLevel, _ERROR_REPORTING_CONFIG,
    VoiceManager, OcrSensor,
    StateSnapshotManager, SnapshotResult,
    _safe_import, _safe_import_from, ModuleLoadError,
    _get_template,
)
