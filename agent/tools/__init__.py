"""MCP 工具注册框架 — 云枢可调用的行动接口

我是云枢的"双手"——每个工具都是一项我能够执行的具体操作。
工具按照 MCP（Model Context Protocol）风格设计，拥有统一接口。
"""

import json
import logging
import os
import time
import uuid
from typing import Callable, Any

logger = logging.getLogger(__name__)

# 全局工具注册表
_registry: dict[str, dict] = {}

# 操作追踪器（可选，由权限模块设置）
_action_tracker = None

# 全局限流器（在 call() 中检查调用频率）
# 【C2 背压】生产实例改由 `tool_limiter_from_env()` 构造：**分类桶的键与数值一字未改**，
#   仅按 env 追加两层——①确认级 L2/L3 低容量桶 ②工具层并发额度（acquire/release 成对，
#   见 `call()` 里的 try/finally）。两个开关都置 0 ⇒ 与改动前逐字同行为。
#   `_RateLimiter` 仍以同一名字导入：既有测试/调用方按该名字引用本模块符号。
from agent.rate_limiter import (
    RateLimiter as _RateLimiter,
    tool_limiter_from_env as _tool_limiter_from_env,
)
_rate_limiter = _tool_limiter_from_env()

# ── Task 3.3: 注册表缓存 ──
_registry_version = 0
_list_tools_cache: dict = {"version": -1, "data": None}
_get_tool_defs_cache: dict = {"version": -1, "data": None}

# ── Task 3.4: 工具健康追踪 ──
_tool_health: dict[str, dict] = {}

# ── 内部工具缓存（`internal: true` 的工具：保留注册但不进模型可见集）──
# 为什么不能注销它们：`call()` 要求名字在 `_registry` 中（见本文件 `call()`），
# 而 AsyncExecutor 等内部链路按名调用它们（如 process_distill_run）。故只能"隐藏"。
_internal_cache: dict = {"version": -1, "data": frozenset()}

# ── 「可被 LLM 调用」过滤（`data/tool_definitions/*.yaml` 的可调用性声明）──
# 【为什么要有这一层】`internal` 只覆盖"内部执行体"一种情形；显式声明
# `llm_callable: false` / `callable_mode: manual` / 被权限策略拒绝的工具同样不该进
# 模型可见集。口径集中在 `agent/lines/callability.py`，本文件只做隐藏。
# 【默认开、可回滚】关掉只需 `CP_TOOL_CALLABILITY_ENFORCE=0`（回到"只隐藏 internal"）。
# 【零行为变化】当前唯一被判否的 `process_distill_run` 本就是 internal ⇒ 打开前后
# 模型可见集完全相同（tests/unit/test_tool_callability.py 锁住这条不变量）。
_CALLABILITY_ENFORCE_ENV = "CP_TOOL_CALLABILITY_ENFORCE"
_CALLABILITY_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})
_callability_cache: dict = {"version": -1, "data": frozenset()}

# 工具来源枚举
SOURCE_BUILTIN = "builtin"    # 内置工具（8 个模块注册）
SOURCE_PLUGIN = "plugin"      # 插件系统提供
SOURCE_MCP = "mcp"           # MCP 服务提供
SOURCE_GENERATED = "generated"  # LLM 自生成
SOURCE_MARKET = "market"     # 从扩展市场安装
# 【TASK-04 新增】MCP **管理面**（扫描/连接/断开/列出 MCP 服务）。
# 【不易·为什么不用 SOURCE_MCP】管理面工具是随仓库发布的内置工具，
# 若标成 SOURCE_MCP，`unregister_by_source("mcp")`（MCP 断连时的批量清理，
# 见 agent/tools/mcp_connector.py:241 与 tests/test_dynamic_tools.py:143,488）
# 会把它们一并注销 —— 那是"清理远端工具"误伤"管理远端的能力"。
# 单独一个来源值让事实可分辨：**它们管理 MCP，但它们本身不是 MCP 提供的工具**。
SOURCE_MCP_ADMIN = "mcp_admin"

#: 注册期同名冲突记录（**禁止静默改名/静默覆盖**，见 `register` / `register_dynamic`）
#: 结构：[{"name", "final_name", "kind", "module"}]；`kind` ∈ {"overwrite", "renamed"}
_name_conflicts: list = []

# ════════════════════════════════════════════════════════════
#  注入防御总闸门（TASK-07 第 3 步）——机制 2（指令/数据分离）+ 机制 5（人机边界词）
# ════════════════════════════════════════════════════════════
# 【为什么接在这里】与本文件 `call()` 里的 `tool_gate.check_tool_call` **同一位置**：
#   `call()` 是工具分发的唯一汇聚点（`tool_calling._execute_safe` 与 orchestrator 的
#   直连调用都落到这里），接在别处都会留旁路（TASK-07 §5「接在部分入口而留旁路」= 不通过）。
#
# 【为什么放在 `check_tool_call` **之前**】（这是本节唯一需要论证的顺序问题）
#   1. **不给注定不执行的调用挂审批单**：`tool_gate` 的审批边界会**幂等挂单**并返回
#      `APPROVAL_REQUIRED`。若先过闸门再过本层，一次"参数被外来文本污染"的调用会先
#      产生一张审批单、人工批准后重试、然后才被本层拒绝 —— 那张单子就是 TASK-05
#      已证实过的「悬空挂单」缺陷（非交互来源尤其致命）。
#   2. **不可能把旧层短路**：本层**只出 deny、从不出 allow**。TASK-06 踩过的坑是
#      "新层把伦理硬规则短路成死代码"——那是**新层放行**导致旧层判定不再执行。
#      本层在旧层之前只可能**多拒一次**，绝不会让任何旧层本该拒的调用变成放行。
#      两条拒绝理由不合并是有意的：合并要求旧层也跑一遍，而那正是 1 要避免的代价。
_INJECTION_GUARD_ENV = "CP_GUARDRAILS_GUARD_TOOL"       # 既有开关（默认开）
_TOOL_GATE_ENABLED_ENV = "CP_TOOL_GATE_ENABLED"         # 治理层**总开关**（回滚口）
_MARK_RESULTS_ENV = "CP_GUARDRAILS_MARK_TOOL_RESULTS"   # 结果强制打标的开关（默认开）
_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})

#: 边界确认凭据的**保留参数名**：调用方通过它把 UI 单次确认凭据传进来
#: （`guard_tool_execution(token=...)`）。取 `__` 前缀是为了不与任何工具的
#: JSON Schema 参数冲突；**本文件会在调用 handler 之前把它摘掉**，handler 永远看不到它。
BOUNDARY_TOKEN_PARAM = "__boundary_token__"


def _env_on(name: str, default: str = "1") -> bool:
    """环境开关是否为"开"（大小写不敏感；缺省取 default）"""
    return str(os.environ.get(name, default)).strip().lower() not in _DISABLED_VALUES


def injection_guard_enabled() -> bool:
    """注入防御总闸门是否接线（**受既有治理层总开关约束**）

    【TASK-06 最严重的教训（必须照做）】TASK-06 落地 L0–L3 后打红了 56 条测试，
    其中 **30 条是实现真缺陷**：新层的开关**不受既有总开关约束** ⇒
    `CP_TOOL_GATE_APPROVAL_ENFORCE=0` 管不住新层，**回滚开关失效**。
    本层因此显式遵守：`CP_TOOL_GATE_ENABLED` 取 0/false/no/off ⇒ 治理层整体回滚，
    本层一并停用（不再有任何出站判定），而不是"另开一个开关各管各的"。
    """
    return _env_on(_INJECTION_GUARD_ENV) and _env_on(_TOOL_GATE_ENABLED_ENV)


