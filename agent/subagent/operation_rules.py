"""子代理工具名 → Actor 矩阵操作 的唯一映射/派生（2026-12-26 Phase 0 下沉）

背景：原先把 ``_TOOL_OPERATION_RULES`` / ``_derive_tool_operation_rules`` /
``_all_tool_operation_rules`` 放在 ``agent/subagent/toolset.py``。但
``readonly_policy.is_scoped_memory_tool`` 需要这张总表，而 ``toolset`` 又在模块级导入
``readonly_policy``，于是形成 ``readonly_policy → toolset`` 的循环依赖（架构规则
``no_circular_dependency`` 红，2026-12-26 定时「可观测性质量保障」失败）。
把纯规则与派生下沉到本模块后：``toolset`` 与 ``readonly_policy`` 都只依赖本模块，无循环。

依赖纪律：只依赖 ``agent.security.actor_matrix``（纯表 + 纯函数，零内部依赖）；
``agent.lines.models`` 在函数内惰性导入，import 期不触碰执行器/通道/工具层。
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

from agent.security.actor_matrix import (
    OP_APPROVE,
    OP_DENY,
    OP_FORCE_STAGE,
    OP_MODIFY_POLICY,
    OP_REMOVE_SOURCE,
    OP_SUBMIT_APPROVAL,
    OP_SWITCH_FORGE,
    OP_VIEW_MEMORY,
    OP_VIEW_PANEL,
    OP_VIEW_TRACE,
    OP_WRITE_MEMORY,
)

logger = logging.getLogger(__name__)

#: 工具名（规范化后）→ §7.0 矩阵操作
#: 为什么用映射而不是复制一张「禁列表」：矩阵是唯一权威，映射只是**寻址**。
TOOL_OPERATION_RULES: Dict[str, str] = {
    # ── 记忆读写（§5.7 机制 3 点名：不含记忆读写）──
    "memory.read": OP_VIEW_MEMORY,
    "memory.recall": OP_VIEW_MEMORY,
    "memory.search": OP_VIEW_MEMORY,
    "memory.query": OP_VIEW_MEMORY,
    "memory.list": OP_VIEW_MEMORY,
    "memory.write": OP_WRITE_MEMORY,
    "memory.forget": OP_WRITE_MEMORY,
    "memory.delete": OP_WRITE_MEMORY,
    "memory.update": OP_WRITE_MEMORY,
    "memory.promote": OP_WRITE_MEMORY,
    # ── 轨迹/面板查看（矩阵：sub_agent ❌）──
    "trace.read": OP_VIEW_TRACE,
    "trace.query": OP_VIEW_TRACE,
    "panel.view": OP_VIEW_PANEL,
    # ── 审批权（§5.7 机制 3 点名：不含审批权；矩阵 sub_agent 不可 approve/reject）──
    "approval.approve": OP_APPROVE,
    "approval.deny": OP_DENY,
    "approval.reject": OP_DENY,
    "approval.submit": OP_SUBMIT_APPROVAL,
    # ── 核心改写（§5.7 机制 3 点名：不含核心改写）──
    # 核心改写 = 改动熔炉/策略/审批矩阵本身，按 §7.0 治理写行判定（sub_agent 全 ❌）
    "core.rewrite": OP_SWITCH_FORGE,
    "core.modify": OP_SWITCH_FORGE,
    "core.switch": OP_SWITCH_FORGE,
    "core.patch": OP_MODIFY_POLICY,
    "prompt.rewrite": OP_MODIFY_POLICY,
    "self_rewrite": OP_MODIFY_POLICY,
    # ── 治理写（矩阵 sub_agent ❌）──
    "governance.switch_forge": OP_SWITCH_FORGE,
    "governance.modify_policy": OP_MODIFY_POLICY,
    "governance.force_stage": OP_FORCE_STAGE,
    "governance.remove_source": OP_REMOVE_SOURCE,
}


def derive_tool_operation_rules() -> Dict[str, str]:
    """从 ``data/tool_definitions/*.yaml`` 派生**真实工具名** → 矩阵操作。

    判定口径（YAML 声明是唯一权威，与 ``agent.lines`` 同源）：
        - tags 含 ``memory``（且非 ``knowledge``）且 effect=read  → ``OP_VIEW_MEMORY``
        - tags 含 ``memory``（且非 ``knowledge``）且 effect=write → ``OP_WRITE_MEMORY``

    ``kb_*``（共享知识库）虽带 memory 标签但属 ``knowledge``，不纳入私人记忆硬禁。
    任何异常都返回空表（fail-closed）：静态表继续生效，绝不因读不到声明就放行。
    """
    try:  # 延迟导入：import 期不引入 agent.lines / 执行器
        from agent.lines.models import load_tool_meta
        meta = load_tool_meta()
    except Exception as e:  # noqa: BLE001 派生失败 ⇒ 退回静态表（不放行）
        logger.warning("[Toolset] 受保护工具表派生失败，仅用静态表（fail-closed）: %s", e)
        return {}

    derived: Dict[str, str] = {}
    for name, m in meta.items():
        tags = {str(t).strip().lower() for t in (m.tags or ())}
        if "memory" not in tags or "knowledge" in tags:
            continue
        if m.effect == "read":
            derived[name] = OP_VIEW_MEMORY
        elif m.effect == "write":
            derived[name] = OP_WRITE_MEMORY
        else:
            logger.debug("[Toolset] 记忆类工具 %s 的 effect=%s 未映射（不猜）", name, m.effect)
    return derived


#: 派生表缓存（None = 尚未计算；供 readonly_policy 侧调用 use；toolset 侧另有自己的缓存）
_RULES_CACHE: Optional[Dict[str, str]] = None


def all_tool_operation_rules() -> Dict[str, str]:
    """合并后的「工具名 → 矩阵操作」总表（显式登记优先于派生）

    结果随进程缓存（YAML 目录是启动期产物）。仅本模块与工具集调用；
    toolset 保留自己的 ``_DERIVED_RULES_CACHE`` 以兼容既有测试的 monkeypatch。
    """
    global _RULES_CACHE
    if _RULES_CACHE is None:
        merged = derive_tool_operation_rules()
        merged.update(TOOL_OPERATION_RULES)
        _RULES_CACHE = merged
    return _RULES_CACHE
