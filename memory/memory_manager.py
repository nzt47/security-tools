"""MemoryManager — 记忆管理系统的核心编排层"""

import asyncio
import collections
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from .token_counter import TokenCounter
from . import token_meter
from .llm_service import LLMService
from .summarizer import Summarizer
from .storage import Storage
from .black_box import BlackBox

# 【2026-10-03 审计 P2-5】压缩阈值/窗口默认值不再在本文件里写死 4096：
#   那是"同一批数字的又一份副本"，改 config.py 的常量时不会跟着变。
try:
    from config import MEMORY_TOKEN_LIMIT_DEFAULT as _TOKEN_LIMIT_DEFAULT
except Exception:  # noqa: BLE001 独立运行时（如 memory/ 单包测试）退化为同值字面量
    _TOKEN_LIMIT_DEFAULT = 131072

logger = logging.getLogger(__name__)

#: 压缩触发看「最近多少条记忆」（**floor 水位必须用同一个窗口**）。
#: 【为什么必须同窗口】2026-11-08 实测（scripts/probe_compress_vs_cache.py）：
#:   触发按最近 200 条算 counted=130,469；floor 却按 load_recent_messages(limit=100) 记
#:   counted=69,895 ⇒ `counted200 >= 1.1 × floor` **恒成立**，「再压要长 10%」形同虚设
#:   （同一份消息池模拟：窗口失配 186 次触发，同窗口只有 6 次）。
COMPRESS_TRIGGER_WINDOW = 200
#: 送进摘要的原文条数（摘要输入口径，与触发窗口无关；保持既有行为）
COMPRESS_INPUT_WINDOW = 100
#: 复用对话前缀时给窗口留的余量（token）：摘要指令 + chat 模板开销 + 上游取整。
#: 前缀 + 输出预算(RETRY_TOKENS) + 本余量 > 窗口 ⇒ **不**复用，回落旧路径（宁可全价，不可 400）。
COMPRESS_PREFIX_MARGIN_TOKENS = 1024

#: 摘要按会话分家的开关（默认关 = 逐字旧行为：全仓一份 summary.txt）。
#: 【为什么是开关】分家影响读侧（get_context / load_summary 的缺省会话）与写侧（压缩落盘），
#:   一开就得整条链一致；默认关让"回滚"只是一个布尔，且旧数据完全不动。
ENV_SESSION_SUMMARY_SCOPED = "CP_SESSION_SUMMARY_SCOPED"
_TRUE_VALUES = ("1", "true", "yes", "on")


def _session_summary_scoped() -> bool:
    """摘要是否按会话分家（缺省/拼错一律关 ⇒ 旧行为）"""
    return str(os.environ.get(ENV_SESSION_SUMMARY_SCOPED, "")).strip().lower() in _TRUE_VALUES


#: 上下文「最近消息」是否也按会话过滤（默认关）。
#: 【为什么与摘要分家分开一个开关】两件事的风险不同：摘要分家改的是"写盘与读哪一份"，
#:   消息窗口分家改的是"这次装配看到哪些原文"。后者会减少上下文（会话越短越明显），
#:   必须能单独回滚，不能捆在一个布尔里。
ENV_CONTEXT_WINDOW_SCOPED = "CP_CONTEXT_WINDOW_SCOPED"
#: get_context 装配的「最近消息」条数（与旧行为一致）
CONTEXT_WINDOW_MESSAGES = 20
#: 会话过滤时从落盘多取一段再筛（跨会话穿插时也能凑够本会话的条数）
CONTEXT_WINDOW_FETCH = 200


def _context_window_scoped() -> bool:
    """上下文最近消息是否按会话过滤（缺省/拼错一律关 ⇒ 旧行为）"""
    return str(os.environ.get(ENV_CONTEXT_WINDOW_SCOPED, "")).strip().lower() in _TRUE_VALUES


def log_event_loop_status() -> str:
    """检查并记录事件循环状态"""
    try:
        loop = asyncio.get_running_loop()
        return f"事件循环: {type(loop).__name__}, 运行中: {loop.is_running()}, 关闭: {loop.is_closed()}"
    except RuntimeError:
        return "事件循环: 未找到运行中的事件循环"
    except Exception as e:
        return f"事件循环检查异常: {e}"