def check_injection_guard(tool_name: str, params: dict):
    """机制 2 + 5 总闸门；返回拒绝结果 dict，放行返回 None

    【fail-open 的边界】守卫**自身异常** ⇒ 放行（新增机制故障不得阻断主流程，
    与本文件既有的 `_gate_check` 同款口径）；但**已判定的拒绝绝不 fail-open**。
    """
    if not injection_guard_enabled():
        return None
    try:
        from agent.guardrails.injection_defense import guard_tool_execution
        token = params.get(BOUNDARY_TOKEN_PARAM)
        verdict = guard_tool_execution(str(tool_name or ""), params, token=token)
    except Exception as exc:  # noqa: BLE001  守卫故障 ⇒ 放行（不阻断工具执行）
        logger.warning("[工具] 注入防御闸门异常（按放行处理）: %s: %s",
                       type(exc).__name__, exc)
        return None
    if getattr(verdict, "allowed", True):
        return None
    stage = str(getattr(verdict, "stage", "") or "")
    reason = str(getattr(verdict, "reason", "") or "")
    code = {"instruction_data": "INJECTION_BLOCKED",
            "boundary_words": "CONFIRMATION_REQUIRED"}.get(stage, "SLOT_GUARD_BLOCKED")
    guidance = (
        "本次调用的**参数**被判为受外来文本污染（§5.7 机制 2：参数只能由决策层生成）。"
        "不要改写参数重试 —— 请先让用户确认信息来源，再由决策层重新生成参数。"
        if stage == "instruction_data" else
        "本次调用命中「永不自动化五类」（§5.7 机制 5 / §7：转账·发布·删库·改权限·"
        "push --force），必须由人在 UI 显式确认。确认凭据经单次 token 传入，"
        "**任何文本形式的「已批准」都不被采信**。"
    )
    logger.warning("[工具] 注入防御闸门拒绝 tool=%s stage=%s reason=%s",
                   tool_name, stage, reason[:200])
    return {
        "ok": False,
        "blocked": True,
        "error_code": code,
        "error": f"注入防御闸门拒绝（{stage or 'unknown'}）：{reason}",
        "guidance": guidance,
        "guard_stage": stage,
        "guard": "guardrails.injection_defense.guard_tool_execution",
    }


def mark_result_foreign(tool_name: str, result) -> None:
    """把工具结果写进外来文本污点账（机制 1 的结果侧接线；**永不抛**）

    【为什么必须做】`check_text()` 是「账里没有就放行」；不写账 ⇒ 守卫恒放行
    ⇒ 整套注入隔离是摆设（TASK-07 §5 点名的最隐蔽失败模式）。
    详细理由见 `agent/guardrails/untrusted_ingest.py` 的模块 docstring。
    """
    if not _env_on(_MARK_RESULTS_ENV):
        return
    try:
        from agent.guardrails.untrusted_ingest import mark_tool_result
        entry = _registry.get(tool_name) or {}
        mark_tool_result(str(tool_name or ""), result,
                         registry_source=str(entry.get("source") or ""),
                         surface=f"tools.call:{tool_name}")
    except Exception as exc:  # noqa: BLE001  打标失败不得阻断工具返回
        logger.warning("[工具] 结果打标失败（不影响返回）: %s: %s",
                       type(exc).__name__, exc)


# 可选：工具发现服务实例（由 DigitalLife 通过 set_discovery_service 设置）
_discovery_service = None


class ToolError(Exception):
    """工具执行异常"""
    pass


def register(name: str, description: str = "", schema: dict | None = None, **kwargs):
    """注册一个工具到全局注册表

    支持装饰器模式和直接调用模式两种用法：

    @register("tool_name", "工具描述")
    def my_tool(**kw): ...

    # 或直接注册已定义的函数
    register("tool_name", "工具描述", handler=my_tool)

    Args:
        name: 工具名称（唯一标识）
        description: 工具描述
        schema: 工具参数的 JSON Schema（可选，用于 tool calling）
        **kwargs: 额外元数据或 handler=func 直接传入函数；
            另有两个**显式来源**参数（TASK-04 新增，向后兼容：缺省行为不变）：
              source:    来源标识（SOURCE_BUILTIN / SOURCE_MCP_ADMIN / …）。
                         【为什么它重要】此前只有 `register_dynamic` 记录来源，
                         普通 `register()` 注册的工具在 `registry_facts()` 里被
                         **兜底成 builtin** ⇒ MCP 管理面工具被误归因为"内置"。
                         现在事实在**注册点**就写清楚，派生层不必再猜。
              source_id: 来源实例标识（如 MCP 服务 id）
    """
    def _do_register(handler: Callable) -> Callable:
        global _registry_version
        if name in _registry:
            logger.warning(f"工具 '{name}' 已存在，将被覆盖")
            # 【TASK-04】同名覆盖改为**结构化记录 + 告警**，让"静默覆盖"变成可见事实
            _name_conflicts.append({
                "name": name, "final_name": name, "kind": "overwrite",
                "module": str(getattr(handler, "__module__", "") or ""),
            })
        entry = {
            "name": name,
            "description": description,
            "handler": handler,
        }
        if schema:
            entry["schema"] = schema
        # 【D2】只有调用方显式给了 source 才写入 —— 缺省时 `registry_facts()` 的
        # `or SOURCE_BUILTIN` 兜底行为与改动前**完全一致**（零行为变化）。
        source = kwargs.get("source")
        if source:
            entry["source"] = str(source)
            entry["source_id"] = kwargs.get("source_id")
        _registry[name] = entry
        _registry_version += 1
        logger.info(f"工具注册: {name} — {description}")
        return handler

    # 如果 kwargs 中有 handler，直接注册
    handler = kwargs.get("handler")
    if handler is not None:
        _do_register(handler)
        return handler

    # 否则返回装饰器
    return _do_register


def name_conflicts() -> list:
    """注册期同名冲突记录（**只读快照**）

    用途：TASK-04 要求"命名冲突显式可见（禁止静默改名）"。本函数把冲突一次性
    暴露给清单生成器与测试；冲突**不改变**注册行为（仍覆盖/改名，D2 向后兼容）。
    """
    return [dict(c) for c in _name_conflicts]


def reset_name_conflicts() -> None:
    """清空冲突记录（测试用）"""
    _name_conflicts.clear()


def unregister(name: str):
    """注销一个工具"""
    global _registry_version
    if name in _registry:
        del _registry[name]
        _registry_version += 1
        logger.info(f"工具注销: {name}")


def register_dynamic(name: str, description: str = "",
                     handler: Callable = None, schema: dict | None = None,
                     source: str = "dynamic", source_id: str | None = None) -> Callable:
    """注册动态获取的工具到全局注册表（带来源元数据）

    与 register() 的区别在于记录来源信息，支持后续按来源批量管理。
    若名称与已有工具冲突，自动添加数字后缀。

    Args:
        name: 工具名称
        description: 工具描述
        handler: 处理函数
        schema: JSON Schema
        source: 来源（SOURCE_BUILTIN / SOURCE_PLUGIN / SOURCE_MCP /
                SOURCE_GENERATED / SOURCE_MARKET）
        source_id: 来源标识符（如插件 ID）

    Returns:
        实际注册的处理函数（名称冲突时可能有别名）
    """
    global _registry_version

    # 处理名称冲突：如果已存在，加数字后缀
    final_name = name
    suffix = 1
    while final_name in _registry:
        suffix += 1
        final_name = f"{name}_{suffix}"

    if final_name != name:
        logger.warning(f"工具 '{name}' 已存在，以 '{final_name}' 注册")
        # 【TASK-04】把"静默改名"变成**可见的别名事实**：名字与来源都记下来，
        # 清单/盘点表据此登记显式 alias（不改变注册行为，D2 向后兼容）。
        _name_conflicts.append({
            "name": name, "final_name": final_name, "kind": "renamed",
            "module": str(getattr(handler, "__module__", "") or ""),
            "source": str(source or ""), "source_id": source_id,
        })

    entry = {
        "name": final_name,
        "description": description,
        "handler": handler,
        "source": source,
        "source_id": source_id,
        "dynamic": source != SOURCE_BUILTIN,
        "registered_at": time.time(),
    }
    if schema:
        entry["schema"] = schema
    _registry[final_name] = entry
    _registry_version += 1
    logger.info(f"动态工具注册: {final_name} (来源: {source}, ID: {source_id})")
    return handler


def set_action_tracker(tracker):
    """设置操作追踪器（可选），用于记录工具调用历史

    Args:
        tracker: ActionTracker 实例，或 None 以清除追踪
    """
    global _action_tracker
    _action_tracker = tracker


def set_discovery_service(service):
    """设置工具发现服务实例

    由 DigitalLife 在初始化时设置，用于 call() 中找不到工具时自动触发发现流程。

    Args:
        service: ToolDiscoveryService 实例，或 None 以清除
    """
    global _discovery_service
    _discovery_service = service


