"""Subagent 容器 — 分身独立容器定义

每个 SubagentContainer 持有：
- 选配的 LLM（模型 ID）
- 选配的记忆提供商
- 选配的工具集
- 独立的上下文窗口
- 执行结果追踪

【v7.2 升级（S4-04）】新增 ``run_delegation()``：把容器接入**真实委派执行器**
（八要素契约 / CLI 通道 / 回收三件套 / 临时凭据 / 工具裁剪）。
既有 ``execute()`` 的签名与行为**保持不变**（占位骨架仍是骨架，升级走新增路径）。
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable, Optional

from agent.subagent.sandbox import Sandbox, PermissionDenied

if TYPE_CHECKING:  # 仅类型检查期导入：容器模块不因此耦合安全/可观测域
    from agent.subagent.delegation import DelegationContext
    from agent.subagent.executor import ExecutionOutcome

logger = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════════
#  配置定义
# ════════════════════════════════════════════════════════════════════


@dataclass
class SubagentConfig:
    """分身选配配置

    每个分身独立选配 LLM、记忆、工具集和权限。

    Attributes:
        name: 分身名称（唯一标识）
        model_id: 选配的 LLM 模型 ID（如 'gpt-4', 'claude-3-opus'）
        memory_provider: 记忆提供商名称（来自 MemoryRouter，如 'holographic', 'mem0'）
        tool_sources: 选配的工具源列表（如 ['builtin', 'mcp:filesystem']）
        context_window: 独立上下文窗口大小
        permissions: 权限声明列表
            - 'read': 读取文件/信息
            - 'write': 写入/修改
            - 'execute': 执行命令
            - 'network': 网络访问
            - 'system': 系统级操作
        tags: 标签（用于任务匹配）
        ttl_seconds: 存活时间（秒），超时自动销毁；0 表示永久
        llm_temperature: 生成温度（0.0–2.0）；``None`` = **不干预**（用执行器默认），
            不是 0.0 —— "没表态"与"要最确定性"是两回事。
            生效路径见 `agent/subagent/llm_factory.py`（同一 provider 内的生成参数，
            不改 provider / 密钥 / base_url）。
        role_template: 受控角色模板 id（`agent/subagent/role_templates.py::ROLE_TEMPLATES`
            的键）。**空 = 未装角色**（执行器 system prompt 与改动前逐字相同）；
            非空但不在词表里 ⇒ 创建/委派端点 400（不回退默认模板）。
        role_mode: 角色分级开关（默认 `"template"`）。`"template"` = 只用词表正文；
            `"template+text"` = 自由文本只进 ②约束；`"full-system"` = 自由文本进
            system prompt（**打破 §5.7 机制 1/2**，必须显式开启 + 审计 + UI 红档徽章）。
            词表与语义见 `agent/subagent/role_templates.py`。
        role_text: 角色自由文本（仅 `template+text` / `full-system` 档生效）。
            默认档下给非空值会被端点**拒绝**（不静默忽略 —— 那会让使用者以为它生效了）。
        memory_mode: 记忆档位（默认 `"none"` = 逐字旧行为）。
            `"none"` 不分身记忆；`"brokered"` 母体代管——按 `memory_scope` 取一段
            **只读、限定域**的记忆进委派契约 ②约束，记忆 id/tenancy 只进 metadata，
            分身侧仍无任何记忆工具；`"scoped"` 分身自带私人记忆域（**显式开启的受控档**：
            必须 memory_scope 含 tenant_id/workspace_id/subject_id 三要素且
            memory_provider 非空，缺任一 ⇒ 端点 400；配额/熔断见 memory_quota）。
            词表与校验见 `agent/subagent/memory_broker.py`。
        memory_scope: 记忆域（键：tenant_id / workspace_id / subject_id /
            workspace_root / memory_types / limit）。brokered/scoped 使用；默认档给
            非空值会被端点**拒绝**；scoped 要求前三个键齐全。
        memory_topics: 可装载的主题类（闭集见 agent/topics.py）。空 = 未声明 ⇒ 只读
            general；与 memory_mode 无关（none 档也能声明）。读侧统一由
            agent/memory/topic_policy.py 解析（声明 > 主线档案 > general）。
        memory_quota: scoped 档的配额（键：max_entries / max_bytes /
            consecutive_reject_limit）。缺省用 memory_quota.py 的默认值；非 scoped 给值
            会被端点**拒绝**（不静默忽略）。
        autonomy_level: 自主权档位（L1–L5）；**空 = 不接入**（逐字旧行为，走母体默认）。
            非空值在创建/热更新端点严格校验（非法 → 400）。生效时执行器包
            AutonomyContext 并在工具闸门里拒绝档位外的声称调用。见
            agent/subagent/autonomy_gate.py 与 agent/autonomy.py。
        line_id: 模板/创建期钉住的主线 id（默认 ``""`` = 未点名 ⇒ 逐字旧行为）。
            非空 ⇒ 本次委派授出的工具集 = 原本要授的集合 ∩ 该主线装配集（**只减不增**，
            见 ``agent/subagent/assembly.py::narrow_tools_for_line``）；主线不可用 ⇒
            本次委派失败（``E_SUBAGENT_LINE_UNAVAILABLE``），绝不回退成全授。
    """
    name: str
    model_id: str
    memory_provider: str = "holographic"
    tool_sources: list[str] = field(default_factory=list)
    context_window: int = 4096
    permissions: list[str] = field(default_factory=lambda: ["read"])
    tags: list[str] = field(default_factory=list)
    ttl_seconds: int = 0  # 0 = 永久存活
    llm_temperature: Optional[float] = None
    role_template: str = ""
    role_text: str = ""
    role_mode: str = "template"
    # P3 记忆档：默认 none/None ⇒ 行为逐字不变
    memory_mode: str = "none"
    memory_scope: Optional[dict] = None
    # P3 scoped 档配额（仅 scoped 生效；默认 None ⇒ 用默认配额）
    memory_quota: Optional[dict] = None
    #: 可装载的主题类（agent/topics.py 闭集）。**与 memory_mode 无关**：
    #: 默认空 = 未声明 ⇒ 只读 general（fail-closed）；声明了 non-general 就要按它过滤三库检索。
    #: 【为什么不做进 memory_scope】那是"私人域"（tenant/workspace/subject）且 none 档拒收非空域，
    #: 而"装载哪些知识"与"记忆归谁"是两件事 —— 挂一起会让未开记忆的分身无法声明类。
    memory_topics: list = field(default_factory=list)
    # P5 执行后端（声明式选路）：""=auto（CP_SUBAGENT_CONTAINER_ENABLED 开则 container，
    # 否则 inproc）；"inproc"/"container" 显式覆盖。见 _resolve_execution_channel。
    execution_backend: str = ""
    # 自主权档位（L1–L5）；""=不接入（逐字旧行为）。接线见 autonomy_gate.py。
    autonomy_level: str = ""
    # 引用式密钥（bundle 的 secrets.refs；**只存引用不存值**）：导入后由到达端在每次
    # 委派时按本地环境解析成 TTL 凭据（credentials.refs_to_specs）。空=不接入（逐字旧行为）。
    secret_refs: tuple = ()
    # 跨 provider 覆盖（可选）：{provider, base_url, model, api_key_ref}。**opt-in + host 白名单**
    # （CP_SUBAGENT_LLM_ALLOW）；未配置白名单一律拒绝并回退母体实例（见 llm_factory）。
    llm_override: Optional[dict] = None
    # 模板/创建期钉住的主线 id（默认 "" = 未点名 ⇒ 逐字旧行为）。非空时委派授出的工具集
    # 按该主线**收窄**（只减不增，见 assembly.narrow_tools_for_line）；未知线在创建端点 400。
    # 【为什么不直接换成装配集】那会给 dev/engineering 的分身开 shell/写/git ——
    # 而分身侧没有审批闸门（needs_approval 只是标注），等于按一个"模板"按钮放大执行权。
    line_id: str = ""


# ════════════════════════════════════════════════════════════════════
#  执行结果
# ════════════════════════════════════════════════════════════════════


@dataclass
class ExecutionResult:
    """分身执行结果

    Attributes:
        output: 执行输出文本
        trace_id: 执行追踪 ID
        memory_delta: 执行过程中产生的记忆变更（key → data 映射）
        tool_calls: 执行的工具调用记录
        error: 错误信息（如有）
        duration_ms: 执行耗时（毫秒）
        timestamp: 执行完成时间
    """
    output: str = ""
    trace_id: str = ""
    memory_delta: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[dict] = field(default_factory=list)
    error: Optional[str] = None
    duration_ms: float = 0.0
    timestamp: str = ""


# ════════════════════════════════════════════════════════════════════
#  分身容器
# ════════════════════════════════════════════════════════════════════


class SubagentContainer:
    """分身容器

    每个实例代表一个独立的分身，包含：
    - 独立的上下文（消息历史）
    - 选配的组件（LLM、记忆、工具）
    - 生命周期状态
    - 执行隔离沙箱
    """

    def __init__(self, config: SubagentConfig):
        """
        Args:
            config: 分身配置
        """
        self.config = config
        self.id: str = f"sa-{uuid.uuid4().hex[:12]}"
        self.created_at: float = time.time()
        self.updated_at: float = self.created_at
        self._is_destroyed: bool = False

        # 独立上下文（消息历史）
        self.context: list[dict] = []

        # 沙箱（基于配置的权限声明）
        self._sandbox = Sandbox(allowed_permissions=set(config.permissions))

        # 运行时内存增量（执行产生的记忆变更）
        self._memory_delta: dict[str, Any] = {}
        # scoped 私人记忆域（每容器一份；配额/熔断跨委派持续生效）
        self._scoped_memory_domain: Any = None

        logger.info("[Subagent] 创建分身: %s (id=%s, model=%s, memory=%s, memory_mode=%s, permissions=%s)",
                    config.name, self.id, config.model_id, config.memory_provider,
                    getattr(config, "memory_mode", "none"), config.permissions)

    # ── 属性 ──

    @property
    def is_expired(self) -> bool:
        """是否已超时

        Returns:
            True 表示已超过 ttl_seconds 存活时间
        """
        if self.config.ttl_seconds <= 0:
            return False
        return (time.time() - self.created_at) > self.config.ttl_seconds

    @property
    def age_seconds(self) -> float:
        """分身已存活时间（秒）"""
        return time.time() - self.created_at

    @property
    def is_destroyed(self) -> bool:
        """是否已销毁"""
        return self._is_destroyed

    # ── 核心执行 ──

    def execute(self, task: str) -> ExecutionResult:
        """在隔离环境中执行任务

        执行流程：
        1. 检查分身是否已销毁
        2. 记录任务到上下文
        3. 权限检查（通过沙箱）
        4. 执行任务（选配组件由外部注入）
        5. 记录执行结果

        Args:
            task: 要执行的任务描述

        Returns:
            ExecutionResult: 执行结果
        """
        start_time = time.time()
        trace_id = uuid.uuid4().hex[:16]

        if self._is_destroyed:
            return ExecutionResult(
                error="分身已销毁，无法执行任务",
                trace_id=trace_id,
                duration_ms=0,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )

        logger.info("[Subagent:%s] 执行任务: trace=%s, task=%.80s", self.id, trace_id, task)

        # 记录任务到上下文
        self.context.append({
            "role": "user",
            "content": task,
            "trace_id": trace_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        try:
            # 沙箱权限检查骨架
            # TODO(P5): 实现完整的隔离执行引擎
            self._sandbox.check_execute(task)

            # 占位：实际 LLM 调用由外部机制注入
            # 目前返回占位结果，供集成测试验证
            output = (
                f"[Subagent:{self.config.name}] 收到任务: {task[:100]}...\n"
                f"  模型: {self.config.model_id}\n"
                f"  记忆: {self.config.memory_provider}\n"
                f"  Trace: {trace_id}\n"
                f"  (骨架实现，实际执行由 Orchestrator 注入)"
            )

            result = ExecutionResult(
                output=output,
                trace_id=trace_id,
                memory_delta=dict(self._memory_delta),
                duration_ms=(time.time() - start_time) * 1000,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )

            self.context.append({
                "role": "assistant",
                "content": result.output,
                "trace_id": trace_id,
            })

            self.updated_at = time.time()
            return result

        except PermissionDenied as e:
            logger.warning("[Subagent:%s] 权限拒绝: %s", self.id, e)
            return ExecutionResult(
                error=str(e),
                trace_id=trace_id,
                duration_ms=(time.time() - start_time) * 1000,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )
        except Exception as e:
            logger.error("[Subagent:%s] 执行异常: %s", self.id, e)
            return ExecutionResult(
                error=f"执行异常: {e}",
                trace_id=trace_id,
                duration_ms=(time.time() - start_time) * 1000,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )

    # ════════════════════════════════════════════════════════════════════
    #  真实委派执行（v7.2 §3.9 / §3.10）
    # ════════════════════════════════════════════════════════════════════

    def _narrow_tools_by_line(self, tools: Any, authorized: Any) -> Any:
        """按 ``config.line_id`` 收窄本次委派的工具集（**只减不增**）

        未点名（``line_id`` 为空）⇒ 原样返回，逐字旧行为。
        主线不可用 ⇒ ``LineUnavailable`` 上抛（由 run_delegation 转成委派失败）。
        """
        line_id = str(getattr(self.config, "line_id", "") or "").strip()
        if not line_id:
            return tools, authorized, {}
        from agent.subagent.assembly import narrow_tools_for_line

        requested = tuple(str(t).strip() for t in (tools or ()) if str(t).strip())
        kept, dropped, note = narrow_tools_for_line(line_id, requested)
        logger.info("[Subagent] %s", note)
        kept_set = set(kept)
        narrowed_tools = tuple(t for t in (tools or ()) if str(t).strip() in kept_set)
        # 回显用：前端/接口必须看得见"钉了线到底少给了什么"，否则就是"填了看不出生效"
        view = {"line": line_id, "requested": list(requested),
                "kept": list(kept), "dropped": list(dropped), "note": note}
        if authorized is None:
            return narrowed_tools, None, view
        narrowed_auth = tuple(t for t in (authorized or ()) if str(t).strip() in kept_set)
        return narrowed_tools, narrowed_auth, view

    def run_delegation(
        self,
        ctx: "DelegationContext",
        *,
        executor: Any = None,
        llm: Any = None,
        tools: Iterable[str] = (),
        authorized_capabilities: Optional[Iterable[str]] = None,
        credentials: Iterable[dict[str, Any]] = (),
        parent_trace: Any = None,
        input_text: str = "",
        system_prompt: str = "",
        role_tier: str = "",
        source: str = "",
    ) -> "ExecutionOutcome":
        """经**真执行器**执行一次委派（八要素 → task_file → CLI 通道 → 回收三件套）

        与 ``execute()`` 的区别：``execute()`` 是既有占位骨架（保持原样，不调 LLM、
        不做委派协议）；本方法走 ``DelegationExecutor`` 的完整治理链路——八要素校验
        前置、工具裁剪、临时凭据 TTL 销毁、隔离环境、Trace（``actor=sub_agent``）、
        回收三件套与成本记账。

        Args:
            ctx: 委派上下文（八要素）。
            executor: 注入的执行器（缺省按 ``llm`` 构造内部 LLM 执行器）。
            llm: 内部执行器所用 LLM（``chat(messages, system_prompt=)``）。
            tools / authorized_capabilities / credentials / parent_trace / input_text:
                透传 ``DelegationExecutor.execute``。
            system_prompt / role_tier: 角色片段与档位（见
                ``agent/subagent/role_templates.py``）。空 ``system_prompt`` = 不加角色，
                system prompt 与改动前逐字相同；非默认 ``role_tier`` 由执行器写审计并
                回投 ``outcome.role_audit``。
            source: 委派入口标注（``ui`` / ``tool`` / ``fan_out`` / ``lifecycle``），
                仅用于**委派记录**（``agent/subagent/delegation_history.py``）里区分谁发起的；
                缺省空串 = 未标注，不改变任何执行语义。

        Returns:
            ``ExecutionOutcome``（已销毁则返回 ``ok=False`` 的结果，不抛异常）。
        """
        from agent.subagent.executor import DelegationExecutor, ExecutionOutcome

        if self._is_destroyed:
            destroyed = ExecutionOutcome(
                delegation_id=getattr(ctx, "delegation_id", ""), ok=False,
                error_code="E_SUBAGENT_DESTROYED", error="分身已销毁，无法执行委派",
                sub_reason="destroyed")
            # 被销毁的分身收到委派同样是"发生过一次委派"：记下来，
            # 否则 UI 上这次尝试会**完全消失**（用户点了、什么都没发生、也没有记录）
            self._record_delegation(ctx, destroyed, source)
            return destroyed

        # ── config→ctx 桥：把生效记忆档位与域标识写进 ctx.metadata ──
        # memory_mode='none'（默认）⇒ 完全不碰 ctx（行为逐字不变）。
        from agent.subagent.memory_broker import attach_memory_metadata
        from agent.subagent.autonomy_gate import attach_autonomy_metadata

        ctx = attach_memory_metadata(ctx, self.config)
        # 自主权档位（config→ctx 桥；空档不碰 ctx）。与 memory 桥同处，保证单发/具名
        # 路径与批量路径看到同一份生效档位。
        ctx = attach_autonomy_metadata(ctx, self.config)

        # ── 主线收窄（A2：只减不增；未点名 line 时逐字旧行为）──
        # 为什么放在容器这一层：``delegate`` 工具、具名委派、临时分身三条入口最终都走
        # run_delegation；放在这里才只有一份纪律，而不是每个路由各抄一遍。
        line_narrow: dict = {}
        try:
            tools, authorized_capabilities, line_narrow = self._narrow_tools_by_line(
                tools, authorized_capabilities)
        except Exception as e:  # noqa: BLE001  领域异常（LineUnavailable）统一转委派失败
            line_error = getattr(e, "message", "") or "模板指定的主线不可用"
            logger.warning("[Subagent] %s: %s", getattr(self.config, "name", "?"), line_error)
            line_failed = ExecutionOutcome(
                delegation_id=getattr(ctx, "delegation_id", ""), ok=False,
                error_code="E_SUBAGENT_LINE_UNAVAILABLE",
                error=line_error + "（已拒绝本次委派，不回退成全授）",
                sub_reason="line_unavailable")
            self._record_delegation(ctx, line_failed, source)
            return line_failed

        # ── 跨 provider（opt-in + host 白名单）：只有声明了 llm_override 才新建独立 LLM ──
        # 任何一步不成都会回退母体实例并带回非空 error（**绝不静默换 provider**）。
        base_llm = llm if llm is not None else getattr(self, "llm", None)
        override = getattr(self.config, "llm_override", None)
        if override:
            from agent.subagent.llm_factory import resolve_cross_provider_llm

            res = resolve_cross_provider_llm(
                override, parent_llm=base_llm,
                temperature=getattr(self.config, "llm_temperature", None))
            if res is not None:
                base_llm = res.llm

        if executor is None:
            from agent.subagent.callback_channel import default_callback_dispatcher

            # scoped 档注入**容器级**记忆域：配额/熔断跨多次委派持续生效；
            # 非 scoped 时 scoped_memory_domain() 返回 None（默认路径逐字不变）。
            # 同时按部署开关注入回调投递器（未开启 ⇒ None，默认仍只写审计）。
            executor = DelegationExecutor(
                llm=base_llm,
                channel=self._resolve_execution_channel(),
                scoped_memory_domain=self._scoped_domain(),
                callback_dispatcher=default_callback_dispatcher())

        # ── 引用式密钥：到达端把 bundle 的 secrets.refs 解析成本次委派的 TTL 凭据 ──
        # 显式传入的 credentials 优先（逐任务工厂语义）；没有时才回落到 config 的引用。
        # 值只从**到达端自己的环境**解析（缺值跳过，绝不伪造）；签发/销毁仍走
        # credential_scope 的 finally（TTL ≤ ctx.timeout_seconds）。
        if not credentials:
            refs = tuple(getattr(self.config, "secret_refs", ()) or ())
            if refs:
                from agent.subagent.credentials import refs_to_specs

                credentials = refs_to_specs(refs)

        started = time.time()
        # 显式标注：executor 为注入点（Any），标注后再返回可避免 no-any-return
        outcome: "ExecutionOutcome" = executor.execute(
            ctx, tools=tools, authorized_capabilities=authorized_capabilities,
            credentials=list(credentials), parent_trace=parent_trace,
            input_text=input_text or getattr(ctx, "goal", ""),
            system_prompt=system_prompt, role_tier=role_tier,
        )
        # 主线收窄的实况随结果回显（钉了线就必须看得见"少给了什么"，否则等于"填了看不出生效"）
        if line_narrow:
            try:
                outcome.line_narrow = dict(line_narrow)
            except Exception:  # noqa: BLE001  结果对象不可写时只丢回显，不影响委派结果
                logger.info("[Subagent] 主线收窄回显挂载失败（结果不可写），仅日志留痕")
        # 容器侧留痕（独立于执行器 Trace；仅供容器自省，不改 execute() 的上下文语义）
        self.context.append({
            "role": "delegation",
            "delegation_id": getattr(ctx, "delegation_id", ""),
            "ok": bool(getattr(outcome, "ok", False)),
            "trace_id": getattr(outcome, "trace_id", ""),
            "duration_ms": round((time.time() - started) * 1000, 2),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        self.updated_at = time.time()
        self._record_delegation(ctx, outcome, source)
        logger.info("[Subagent:%s] 委派完成 delegation=%s ok=%s tier=%s",
                    self.id, getattr(ctx, "delegation_id", ""),
                    getattr(outcome, "ok", None), getattr(outcome, "tier", ""))
        return outcome

    def _scoped_domain(self) -> Any:
        """容器级 scoped 私人记忆域（非 scoped / 配置非法 ⇒ None）

        【为什么缓存在容器上】配额与连续拒绝熔断必须**跨多次委派**持续生效；
        每次委派新建 guard 会让配额在两次调用之间悄悄清零（等于没有配额）。
        真实后端选择与守卫口径见 agent/memory/scoped_store.py，本方法只是持有者。
        """
        if self._scoped_memory_domain is None:
            from agent.subagent.memory_broker import scoped_memory_domain

            self._scoped_memory_domain = scoped_memory_domain(self.config)
        return self._scoped_memory_domain

    def _resolve_execution_channel(self) -> Any:
        """按 config.execution_backend 选执行通道（缺省/auto ⇒ None = inproc 旧行为）

        container 显式选择（或 CP_SUBAGENT_CONTAINER_ENABLED 开启的 auto）时构造容器
        通道；镜像缺失 ⇒ ContainerBackendError **向上抛**（fail-closed，不回落 inproc）。
        这也是 container 档的**消费者**：import 一个 runtime.backend=container 的 bundle
        后，它的容器委托走这里。
        """
        from agent.subagent.container_backend import (build_container_channel,
                                                      container_backend_enabled)

        backend = str(getattr(self.config, "execution_backend", "") or "").strip().lower()
        if backend in ("", "auto"):
            backend = "container" if container_backend_enabled() else "inproc"
        if backend == "container":
            return build_container_channel()
        return None

    def _record_delegation(self, ctx: "DelegationContext",
                           outcome: "ExecutionOutcome", source: str) -> None:
        """把本次委派落一条轻量记录（**fail-soft**：记不上历史不影响委派结果）

        【为什么写在这里】``run_delegation`` 是所有真委派的**唯一**咽喉：
        模型侧 ``delegate` 工具、批量 ``fan_out`、HTTP ``/api/subagent/<name>/delegate`
        最终都从这里过。写在各调用方 ⇒ 三份实现必然漂移（本仓反复出现的老形态）。
        """
        try:
            from agent.subagent.delegation_history import delegation_history
            delegation_history.record_outcome(
                ctx=ctx, outcome=outcome, subagent=self.config.name, source=source)
        except Exception as e:  # noqa: BLE001 历史记录失败绝不影响委派链路
            logger.debug("[Subagent:%s] 委派记录写入失败（不影响委派）: %s", self.id, e)
        # P4 共享任务看板：与上面的委派流水紧邻、同址、同一份入参口径；
        # 独立 try —— 委派流水写失败不得连带吞掉看板事件（两者互不串线）。
        try:
            from agent.subagent.task_board import task_board
            task_board.record_outcome(
                ctx=ctx, outcome=outcome, subagent=self.config.name, source=source)
        except Exception as e:  # noqa: BLE001 看板写入失败绝不影响委派链路
            logger.debug("[Subagent:%s] 看板记录写入失败（不影响委派）: %s", self.id, e)
        # 【2027-01-01 任务台账 Phase 3】委派结果记为当前工作台任务的子任务（默认关、fail-soft）
        try:
            from agent.tasks import hooks as _task_hooks
            _task_hooks.record_subagent_outcome(
                ctx=ctx, outcome=outcome, subagent=str(getattr(self.config, "name", "") or ""),
                source=source)
        except Exception as e:  # noqa: BLE001 任务台账写入失败绝不影响委派链路
            logger.debug("[Subagent:%s] 任务台账子任务记录失败（不影响委派）: %s", self.id, e)

    # ── 记忆增量管理 ──

    def record_memory_delta(self, key: str, data: Any):
        """记录执行过程中产生的记忆变更

        Args:
            key: 记忆键
            data: 记忆数据
        """
        self._memory_delta[key] = data

    def get_memory_delta(self) -> dict[str, Any]:
        """获取记忆增量（用于持久化）"""
        return dict(self._memory_delta)

    def clear_memory_delta(self):
        """清空记忆增量（持久化后调用）"""
        self._memory_delta.clear()

    # ── 上下文管理 ──

    def clear_context(self):
        """清空上下文（保留分身，重置会话）"""
        self.context.clear()
        logger.info("[Subagent:%s] 上下文已清空", self.id)

    # ── 状态查询 ──

    def role_view(self) -> dict:
        """角色生效情况（**如实回显**：模板 / 档位 / 是否需要审计 / 是否红档）

        【为什么放在容器上】创建响应、列表、委派响应都要回这一份；各写一次必然漂移
        （本仓反复出现的老形态）。这里只调 `agent/subagent/role_templates.py`
        的 `resolve_subagent_role`，不另立口径。
        【刻意不带 role_text 正文】列表载荷不该携带自由文本；正文只在它该去的槽位出现
        （②约束或 system prompt），由委派链路决定。
        """
        try:
            from agent.subagent.role_templates import resolve_subagent_role

            return resolve_subagent_role(self.config.role_template, self.config.role_text,
                                         self.config.role_mode).to_dict()
        except Exception as e:  # noqa: BLE001 角色视图不可用不得让状态查询挂掉
            logger.warning("[Subagent:%s] 角色视图不可用: %s", self.id, e)
            return {"template": "", "tier": "", "source": "", "fragment_chars": 0,
                    "constraints": 0, "audit_required": False, "red": False,
                    "error": str(e)}

    def memory_view(self) -> dict:
        """记忆档位生效情况（**如实回显**：档位 / 域 / 是否需审计）

        【为什么放在容器上】创建响应、列表、热更新响应都要回这一份；各写一次必然漂移。
        这里只调 agent/subagent/memory_broker.py 的 memory_view，不另立口径。
        【刻意不带记忆正文】列表载荷不该携带记忆内容；正文只在 ②约束里出现。
        """
        try:
            from agent.subagent.memory_broker import memory_view

            return memory_view(self.config)
        except Exception as e:  # noqa: BLE001 记忆视图不可用不得让状态查询挂掉
            logger.warning("[Subagent:%s] 记忆视图不可用: %s", self.id, e)
            return {"mode": str(getattr(self.config, "memory_mode", "none") or "none"),
                    "enabled": False, "implemented": False, "scope": {},
                    "audit_required": False, "red": False,
                    "provider": "", "error": str(e)}

    def get_status(self) -> dict:
        """获取分身状态报告"""
        return {
            "id": self.id,
            "name": self.config.name,
            "model_id": self.config.model_id,
            "memory_provider": self.config.memory_provider,
            # 自主权档位（""=未接入）；界面/审计据此显示
            "autonomy_level": str(getattr(self.config, "autonomy_level", "") or ""),
            # 模板/创建期钉住的主线（""=未点名）。界面必须看得见"这个分身被钉在哪条线上"，
            # 否则"模板钉主线"只剩一次性的创建参数，事后查不出来。
            "line_id": str(getattr(self.config, "line_id", "") or ""),
            "tool_sources": list(self.config.tool_sources),
            "permissions": list(self.config.permissions),
            "tags": list(self.config.tags),
            "context_window": self.config.context_window,
            "context_used": len(self.context),
            "ttl_seconds": self.config.ttl_seconds,
            # 生成温度（None = 未干预执行器默认）；界面据此显示 T=…
            "llm_temperature": self.config.llm_temperature,
            # 角色生效情况（三档 + 红档/审计标记）；**不含 role_text 正文**，见 role_view
            "role": self.role_view(),
            # 记忆档位（none/brokered/scoped + 域）；**不含记忆正文**，见 memory_view
            "memory": self.memory_view(),
            "age_seconds": round(self.age_seconds, 1),
            "is_expired": self.is_expired,
            "is_destroyed": self._is_destroyed,
            "created_at": datetime.fromtimestamp(self.created_at, tz=timezone.utc).isoformat(),
            "updated_at": datetime.fromtimestamp(self.updated_at, tz=timezone.utc).isoformat(),
            "memory_delta_size": len(self._memory_delta),
        }

    def __repr__(self) -> str:
        return f"<Subagent {self.config.name} ({self.id}) model={self.config.model_id}>"