class AsyncCompressor:
    """后台压缩任务（asyncio实现）

    使用asyncio协程替代threading，避免阻塞主线程，提高并发性能。
    """

    def __init__(self, memory_manager, interval: int = 60):
        self._memory_manager = memory_manager
        self._interval = interval
        self._pending = False
        # 【QuickNote #145 / 2026-12-26】后台压缩失败计数：失败时退避，连续 3 次失败熔断本次 pending
        # （此前 _pending 只在成功时清，empty_summary/merge_empty/summary_too_long/error 后会紧循环重试）
        self._fail_streak = 0
        self._running = False
        self._task = None
        self._lock = threading.Lock()
        # [2026-08-15 并发修复] 同步启动守卫：
        # start_sync 从无事件循环的线程（waitress worker）调用时，原实现每次
        # 都新建事件循环 + daemon 线程；12 并发请求共享会话时若压缩器未运行，
        # 会重复创建 N 个永久存活线程（线程泄漏），且后台 _execute_compression
        # 的 2 次 LLM 外呼与请求 LLM 并发争抢 DeepSeek 额度 → 请求 LLM 延迟放大。
        self._started = False

    async def start(self):
        """启动后台压缩任务（异步版本）"""
        with self._lock:
            if self._running:
                return
            self._running = True

        self._task = asyncio.create_task(self._run())
        logger.warning("后台压缩任务已启动")

    def start_sync(self):
        """启动后台压缩任务（同步版本，保持向后兼容）"""
        # [2026-08-15 并发修复] 同步置位启动守卫：_started 在锁内置位，
        # 防止 waitress 多 worker 线程并发调用时重复创建事件循环线程。
        with self._lock:
            if self._running or self._started:
                return
            self._started = True
        try:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.start())
            except RuntimeError:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.create_task(self.start())
                threading.Thread(target=loop.run_forever, daemon=True).start()
        except Exception:
            # 启动失败需允许重试（复位守卫）
            with self._lock:
                self._started = False
            raise

    async def stop(self):
        """优雅停止后台压缩任务（异步版本）"""
        with self._lock:
            self._running = False
            self._started = False

        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

        logger.warning("后台压缩任务已停止")

    def stop_sync(self):
        """优雅停止后台压缩任务（同步版本，保持向后兼容）"""
        if self._task:
            self._task.cancel()
            self._task = None
        with self._lock:
            self._running = False
            self._started = False
        logger.warning("后台压缩任务已停止")

    def request(self):
        """标记需要压缩"""
        with self._lock:
            self._pending = True

    def has_pending(self) -> bool:
        """是否有待处理的压缩请求"""
        with self._lock:
            return self._pending

    def is_running(self) -> bool:
        """后台任务是否正在运行"""
        with self._lock:
            return self._running

    async def _run(self):
        """后台任务主循环"""
        loop_start_time = time.time()
        iteration_count = 0
        logger.warning("┌═══════════════════════════════════════════════")
        logger.warning("│ 🔄 [后台压缩循环] 主循环启动")
        logger.warning(f"│    ├─ {log_event_loop_status()}")
        logger.warning(f"│    ├─ 检查间隔: {self._interval}s")
        logger.warning(f"│    └─ 启动时间: {datetime.now(timezone.utc).isoformat()}")
        logger.warning("└═══════════════════════════════════════════════")

        while self._running:
            iteration_count += 1
            iter_start = time.time()
            try:
                with self._lock:
                    pending = self._pending

                if pending:
                    logger.debug(f"[后台压缩循环] 第 {iteration_count} 轮 - 有待处理请求，执行压缩")
                    ok = await self._do_compress()
                    if not ok:
                        # 失败/跳过时至少等到下一个检查间隔再重试，避免 pending 仍为 True 时
                        # 同一轮内立即反复重试（空摘要/合并空/超长/异常）。
                        await asyncio.sleep(self._interval)
                else:
                    logger.debug(f"[后台压缩循环] 第 {iteration_count} 轮 - 无待处理请求，等待 {self._interval}s")
                    await asyncio.sleep(self._interval)

                iter_elapsed = (time.time() - iter_start) * 1000
                logger.debug(f"[后台压缩循环] 第 {iteration_count} 轮完成，耗时: {iter_elapsed:.2f}ms")

            except asyncio.CancelledError:
                logger.warning("┌═══════════════════════════════════════════════")
                logger.warning("│ ⏹️ [后台压缩循环] 收到取消信号，退出循环")
                logger.warning("└═══════════════════════════════════════════════")
                break
            except Exception as e:
                logger.error("┌═══════════════════════════════════════════════")
                logger.error(f"│ ❌ [后台压缩循环] 第 {iteration_count} 轮异常: {e}")
                logger.error(f"│    └─ {log_event_loop_status()}")
                logger.error("└═══════════════════════════════════════════════")
                logger.error("堆栈跟踪:", exc_info=True)
                await asyncio.sleep(self._interval)

        total_elapsed = (time.time() - loop_start_time) * 1000
        logger.warning("┌═══════════════════════════════════════════════")
        logger.warning(f"│ 🛑 [后台压缩循环] 主循环结束")
        logger.warning(f"│    ├─ 总迭代次数: {iteration_count}")
        logger.warning(f"│    ├─ 总运行时间: {total_elapsed:.2f}ms")
        logger.warning(f"│    └─ {log_event_loop_status()}")
        logger.warning("└═══════════════════════════════════════════════")

    def _is_skill_enabled_static(self, skill_id: str) -> bool:
        """静态检查技能是否启用（供后台线程使用）"""
        try:
            import json, os
            result = True
            for sf in [
                os.path.join(os.path.dirname(__file__), '..', 'data', 'skills.json'),
                os.path.join(os.path.dirname(__file__), '..', 'agent', 'data', 'skills.json'),
            ]:
                if os.path.exists(sf):
                    with open(sf, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    for s in data.get("skills", []):
                        if s["id"] == skill_id:
                            result = s.get("enabled", True)
            return result
        except Exception:
            pass
        return True

    async def _do_compress(self):
        """异步执行压缩任务；返回 True = 已处理/成功（清 pending），False = 失败（待退避重试）"""
        if not self._is_skill_enabled_static("memory_summary"):
            logger.debug("[Memory] memory_summary 技能已禁用，跳过压缩")
            # 技能被禁用时不能继续每轮紧循环（否则事件循环被空转占满）；清 pending 等下一次触发。
            with self._lock:
                self._pending = False
                self._fail_streak = 0
            return True
        start_time = time.time()
        logger.warning("┌═══════════════════════════════════════════════")
        logger.warning("│ 🚀 [后台压缩] 开始执行压缩任务")
        logger.warning(f"│    ├─ 线程ID: {threading.current_thread().ident}")
        logger.warning(f"│    ├─ 线程名称: {threading.current_thread().name}")
        logger.warning(f"│    └─ {log_event_loop_status()}")
        logger.warning("└═══════════════════════════════════════════════")

        # 使用线程池执行阻塞操作，避免阻塞事件循环
        loop = asyncio.get_event_loop()
        logger.warning("│ 🔄 [后台压缩] 将压缩任务提交到线程池执行")
        submit_time = time.time()

        success = await loop.run_in_executor(
            None,
            self._memory_manager._execute_compression
        )

        exec_elapsed = (time.time() - submit_time) * 1000
        total_elapsed = (time.time() - start_time) * 1000

        if success:
            with self._lock:
                self._pending = False
                self._fail_streak = 0
            logger.warning("┌═══════════════════════════════════════════════")
            logger.warning("│ ✅ [后台压缩] 压缩任务完成")
            logger.warning(f"│    ├─ 线程池执行耗时: {exec_elapsed:.2f}ms")
            logger.warning(f"│    ├─ 总耗时: {total_elapsed:.2f}ms")
            logger.warning(f"│    ├─ 待处理标记已清除")
            logger.warning(f"│    └─ {log_event_loop_status()}")
            logger.warning("└═══════════════════════════════════════════════")
        else:
            with self._lock:
                self._fail_streak += 1
                streak = self._fail_streak
                if streak >= 3:
                    # 熔断：连续失败不再让 pending 保持 True，等下一次消息/维护检查重新触发。
                    self._pending = False
            logger.warning("┌═══════════════════════════════════════════════")
            logger.warning("│ ⚠️  [后台压缩] 压缩任务失败或无消息")
            logger.warning(f"│    ├─ 线程池执行耗时: {exec_elapsed:.2f}ms")
            logger.warning(f"│    ├─ 总耗时: {total_elapsed:.2f}ms")
            logger.warning(f"│    ├─ 连续失败次数: {streak}（{'已熔断本次 pending' if streak >= 3 else '下个间隔再试'}）")
            logger.warning(f"│    └─ {log_event_loop_status()}")
            logger.warning("└═══════════════════════════════════════════════")
        return bool(success)


def _resolve_llm_config(config: dict) -> dict:
    """解析 LLM 连接配置：**.env 优先**（与工作台对话/过程蒸馏同源），config.yaml 兜底

    【Why 必须 env 优先】本仓有两套 LLM 配置来源：
      - `.env`：`LLM_PROVIDER / LLM_API_KEY / LLM_MODEL / LLM_BASE_URL` —— 工作台对话
        （plugins/chat.py）与过程蒸馏（process_distill.build_default_llm）都读它；
      - `config.yaml: llm`：模板遗留值（provider=openai、model=gpt-4、api_key=${OPENAI_API_KEY}）。
    此前 MemoryManager **只读 config.yaml**，于是同一次部署里出现"两条链路两个模型"：
    对话走 deepseek（.env），而 `Yunshu._llm`（记忆摘要 / 子代理委派 / 工具调用链 / 规划）
    走 gpt-4 ⇒ 子代理真委派必然失败，上游原文是
    `The supported API model names are deepseek-flash, deepseek-v4-pro, but you passed gpt-4`。
    这种"模型名对不上"的报错最容易被误判成"模型服务坏了"，故在此收口为单一来源。

    Returns:
        ``{provider, api_key, model, base_url, timeout, source}``；``api_key`` 为空表示未配置。
    """
    llm_cfg = (config or {}).get("llm", {}) or {}
    env_key = (os.environ.get("LLM_API_KEY", "")
               or os.environ.get("DEEPSEEK_API_KEY", "")).strip()
    if env_key:
        return {
            "provider": os.environ.get("LLM_PROVIDER", "deepseek").strip().lower(),
            "api_key": env_key,
            "model": os.environ.get("LLM_MODEL", "deepseek-v4-flash"),
            "base_url": (os.environ.get("LLM_BASE_URL", "")
                         or os.environ.get("DEEPSEEK_BASE_URL", "")).strip(),
            "timeout": llm_cfg.get("timeout", 30),
            "source": ".env(LLM_*)",
        }
    return {
        "provider": llm_cfg.get("provider", "openai"),
        "api_key": llm_cfg.get("api_key", ""),
        "model": llm_cfg.get("model", "gpt-4"),
        "base_url": llm_cfg.get("base_url", ""),
        "timeout": llm_cfg.get("timeout", 30),
        "source": "config.yaml:llm",
    }


class MemoryManager:
    """记忆管理器 — 云枢的记忆系统入口

    管理对话历史、滚动摘要、黑匣子日志的完整生命周期。
    """

    def __init__(self, config: dict = None):
        config = config or {}

        # Token 计数器
        self._token_counter = TokenCounter()

        # LLM 服务：`.env` 优先、config.yaml 兜底（见 _resolve_llm_config 的 Why）
        _llm_conf = _resolve_llm_config(config)
        if _llm_conf["api_key"]:
            self._llm_service = LLMService(
                provider=_llm_conf["provider"],
                api_key=_llm_conf["api_key"],
                model=_llm_conf["model"],
                timeout=_llm_conf["timeout"],
                base_url=_llm_conf["base_url"],
            )
            logger.info("[MemoryManager] LLM 服务已创建（来源 %s，provider=%s，model=%s）",
                        _llm_conf["source"], _llm_conf["provider"], _llm_conf["model"])
        else:
            self._llm_service = None
            logger.warning("未配置 LLM API Key（.env 的 LLM_API_KEY 与 config.yaml 的 llm.api_key 均为空），摘要功能不可用")

        # 摘要器
        self._summarizer = Summarizer(llm_service=self._llm_service)

        # 存储
        data_dir = config.get("data_dir", "./memory_data")
        self._storage = Storage(data_dir=data_dir)

        # 黑匣子
        bb_cfg = config.get("blackbox", {})
        self._black_box = BlackBox(
            log_dir=config.get("blackbox_dir", f"{data_dir}/blackbox"),
            max_size_bytes=bb_cfg.get("max_size_mb", 10) * 1024 * 1024,
            max_files=bb_cfg.get("max_files", 10)
        )

        # 后台压缩
        ac_cfg = config.get("async_compress", {})
        self._async_compressor = AsyncCompressor(
            memory_manager=self,
            interval=ac_cfg.get("interval_seconds", 60)
        )
        if ac_cfg.get("enabled", True):
            self._async_compressor.start_sync()

        # 压缩阈值
        self._token_limit = config.get("token_limit", _TOKEN_LIMIT_DEFAULT)
        self._compress_threshold = config.get("compress_threshold", 0.8)
        # 【2026-11-05 · 压缩风暴修复】压缩**不删消息**（只 save_summary），所以水位压完不降；
        # 旧逻辑每条新消息都重新判 `>= token_limit*0.8` ⇒ 过了阈值后**每条消息压一次**
        # （本机实测摘要版本已到 89，用户感觉"一直在压缩"）。
        # 现在记一个"上次压缩时的正文 token"地板：再压之前正文至少要比它多长 X 倍。
        # 【2026-11-08 · 按会话】触发口径改成"本会话"（与界面 /api/context/status 同源），
        # 所以地板也必须按会话分桶：否则 A 会话的水位会挡（或放行）B 会话的压缩。
        self._compress_floor_tokens = 0            # 未指定会话时的水位（兼容旧口径/维护线程）
        self._compress_floor_by_session = {}       # {session_id: 上次压缩时的正文 token}
        #: 最近一次触发压缩的会话（后台压缩器执行时据此选输入切片）
        self._pending_session = ""
        #: 最近一次触发压缩的**判据明细**（{source, ...}）：不只说"压了"，
        #: 还要能回答"按哪个口径压的"——界面与排障都读它（/api/context/status.compression_trigger）。
        self._last_trigger_detail = {}
        self._recompress_growth_ratio = float(
            config.get("recompress_growth_ratio", 1.10))
        if self._recompress_growth_ratio <= 1.0:
            self._recompress_growth_ratio = 1.10

        # [审计改进] 内存消息窗口（滑动窗口 LRU 缓存）：
        # 最近的消息在内存中保留，get_context 不再每次读文件，
        # 提升代词指代等即时语境响应速度；文件仍作持久化兜底。
        # deque(maxlen=N) 天然是"最近的 N 条"滑动窗口，超限自动丢弃最旧。
        self._message_window = collections.deque(
            maxlen=config.get("message_window_size", 200)
        )
        # 【2026-11-08 · 重启后补窗】窗口是**压缩触发**的唯一数据源；进程刚起来时它是空的，
        #   而压缩**输入**若也走窗口，就只会压到重启后新写的那几条（实测：全局检查判定要压，
        #   实际输入只有 147 token ⇒ 摘要退化成"只总结两条消息"）。启动时从落盘回填最近 N 条，
        #   让"触发看到的"和"压缩拿到的"是同一段数据。
        try:
            for _m in self._storage.load_recent_messages(
                    limit=int(self._message_window.maxlen or COMPRESS_TRIGGER_WINDOW)):
                if isinstance(_m, dict):
                    self._message_window.append(_m)
        except Exception as _e:  # noqa: BLE001 回填失败=空窗口（旧行为），不影响启动
            logger.debug("[MemoryManager] 启动回填消息窗口失败: %s", _e)

        self._need_compress = False
        # ── 压缩 / 换会话多信号（Owner QuickNote #145，2026-12-26）────────────
        # 依据 Owner 参考《压缩 vs 换新会话：决策逻辑》：触发不只看 token，还要轮次、工具调用、
        # 任务边界、污染度与 defer；阈值/动作由 window_policy.decide 统一判定（压缩 vs 换会话）。
        # 信号是进程内状态（重启即清；压缩成功后清零，视为一次处置）。
        self._signals_lock = threading.RLock()
        self._turn_signals: dict = {}      # {sid: 当前处置周期内的多信号状态}
        self._boundary_seen: dict = {}     # {sid: {goal_id,goal_state,plan_status}} 上次观察
        self._rollover_due: dict = {}      # {sid: 需要换会话的明确原因（如 summary_too_long）}

        # [2026-08-15 并发修复] 摘要内存缓存：
        # get_context / compress_rounds 原每次同步读 summary.txt +
        # summary_version.txt（4 条文件 IO/次），12 并发请求共享同一会话时
        # 每请求放大为多次文件 IO。现缓存最近读取结果，写入侧
        # （save_summary / clear_summary）失效。单写者单读者，缓存赋值
        # 原子，最坏情况读到一帧旧值（下一请求即刷新），不引入锁。
        #: {摘要会话键: (summary, version)}；键 "" = 全局摘要（旧口径）。
        #: 分家后每个会话一份缓存，读侧按会话命中，互不串味。
        self._summary_cache: dict = {}
        logger.info("MemoryManager 初始化完成")

    def _compression_session_key(self, session_id: Optional[str] = None) -> str:
        """压缩实际会写的**摘要键**（单一事实源）。

        None ⇒ 用最近一次触发压缩的会话（`_pending_session`）；"" ⇒ 未分会话（全局口径）；
        再经 `_summary_sid` 收口「是否按会话分家」的开关。

        【为什么要抽出来·2026-11-10】`compress_now()` 过去用 `load_summary()`（按**当前会话**解析）
        读版本，而 `_execute_compression()` 是按 `_pending_session` 写 —— 两者可能不是同一个键：
        本进程还没跑过对话轮次时 `_pending_session` 为空 ⇒ 写的是**全局**摘要，
        读的却是当前会话 ⇒ 面板看到「ok=true 但版本 0/0」，明明全局摘要已经从 96 走到 98。
        """
        sid = (str(getattr(self, "_pending_session", "") or "")
               if session_id is None else str(session_id or ""))
        return self._summary_sid(sid)


    def _execute_compression(self, session_id: Optional[str] = None) -> bool:
        """执行压缩任务的公共方法

        统一的压缩逻辑：加载旧摘要、压缩新消息、合并摘要、保存结果。

        Args:
            session_id: 要压缩的会话。None = 取最近一次触发压缩的会话
                （self._pending_session）；空串 = 未分会话（旧口径/维护线程）。

        Returns:
            bool: 压缩是否成功执行
        """
        sid = (str(getattr(self, "_pending_session", "") or "")
               if session_id is None else str(session_id or ""))
        #: 摘要落盘的会话键：开关关 = ""（全局）；开 = 该会话（空串仍是全局）。
        #   与 compress_now() 读版本用**同一个**解析（_compression_session_key），避免读写分家。
        _ssid = self._compression_session_key(session_id)
        total_start = time.time()
        # 【2026-11-29】版本初值 + 结果记录助手：压缩此前只在日志/黑匣子里留痕，界面只看到一个
        #   "压缩次数"。这里把**结果**（含失败原因）记进进程内事件环，/api/context/status 读它，
        #   手工/自动两条路都走同一个真实执行点 —— 不在调用方各记一份（否则两套口径）。
        old_version = 0
        new_version = 0
        #: 本次实际并入的消息数。嵌套函数 _note_compaction 里 locals() 只有它自己的参数，
        #: 读不到外层的 recent_messages（2026-11-29 端到端实测：events.messages 恒 0，
        #: 面板「最近压缩」永远显示 0 条）⇒ 用容器把值带进去。
        _msg_stat = {"messages": 0}

        def _note_compaction(ok: bool, reason: str) -> None:
            try:
                from agent.context import compaction_log as _clog
                _clog.record(
                    _ssid or sid, ok=ok, reason=reason,
                    version_before=old_version,
                    version_after=(new_version if ok else None),
                    messages=int(_msg_stat.get("messages") or 0),
                    scope=("session" if _ssid else "global"),
                    used_prefix=getattr(self, "_last_compress_used_prefix", None),
                    trigger=getattr(self, "_compress_trigger", "auto"),
                )
            except Exception:  # noqa: BLE001 读数失败绝不影响压缩
                pass
            # ── 可观测性（2026-12-14 会话上下文重构）──
            # 事件落盘（JSONL）+ Prometheus 计数器（business_metrics 的钩子此前 0 调用方）。
            # 成败都记：失败原因分布是调参的第一手信息。best-effort，绝不影响压缩结果。
            try:
                _trigger = ("manual" if str(getattr(self, "_compress_trigger", "auto")) == "manual"
                            else "auto")
                _before = int(_msg_stat.get("before_tokens") or 0)
                _summary_tokens = int(_msg_stat.get("summary_tokens") or 0) if ok else 0
                _saved_ratio = (
                    round(1.0 - (_summary_tokens / _before), 4)
                    if ok and _before > 0 and _summary_tokens >= 0 else None
                )
                try:
                    from agent.context import compaction_metrics as _cmetrics
                    _cmetrics.record_event({
                        "session_id": _ssid or sid,
                        "ok": bool(ok),
                        "reason": reason,
                        "trigger": _trigger,
                        "messages": int(_msg_stat.get("messages") or 0),
                        "version_before": old_version,
                        "version_after": (new_version if ok else None),
                        "before_tokens": (_before or None),
                        "summary_tokens": (_summary_tokens if ok else None),
                        "saved_ratio": _saved_ratio,
                        "duration_ms": round((time.time() - total_start) * 1000, 2),
                        "used_prefix": bool(getattr(self, "_last_compress_used_prefix", False)),
                    })
                except Exception:  # noqa: BLE001
                    pass
                try:
                    from agent.monitoring.business_metrics import get_business_metrics_collector
                    get_business_metrics_collector().record_memory_compression(_trigger, bool(ok))
                except Exception:  # noqa: BLE001
                    pass
                # 【2026-12-19 代裁重开 context-audit-bridge】压缩结果同时进审计链（action=context.compact）。
                # 只写结构化结果字段（不含摘要正文/消息内容）；best-effort，审计失败绝不影响压缩。
                # 原来只落 JSONL+Prometheus：审计/回放中心看不到压缩事件；审计链 0 断点不受影响（追加）。
                try:
                    from agent.audit.facade import audit as _audit
                    _audit.record(
                        "context.compact",
                        actor="agent.context.compaction",
                        subject=str(_ssid or sid or ""),
                        payload={
                            "ok": bool(ok),
                            "reason": str(reason or ""),
                            "trigger": _trigger,
                            "messages": int(_msg_stat.get("messages") or 0),
                            "version_before": old_version,
                            "version_after": (new_version if ok else None),
                            "before_tokens": (_before or None),
                            "summary_tokens": (_summary_tokens if ok else None),
                            "saved_ratio": _saved_ratio,
                            "duration_ms": round((time.time() - total_start) * 1000, 2),
                            "used_prefix": bool(getattr(self, "_last_compress_used_prefix", False)),
                        },
                        status=("ok" if ok else "failed"),
                    )
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001
                pass

        try:
            logger.warning("┌─────────────────────────────────────────────")
            logger.warning("│ [压缩] 开始执行压缩任务")
            logger.warning(f"│   ├─ 线程ID: {threading.current_thread().ident}")
            logger.warning(f"│   ├─ 线程名称: {threading.current_thread().name}")
            logger.warning(f"│   └─ 是否主线程: {threading.current_thread().name == 'MainThread'}")
            logger.warning("└─────────────────────────────────────────────")

            step_start = time.time()
            logger.warning("├─ [步骤1] 加载旧摘要（%s）",
                           ("会话 " + _ssid) if _ssid else "全局")
            old_summary = self._storage.load_summary(_ssid)
            if old_summary is None and _ssid:
                # 【迁移 1①·2026-11-09】该会话第一次压缩：用**全局摘要**作基底（带着老包袱分家），
                #   否则新会话的摘要从空开始、把历史要点全丢。之后只写自己的文件，互不串味。
                old_summary = self._storage.load_summary("")
                if old_summary:
                    logger.warning("│   ├─ 迁移：以全局摘要 v%d 作基底", old_summary[1])
            old_version = old_summary[1] if old_summary else 0
            step_elapsed = (time.time() - step_start) * 1000
            logger.warning("│   └─ 旧摘要版本: %d, 耗时: %.2fms", old_version, step_elapsed)

            step_start = time.time()
            # 【2026-11-08 · 按会话】压缩输入切片与触发口径同源：只取**触发这次压缩的那个会话**
            #   的最近 COMPRESS_INPUT_WINDOW 条（未分会话时回退到全局，保持旧行为）。
            #   此前恒定取全局最近 100 条：A 会话触发、却把 B 会话的内容摘进摘要。
            logger.warning("├─ [步骤2] 加载最近消息 (limit=%d, session=%s)",
                           COMPRESS_INPUT_WINDOW, sid or "(未分会话)")
            recent_messages = self._recent_messages(sid, COMPRESS_INPUT_WINDOW)
            _msg_stat["messages"] = len(recent_messages)
            try:
                _msg_stat["before_tokens"] = sum(
                    self._token_counter.count(str(m.get("content") or "")) for m in recent_messages)
            except Exception:  # noqa: BLE001 计量失败不影响压缩
                _msg_stat["before_tokens"] = 0
            step_elapsed = (time.time() - step_start) * 1000
            logger.warning("│   └─ 加载到消息数: %d, 耗时: %.2fms", len(recent_messages), step_elapsed)

            if not recent_messages:
                logger.warning("│   └─ ⚠️ 无消息需要压缩，跳过")
                _note_compaction(False, "no_messages")
                return False

            step_start = time.time()
            # 【2026-11-08 · 复用对话前缀】开关打开且前缀新鲜、装得下时：压缩请求与
            #   本轮对话**逐字同前缀**（system + tools + 消息切片），摘要指令放末尾。
            #   实测命中 99.8%（hit=87,552/87,701），单次压缩成本 −81%；冷缓存会贵 1.85 倍，
            #   所以只在 MAX_AGE_SECONDS 内复用，超时就回落旧路径。见 docs/handoff §11.71。
            _prefix = self._chat_prefix_for(sid)
            # 把「这一次用的是哪条路径」记下来供手动压缩回报（面板要能看见，不靠猜日志）
            self._last_compress_used_prefix = bool(_prefix)
            self._last_compress_prefix_messages = (
                len(_prefix.get("messages") or []) if _prefix else 0)
            logger.warning("├─ [步骤3] 调用 LLM 压缩消息（%s）",
                           "复用对话前缀" if _prefix else "独立摘要前缀")
            must_keep = []
            try:
                from agent.context.session_handoff import extract_must_keep as _extract_mk
                must_keep = _extract_mk(recent_messages)
            except Exception:  # noqa: BLE001
                must_keep = []
            if _prefix:
                try:
                    summary = self._summarizer.compress(recent_messages, prefix=_prefix, must_keep=must_keep)
                except TypeError:  # 旧替身签名没有 must_keep
                    summary = self._summarizer.compress(recent_messages, prefix=_prefix)
            else:
                try:
                    summary = self._summarizer.compress(recent_messages, must_keep=must_keep)
                except TypeError:
                    summary = self._summarizer.compress(recent_messages)
            step_elapsed = (time.time() - step_start) * 1000
            logger.warning("│   └─ ✓ LLM 返回摘要长度: %d 字符, 耗时: %.2fms", len(summary) if summary else 0, step_elapsed)

            # 【2026-10-28】空摘要守卫：LLM 返回 0 字符时**不得落盘**。
            # 生产实测 30 次压缩里 22 次 0 字符（推理型模型把 max_tokens 吃满），
            # 旧代码照样 save_summary 并把版本号 +1 ⇒ summary.txt 0 字节、版本到 88；
            # 还顺手清掉 _need_compress，要再攒满 100 条消息才会重试。
            if not (summary or "").strip():
                streak = getattr(self, "_empty_compress_streak", 0) + 1
                self._empty_compress_streak = streak
                logger.error("│   └─ ✗ 摘要为空，拒绝落盘（版本保持 %d 不变，连续第 %d 次）",
                             old_version, streak)
                try:
                    self._black_box.log("memory_compress_empty", {
                        "old_version": old_version,
                        "messages_count": len(recent_messages),
                        "execution_time_ms": (time.time() - total_start) * 1000,
                    })
                except Exception:  # noqa: BLE001 观测失败不影响压缩决策
                    pass
                if streak >= 3:
                    # 连续空摘要说明当前模型/预算组合不可用：先放弃本轮，别每分钟烧 LLM
                    logger.error("│   └─ 连续 %d 次空摘要，本轮放弃（保留消息，等下一次触发）", streak)
                    self._need_compress = False
                _note_compaction(False, "empty_summary")
                return False

            step_start = time.time()
            if old_summary:
                old_text, old_version = old_summary
                logger.warning("├─ [步骤4] 合并旧摘要 (版本 %d)", old_version)
                try:
                    merged = self._summarizer.merge_summaries(old_text, summary, must_keep=must_keep)
                except TypeError:
                    merged = self._summarizer.merge_summaries(old_text, summary)
                # 【2026-11-21】合并这步**也会返回 0 字符**（2026-11-21 12:18 生产实证：压缩本身
                # 回了 451 字符，merge_summaries 回 0 字符，旧代码照样落盘 ⇒ summary.txt 0 字节、
                # 版本 102→103、把上一份好摘要冲掉）。空摘要守卫只在 compress 之后查过一次，
                # 合并之后必须**再查一次**：保持旧摘要与版本不变，返回 False 等下次重试。
                if not (merged or "").strip():
                    streak = getattr(self, "_empty_compress_streak", 0) + 1
                    self._empty_compress_streak = streak
                    logger.error("│   └─ ✗ 合并结果为空，拒绝落盘（保留 v%d 与 %d 字符旧摘要，连续第 %d 次）",
                                 old_version, len(old_text or ""), streak)
                    try:
                        self._black_box.log("memory_compress_merge_empty", {
                            "old_version": old_version,
                            "old_chars": len(old_text or ""),
                            "new_chars": len(summary or ""),
                            "messages_count": len(recent_messages),
                            "execution_time_ms": (time.time() - total_start) * 1000,
                        })
                    except Exception:  # noqa: BLE001 观测失败不影响压缩决策
                        pass
                    if streak >= 3:
                        logger.error("│   └─ 连续 %d 次空摘要，本轮放弃（保留消息，等下一次触发）", streak)
                        self._need_compress = False
                    _note_compaction(False, "merge_empty")
                    return False
                summary = merged
                new_version = old_version + 1
            else:
                new_version = 1
                logger.warning("├─ [步骤4] 无旧摘要，创建初始摘要 (版本 1)")
            step_elapsed = (time.time() - step_start) * 1000
            logger.warning("│   └─ 合并/创建完成, 耗时: %.2fms", step_elapsed)

            step_start = time.time()
            logger.warning("├─ [步骤5] 保存摘要 (版本 %d，%s)", new_version,
                           ("会话 " + _ssid) if _ssid else "全局")
            # 【2026-12-14】确定性保留块：用户「记住」+ 路径/ID 结构化实体，跨次压缩累积、
            # 替换/追加在保存前（不依赖模型遵守摘要规格；真机实测合并时会丢）。
            try:
                from agent.context import session_handoff as _sh
                _old_keep = _sh.parse_keep_block(((old_summary[0] if old_summary else "")
                                                   + "\n" + str(summary)))
                _new_ents = _sh.extract_entities(
                    [str(m.get("content") or "") for m in recent_messages])
                _merged_ents = {
                    k: _sh._dedupe(list((_old_keep.get("entities") or {}).get(k) or [])
                                  + list(_new_ents.get(k) or []))
                    for k in _new_ents
                }
                _merged_mk = _sh._dedupe(list(_old_keep.get("must_keep") or [])
                                         + list(must_keep))
                summary = _sh.apply_keep_block(
                    summary, must_keep=_merged_mk, entities=_merged_ents)
            except Exception:  # noqa: BLE001 保留块失败不影响压缩结果
                pass
            try:
                _msg_stat["summary_tokens"] = self._token_counter.count(summary)
            except Exception:  # noqa: BLE001
                _msg_stat["summary_tokens"] = 0
            # 【2026-12-19 代裁重开 context-summary-verbosity】摘要长度上限：
            #   summary_tokens ≤ max(400, before_tokens × CP_SUMMARY_MAX_RATIO)，超了不落盘。
            #   短历史下 spec v2 摘要比原文还长（saved_ratio=−3.6~−3.9），直接拒绝保存（旧摘要不动）。
            try:
                from memory.summarizer import summary_max_ratio as _summary_max_ratio
                _ratio = _summary_max_ratio()
            except Exception:  # noqa: BLE001
                _ratio = 0.0
            try:
                _before_n = int(_msg_stat.get("before_tokens") or 0)
                _sum_n = int(_msg_stat.get("summary_tokens") or 0)
                if _ratio > 0 and _before_n > 0 and _sum_n > max(400, int(_before_n * _ratio)):
                    logger.warning(
                        "│   └─ ✗ 摘要 %d tok 超过长度上限（原文 %d tok × %.2f = %d tok），拒绝落盘",
                        _sum_n, _before_n, _ratio, int(_before_n * _ratio))
                    # 【Owner QuickNote #145】摘要长度接近原文 ⇒ 压缩收益为负，按参考直接换会话：
                    # 记住该会话需要换会话的原因（下一次判定会被 window_policy 升为 l3_rollover）；
                    # 同时清 _need_compress，避免同一会话在 get_context 里反复重试压缩。
                    try:
                        with self._signals_lock:
                            for _due_sid in {str(sid or ""), str(_ssid or "")}:
                                if _due_sid:
                                    self._rollover_due[_due_sid] = "summary_too_long"
                        self._need_compress = False
                    except Exception:  # noqa: BLE001 标记失败不影响压缩失败返回
                        pass
                    _note_compaction(False, "summary_too_long")
                    return False
            except Exception:  # noqa: BLE001
                pass
            # 【2026-11-29】版本快照的元数据（存进摘要 data_dir 的 summary_versions 索引）：
            #   界面「摘要版本历史」要能说清"这一版是哪次压缩写的、并入了几条、走没走前缀"。
            #   正文快照由 Storage.save_summary 统一落（摘要唯一写入点），这里只补事实。
            _save_meta = {
                "messages": len(recent_messages),
                "trigger": ("manual" if str(getattr(self, "_compress_trigger", "auto")) == "manual"
                            else "auto"),
                "used_prefix": bool(getattr(self, "_last_compress_used_prefix", False)),
                "source": "compression",
            }
            if getattr(self._storage, "supports_summary_meta", False):
                self._storage.save_summary(
                    summary, new_version, session_id=_ssid, meta=_save_meta)
            else:
                # 【2026-11-29】旧替身/旧存储只认 (text, version, session_id)：保留这条调用形态。
                #   单测里的 _FakeStorage 就是这么写的；无条件传 meta 会 TypeError 被外层吞掉，
                #   表现成"压缩失败"（CI Shard 2 两平台同红过一次）。
                self._storage.save_summary(summary, new_version, session_id=_ssid)
            self._empty_compress_streak = 0
            # [2026-08-15 并发修复] 写入后同步刷新摘要缓存，避免请求线程
            # 读到一帧旧摘要（compress_rounds / get_context 使用）
            if not isinstance(self._summary_cache, dict):
                self._summary_cache = {}
            self._summary_cache[_ssid] = (summary, new_version)
            step_elapsed = (time.time() - step_start) * 1000
            logger.warning("│   └─ ✓ 摘要保存成功, 耗时: %.2fms", step_elapsed)

            step_start = time.time()
            logger.warning("├─ [步骤6] 记录黑匣子日志")
            self._black_box.log("memory_compress", {
                "version": new_version,
                "messages_count": len(recent_messages),
                "execution_time_ms": (time.time() - total_start) * 1000
            })
            step_elapsed = (time.time() - step_start) * 1000
            logger.warning("│   └─ ✓ 日志记录完成, 耗时: %.2fms", step_elapsed)

            total_elapsed = (time.time() - total_start) * 1000
            logger.warning("└─────────────────────────────────────────────")
            logger.warning("│ ✓ 压缩完成！版本: %d | 消息数: %d | 总耗时: %.2fms", 
                       new_version, len(recent_messages), total_elapsed)
            logger.warning("└─────────────────────────────────────────────")
            # [P0 修复] 压缩成功后清除需求标记。
            # 原逻辑在 get_context 内清除：后台未运行时标记会被直接丢弃（压缩永不执行）；
            # 现改由压缩执行处清除，失败则保留标记供后台下一轮重试。
            self._need_compress = False
            # 记录本次压缩时的正文水位：下一次要么多长 10%（默认），要么永不重复压。
            # 【口径】水位必须用**触发窗口**（最近 COMPRESS_TRIGGER_WINDOW 条）量，不能拿
            #   摘要输入切片（COMPRESS_INPUT_WINDOW 条）去量 —— 两者差一倍时闸门恒开（见常量注释）。
            try:
                trigger_msgs = self._recent_messages(sid, COMPRESS_TRIGGER_WINDOW)
                counted_now, _ = self._compress_accounting(trigger_msgs)
                self._set_floor(sid, counted_now)
            except Exception:  # noqa: BLE001 记录失败不影响压缩结果
                self._set_floor(sid, 0)
            # 【E0-2④】实测口径的水位同样在"压缩成功后"记：压缩只写摘要、不删消息 ⇒
            #   实测值不会自己掉下来，不记水位就会每条消息压一次（口径 §7）。
            try:
                token_meter.note_compaction(sid)
            except Exception:  # noqa: BLE001 水位记录失败不影响压缩结果
                pass
            # 【Owner QuickNote #145】压缩成功 = 一次处置：清零轮次/工具/污染/defer 信号与换会话到期标记。
            try:
                for _sig_sid in {str(sid or ""), str(_ssid or "")}:
                    if _sig_sid:
                        self._reset_turn_signals(_sig_sid)
            except Exception:  # noqa: BLE001 信号重置失败不影响压缩结果
                pass
            _note_compaction(True, "ok")
            return True
        except Exception as e:
            total_elapsed = (time.time() - total_start) * 1000
            logger.error("└─────────────────────────────────────────────")
            logger.error("│ ✗ 压缩失败: %s", e)
            logger.error(f"│   └─ 失败前耗时: {total_elapsed:.2f}ms")
            logger.error("└─────────────────────────────────────────────")
            logger.error("堆栈跟踪:", exc_info=True)
            _note_compaction(False, "error")
            return False

    # ════════════════════════════════════════════════════════════════════
    #  压缩触发口径
    # ════════════════════════════════════════════════════════════════════

    def _compress_accounting(self, messages: list) -> tuple:
        """把待压缩窗口切成 (计入触发的正文 token, 工具结果 token)

        【为什么把工具结果**单独计量**（2026-09-13 Owner 立规，2026-10-02 落地）】
        工具输出动辄上万 token（实测 ``list_directory`` 返回 195 项 ≈14k），若与对话正文
        一起计入触发口径，就是"**一次大工具输出 = 一次压缩**"：既产生额外 LLM 摘要调用
        （钱 + 延迟），又把刚拿到的上下文压掉。

        【现状核实 · 2026-10-02】真实记忆文件（``memory_data/messages.jsonl``，1481 条）里
        **只有 user/assistant** —— 编排器只把这两类写进记忆，工具结果留在**请求内**的
        ``_working``（``orchestrator.py:3744-3753``）。所以本口径今天是**防御性**的：
        它让"工具结果不触发压缩"成为**构造性事实**，而不是"碰巧没人写进去"。
        将来谁把工具结果落进记忆，这里立刻兜住，不会静默变成"每轮一次压缩"。

        Returns:
            ``(counted_tokens, tool_tokens)``。工具结果的判据：``role == "tool"``
            或带 ``tool_call_id``（OpenAI 兼容两种形态都认）。
        """
        counted = 0
        tool_tokens = 0
        for msg in messages or ():
            try:
                content = msg.get("content", "") or ""
                tokens = int(self._token_counter.count(content))
            except Exception:  # noqa: BLE001 单条计数失败按 0 计（不因一条脏数据丢整段统计）
                tokens = 0
            if str(msg.get("role", "")) == "tool" or msg.get("tool_call_id"):
                tool_tokens += tokens
            else:
                counted += tokens
        return counted, tool_tokens

    # ── 触发池与水位：**按会话**取、**同窗口**量（2026-11-08）────────────────
    def _recent_messages(self, session_id: str = "",
                         limit: int = COMPRESS_TRIGGER_WINDOW) -> list:
        """取"压缩口径"看的那一段记忆（默认最近 COMPRESS_TRIGGER_WINDOW 条）。

        【为什么按会话过滤】界面的占用率（/api/context/status）算的是**本会话**，
        而压缩原先算的是**全库最近 200 条**（跨会话、无 session 字段）。2026-11-08 实测：
        全库 200 条已到 99.5% 窗口、本会话只有 52% ⇒ 新会话哪怕 3% 也会被别的会话顶到触发。

        【为什么回退全局】进程刚重启时内存窗口是空的；此时从落盘读一段再按会话筛，
        而不是直接判定"没有消息可压"。未指定会话（旧调用方/维护线程）时**保持旧口径**：
        就是最近 limit 条，不筛。
        """
        limit = max(1, int(limit or COMPRESS_TRIGGER_WINDOW))
        sid = str(session_id or "")
        # 防御：单测/维护线程可能用 __new__ 造出没有窗口的实例
        msgs = list(getattr(self, "_message_window", []) or [])
        if sid:
            msgs = [m for m in msgs if str(m.get("session_id") or "") == sid]
            if not msgs:
                try:
                    # 窗口为空（重启）时多读一段再筛：会话消息可能被别的会话穿插
                    loaded = self._storage.load_recent_messages(limit=limit * 4)
                except Exception:  # noqa: BLE001 读失败按空处理（不触发压缩，绝不炸主链路）
                    loaded = []
                msgs = [m for m in loaded if str(m.get("session_id") or "") == sid]
        elif not msgs:
            try:
                msgs = self._storage.load_recent_messages(limit=limit)
            except Exception:  # noqa: BLE001 同上
                msgs = []
        return msgs[-limit:]

    def _chat_prefix_for(self, session_id: str):
        """能复用的「本轮对话前缀」（开关关 / 过期 / 装不下窗口 ⇒ None）

        【为什么放在这里】复用是**压缩侧**的决定：输入切片、窗口余量、回落策略都由
        MemoryManager 掌握；前缀本身由 plugins/chat.py 在真实发请求前登记
        （agent/chat_prefix.py）。两边只共享那一个叶子模块，没有 chat↔memory 依赖边。

        【为什么必须判「装得下」】前缀是对话窗口（80% 时约 10 万 token），再加指令与输出
        可能顶穿窗口；一旦 400 就连摘要都没了。宁可回落旧路径（全价但一定成功）。
        """
        try:
            from agent import chat_prefix as _chat_prefix
            if not _chat_prefix.enabled():
                return None
            item = _chat_prefix.get_if_fresh(session_id)
            if not item or not item.get("messages"):
                return None
            # 模型必须一致：缓存键含模型，不一致 ⇒ 命中恒 0，而请求却从 6.6 万变 12 万
            # （冷价 = 现状的 1.85 倍）⇒ 宁可回落旧路径。会话绑定分身时会走到这里。
            want_model = str(getattr(self._llm_service, "model", "") or "")
            got_model = str(item.get("model") or "")
            if got_model and want_model and got_model != want_model:
                logger.info("[MemoryManager] 压缩前缀模型不一致（%s vs %s）⇒ 回落旧路径",
                            got_model, want_model)
                return None
            tokens = int(self._token_counter.count(str(item.get("system_prompt") or "")))
            for _m in item["messages"]:
                tokens += int(self._token_counter.count(str(_m.get("content") or "")))
            reserve = int(getattr(Summarizer, "RETRY_TOKENS", 2000)) + COMPRESS_PREFIX_MARGIN_TOKENS
            limit = int(getattr(self, "_token_limit", 0) or 0)
            if limit > 0 and tokens + reserve > limit:
                logger.warning(
                    "[MemoryManager] 压缩前缀装不下窗口：%d + %d 余量 > %d ⇒ 回落旧路径",
                    tokens, reserve, limit)
                return None
            return item
        except Exception as e:  # noqa: BLE001 判断失败 ⇒ 回落旧路径（旧行为一定可用）
            logger.debug("[MemoryManager] 压缩前缀复用判断失败（回落旧路径）: %s", e)
            return None

    def _floor_for(self, session_id: str = "") -> int:
        """该会话上次压缩时的正文水位（0 = 还没压过）"""
        sid = str(session_id or "")
        if not sid:
            return int(getattr(self, "_compress_floor_tokens", 0) or 0)
        return int((getattr(self, "_compress_floor_by_session", {}) or {}).get(sid, 0) or 0)

    def _set_floor(self, session_id: str, counted_tokens: int) -> None:
        """记录该会话的正文水位（下次要么多长 recompress_growth_ratio 倍，要么不压）"""
        counted = int(counted_tokens or 0)
        sid = str(session_id or "")
        if not sid:
            self._compress_floor_tokens = counted
            return
        floors = getattr(self, "_compress_floor_by_session", None)
        if not isinstance(floors, dict):   # 防御：外部把它改成别的类型时不炸
            floors = {}
            self._compress_floor_by_session = floors
        floors[sid] = counted

    def _should_compress_now(self, messages: list, session_id: str = "",
                             *, shadow_source: str = "") -> bool:
        """是否该压缩：正文按阈值触发；工具结果**单独**只有当它自己撑爆窗口时才触发

        最后那半句是**兜底**：工具结果单独计量 ≠ 永不压缩 —— 否则一个只产工具输出的
        记忆会无界增长。

        Args:
            messages: 参与计量的消息（调用方用 self._recent_messages(session_id) 取）。
            session_id: 分会话水位用；空串 = 未分会话（旧口径）。
        """
        counted, tool_tokens = self._compress_accounting(messages)
        # 【QuickNote #145 / 2026-12-26】先做 window_policy 多信号判定，再进入水位早退与旧阈值：
        #   - L3（换会话）不能被 floor 的 1.10× 早退或旧 0.8× 阈值抢先绕过（否则可能一直压缩永不换会话）；
        #   - policy=on 时 l1/l2 直接触发压缩；l3 且 CP_CONTEXT_ROLLOVER=on 时压缩器不动作，交收尾编排换会话；
        #   - policy=off/shadow 保留旧触发顺序（shadow 仍只记录判定、不改行为）。
        _policy_mode = "off"
        _policy_detail = None
        _rollover_on = False
        try:
            from agent.context import window_policy as _wp
            _policy_mode = _wp.policy_mode()
            if _policy_mode != "off":
                _policy = _wp.derive_policy(getattr(self, "_token_limit", 0), 16384)
                _usage = int(counted or 0)
                try:
                    _snap = token_meter.usage(session_id, limit_tokens=self._token_limit)
                    if _snap:
                        _usage = max(_usage, int(_snap.get("prompt_tokens") or 0))
                except Exception:  # noqa: BLE001
                    pass
                # 任务边界：目标完成/切换、计划批准（首次观察只记不触发）
                try:
                    self._update_task_boundary(session_id)
                except Exception:  # noqa: BLE001
                    pass
                with self._signals_lock:
                    _sig = self._turn_signals.get(str(session_id or ""))
                    _sig_snap = {
                        "turns_since": int((_sig or {}).get("turns") or 0),
                        "tool_calls_since": int((_sig or {}).get("tool_calls") or 0),
                        "pollution": bool((_sig or {}).get("pollution")),
                        "task_boundary": bool((_sig or {}).get("task_boundary")),
                        "retrieval_left": int((_sig or {}).get("retrieval_left") or 0),
                        "debug_left": int((_sig or {}).get("debug_left") or 0),
                    }
                    _rollover_due = str(self._rollover_due.get(str(session_id or "")) or "")
                _defer = []
                if _sig_snap["retrieval_left"] > 0:
                    _defer.append("fresh_retrieval")
                if _sig_snap["debug_left"] > 0:
                    _defer.append("debugging_same_error")
                _decision = _wp.decide(
                    _usage, _policy,
                    turns_since=_sig_snap["turns_since"],
                    tool_calls_since=_sig_snap["tool_calls_since"],
                    task_boundary=_sig_snap["task_boundary"],
                    pollution=_sig_snap["pollution"],
                    defer_reasons=_defer,
                )
                _task_boundary_ratio = _wp.task_boundary_min_ratio()
                # 摘要长度不划算（超长被拒/低密度）⇒ 按 Owner 参考直接换会话。
                if _rollover_due:
                    _reasons = list(_decision.get("reasons") or [])
                    _reasons.append("summary_density:" + _rollover_due)
                    _decision = {"action": "l3_rollover", "reasons": _reasons}
                try:
                    from agent.context import rollover as _rollover_mod
                    _rollover_on = str(_rollover_mod.rollover_mode()) == "on"
                except Exception:  # noqa: BLE001
                    _rollover_on = False
                _policy_detail = {
                    "source": "window_policy",
                    "mode": _policy_mode,
                    "session_id": str(session_id or ""),
                    "action": _decision.get("action"),
                    "reasons": _decision.get("reasons") or [],
                    "usage_tokens": _usage,
                    "window": _policy.get("window"),
                    "l1": _policy.get("l1"),
                    "l2": _policy.get("l2"),
                    "l3": _policy.get("l3"),
                    "hard": _policy.get("hard"),
                    "task_boundary_min_ratio": _task_boundary_ratio,
                    "task_boundary_min_tokens": int(int(_policy.get("window") or 0) * _task_boundary_ratio),
                    "signals": _sig_snap,
                    "defer_reasons": _defer,
                }
                self._last_trigger_detail = dict(_policy_detail)
                if _policy_mode == "shadow" and shadow_source:
                    # 【2026-12-14】shadow 一周收集判定分布：只追加观测日志，不改任何行为。
                    # 仅在「会话新增消息后的检查」记录（维护线程的重复检查不放大权重）。
                    try:
                        from agent.context import policy_shadow as _pshadow
                        _pshadow.record_decision(
                            _decision, session_id=str(session_id or ""), mode=_policy_mode,
                            usage_tokens=_usage, policy=_policy,
                            counted_tokens=int(counted or 0), tool_tokens=int(tool_tokens or 0),
                            source=shadow_source)
                    except Exception:  # noqa: BLE001 观测失败绝不影响判定
                        pass
                if _policy_mode == "on":
                    _action = str(_decision.get("action") or "")
                    if _action in ("l1_light", "l2_heavy"):
                        logger.info("[MemoryManager] 策略触发（%s）：usage=%d %s",
                                    _action, _usage, _decision.get("reasons"))
                        return True
                    if _action == "defer":
                        logger.info("[MemoryManager] 推迟压缩（defer）：usage=%d %s",
                                    _usage, _decision.get("reasons"))
                        return False
                    if _action == "l3_rollover":
                        if _rollover_on:
                            # 交接编排（plugins/chat.py 收尾）会读取本 detail 执行换会话；压缩器不抢先压。
                            logger.info("[MemoryManager] 策略判定换会话（l3_rollover）：usage=%d %s"
                                        "（压缩器不动作，交收尾交接）",
                                        _usage, _decision.get("reasons"))
                            return False
                        # 换会话开关关：不让 L3 的“不压缩”挡住旧兜底，继续走下面旧阈值。
        except Exception:  # noqa: BLE001 策略失败回落旧行为
            _policy_mode = "off"
            _policy_detail = None

        # 地板：压过之后正文没再长到 floor * growth 就先不压（否则每来一条消息压一次）
        floor = self._floor_for(session_id)
        if floor and counted < int(floor * getattr(self, "_recompress_growth_ratio", 1.10)):
            return False
        if tool_tokens:
            # 只在与"确实有工具结果"时才多说一句：让"为什么没压缩"可复核
            logger.info(
                "[MemoryManager] 压缩口径：正文 %d tok（工具结果 %d tok 单独计量，不计入触发）",
                counted, tool_tokens)
        if self._summarizer.should_compress(counted, self._token_limit,
                                            self._compress_threshold):
            self._last_trigger_detail = {"source": "memory_window",
                                         "counted_tokens": int(counted),
                                         "tool_tokens": int(tool_tokens)}
            return True
        if tool_tokens >= self._token_limit:
            self._last_trigger_detail = {"source": "tool_results",
                                         "tool_tokens": int(tool_tokens)}
            return True
        # 【E0-2④ · 2026-11-26】实测口径（token-meter）：记忆池正文只是**代理指标**，
        #   真正装进请求的还有系统提示/工具 schema/摘要/检索。实测到"快满"时同样该压，
        #   判据与水位全在 memory.token_meter（同一入口，界面读数也调它）。
        metered = self._meter_trigger(session_id)
        if metered:
            self._last_trigger_detail = dict(metered)
            logger.info("[MemoryManager] 压缩触发（实测口径）：实测 %d tok / 窗口 %d（%.1f%%），"
                        "上次压缩水位 %d tok",
                        metered.get("prompt_tokens", 0), metered.get("limit_tokens", 0),
                        float(metered.get("percentage") or 0.0),
                        metered.get("watermark_tokens", 0))
            return True
        if _policy_mode == "off" or _policy_detail is None:
            self._last_trigger_detail = {}
        return False

    def _meter_trigger(self, session_id: str = "") -> dict | None:
        """实测口径（token-meter）判一次触发；无样本/未到阈值/水位没长够 ⇒ None

        【为什么单独一个方法】口径只有一份（memory.token_meter.should_compress），
        这里只负责把本实例的三个参数（窗口/阈值/水位倍数）传下去，不再自己算一遍。
        """
        try:
            return token_meter.should_compress(
                session_id,
                limit_tokens=int(getattr(self, "_token_limit", 0) or 0),
                threshold=float(getattr(self, "_compress_threshold", 0.8) or 0.8),
                growth_ratio=float(getattr(self, "_recompress_growth_ratio", 1.10) or 1.10),
            )
        except Exception as e:  # noqa: BLE001 读数异常 ⇒ 退回旧口径（绝不因读数炸主链路）
            logger.debug("[MemoryManager] 实测口径判定失败（回落记忆窗口）: %s", e)
            return None

    def last_compression_trigger(self) -> dict:
        """最近一次触发压缩的判据明细（无触发时返回空字典，**不伪造** source）"""
        detail = getattr(self, "_last_trigger_detail", None)
        return dict(detail) if isinstance(detail, dict) else {}

    def add_message(self, role: str, content: str, session_id: str = "") -> str:
        """添加新消息

        保存消息、记录日志、检查是否需要压缩。

        Args:
            role: 消息角色（user/assistant/system）
            content: 消息内容
            session_id: 消息属于哪个会话。压缩触发按它分口径（与界面读数同源）；
                不传 = 未分会话（旧口径：全库最近 200 条）。落盘时**只在非空时**写该键，
                保持历史行格式不变。

        Returns:
            消息的时间戳 ID
        """
        message = {
            "role": role,
            "content": content,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        if session_id:
            message["session_id"] = str(session_id)
        msg_id = self._storage.save_message(message)
        # [审计改进] 追加到内存滑动窗口（提供即时语境，避免重复读文件）
        self._message_window.append(message)

        # 记录黑匣子
        self._black_box.log("message_added", {
            "role": role,
            "tokens": self._token_counter.count(content)
        })

        # 检查 Token 占用（**本会话**最近 COMPRESS_TRIGGER_WINDOW 条；窗口空则回退文件）
        if role == "user":
            self._note_user_turn(session_id)
        self._maybe_request_compress(session_id)

        return msg_id

    def _maybe_request_compress(self, session_id: str = "") -> bool:
        """按**会话口径**判定一次压缩，需要就点亮标记并通知后台压缩器。

        【为什么收成一个方法】触发点有两处（add_message / score_and_save_message），
        口径若各写一份，就会出现"一处按会话、一处按全库"的分裂（本轮修的就是这类分裂）。
        """
        recent = self._recent_messages(session_id, COMPRESS_TRIGGER_WINDOW)
        # 【2026-10-02】触发口径走 _should_compress_now：工具结果单独计量（见其 docstring）
        if not self._should_compress_now(recent, session_id, shadow_source="message"):
            return False
        self._need_compress = True
        # 后台压缩器执行时按这个会话取输入切片（同一时刻只跟最近一次触发，够用且不引入锁）
        self._pending_session = str(session_id or "")
        self._async_compressor.request()
        return True


    # ── 压缩 / 换会话多信号（Owner QuickNote #145，2026-12-26）────────────────
    @staticmethod
    def _blank_signal_state() -> dict:
        return {
            "turns": 0, "tool_calls": 0, "fail_streak": 0,
            "tool_failures": {}, "error_counts": {},
            "pollution": False, "retrieval_left": 0,
            "debug_left": 0, "debug_done": False,
            "task_boundary": False, "last_error": "",
        }

    def _note_user_turn(self, session_id: str = "") -> None:
        """本会话新增一条 user 消息 ⇒ 自上次处置以来的轮次 +1（多信号之一）。"""
        sid = str(session_id or "")
        if not sid:
            return
        try:
            with self._signals_lock:
                cur = self._turn_signals.get(sid)
                if not isinstance(cur, dict):
                    cur = self._blank_signal_state()
                    self._turn_signals[sid] = cur
                cur["turns"] = int(cur.get("turns") or 0) + 1
                # 任务边界是一次性信号：新一轮 user 消息开始即清掉上一轮留下的标记。
                # 与 note_turn_signals 的清理一致；也保证非工作台 /api/chat 路径不会把
                # 旧边界留到后续轮次，等窗口变大后才误触发换会话。
                cur["task_boundary"] = False
        except Exception:  # noqa: BLE001 信号失败不影响主链路
            pass

    def note_turn_signals(self, session_id: str = "", *, steps=None) -> dict:
        """记录工作台一轮的工具/检索多信号（plugins/chat.py 收尾调用，best-effort）。

        提取口径见 agent/context/turn_signals.py：工具调用数、失败（顺序/工具/错误码）、检索命中。
        返回当前信号快照（只读副本）；失败返回空字典、绝不抛。
        """
        sid = str(session_id or "")
        if not sid:
            return {}
        try:
            from agent.context import turn_signals as _ts
            sig = _ts.summarize_turn(steps or [])
        except Exception:  # noqa: BLE001 提取失败按无信号处理
            sig = {}
        try:
            with self._signals_lock:
                cur = self._turn_signals.get(sid)
                if not isinstance(cur, dict):
                    cur = self._blank_signal_state()
                    self._turn_signals[sid] = cur
                # 新一轮开始：先消耗上一轮设置的 defer 轮数（最多 2 轮）
                if int(cur.get("retrieval_left") or 0) > 0:
                    cur["retrieval_left"] = int(cur["retrieval_left"]) - 1
                if int(cur.get("debug_left") or 0) > 0:
                    cur["debug_left"] = int(cur["debug_left"]) - 1
                # 任务边界是一次性的：新的一轮开始即清掉上一轮留下的标记（同一轮的 user/assistant
                # 两次 add_message 都会看到它；交接失败也不长期粘住压缩）。
                cur["task_boundary"] = False
                cur["tool_calls"] = int(cur.get("tool_calls") or 0) + int(sig.get("tool_calls") or 0)
                for ev in (sig.get("outcomes") or []):
                    tool = str(ev.get("tool") or "tool")
                    if ev.get("failed"):
                        code = str(ev.get("error_code") or "error")
                        cur["fail_streak"] = int(cur.get("fail_streak") or 0) + 1
                        tf = cur.get("tool_failures")
                        if not isinstance(tf, dict):
                            tf = {}
                            cur["tool_failures"] = tf
                        tf[tool] = int(tf.get(tool) or 0) + 1
                        ec = cur.get("error_counts")
                        if not isinstance(ec, dict):
                            ec = {}
                            cur["error_counts"] = ec
                        ec[code] = int(ec.get(code) or 0) + 1
                        if int(cur["fail_streak"]) >= 3 or int(tf[tool]) >= 3:
                            cur["pollution"] = True
                        if int(ec[code]) >= 3 and not cur.get("debug_done"):
                            # 连续调试同一报错：推迟压缩（最多 2 轮；不豁免 L3/hard）
                            cur["debug_left"] = 2
                            cur["debug_done"] = True
                        cur["last_error"] = code
                    else:
                        cur["fail_streak"] = 0
                if sig.get("retrieval"):
                    # 刚拿到关键检索结果：未来 2 轮推迟压缩
                    cur["retrieval_left"] = 2
                return {k: (dict(v) if isinstance(v, dict) else v) for k, v in cur.items()}
        except Exception:  # noqa: BLE001
            return {}

    def _reset_turn_signals(self, session_id: str = "") -> None:
        """一次成功处置（压缩）后清零信号；任务边界观察记录保留（防重复触发）。"""
        sid = str(session_id or "")
        if not sid:
            return
        with self._signals_lock:
            self._turn_signals.pop(sid, None)
            self._rollover_due.pop(sid, None)

    def _update_task_boundary(self, session_id: str = "") -> bool:
        """观察 goal / plan 状态，检测任务完成/切换/批准边界（首次观察不触发）。"""
        sid = str(session_id or "")
        if not sid:
            return False
        goal_id = ""
        goal_state = ""
        plan_status = ""
        try:
            from agent.context import goal as _goal
            gs = _goal.get_state(sid)
            goal_id = str(gs.get("goal_id") or "")
            goal_state = str(gs.get("state") or "")
        except Exception:  # noqa: BLE001 目标状态不可用不影响
            pass
        try:
            from agent.context import plan_mode as _pm
            ps = _pm.get_state(sid)
            plan_status = str(ps.get("status") or "")
        except Exception:  # noqa: BLE001
            pass
        with self._signals_lock:
            prev = self._boundary_seen.get(sid)
            boundary = False
            if isinstance(prev, dict):
                prev_goal = str(prev.get("goal_id") or "")
                prev_state = str(prev.get("goal_state") or "")
                prev_plan = str(prev.get("plan_status") or "")
                if goal_id and prev_goal and goal_id != prev_goal:
                    boundary = True
                if goal_state == "completed" and prev_state != "completed":
                    boundary = True
                if plan_status == "approved" and prev_plan != "approved":
                    boundary = True
            self._boundary_seen[sid] = {
                "goal_id": goal_id, "goal_state": goal_state, "plan_status": plan_status,
            }
            if boundary:
                cur = self._turn_signals.get(sid)
                if not isinstance(cur, dict):
                    cur = self._blank_signal_state()
                    self._turn_signals[sid] = cur
                cur["task_boundary"] = True
            return boundary


    def find_message(self, msg_id: str) -> dict | None:
        """按 id 查一条长期记忆（先内存窗口，再落盘文件）；找不到返回 None。"""
        target = str(msg_id or "").strip()
        if not target:
            return None
        for message in self._message_window:
            if str(message.get("timestamp") or "") == target:
                return dict(message)
        return self._storage.find_message(target)

    def delete_message(self, msg_id: str) -> bool:
        """按 id 物理删除一条长期记忆（**不可恢复**；调用方负责 dry-run/confirm）。

        【为什么必须同时清窗口】窗口是"最近 200 条"的内存副本，供 `get_context`
        零 IO 取用。只删文件不清窗口，会让**已删除的内容继续出现在上下文里**——
        这是"删了但没删干净"的典型形态，比不删更危险（用户以为没了）。
        """
        target = str(msg_id or "").strip()
        if not target:
            return False
        deleted = self._storage.delete_message(target)
        if not deleted:
            return False
        # 重建 deque 以保持 maxlen（deque 不支持有条件删除）
        self._message_window = collections.deque(
            (m for m in self._message_window
             if str(m.get("timestamp") or "") != target),
            maxlen=self._message_window.maxlen,
        )
        try:
            self._black_box.log("message_deleted", {"msg_id": target})
        except Exception as exc:  # noqa: BLE001 黑匣子失败不掩盖删除结果
            logger.warning("[MemoryManager] 删除记忆后写黑匣子失败: %s", exc)
        return True

    def score_and_save_message(self, role: str, content: str, session_id: str = "") -> str:
        """评分并保存消息

        根据消息内容进行重要性评分（1-10），附带评分一起保存。
        高重要性消息会在后续的记忆压缩和检索中优先保留。

        Args:
            role: 消息角色（user/assistant）
            content: 消息内容
            session_id: 所属会话（压缩触发按它分口径；不传 = 未分会话）

        Returns:
            消息的时间戳 ID
        """
        # 计算重要性分数
        score = self._score_content(role, content)

        message = {
            "role": role,
            "content": content,
            "importance_score": score,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        if session_id:
            message["session_id"] = str(session_id)
        msg_id = self._storage.save_message(message)
        # [审计改进] 追加到内存滑动窗口（提供即时语境，避免重复读文件）
        self._message_window.append(message)

        # 记录评分到黑匣子
        self._black_box.log("message_scored", {
            "role": role,
            "score": score,
            "tokens": self._token_counter.count(content)
        })

        # 压缩检查（**每次必查**）
        # 【2026-10-03 审计 P2-4】原先这段被 score>=7 包着，只有"高重要性"消息才查；
        #   而主链路另一处无条件的 add_message 被去掉之后（同一轮写两遍的缺陷修复），
        #   若不提到外面就会出现"低重要性消息堆到超阈值也不触发压缩"的新洞。
        #   故这里恢复"每次必查"，与 add_message 的既有语义一致。
        # 【2026-10-02】工具结果单独计量；【2026-11-08】触发池按会话（口径只有一份）
        if role == "user":
            self._note_user_turn(session_id)
        self._maybe_request_compress(session_id)

        return msg_id

    def _score_content(self, role: str, content: str) -> int:
        """对消息内容进行重要性评分（1-10）

        启发式评分策略：
        - 长度因子：更长消息更可能重要
        - 内容因子：问题、代码、指令等关键模式
        - 角色因子：用户消息权重略高于助手的常规回复
        """
        if not content or not content.strip():
            return 1

        score = 5  # 基准分

        # 长度因子（最长 2000 字符以上得满分）
        length = len(content)
        if length > 2000:
            score += 2
        elif length > 500:
            score += 1
        elif length < 20:
            score -= 1

        # 用户消息——检测问题、请求、指令
        if role == "user":
            # 包含问号（中文/英文）
            if any(q in content for q in ["？", "?", "吗", "么", "呢", "吧"]):
                score += 1
            # 包含指令性词汇
            if any(kw in content for kw in ["请", "帮", "写", "创建", "修改", "修复",
                                              "分析", "解释", "如何", "为什么", "怎么"]):
                score += 1
            # 包含代码或配置相关
            if any(kw in content for kw in ["代码", "函数", "class", "def ", "import",
                                              "配置", "错误", "报错", "异常", "bug"]):
                score += 1
            # 长/复杂用户消息
            if length > 300:
                score += 1

        # 助手消息——检测技术性回复
        elif role == "assistant":
            # 包含代码块
            if "```" in content:
                score += 1
            # 技术性内容
            if any(kw in content for kw in ["函数", "类", "接口", "方法", "配置",
                                              "方案", "步骤", "修复"]):
                score += 1
            # 较长回复通常更有信息量
            if length > 800:
                score += 1

        # 归一化到 1-10
        return max(1, min(10, score))

    def get_context(self, token_limit: int, session_id: Optional[str] = None) -> list[dict]:
        """获取压缩后的上下文

        如果标记了需要压缩，先尝试同步压缩（当没有后台线程时）。
        组装为 [system 摘要, recent_messages...] 格式。

        Args:
            token_limit: 上下文窗口 Token 上限
            session_id: 摘要按会话分家时读哪个会话的摘要。None = 当前会话（分家时）/
                全局（未分家时），与 load_summary 同一套解析。

        Returns:
            消息列表 [{"role": "...", "content": "..."}]，无内容时返回空列表

        【已知边界】这里的 recent_messages 仍取**全局**内存窗口（最近 20 条，跨会话）。
        本轮只收口「摘要」这一半；消息窗口的会话归属是另一条（见 data/handoff_next.json）。
        """
        # [P0 修复] 压缩需求只通知后台压缩器，绝不在请求线程内同步执行 LLM 压缩。
        # Why: 同步压缩含 2 次 LLM 外呼（compress + merge_summaries），会阻塞请求线程，
        #      放大高并发串行（见 并发串行瓶颈排查技术备忘录_20260815.md）；
        #      _need_compress 改为由后台 _execute_compression 成功后清除，避免压缩需求丢失。
        if self._need_compress:
            logger.warning("┌═══════════════════════════════════════════════")
            logger.warning("│ 🔄 [压缩需求] 已标记，交由后台压缩器处理（不阻塞请求线程）")
            logger.warning("│    └─ 后台线程状态: %s", "运行中 ✓" if self._async_compressor.is_running() else "未运行 ✗")
            self._async_compressor.request()
            if not self._async_compressor.is_running():
                logger.warning("│    └─ 后台压缩器未运行，尝试启动（幂等）")
                self._async_compressor.start_sync()
            logger.warning("│    └─ 压缩完成标记由后台 _execute_compression 负责清除")
            logger.warning("└═══════════════════════════════════════════════")

        # [审计改进] 加载摘要和最近消息：
        # 优先从内存滑动窗口读取（零文件 IO，提升代词指代等即时语境响应速度），
        # 窗口为空（如进程刚重启）时回退文件读取（保持既有持久化兜底）。
        logger.info("┌═══════════════════════════════════════════════")
        logger.info("│ 🪟 [上下文来源] 内存滑动窗口大小: %d 条 (maxlen=%d)",
                    len(self._message_window), self._message_window.maxlen)
        # [2026-08-15 并发修复] 摘要走内存缓存，不再每次同步读文件
        # [2026-11-09] 分家后按会话取（session_id=None ⇒ 当前会话），未分家恒全局
        summary = self._load_summary_cached(session_id)
        logger.info("│    └─ 摘要: %s", "已加载 ✓" if summary else "无摘要（首次对话）")
        # 【2026-11-09】消息窗口是否也按会话过滤（CP_CONTEXT_WINDOW_SCOPED，默认关）。
        #   关 = 旧行为：最近 20 条（跨会话）；开 = 只取本会话（与摘要分家同源）。
        _window_sid = self._session_key(session_id) if _context_window_scoped() else ""
        if _window_sid:
            recent = [m for m in list(self._message_window)
                      if str(m.get("session_id") or "") == _window_sid][-CONTEXT_WINDOW_MESSAGES:]
            logger.info("│    ├─ [按会话过滤] 会话 %s：内存窗口命中 %d 条", _window_sid, len(recent))
            if not recent:
                loaded = self._storage.load_recent_messages(limit=CONTEXT_WINDOW_FETCH)
                recent = [m for m in loaded
                          if str(m.get("session_id") or "") == _window_sid][-CONTEXT_WINDOW_MESSAGES:]
                logger.info("│    │    └─ [文件回退] 从 messages.jsonl 按会话筛出 %d 条", len(recent))
        else:
            recent = list(self._message_window)[-CONTEXT_WINDOW_MESSAGES:]
            if recent:
                logger.info("│    ├─ [窗口命中] 从内存滑动窗口取最近 %d 条（零文件 IO）", len(recent))
                logger.info("│    │    └─ 最新一条: role=%s content=%s…",
                            recent[-1].get("role"), str(recent[-1].get("content"))[:60])
            else:
                logger.info("│    ├─ [窗口为空] 进程重启或首次调用，回退文件读取…")
                recent = self._storage.load_recent_messages(limit=CONTEXT_WINDOW_MESSAGES)
                if recent:
                    logger.info("│    │    └─ [文件回退] 从 messages.jsonl 恢复 %d 条", len(recent))
                else:
                    logger.info("│    │    └─ [文件回退] 文件亦无历史消息")
        logger.info("└═══════════════════════════════════════════════")

        # 有摘要没消息（会话刚分家/刚压完）也要把摘要带出去 —— 不能因为 recent 空就整体返回空
        if not recent and not summary:
            return []

        context = []
        if summary:
            summary_text, _ = summary
            context.append({
                "role": "system",
                "content": f"以下是之前的对话摘要：\n{summary_text}"
            })

        context.extend(recent)

        # 如果仍然超限，丢弃最旧消息（单次 token 统计 + 单次裁剪）
        # [2026-08-15 并发修复] 原 while 循环每轮重算全量 token（O(n²)）——
        # 共享会话窗口（maxlen=200）在 12 并发下放大为 CPU 串行热点；
        # 现改为先统计一次总量，逐条弹出时按"消息 token + 4 格式开销"精确扣减。
        has_summary = summary is not None
        total = self._token_counter.count_messages(context)
        drop_idx = 1 if has_summary else 0
        while len(context) > 1 and total > token_limit:
            dropped = context.pop(drop_idx)
            total -= self._token_counter.count(dropped.get("content", "")) + 4

        return context

    # ── 摘要的会话归属（2026-11-09 · 按会话分家）────────────────────────────

    def _session_key(self, session_id: Optional[str] = None) -> str:
        """把调用方给的 session_id 解析成**会话键**（与任何开关无关）。

        - 显式给了就用显式的（"" = 未分会话，调用方按全局处理）；
        - 没给（None）就用进程内「当前会话」（agent/current_session，由 SessionManager 发布）；
        - 连当前会话都没有 ⇒ ""（回退全局，绝不猜）。
        """
        if session_id is None:
            try:
                from agent import current_session as _current_session
                return str(_current_session.get_current() or "")
            except Exception:  # noqa: BLE001 指针不可用 ⇒ 回退全局
                return ""
        return str(session_id or "")

    def _summary_sid(self, session_id: Optional[str] = None) -> str:
        """摘要落盘用的会话键：摘要开关关 ⇒ 恒 ""（全局，逐字旧行为）；开 ⇒ 会话键。"""
        if not _session_summary_scoped():
            return ""
        return self._session_key(session_id)

    def session_summary_scoped(self) -> bool:
        """面板/端点判断用：摘要是否已按会话分家（热读 env，改完即生效）"""
        return _session_summary_scoped()

    def summary_history_key(self, session_id: Optional[str] = None) -> str:
        """该会话「摘要版本历史」的键（= 摘要文件名 token：会话 sha256 前 16 位 / "global"）。

        与摘要正文、版本号用**同一个**键（走 _summary_sid + Storage.summary_token），
        否则界面拿着会话 id 去查历史、存储按另一个 token 落盘，两边永远对不上。
        """
        return self._storage.summary_token(self._summary_sid(session_id))

    def summary_versions(self, session_id: Optional[str] = None,
                         limit: int = 10) -> list[dict]:
        """该会话留存的历史版本（新→旧）；读失败/没历史都回空表（界面如实说"没有"）。"""
        try:
            from agent.context import summary_history as _history
            return _history.versions(self._storage.data_dir,
                                     self.summary_history_key(session_id), limit=limit)
        except Exception:  # noqa: BLE001
            return []

    def summary_versions_count(self, session_id: Optional[str] = None) -> int:
        """该会话留存了几个版本（界面显示"留存 N/MAX"）。"""
        try:
            from agent.context import summary_history as _history
            return _history.count(self._storage.data_dir,
                                  self.summary_history_key(session_id))
        except Exception:  # noqa: BLE001
            return 0

    def summary_version_text(self, session_id: Optional[str], version: int) -> Optional[dict]:
        """读某个留存版本的完整摘要；没留存回 None（不拿当前摘要冒充历史）。"""
        try:
            from agent.context import summary_history as _history
            return _history.read(self._storage.data_dir,
                                 self.summary_history_key(session_id), version)
        except Exception:  # noqa: BLE001
            return None

    def summary_version_diff(self, session_id: Optional[str], from_version: Any,
                             to_version: Any) -> dict:
        """两个留存版本的行级差异（只读；纯本地计算，不调 LLM、不写盘）

        读不到历史/版本不存在 ⇒ available=false（界面如实写"该版本未留存"）。
        """
        try:
            from agent.context import summary_history as _history
            return _history.diff_versions(self._storage.data_dir,
                                          self.summary_history_key(session_id),
                                          from_version, to_version)
        except Exception:  # noqa: BLE001 对比是只读展示，失败不该把面板打成错误页
            return {"available": False, "missing": [], "lines": [],
                    "added": 0, "removed": 0, "truncated": False}

    def restore_summary_version(self, session_id: Optional[str], version: Any) -> dict:
        """把某个留存版本恢复成**当前摘要**（Owner 2026-11-30 的「完整版」之一）

        【为什么是显式动作】恢复会改"下一次压缩的底稿"，不是读，必须由人点。
        【为什么新增一版而不是原地改】摘要的唯一落盘点仍是 Storage.save_summary：
        恢复本身也是一次落盘 ⇒ 历史里多一条 source=restore（带 restored_from），
        这样"谁在什么时候把哪一版拿回来了"有据可查，也不破坏 append-only 的历史语义。
        【为什么不删消息】恢复只换摘要，不动 messages（压缩语义：只写摘要、不删消息）。
        """
        try:
            want = int(version)
        except (TypeError, ValueError):
            return {"ok": False, "code": "bad_version"}
        if want <= 0:
            return {"ok": False, "code": "bad_version"}
        rec = self.summary_version_text(session_id, want)
        text = (rec or {}).get("text")
        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "code": "version_not_found", "version": want}
        sid = self._summary_sid(session_id)
        current = self._load_summary_cached(session_id)
        next_version = int((current or (None, 0))[1] or 0) + 1
        try:
            self._storage.save_summary(text, next_version, session_id=sid,
                                       meta={"source": "restore",
                                             "restored_from": want,
                                             "trigger": "manual_restore"})
        except Exception as exc:  # noqa: BLE001 存储失败如实回错误码，不抛给界面
            logger.warning("[summary] 恢复版本失败（详见服务日志）：%s", type(exc).__name__)
            return {"ok": False, "code": "save_failed", "version": want}
        if isinstance(self._summary_cache, dict):
            self._summary_cache.pop(sid, None)
        return {"ok": True, "version": next_version, "restored_from": want,
                "chars": len(text),
                "summary_scope": ("session" if sid else "global")}

    def _load_summary_cached(self, session_id: Optional[str] = None) -> tuple[str, int] | None:
        """读取摘要（内存缓存优先，避免每个请求同步文件 IO）。

        Args:
            session_id: None = 当前会话（开关开时）/ 全局（开关关时）；"" = 显式全局。
        """
        key = self._summary_sid(session_id)
        if not isinstance(self._summary_cache, dict):
            # 防御：旧实例/测试可能把它设成 None（旧实现是单值缓存）⇒ 就地升级成字典
            self._summary_cache = {}
        if key in self._summary_cache:
            return self._summary_cache[key]
        try:
            data = self._storage.load_summary(key)
        except Exception:  # noqa: BLE001 读失败按"没有摘要"处理（与旧行为一致）
            data = None
        self._summary_cache[key] = data
        return data

    def compress(self, old_messages: list[dict]) -> str:
        """压缩历史对话（同步接口）

        Args:
            old_messages: 待压缩的消息列表

        Returns:
            摘要文本
        """
        return self._summarizer.compress(old_messages)

    def compress_now(self, session_id: Optional[str] = None) -> dict:
        """手动压缩（同步）：执行一次**真正的**压缩，并回报可核实的结果。

        【为什么需要它】工作台面板的「手动压缩」此前调用的是上面那个
        compress(old_messages) —— 它是**摘要器的薄封装**（返回 str），而调用点
        plugins/memory.py::api_context_compress 既没传参、又按 dict 取
        result.get("freed") ⇒ 必然 TypeError，接口恒 500
        （2026-10-14 实测：MemoryManager.compress() missing 1 required positional
        argument: 'old_messages'）。这里给出与面板契约一致的手动入口。

        【为什么不报 freed_tokens】本实现的压缩**不删除**已存消息：它把窗口内消息
        压成 / 并入摘要（_execute_compression 只 save_summary），消息仍留在
        messages.jsonl 与内存窗口里。因此"释放了多少 token"在当前结构下
        **不可核实** —— 报一个数字只会是编的（本仓纪律：取不到就如实说取不到）。
        故这里只回报「是否成功 + 摘要版本前后 + 参与压缩的消息数」。

        Returns:
            dict: {ok, summary_version, version_before, messages_compressed, scope}

        【2026-11-10 修「ok=true 但版本 0/0」】版本必须从**压缩实际写的那个键**读：
        旧实现用 load_summary()（按当前会话解析），而 _execute_compression() 按
        _pending_session 写 —— 本进程还没跑过对话轮次时 pending 为空 ⇒ 写全局、读会话，
        面板就会显示「成功但版本没变」。现在读写同键（_compression_session_key），
        并额外回报 scope（session/global）让人一眼看出这次压到了哪儿。
        """
        # 【2026-11-29】显式会话优先：面板"手动压缩"必须压**当前选中的那个会话**。
        #   此前只有 _pending_session（最近一次触发压缩的会话）可用 ⇒ 面板看着会话 A、
        #   实际压的是 B（甚至进程刚起时压到全局桶），事件也记到错的桶里。
        sid = (str(session_id or "") if session_id is not None
               else str(getattr(self, "_pending_session", "") or ""))
        key = self._compression_session_key(session_id)
        version_before = 0
        try:
            summary = self._storage.load_summary(key)
            version_before = int(summary[1]) if summary else 0
        except Exception:  # noqa: BLE001 旧版本读不到不阻断压缩
            version_before = 0
        try:
            # 【2026-11-29】与 _execute_compression 同一取数口径（按会话切最近 N 条）：
            #   原来读全局最近 N 条 ⇒ 面板报"并入 M 条"经常与真正被压的条数不符
            #   （会话分家后尤其明显：全局桶是空的，于是恒报 0 条）。
            messages = self._recent_messages(sid, COMPRESS_INPUT_WINDOW)
        except Exception:  # noqa: BLE001 消息读不到按 0 计
            messages = []
        # 不传参调用：`_execute_compression()` 自己按 `_pending_session` 解析（与上面 key 同一解析），
        # 且既有调用方/测试替身都按无参形态签名 —— 保持这个签名不动（口径 §6：接口同步三处）。
        # 【2026-11-29】标记触发来源：事件环里区分"手动点的"与"后台自动的"（同一执行点记录）。
        _prev_trigger = getattr(self, "_compress_trigger", "auto")
        self._compress_trigger = "manual"
        try:
            # 有显式会话才传参：保持"无参调用"这条旧形态（既有替身/单测按 `_execute_compression()`
            # 零参签名写，无条件传位置参数会 TypeError —— CI Shard 4 实测踩过）。
            ok = (self._execute_compression(session_id) if session_id is not None
                  else self._execute_compression())
        finally:
            self._compress_trigger = _prev_trigger
        version_after = version_before
        try:
            summary = self._storage.load_summary(key)
            version_after = int(summary[1]) if summary else version_before
        except Exception:  # noqa: BLE001
            version_after = version_before
        return {
            "ok": bool(ok),
            "summary_version": int(version_after),
            "version_before": int(version_before),
            "messages_compressed": len(messages),
            # 这次压到了哪儿（session/global）：键为空 = 未分会话（全局摘要）
            "scope": "session" if key else "global",
            # 【2026-11-09】这次压缩用的是哪条路径（可核实，不是猜）：
            #   used_prefix=True ⇒ 压缩请求复用了本轮对话前缀（命中价）；False ⇒ 独立前缀（全价）。
            "used_prefix": bool(getattr(self, "_last_compress_used_prefix", False)),
            "prefix_messages": int(getattr(self, "_last_compress_prefix_messages", 0) or 0),
        }

    def save_log(self, event_type: str, data: dict):
        """记录黑匣子事件（快捷入口）"""
        self._black_box.log(event_type, data)

    def load_summary(self, session_id: Optional[str] = None) -> tuple[str, int] | None:
        """加载摘要（session_id=None ⇒ 当前会话（分家时）/ 全局（未分家时））。

        【为什么这里**绕过**缓存】旧实现就是直读存储（外部写完立刻能读到）；get_context
        才走缓存。分家后保持同一分工，避免"刚写完又被旧缓存盖住"。
        """
        key = self._summary_sid(session_id)
        try:
            data = self._storage.load_summary(key)
        except Exception:  # noqa: BLE001 读失败按"没有摘要"（与旧行为一致）
            data = None
        self._summary_cache[key] = data
        return data

    def compress_rounds_for(self, session_id: Optional[str] = None) -> int:
        """该会话的摘要版本号（未分家时就是全局版本，口径与旧行为一致）"""
        try:
            summary = self._load_summary_cached(session_id)
            return summary[1] if summary else 0
        except Exception:  # noqa: BLE001 读不到按 0（面板显示用，不阻断）
            return 0

    @property
    def compress_rounds(self) -> int:
        """已压缩次数（从摘要版本号获取；分家后是**当前会话**的版本）"""
        return self.compress_rounds_for(None)

    def reset_runtime_cache(self) -> None:
        """清空**进程内**缓存（消息窗口 + 摘要缓存），**不动落盘消息 / 摘要**。

        【为什么需要它】configure_llm 收尾过去调 clear_memory() —— 那会清空
        data/messages.jsonl：每次重启 / 改模型配置都删一次持久化对话
        （2026-11-29 端到端实测：启动日志 [Storage.clear_messages] 清空文件: data\messages.jsonl）。
        切模型只需要丢掉"按旧模型组装过的内存态"，落盘消息必须保留。
        窗口清空后 _recent_messages 会在下次需要时从落盘回填（已有逻辑）。
        """
        try:
            self._message_window.clear()
        except Exception as exc:  # noqa: BLE001 缓存清理失败不影响切换模型
            logger.debug("[MemoryManager] 消息窗口清理失败: %s", exc)
        self._summary_cache = {}

    def clear_memory(self):
        """清空记忆（保留摘要和黑匣子日志）"""
        self._storage.clear_messages()
        self._message_window.clear()  # [审计改进] 同步清空内存滑动窗口
        self._need_compress = False
        self._black_box.log("memory_cleared", {})
        logger.info("记忆已清空")

    def clear_summary(self, session_id: Optional[str] = None):
        """清空摘要并重置版本号（session_id=None ⇒ 当前会话（分家时）/ 全局（未分家时））"""
        key = self._summary_sid(session_id)
        self._storage.clear_summary(key)
        # [2026-08-15 并发修复] 写入侧同步失效摘要缓存
        self._summary_cache.pop(key, None)
        self._black_box.log("summary_cleared", {"scope": key or "global"})
        logger.info("长期摘要已清空（%s）", ("会话 " + key) if key else "全局")

    def query_logs(self, **filters) -> list[dict]:
        """查询黑匣子日志（快捷入口）"""
        return self._black_box.query(**filters)

    def __del__(self):
        """析构时停止后台任务"""
        if hasattr(self, '_async_compressor'):
            self._async_compressor.stop_sync()