def _update_health(name: str, ok: bool, duration: float):
    """更新工具健康状态"""
    if name not in _tool_health:
        _tool_health[name] = {
            "last_call_time": None,
            "last_ok": True,
            "last_duration": 0.0,
            "call_count": 0,
            "error_count": 0,
        }
    h = _tool_health[name]
    h["last_call_time"] = time.time()
    h["last_ok"] = ok
    h["last_duration"] = duration
    h["call_count"] += 1
    if not ok:
        h["error_count"] += 1


# ════════════════════════════════════════════════════════════
#  闸门不可用时的分流（A2/R3：确认门 fail-closed）
# ════════════════════════════════════════════════════════════
# 【这一层为什么必须存在】`call()` 是本仓工具分发的唯一汇聚点，而它对 `tool_gate`
#   的调用原本写在 `try` 内、异常一律当成「放行」⇒ `agent.tool_gate` 因任何原因
#   导入失败（依赖缺失 / 语法错误 / 循环导入 / 被改名）都会让**全部能力（含 L3）**
#   免确认放行，且**没有任何告警**（审计 S2 / Q1 §5.2）。闸门**内部**的 fail-closed
#   （治理动作异常即拒）救不了这一层：它只在 `check_tool_call` 被成功调用之后才生效。
# 【分流口径】L2/L3 ⇒ 拒；L0/L1 ⇒ 放行（与计划 R3 的验收判据逐字一致）。
#   为什么 L0/L1 仍放行：闸门不可用不该把日常读写全部封死（可用性代价），而 L2/L3 是
#   「逐次确认 / 默认禁止」的能力 —— 在**证不出它无害**时放行，才是代价无上界的那一侧。
# 【为什么不去读 `CP_TOOL_GATE_APPROVAL_ENFORCE`】那等于把开关的解析口径在本文件里
#   再抄一遍（D1：单一真相源）。本层对 L2/L3 一律拒，方向是「只会更严」：闸门可用且
#   总开关=0 时它们本就放行 ⇒ 本层不会比那种配置更宽。
GATE_UNAVAILABLE_EVENT = "tool_gate_import_failed"
_GATE_CALL_FAILED_EVENT = "tool_gate_call_failed"
_GATE_UNAVAILABLE_ALLOWED_LEVELS = frozenset({"L0", "L1"})


def _confirm_level_without_gate(name: str) -> str:
    """闸门不可用时**独立**取该工具的确认级；判不出 ⇒ ``L3``（最严）

    数据来源与闸门**同一个真相源**（``data/tool_definitions/*.yaml`` 经
    ``agent.lines.load_tool_meta`` 读出的 ``effective_confirm_level``），只是换了一个
    入口 —— 而不是另抄一份级别表。``agent.lines`` 与 ``agent.tool_gate`` 是两个独立
    模块（前者只依赖 yaml），后者不可用不代表前者不可用。
    """
    try:
        from agent.lines import load_tool_meta  # noqa: PLC0415 惰性：本层只在降级时走
        metas = load_tool_meta()
    except Exception as e:  # noqa: BLE001  元数据读不到 ⇒ 证不出级别 ⇒ 从严（L3）
        logger.error("[工具闸门] 降级路径下工具元数据不可用（按 L3 处置）: %s: %s",
                     type(e).__name__, e)
        return "L3"
    raw = str(name or "").strip()
    meta = None
    for key in (raw, raw.lower(), raw.rsplit(".", 1)[-1].lower() if "." in raw else ""):
        if key and key in metas:
            meta = metas[key]
            break
    level = str(getattr(meta, "effective_confirm_level", "") or "").strip().upper()
    return level if level in ("L0", "L1", "L2", "L3") else "L3"


def _record_gate_unavailable(name: str, params: Any, exc: BaseException,
                             level: str, decision: str, event: str) -> None:
    """降级事件留两条痕：结构化日志（``event=<event>``）+ 审计链

    【为什么两条都要】日志是运维第一时间能看到的；审计链是不可否认的治理记录
    （「某段时间闸门不可用、期间哪些调用被降级处理」必须可复盘）。两处各自
    best-effort —— 留痕失败绝不改变已经做出的判定。
    【为什么不记参数值】只记**参数名**。参数里可能带密钥/口令（审计 S6 同类问题）。
    """
    payload = {
        "event": str(event),
        "module_name": "agent.tools",
        "action": "tool.gate_unavailable",
        "tool": str(name or ""),
        "confirm_level": str(level or ""),
        "decision": str(decision or ""),
        "error": "%s: %s" % (type(exc).__name__, exc),
        "param_keys": sorted(str(k) for k in (params or {}).keys()),
        "degraded": True,
    }
    try:
        from agent.logging_utils import log_dict  # noqa: PLC0415
        logger.error(log_dict(payload))
    except Exception:  # noqa: BLE001  结构化日志不可用 ⇒ 退回普通日志（仍不静默）
        logger.error("[工具闸门] %s tool=%s level=%s decision=%s error=%s",
                     event, name, level, decision, payload["error"])
    try:
        from agent.audit.chain import SOURCE_SYSTEM  # noqa: PLC0415
        from agent.audit.facade import record as _audit_record  # noqa: PLC0415
        _audit_record(action=str(event), subject="tool:" + str(name or ""),
                      extra=payload, source=SOURCE_SYSTEM)
    except Exception as e:  # noqa: BLE001  留痕失败不得影响执行（但绝不静默）
        logger.error("[工具闸门] 降级事件审计写入失败: %s: %s", type(e).__name__, e)


def _gate_unavailable_outcome(name: str, params: Any, exc: BaseException, *,
                              event: str = GATE_UNAVAILABLE_EVENT) -> Any:
    """闸门不可用的分流：``None`` = 放行（L0/L1）；dict = 拒绝结果（L2/L3 或级别判不出）"""
    level = _confirm_level_without_gate(name)
    allowed = level in _GATE_UNAVAILABLE_ALLOWED_LEVELS
    _record_gate_unavailable(name, params, exc, level,
                             "allowed_degraded" if allowed else "denied", event)
    if allowed:
        return None
    return {
        "ok": False,
        "blocked": True,
        # error_code 沿用本仓既有的拒绝契约（客户端不必为新降级态加分支），
        # 具体原因放在 error_code_detail，便于日志/巡检按「降级拒绝」单独统计。
        "error_code": "PERMISSION_DENIED",
        "error_code_detail": str(event),
        "error": ("工具闸门当前不可用（%s），而工具 %s 的确认级为 %s"
                  "（逐次确认 / 默认禁止）⇒ 按 fail-closed **拒绝**本次调用。"
                  "闸门可用时该调用会走确认流程；请先修复 agent.tool_gate 的"
                  "导入/加载错误后重试。" % (type(exc).__name__, name, level)),
        "tool": str(name or ""),
        "confirm_level": level,
        "degraded": True,
    }


def _saga_begin_for_tool(name: str, params: dict, trace_id: str = ""):
    """为**破坏性**工具调用开一次 Saga 三阶段账本（§4.6）；不适用/不可用返回 None。

    【为什么是"开账本"而不是"拦调用" —— 这是本次接线的关键取舍】
      `agent/self_healing/saga.py` 早已实现（prepare→execute→confirm + journal +
      补偿失败升级 L4），但**没有任何生产调用方**（审计实测：`Saga(` 仅出现在自身
      文件内）。§4.6 的原话是「高风险操作（risk ≥ high）必须走 Saga」。
      然而"必须走 Saga"有两种落法：
        a) **硬闸门** —— risk ≥ high 且无 undo_hint 就拒绝执行；
        b) **开账本** —— 照常执行，但把"打算做什么 / 前后状态 / 该补偿什么"记进 journal。
      本实现选 b，理由：本仓存量描述符的 `undo_hint` 覆盖率很低（S1-02 仍在回填），
      选 a 会**当场拦死一批原本可用的写操作**，属"一次性打挂"；而 a 的价值
      （可追溯、可补偿）在 b 下同样拿到。缺口不再沉默：risk ≥ high 且 undo_hint
      不可执行时，这里**显式记 ERROR 事件**，把"该补而没补"暴露出来（INV-08）。

    【失败姿态】任何异常 ⇒ 返回 None ⇒ 调用方按**原路径**执行（不因账本故障而
      改变工具的可执行性）。
    """
    try:
        from agent.lines.models import load_tool_meta
        meta = load_tool_meta().get(name)
        if meta is None:
            return None
        effect = str(getattr(meta, "effect", "") or "").strip().lower()
        # 只给**会改变世界**的后果等级开账本；read 无需补偿
        if effect not in ("write", "execute", "extend"):
            return None
        from agent.self_healing.saga import (
            SAGA_REQUIRED_RISK, Saga, SagaStep, check_undo_hint, risk_rank,
        )
        risk = getattr(meta, "risk", "")
        undo_hint = ""
        try:
            from agent.descriptors.registry import DescriptorRegistry
            desc = None
            try:
                desc = DescriptorRegistry().get("cp.builtin." + name)
            except Exception:  # noqa: BLE001
                desc = None
            if desc is not None:
                gov = getattr(getattr(desc, "governance", None), "undo_hint", "")
                undo_hint = str(gov or "")
        except Exception:  # noqa: BLE001
            undo_hint = ""
        # 缺口显式化：risk ≥ high 而 undo_hint 不可执行 ⇒ 记 ERROR（**不拦调用**）
        if risk_rank(risk) >= risk_rank(SAGA_REQUIRED_RISK):
            try:
                _check = check_undo_hint({"governance": {"undo_hint": undo_hint}})
                if not bool(_check.get("ok", False)):
                    logger.error(
                        "[Saga] 工具 %s 的 risk=%s（≥%s）但 undo_hint 不可执行 ⇒ "
                        "本次按「开账本不拦调用」执行；缺口已登记待回填（INV-08 不静默）: %s",
                        name, risk, SAGA_REQUIRED_RISK, _check.get("reason", ""))
            except Exception:  # noqa: BLE001
                pass
        saga = Saga(steps=[SagaStep(name=name, action=name,
                                 compensating_action=undo_hint)],
                    trace_id=str(trace_id or ""))
        saga.prepare({"tool": name, "params": params or {}})
        return saga
    except Exception as exc:  # noqa: BLE001  账本故障不得改变工具可执行性
        logger.debug("[Saga] 工具 %s 未能开账本（按原路径执行）: %s", name, exc)
        return None


def _call_impl(*args, **params) -> Any:
    """调用指定工具

    支持两种调用方式:
      1. call("tool_name", **params) — 标准方式
      2. call(**params_with_name) — params 中包含 name 字段（用于扩展管理工具等场景）

    Args:
        *args: 第一个参数为工具名称（可选，也可从 params 中取）
        **params: 工具参数

    Returns:
        工具执行结果

    Raises:
        ToolError: 工具不存在或执行失败
    """
    # 生成追踪 ID
    trace_id = uuid.uuid4().hex[:12]

    # 从 args 或 params 中提取工具名称，避免 name 关键字冲突
    name = args[0] if args else params.pop("name", None)
    if not name:
        raise ToolError("调用工具时缺少工具名称")

    # ── 注入防御总闸门（TASK-07 机制 2 + 5）──────────────────────────────
    # 【顺序与理由见本文件顶部「注入防御总闸门」一节】放在 `check_tool_call`
    # **之前**：避免为注定不执行的调用挂出悬空审批单；且本层只出 deny、不出 allow，
    # 因此不可能把 `tool_gate` 的既有层短路成死代码（TASK-06 踩过的坑）。
    _injection_denied = check_injection_guard(name, params)
    if _injection_denied is not None:
        return _injection_denied

    # ── 入站只读闸门（2026-12-12 inbound-message-channel）──────────────────
    # 【为什么放在这里】本函数是工具分发的**唯一汇聚点**（见上文「集中式工具闸门」），
    #   所有调用方——tool_calling 的 _execute_safe、orchestrator 直连、未来新增入口——
    #   都必经此处。只读上下文（外部 IM 回合）下拒绝 effect != read 的工具，
    #   连"审批"类工具也一并拒绝；不在只读上下文时**零开销放行**（首行判断即返回 None）。
    #   与编排器的"只下发只读工具"是双保险：那条只是"看不见"，这条才是"做不了"。
    # 【2026-12-21 架构环修复】只 import 叶子契约 `readonly_guard`（不 import agent.tools）；
    #   `agent.inbound.readonly` 仍可 import `agent.tools` 取全量清单（单向），不再成环。
    try:
        from agent.inbound.readonly_guard import guard_call as _inbound_guard
        _inbound_denied = _inbound_guard(name)
    except Exception:  # noqa: BLE001 闸门模块故障 ⇒ 按旧路径执行，绝不因此拒绝全部工具
        _inbound_denied = None
    if _inbound_denied is not None:
        return _inbound_denied

    # 边界确认凭据是**保留参数**：摘掉后再交给 handler（handler 不该看到它）
    params.pop(BOUNDARY_TOKEN_PARAM, None)

    # 集中式工具闸门（**唯一汇聚点**：所有调用方——含 orchestrator 直连——
    # 都必经此处；被拒直接 return，不抛异常）
    #
    # 【A2/R3：本层**不再**无条件 fail-open】原实现把 `from agent.tool_gate import ...`
    #   写在 try 内、**任何**异常都置 `_denied = None` ⇒ 导入失败即全部能力（含 L3）
    #   免确认放行，而且是一条单点、静默、无告警的全局致盲开关（审计 S2 / Q1 §5.2）。
    #   现在按确认级分流：**L2/L3 一律拒、L0/L1 放行**，并留结构化事件
    #   `tool_gate_import_failed`（结构化日志 + 审计链；实现在上面的同名小节）。
    #   闸门**可用**时的判据一字未改：仍由 `check_tool_call` 全权裁决。
    try:
        from agent.tool_gate import check_tool_call as _gate_check
    except Exception as _gate_import_err:  # noqa: BLE001  导入失败 ⇒ 按级 fail-closed
        _denied = _gate_unavailable_outcome(name, params, _gate_import_err)
    else:
        try:
            _denied = _gate_check(name, params)
        except Exception as _gate_call_err:  # noqa: BLE001  闸门自身抛异常（其内部已吞异常，
            # 走到这里说明模块在**调用期**也坏了）⇒ 与导入失败同一处置口径，但事件名区分开，
            # 便于定位是「装不上」还是「跑起来炸」。
            _denied = _gate_unavailable_outcome(name, params, _gate_call_err,
                                                event=_GATE_CALL_FAILED_EVENT)
    if _denied is not None:
        return _denied

    # 限流检查
    # 【2026-12-16】优先使用带 params 的工具级入口：rate_limiter 用它识别只读动作
    #   （如 terminal read/list 不占 L3 确认级桶）；旧测试桩/外部替换的限流器没有
    #   `check_tool_call` 时回退旧的 `check(name)/wait_time(name)`，保持兼容。
    # 【为什么从 type 取方法而不是 getattr(instance, ...)】测试/外部常把
    #   `_rate_limiter` 换成 MagicMock 或只实现 check(name) 的旧桩；getattr 对
    #   MagicMock 会返回一个自动生成的“永远可调用”属性 ⇒ 旧断言
    #   `limiter.check.assert_called_once_with(...)` 会被绕过。按类查找只认
    #   真正声明了该方法的新限流器，旧桩/MagicMock 一律走原 check(name) 路径。
    # 【2026-12-17 Owner：不用提醒模型，从机制上吸收】真实 RateLimiter 的
    #   `wait_for_tool_call` 在桶空时于本次工具调用线程内**有界等待**（默认 ≤12s，
    #   env CP_TOOL_RATE_WAIT_MAX，0=旧行为立即拒）并按 retry_after 重试；只有等满
    #   预算仍拿不到令牌才把限流错误返回给模型。旧桩/MagicMock 没有该方法 ⇒ 保持
    #   原来的即时判定路径（测试语义不变）。
    _rate_wait_hook = (getattr(_rate_limiter, "wait_for_tool_call", None)
                       if callable(getattr(type(_rate_limiter), "wait_for_tool_call", None))
                       else None)
    _rate_waited = 0.0
    if callable(_rate_wait_hook):
        _rate_result = _rate_wait_hook(name, params)
        _rate_allowed = bool(_rate_result.get("allowed"))
        wait = float(_rate_result.get("retry_after") or 0.0)
        _rate_waited = float(_rate_result.get("waited") or 0.0)
        if _rate_allowed and _rate_waited > 0:
            logger.info("[%s] 工具限流自动等待 %.2fs 后放行: %s",
                        trace_id, _rate_waited, name)
    else:
        _rate_check = (getattr(_rate_limiter, "check_tool_call", None)
                       if callable(getattr(type(_rate_limiter), "check_tool_call", None))
                       else None)
        _rate_allowed = (_rate_check(name, params) if callable(_rate_check)
                         else _rate_limiter.check(name))
        wait = 0.0
        if not _rate_allowed:
            _rate_wait_fn = (getattr(_rate_limiter, "wait_time_tool_call", None)
                             if callable(getattr(type(_rate_limiter), "wait_time_tool_call", None))
                             else None)
            wait = (_rate_wait_fn(name, params) if callable(_rate_wait_fn)
                    else _rate_limiter.wait_time(name))
    if not _rate_allowed:
        # 【观测缺口 2026-12-16】被限流的调用此前在入口日志之前直接 return，日志里
        #   只看到模型的工具调用、看不到拒绝记录，也读不到是哪个桶挡的。现在打一条
        #   WARNING（带 trace/工具/分类/确认级/retry_after，不记参数值）+ 限流指标
        #   （在 rate_limiter._check_old 里记 yunshu_rate_limit_trigger_total）。
        _rate_category = ""
        _rate_level = ""
        _rate_classes = (getattr(_rate_limiter, "rate_classes_for", None)
                         if callable(getattr(type(_rate_limiter), "rate_classes_for", None))
                         else None)
        if callable(_rate_classes):
            try:
                _rate_category, _rate_level = _rate_classes(name, params)
            except Exception:  # noqa: BLE001 观测字段失败不影响拒绝结果
                _rate_category, _rate_level = "", ""
        logger.warning(
            "[%s] 工具限流拒绝: %s（category=%s, level=%s, retry_after=%.1fs）—— 未执行，返回退避提示",
            trace_id, name, _rate_category or "?", _rate_level or "-", wait)
        return {"ok": False, "error": f"调用频率过高，请稍后重试", "retry_after": round(wait, 1)}

    # ── 工具层并发额度（C2 背压第二道）──────────────────────────────────
    # 【为什么在这里】本函数是工具分发的**唯一汇聚点**（见上文），把额度加在这一层
    #   就一次覆盖所有调用方（tool_calling 的 _execute_safe、orchestrator 直连、
    #   以及未来新增入口），不必逐个业务工具去补。
    # 【与 check() 的分工】`check(name)` 走 `_check_old` 只判**速率**（分类桶 + 确认级
    #   桶），不占并发额度（Q8 第 4 节实测：`_acquire_concurrent()` 在生产无调用者）；
    #   这里显式 acquire，并在 try/finally 里 release ⇒ **未知工具（下方 raise）、
    #   handler 抛异常、执行超时**三条路径都必然归还，额度不泄漏。
    # 【失败姿态】拿不到额度即**拒绝**（strategy=REJECT，不排队）：工具调用是同步调用，
    #   静默排队会把 waitress 线程一起钉住（Q8 P3）。
    # 【可回滚】`CP_TOOL_CONCURRENCY_GATE=0` ⇒ `concurrency_gate=False` ⇒ 本段整支跳过。
    _concurrency_gate_on = bool(getattr(_rate_limiter, "concurrency_gate", False))
    if _concurrency_gate_on and not _rate_limiter.acquire_concurrent():
        logger.warning("[%s] 工具并发额度已满（上限 %s）⇒ 拒绝本次调用: %s",
                       trace_id, getattr(_rate_limiter, "max_concurrent", "?"), name)
        return {"ok": False, "error": "工具并发调用过多，请稍后重试", "retry_after": 1.0}
    try:
        tool = _registry.get(name)
        if not tool:
            # 尝试通过发现服务自动获取
            if _discovery_service:
                try:
                    logger.info(f"[工具] '{name}' 未找到，尝试自动发现...")
                    result = _discovery_service.on_tool_not_found(name, params)
                    if result.get("acquired"):
                        logger.info(f"[工具] 自动获取成功: '{name}'")
                        tool = _registry.get(name)
                except Exception as de:
                    logger.debug(f"[工具] 自动发现失败: {de}")

            if not tool:
                raise ToolError(f"未知工具: '{name}'，可用工具: {list_tools()}")

        # 操作追踪（可选）
        if _action_tracker:
            target = str(params.get("path", params.get("url", params.get("target", ""))))
            _action_tracker.start_action(name, params, target)

        # 关键工具：额外追踪信息
        if name == "web_search":
            query_preview = str(params.get("query", ""))[:100]
            engine = params.get("engine", "auto")
            logger.info(f"[{trace_id}] 调用工具: {name}, 查询: {query_preview}, 引擎: {engine}")
        elif name == "shell_execute":
            cmd_preview = str(params.get("command", ""))[:100]
            logger.info(f"[{trace_id}] 调用工具: {name}, 命令: {cmd_preview}")
        else:
            logger.info(f"[{trace_id}] 调用工具: {name}, 参数: {params}")

        start = time.time()
        try:
            # ── 超时上界（TASK-08 子工作流 D / E1j · E15）────────────────────────
            # 【为什么必须在这里】`call()` 是工具分发的**唯一汇聚点**（见本节上文），
            # 因此把上界加在这一层，等于一次性覆盖所有调用方（tool_calling 的
            # `_execute_safe`、orchestrator 直连、以及任何未来新增入口），
            # 不必逐个业务工具去补 —— 逐个补必然漏，漏掉的那个就是永久阻塞点。
            #
            # 【为什么是"兜底"而不是"主判定"】各工具自己**已经有**更精细的内部超时
            # （shell 120 / git 120 / lint 600 / test 900，见各模块 schema 自述）。
            # 本层不替代它们，只封住它们**没有**覆盖的情形：handler 自身挂死、
            # 或其内部超时机制失效（`code_tools` 的「不设置则不限时」即此类）。
            # 默认上界（1800s）严格高于全部既有自述上限，故不裁掉任何既有契约。
            #
            # 【降级】开关读不到 / 模块导入失败 ⇒ 上界为 0（不限）＝ 旧行为，
            # 保证新模块的任何问题都不会让工具调用链断掉（D4/D2）。
            try:
                from agent.timeout_budget import (
                    call_with_timeout, resolve_tool_handler_timeout,
                    timeout_error_payload,
                )
                _handler_timeout = resolve_tool_handler_timeout(tool, params)
            except Exception:  # noqa: BLE001  上界机制自身故障 ⇒ 退化为旧行为
                _handler_timeout = 0.0

            # ── §4.6 Saga：破坏性操作的三阶段账本（**本次接线补齐**）──────
            # 【为什么接在这里】本行是工具 handler 的**唯一执行点**；把账本开在
            #   "执行前、执行后"两侧，prepare/execute/confirm 三条 journal 才真正落盘。
            # 【不改变可执行性】_saga_begin_for_tool 失败返回 None，且 abort/confirm
            #   全程 best-effort —— 账本故障绝不让一次原本可用的写操作失败。
            _saga = _saga_begin_for_tool(name, params, trace_id)
            _ok, _outcome = call_with_timeout(
                tool["handler"], _handler_timeout, kwargs=params, label=name,
            )
            if not _ok:
                duration = time.time() - start
                _update_health(name, False, duration)
                if _saga is not None:
                    try:
                        _saga.abort("timeout: 工具执行超过上界 %.1fs" % _handler_timeout)
                    except Exception as _sg_err:  # noqa: BLE001
                        logger.debug("[Saga] abort 失败（不影响超时返回）: %s", _sg_err)
                logger.error("[%s] 工具执行超时: %s — 上界 %.1fs",
                             trace_id, name, _handler_timeout)
                if _action_tracker:
                    _action_tracker.finish_action("timeout", f"上界 {_handler_timeout:.1f}s")
                # 返回**结构化**错误而非抛异常：超时是"可预期的资源耗尽"，
                # 上层（LLM 循环）应能读到它并换策略，而不是把整轮对话打断。
                return timeout_error_payload(name, _handler_timeout)
            result = _outcome

            # ── E0-4 治理小件：重复调用提醒 `_repeat`（命中提醒点才加字段）────────
            # 放在 handler 返回之后、污点打标/spill 之前：提醒也是模型要读的结果内容，
            # 应一起进 spill 的落盘文本。治理旁路失败只记 debug（不改工具可用性）。
            try:
                from agent.tools.governance import annotate_result as _annotate
                _annotate(name, params, result)
            except Exception as _gov_err:  # noqa: BLE001
                logger.debug("[%s] governance 跳过: %s", trace_id, type(_gov_err).__name__)

            if _saga is not None:
                try:
                    _saga.confirm(result=result)
                except Exception as _sg_err:  # noqa: BLE001
                    logger.debug("[Saga] confirm 失败（不影响工具结果）: %s", _sg_err)

            duration = time.time() - start
            _update_health(name, True, duration)

            # 关键工具：记录返回信息
            if name == "web_search":
                if isinstance(result, dict):
                    result_count = len(result.get("results", []))
                    logger.info(f"[{trace_id}] 工具返回: {name} → 结果数: {result_count}")
                else:
                    logger.info(f"[{trace_id}] 工具返回: {name} → {str(result)[:200]}")
            elif name == "shell_execute":
                if isinstance(result, dict):
                    exit_code = result.get("returncode", result.get("code", "?"))
                    output_size = len(str(result.get("stdout", result.get("output", ""))))
                    logger.info(f"[{trace_id}] 工具返回: {name} → 退出码: {exit_code}, 输出大小: {output_size}")
                else:
                    logger.info(f"[{trace_id}] 工具返回: {name} → {str(result)[:200]}")
            else:
                logger.info(f"[{trace_id}] 工具返回: {name} → {str(result)[:200]}")

            # 完成操作追踪
            if _action_tracker:
                _action_tracker.finish_action("completed", str(result)[:200])
                if any(k in name for k in ["http", "fetch", "search", "api", "browse"]):
                    access_type = "network"
                elif any(k in name for k in ["read", "write", "list", "delete", "rename", "copy"]):
                    access_type = "file"
                else:
                    access_type = "sensor"
                _action_tracker.log_access(access_type, target or name, name, "allowed")

            # ── E0-3 每轮 workspace 变更快照（只对会改工作区的工具，成功后后台抓）──
            # 去抖/单飞都在 checkpoint 模块内；这里只做「是否排入」的判定，
            # 快照异常只记 debug（旁路，绝不影响工具返回）。
            try:
                from agent.context.checkpoint import maybe_snapshot as _maybe_snapshot
                if isinstance(result, dict) and result.get("ok"):
                    _maybe_snapshot(name)
            except Exception as _cp_err:  # noqa: BLE001
                logger.debug("[%s] checkpoint 跳过: %s", trace_id, type(_cp_err).__name__)

            # ── 外来文本污点标记（TASK-07 机制 1 的结果侧接线）────────────────
            # 位置：**handler 返回之后、结果交给调用方之前** —— 这是"数据进入上下文
            # 之前"的唯一可靠时点（调用方拿到结果后会立刻拼进消息）。
            # 详见 `agent/guardrails/untrusted_ingest.py`。
            mark_result_foreign(name, result)

            # ── E0-2③ 图片 offload（先于 spill：base64 先换成占位，spill 才看得到小信封）──
            # 位置同 spill：handler 返回之后、交给调用方之前。一次 browser_screenshot 的
            # base64 可达 50 万字符（比整个上下文窗口还大），这里落盘到 agent/data/images/
            # 并回 {image_offloaded, image_locator, ...}；再读走 read_spill(locator=image:...)。
            # 失败姿态：只记 debug、原样返回（内容保全不能反过来让工具调用失败）。
            try:
                from agent.context.image_offload import offload_result as _image_offload
                _offloaded = _image_offload(name, result)
                if _offloaded is not None:
                    result = _offloaded
            except Exception as _img_err:  # noqa: BLE001
                logger.debug("[%s] 图片 offload 跳过: %s", trace_id, type(_img_err).__name__)

            # ── E0-2 大输出 spill（唯一汇聚点，覆盖所有调用方）─────────────────
            # 位置：handler 返回之后、交给调用方之前。超阈值的结果落盘为
            # `agent/data/spill/<id>.txt`，这里只回 {spilled, locator, preview}；
            # 模型需要细节时调 read_spill(locator=..., offset=..., limit=...) 分段取。
            # 失败姿态：spill 自身异常只记 debug、**原样返回结果**（内容保全机制不能反过来
            # 让工具调用失败）；`read_spill` 自身不 spill（防递归）。
            _spilled = False
            try:
                from agent.context.spill import spill_result as _spill_result
                _spilled_result = _spill_result(name, result)
                if _spilled_result is not None:
                    result = _spilled_result
                    _spilled = True
                    # 【污点账不能因为 spill 掉线】上面已按原文打标；模型看到的是**预览**
                    # （原文子串）。摘要按片段算，预览的切片边界不同 ⇒ 可能匹配不上，
                    # 所以对预览再打一次（classify 对非外来工具返回空串，幂等无害）。
                    try:
                        mark_result_foreign(name, {"content": _spilled_result.get("preview") or ""})
                    except Exception:  # noqa: BLE001  打标是旁路
                        pass
            except Exception as _spill_err:  # noqa: BLE001
                logger.debug("[%s] spill 跳过: %s", trace_id, type(_spill_err).__name__)

            # ── E0-2 ② 结果裁剪（spill 之后的第二道；超阈值留头 70% / 尾 30%）──────
            # 与 spill 分工：spill 保全全文（可 read_spill 取回），pruner 直接裁中段
            # （要细节请用更窄参数重跑）。被 spill 吸收的结果已是小信封，不再裁。
            # 失败姿态同 spill：裁剪异常只记 debug，原样返回结果。
            try:
                if not _spilled:
                    from agent.context.tool_result_pruner import (
                        prune_result as _prune_result,
                    )
                    result, _prune_meta = _prune_result(name, result)
                    if _prune_meta.get("pruned"):
                        logger.info("[%s] 工具结果已裁剪 %d 字符（阈值 %d）",
                                    trace_id, _prune_meta.get("removed_chars", 0),
                                    _prune_meta.get("limit", 0))
            except Exception as _prune_err:  # noqa: BLE001
                logger.debug("[%s] 结果裁剪跳过: %s", trace_id, type(_prune_err).__name__)

            # ── P2 PostToolUse 本地钩子（默认关闭：data/tool_hooks.json enabled=true 才执行）──
            # 放在结果交给调用方之前的唯一汇聚点；钩子异常/超时绝不改变工具返回值。
            try:
                from agent.tool_hooks import run_post_tool_use as _run_post_hooks
                _run_post_hooks(name, params, result, ok=True,
                                duration_ms=(time.time() - start) * 1000.0)
            except Exception as _hook_err:  # noqa: BLE001
                logger.debug("[%s] tool hooks 跳过: %s", trace_id, type(_hook_err).__name__)

            return result
        except Exception as e:
            duration = time.time() - start
            _update_health(name, False, duration)
            logger.error(f"[{trace_id}] 工具执行失败: {name} — {e}")

            # 操作追踪失败
            if _action_tracker:
                _action_tracker.finish_action("failed", str(e)[:200])

            # P2 PostToolUse 钩子（失败路径同样通知；钩子自身异常不影响原始错误）
            try:
                from agent.tool_hooks import run_post_tool_use as _run_post_hooks
                _run_post_hooks(name, params, {"error": str(e)[:500]}, ok=False,
                                duration_ms=(time.time() - start) * 1000.0)
            except Exception:  # noqa: BLE001
                pass

            raise ToolError(f"工具 '{name}' 执行失败: {e}") from e
    finally:
        if _concurrency_gate_on:
            _rate_limiter.release()


def call(*args, **params) -> Any:
    """调用指定工具（任务台账 Phase 1 步骤挂钩；台账关闭/无任务上下文时直通）。

    注意：只把「导入 hooks」包在 try 里；_call_impl 的任何异常原样向上抛，
    绝不在异常路径重试一次 _call_impl（避免重复副作用）。
    """
    try:
        from agent.tasks import hooks as _task_hooks
    except Exception:  # noqa: BLE001
        return _call_impl(*args, **params)
    return _task_hooks.tool_step_wrapper(_call_impl, args, params)


def list_tools() -> list[dict]:
    """列出所有已注册的工具（带缓存）"""
    global _list_tools_cache
    if _list_tools_cache["version"] != _registry_version:
        _list_tools_cache = {
            "version": _registry_version,
            "data": [
                {"name": t["name"], "description": t["description"]}
                for t in _registry.values()
            ],
        }
    return _list_tools_cache["data"]


def get_handler(name: str):
    """取已注册工具的处理函数（未注册返回 None）。

    【为什么需要】`list_tools()` 只投影 name/description（缓存友好，也不把可调用对象
    泄漏出去）；但可调用性标注要知道"这个工具到底有没有执行器"。动态工具（吞噬登记）
    没有静态注册点、只有运行时 handler，标注侧必须能取到它，否则新工具一律被判
    「无执行器 ❌ 不可调用」——比"没有徽章"更误导。
    """
    entry = _registry.get(str(name or ""))
    return entry.get("handler") if entry else None


def list_tools_by_source(source: str) -> list[dict]:
    """按来源列出工具

    Args:
        source: 来源标识（如 SOURCE_PLUGIN）

    Returns:
        匹配的工具列表
    """
    return [
        {"name": t["name"], "description": t["description"]}
        for t in _registry.values()
        if t.get("source") == source
    ]


def unregister_by_source(source: str, source_id: str | None = None) -> int:
    """按来源注销工具组

    用于插件卸载/MCP 断连时批量清理。

    Args:
        source: 来源标识
        source_id: 来源标识符（可选，指定则只注销特定来源实例的工具）

    Returns:
        注销的工具数量
    """
    global _registry_version
    to_remove = [
        name for name, t in _registry.items()
        if t.get("source") == source
        and (source_id is None or t.get("source_id") == source_id)
    ]
    for name in to_remove:
        del _registry[name]
    if to_remove:
        _registry_version += 1
        logger.info(f"按来源注销 {len(to_remove)} 个工具: source={source}, source_id={source_id}")
    return len(to_remove)


def _internal_tool_names() -> frozenset:
    """取"内部工具"名单（`data/tool_definitions/*.yaml` 里 `internal: true` 的工具）

    【不易】任何异常都降级为空集（即不隐藏任何工具）——宁可多暴露，不可因
            YAML 读取失败而把工具静默藏掉，让问题隐形。
    【变易】名单来自 YAML，是数据；随 `_registry_version` 失效重算。
    """
    global _internal_cache
    if _internal_cache["version"] == _registry_version:
        return _internal_cache["data"]
    names: frozenset = frozenset()
    try:
        from agent.lines.models import load_tool_meta
        names = frozenset(n for n, m in load_tool_meta().items() if m.internal)
    except Exception as e:  # noqa: BLE001
        logger.debug("[工具] 内部工具名单加载失败（不隐藏任何工具）: %s", e)
    _internal_cache = {"version": _registry_version, "data": names}
    return names


def _non_callable_names() -> frozenset:
    """取"声明为不可被 LLM 调用"的工具名（`data/tool_definitions/*.yaml` 的可调用性声明）

    【不易】任何异常都降级为空集（即不额外隐藏任何工具）——宁可多暴露，不可因 YAML
            读取失败把工具静默藏掉（与 `_internal_tool_names` 同一纪律）。
    【变易】`CP_TOOL_CALLABILITY_ENFORCE` 取 0/false/no/off ⇒ 退回"只隐藏 internal"。
    """
    global _callability_cache
    if _callability_cache["version"] == _registry_version:
        return _callability_cache["data"]
    names: frozenset = frozenset()
    if str(os.environ.get(_CALLABILITY_ENFORCE_ENV, "1")).strip().lower() \
            not in _CALLABILITY_DISABLED_VALUES:
        try:
            from agent.lines.callability import non_callable_tool_names
            names = non_callable_tool_names()
        except Exception as e:  # noqa: BLE001
            logger.debug("[工具] 可调用性声明加载失败（不额外隐藏工具）: %s", e)
    _callability_cache = {"version": _registry_version, "data": names}
    return names


#: 声明层停用集合缓存（键 = 注册表版本 + 工具目录 mtime/size）
#: 停止/恢复停用要改 YAML，YAML 改动不碰注册表版本 ⇒ 与"停用后需重启"的约定一致。
_DISABLED_NAMES_CACHE: dict = {"key": None, "data": frozenset()}
#: UI「启用/停用」开关的落盘位置（plugins/skills.py 写、本模块读）
TOOLS_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data", "tools_config.json")
_TOOL_STATES_CACHE: dict = {"key": None, "data": {}}


def runtime_tool_states() -> dict:
    """UI 开关的运行时状态（工具名 → 是否启用；按文件 mtime 缓存）。

    【为什么由 agent.tools 自己读】写入口在 plugins/skills.py（data/tools_config.json），
    而「模型可见集」在 get_tool_defs() —— 两边各自为政时，UI 停用就是**装饰性的**
    （2026-10-27 实测：页面显示停用、模型照样看得见）。这里读同一份文件，口径对齐。
    """
    global _TOOL_STATES_CACHE
    try:
        st = os.stat(TOOLS_CONFIG_PATH)
    except OSError:
        return {}
    key = (st.st_mtime_ns, st.st_size)
    if _TOOL_STATES_CACHE["key"] == key:
        return _TOOL_STATES_CACHE["data"]
    try:
        with open(TOOLS_CONFIG_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    states = raw.get("tool_states") if isinstance(raw, dict) else {}
    data = {str(k): bool(v) for k, v in (states or {}).items()}
    _TOOL_STATES_CACHE = {"key": key, "data": data}
    return data


def tool_enabled(name: str, declared: bool = True) -> bool:
    """**生效**的启用状态：UI 开关优先，其次 YAML 声明。

    停用观察的两种写法都支持：
      · YAML enabled: false（声明层默认值，入库）；
      · UI 开关写 data/tools_config.json（运行期覆盖，不改仓库）。
    """
    return runtime_tool_states().get(str(name), bool(declared))


def _declared_disabled_names() -> frozenset:
    """声明层 `enabled: false` 的工具（"停用观察"必须真的从模型可见集里消失）

    【为什么必须补这一层（实测）】UI 的「停用」只写 `data/tools_config.json`，
    而 `get_tool_defs()` 只看 internal / llm_callable，**根本不读它** ⇒ 停用是装饰性的：
    页面显示"停用"，模型照样看得见、照样会调用。把 YAML 的 `enabled: false` 接进来后，
    "停用"才是一个可观察、可回滚的动作（改回 true 即恢复）。
    """
    global _DISABLED_NAMES_CACHE
    try:
        from agent.lines import callability as _call
        root = _call.TOOL_DEFS_DIR
        st = os.stat(root)
        # 键里必须带 root：测试会把 callability.TOOL_DEFS_DIR 指到 tmp，若只按
        # persistence.TOOL_DEFS_DIR 的 stat 建键，就会出现"另一套目录的缓存命中"。
        # 还要带 UI 开关文件的 mtime：否则在界面点「停用」要重启才生效。
        try:
            _cfg = os.stat(TOOLS_CONFIG_PATH)
            cfg_key = (_cfg.st_mtime_ns, _cfg.st_size)
        except OSError:
            cfg_key = None
        key = (_registry_version, str(root), st.st_mtime_ns, st.st_size, cfg_key)
        if _DISABLED_NAMES_CACHE["key"] == key:
            return _DISABLED_NAMES_CACHE["data"]
    except (OSError, ImportError):
        root, key = None, None
    try:
        # 用 callability 里按"逐文件指纹"缓存的集合（命中只需 94 次 stat）：
        # 这是 `get_tool_defs(whitelist=...)` 的每轮热路径，不能每次 deepcopy 94 份文档。
        from agent.lines.callability import disabled_tool_names
        yaml_disabled = set(disabled_tool_names(root) or ())
        states = runtime_tool_states()
        # YAML 停用可被 UI 显式 re-enable（true）；UI 显式停用（false）也生效。
        out = {n for n in yaml_disabled if states.get(n) is not True}
        out |= {n for n, enabled in states.items() if not enabled}
        data = frozenset(out)
        _DISABLED_NAMES_CACHE = {"key": key, "data": data}
        return data
    except Exception as e:  # noqa: BLE001 声明读不到时不得让工具面整体消失
        logger.debug("[工具] 停用声明加载失败（不额外隐藏工具）: %s", e)
        return frozenset()


def declared_disabled_tool_names() -> frozenset:
    """声明层 `enabled: false` 的工具名（**公开入口**，供 REST/UI 复用）。

    【为什么需要公开】工具集页的「启用/停用」必须与「模型可见集」同一口径，
    否则「停用观察」是装饰性的。2026-10-29 实测：`schedule_task` 的 YAML 是
    `enabled: false`（模型已看不见），但 `/api/tools/config` 仍报 `enabled: true`
    —— 页面显示「启用」，与真实生效状态相反。REST 侧改读这份集合即对齐。
    """
    return _declared_disabled_names()


def _hidden_tool_names() -> frozenset:
    """不给模型看的工具名 = 内部工具 ∪ 声明为不可被 LLM 调用的工具 ∪ 声明停用的工具"""
    return (_internal_tool_names() | _non_callable_names()
            | _declared_disabled_names())


def registry_facts() -> dict[str, dict]:
    """当前注册表里每个工具的**事实**（供可调用性清单与诊断读，不涉及策略）

    返回 `{工具名: {"schema_registered": bool, "host_executor": str,
                    "source": str, "module": str}}`：
      - `schema_registered`：注册时**真的**给了 schema（而非 `get_tool_defs` 兜的
        空壳 `{"type":"object","properties":{}}` —— 那种情况模型不知道参数名）；
      - `host_executor`：`模块:函数` 形态的执行入口；
      - `source`：内置 / 插件 / MCP / 生成 / 市场（见 SOURCE_* 常量）。
    """
    facts: dict[str, dict] = {}
    for name, tool in _registry.items():
        handler = tool.get("handler")
        module = str(getattr(handler, "__module__", "") or "")
        qual = str(getattr(handler, "__qualname__", "") or getattr(handler, "__name__", ""))
        facts[name] = {
            "schema_registered": bool(tool.get("schema")),
            "host_executor": f"{module}:{qual}" if module and qual else "",
            "module": module,
            "source": str(tool.get("source") or SOURCE_BUILTIN),
        }
    return facts


def get_tool_defs(whitelist: list[str] | None = None) -> list[dict]:
    """获取工具定义的 OpenAI/Anthropic 格式列表（带缓存）

    不给模型看的工具**不会**出现在返回结果里（模型看不见），但它们仍在 `_registry`
    中，`call()` 依旧可以按名调用。有两类被隐藏：
      1. `internal: true` 的内部工具（保留注册供后台链路按名调用）；
      2. 声明为不可被 LLM 调用的工具（`llm_callable: false` / `callable_mode: manual`
         / 被权限策略拒绝，见 `agent/lines/callability.py`）。

    Args:
        whitelist: 允许返回的工具名称列表，None 表示全部

    Returns:
        OpenAI-compatible tool definitions list
    """
    hidden = _hidden_tool_names()
    # 无白名单时使用缓存
    if whitelist is None:
        global _get_tool_defs_cache
        if _get_tool_defs_cache["version"] != _registry_version:
            defs = []
            for name, tool in _registry.items():
                if name in hidden:
                    continue
                schema = tool.get("schema", {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": True,
                })
                defs.append({
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": tool["description"],
                        "parameters": schema,
                    }
                })
            _get_tool_defs_cache = {
                "version": _registry_version,
                "data": defs,
            }
        return _get_tool_defs_cache["data"]

    # 有白名单时不使用缓存，实时计算
    defs = []
    for name, tool in _registry.items():
        if whitelist and name not in whitelist:
            continue
        if name in hidden:
            continue
        schema = tool.get("schema", {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        })
        defs.append({
            "type": "function",
            "function": {
                "name": name,
                "description": tool["description"],
                "parameters": schema,
            }
        })
    return defs


def get_tool_schema(name: str) -> dict | None:
    """获取指定工具的 JSON Schema

    Args:
        name: 工具名称

    Returns:
        工具参数的 JSON Schema，如果工具不存在则返回 None
    """
    tool = _registry.get(name)
    if not tool:
        return None
    return tool.get("schema", {
        "type": "object",
        "properties": {},
        "additionalProperties": True,
    })


def sync_web_search_engines(engine_names: list[str], search_engine=None) -> bool:
    """同步 web_search 工具的可用搜索引擎列表（动态更新 enum）

    当搜索引擎新增/删除时调用，让 LLM 知道哪些引擎可以用。

    Args:
        engine_names: 可用的搜索引擎名称列表
        search_engine: 可选的 SearchEngine 实例，传入后自动过滤不可用的引擎

    Returns:
        bool: 是否成功更新
    """
    tool = _registry.get("web_search")
    if not tool:
        logger.warning("[工具] web_search 工具未注册，无法同步引擎列表")
        return False

    # 如果传入了 SearchEngine 实例，过滤出真正可用的引擎
    if search_engine is not None:
        try:
            available = search_engine.get_available_engines()
            engine_names = [
                e["name"] for e in available
                if e.get("enabled", True)
                and (not e.get("needs_key") or e.get("configured"))
            ]
        except Exception:
            pass  # 回退到传入的 engine_names

    if not engine_names:
        engine_names = []  # 至少为空列表

    schema = tool.get("schema", {})
    props = schema.get("properties", {})
    engine_prop = props.get("engine")
    if engine_prop is None:
        logger.warning("[工具] web_search 工具的 engine 参数不存在")
        return False

    engine_prop["enum"] = engine_names
    engine_prop["description"] = (
        f"搜索引擎名称（可选）。可用引擎: {', '.join(engine_names)}。"
        "不指定则按优先级自动选择"
    )
    global _registry_version
    _registry_version += 1
    logger.info(f"[工具] web_search 引擎 enum 已同步: {engine_names}")
    return True


def get_health_status() -> dict:
    """获取所有工具的健康状态

    Returns:
        dict: {
            "tools": {tool_name: {last_call_time, last_ok, last_duration, call_count, error_count}},
            "overall_score": int (0-100),
            "total_tools": int,
            "healthy_tools": int,
        }
    """
    tools_health = dict(_tool_health)
    total = len(tools_health)

    if total == 0:
        return {
            "tools": {},
            "overall_score": 100,
            "total_tools": 0,
            "healthy_tools": 0,
        }

    healthy_count = sum(1 for h in tools_health.values() if h["last_ok"])
    # 计算整体评分: 基于健康工具比例和错误率
    total_calls = sum(h["call_count"] for h in tools_health.values())
    total_errors = sum(h["error_count"] for h in tools_health.values())

    if total_calls == 0:
        # 尚未有任何调用，返回完美评分
        overall_score = 100
    else:
        error_rate = total_errors / total_calls
        healthy_ratio = healthy_count / total
        # 加权评分: 健康比例占 70%，错误率占 30%
        overall_score = int(healthy_ratio * 70 + (1 - error_rate) * 30)
        overall_score = max(0, min(100, overall_score))

    return {
        "tools": {
            name: {
                "last_call_time": h["last_call_time"],
                "last_ok": h["last_ok"],
                "last_duration": round(h["last_duration"], 4),
                "call_count": h["call_count"],
                "error_count": h["error_count"],
            }
            for name, h in tools_health.items()
        },
        "overall_score": overall_score,
        "total_tools": total,
        "healthy_tools": healthy_count,
    }


def clear():
    """清空工具注册表（主要用于测试）"""
    global _registry_version, _list_tools_cache, _get_tool_defs_cache, _callability_cache
    _registry.clear()
    _registry_version += 1
    _list_tools_cache = {"version": -1, "data": None}
    _get_tool_defs_cache = {"version": -1, "data": None}
    _callability_cache = {"version": -1, "data": frozenset()}
    _tool_health.clear()


# ════════════════════════════════════════════════════════════
#  动态工具持久化入口（薄转发到 agent.tools.persistence）
# ════════════════════════════════════════════════════════════
# 【为什么转发而不实现在这里】
#   lifecycle_manager.py:1005-1012 一直调用本模块的
#   init_dynamic_tools_persistence / load_dynamic_tools，但这两个名字此前**不存在**，
#   于是每次启动都 AttributeError → 被 except 吞成 warning ⇒ 自生成的工具重启即失。
#   实现放在独立模块（persistence.py）便于单独测试与替换，这里只做转发保持调用口径。

def init_dynamic_tools_persistence(index_path: str | None = None) -> str:
    """初始化动态工具持久化（见 agent.tools.persistence 模块文档）"""
    from agent.tools.persistence import init_dynamic_tools_persistence as _f
    return _f(index_path)


def load_dynamic_tools() -> int:
    """加载全部持久化的动态工具，返回成功加载数"""
    from agent.tools.persistence import load_dynamic_tools as _f
    return _f()


def persist_dynamic_tool(name: str, description: str = "",
                         schema: dict | None = None, **kwargs) -> bool:
    """登记动态工具并补写治理声明 YAML（见 persistence.ensure_yaml_definition）"""
    from agent.tools.persistence import persist_dynamic_tool as _f
    return _f(name, description, schema, **kwargs)
