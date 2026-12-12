"""裁剪保护 —— **高危工具永不参与裁剪**（v1.4 §7；TASK-08 E8）

## 这条判据为什么必须**只有一处**

它同时被两条真实的裁剪路径消费：

| 路径 | 落点 | 裁什么 |
|---|---|---|
| ① Schema/token 裁剪 | `agent/tool_schema_pruner.py::prune_tool_defs` | 整条 tool_def 被移除（token 预算） |
| ② 名额截断 | `agent/lines/assembler.py::assemble` 第 ⑤ 步 | 打分入选段超出 `max_tools` 的尾巴 |

若两处各写一遍 `risk in ("high", "critical")`，改阈值时**必漏一处** ——
TASK-06 的 `needs_approval` 曾在仓库里有**三份手写副本**（见
`agent/lines/models.py::needs_approval_for` 的 docstring，那次是踩过的坑）。
故判据统一在本模块，两条路径都从这里取。

## 判据（v1.4 §7 逐字，不做任何"等价替换"）

    risk >= high  **或**  confirm_level >= L2  ⇒  **不参与裁剪**

- `risk` 偏序：`low < medium < high < critical`（权威值域 `agent.lines.models.RISKS`）
- `confirm_level` 偏序：`L0 < L1 < L2 < L3`（权威值域 `agent.lines.models.CONFIRM_LEVELS`）

**为什么不用既有的 `needs_approval` 代替**：`needs_approval` =
`govern ∨ extend ∨ risk ∈ {high, critical}`，它带**平面/效果**两轴，而规格的裁剪判据是
**risk + confirm_level** 两轴。两者在实测数据上不相等（例：`compress` 是
`medium` ⇒ `needs_approval=False`，但 `effect=write` ⇒ `confirm_level=L1`；
`generate_tool` 是 `govern+critical` ⇒ 两条都命中）。把判据替换成 `needs_approval`
会让"裁剪误伤率"这个指标**测的不是规格要求的那件事** ⇒ 不做替换。

## 未知风险 ⇒ 不裁（**刻意选择**的失败方向）

拿不到元数据时（名字不在 `data/tool_definitions/*.yaml`，例如运行时注册的 MCP /
插件 / 生成工具），**不得**假设它可裁：宁可少裁一个，也不可误裁一个高危。
这是"裁剪误伤率 = 0"唯一正确的失败方向（与 `agent/lines/assembler.py` 的
fail-closed 同精神，只是方向相反：装配器拒"无法证明安全"的，裁剪器护"无法证明安全"的）。

## 显式声明可裁的逃逸口

规格允许"必须显式声明可裁"的例外。本模块把它做成**调用方传入的显式集合**
（`prunable={...}`），**不新增 YAML 字段** —— 新增字段等于给能力定义再开一个声明面，
而能力定义的权威只有 `data/tool_definitions/*.yaml` 一处（D1）；
`ToolMeta` 的字段由 TASK-04 统一管理，本任务不越界。

## 回滚

`CP_TOOLSET_PRUNE_PROTECT=0` ⇒ 退回"无保护"的旧裁剪行为（不写数据文件）。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "PROTECTED_RISKS",
    "PROTECTED_CONFIRM_RANK",
    "PROTECTED_CONFIRM_LEVELS",
    "CP_TOOLSET_PRUNE_PROTECT",
    "CP_TOOLSET_SCHEMA_TOKEN_BUDGET",
    "BudgetPlan",
    "ProtectionVerdict",
    "default_token_budget",
    "estimate_def_tokens",
    "is_prune_protected",
    "protect_enabled",
    "protection_for",
    "protection_of_meta",
    "protection_of_record",
    "lookup_protection",
    "protected_of_names",
    "plan_token_budget",
    "prune_tool_defs_for_budget",
    "tool_def_name",
    "SHADOW_LEDGER_RELPATH",
    "shadow_enabled",
    "shadow_ledger_path",
    "shadow_verdict",
    "record_shadow_observation",
    "record_round_from_steps",
    "read_shadow_observations",
]


# ════════════════════════════════════════════════════════════
#  开关（读取模式与 `agent/tool_schema_pruner.py` 的 SCHEMA_* 家族一致：
#  模块加载时一次性读、便于 monkeypatch.setattr 注入；两处都已登记进
#  `agent/settings/registry.py`（D5 零缺口守卫 `test_settings_registry.py`））
# ════════════════════════════════════════════════════════════


def _env_bool(key: str, default: bool) -> bool:
    return os.environ.get(key, "1" if default else "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, str(default)))
    except Exception:  # noqa: BLE001  非法值回退默认（默认不误伤）
        return default


#: 裁剪保护总开关（默认开）。置 0 ⇒ **退回无保护的旧裁剪行为**（回滚路径）。
#: 【为什么默认开】保护的默认方向必须是"不裁高危"；默认关等于 E8 的缺陷仍在。
CP_TOOLSET_PRUNE_PROTECT: bool = _env_bool("CP_TOOLSET_PRUNE_PROTECT", True)

#: tool schema 的 token 预算（默认 0 = **不按预算裁剪**，保持既有行为）。
#: 【为什么不给非零默认】既有生产链路从无"按 token 预算裁工具"的能力，
#: 直接给默认预算会改变线上工具集（可能把工具裁掉）。本任务补上这条**路径**
#: 并把保护规则前置；是否启用在运维侧显式声明（`CP_TOOLSET_SCHEMA_TOKEN_BUDGET=N`）。
CP_TOOLSET_SCHEMA_TOKEN_BUDGET: int = _env_int("CP_TOOLSET_SCHEMA_TOKEN_BUDGET", 0)

#: token 预算的 **shadow 模式**（默认关）：只计算「若按预算裁会裁谁」，**不真的裁**。
#: 【为什么要它】预算一旦开启就会改变线上工具集；先 shadow 跑一周，证明被裁的永远是
#: 「这一轮用不到的工具」，再真正开。shadow 时 plan 照常回填（token_pruned 仍为空），
#: 调用方/日志据此对拍。回滚 = 置 0（或删键）。
CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW: bool = _env_bool(
    "CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW", False)


def shadow_enabled() -> bool:
    """token 预算是否处于 shadow（只看不裁）"""
    return bool(CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW)


def shadow_verdict(would_drop: Iterable[Any] = (),
                   used_tools: Iterable[Any] = ()) -> Dict[str, Any]:
    """把「若按预算会裁谁」与「本轮**真的调用了**谁」对拍成一条可判读的裁决。

    【为什么需要它（2026-12-05）】shadow 的放行判据是"被裁的永远是这一轮用不到的
    工具"，但此前只能靠人眼看 `context_breakdown.tools_budget_shadow.would_drop`——
    没人知道这一轮到底用了哪些工具，判据因此不可执行、也留不下证据。
    本函数是纯函数：交集非空 ⇒ `counterexample`（这一轮真的用了会被裁的工具，
    此时置 `SHADOW=0` 会让该轮直接失去能力）；交集为空 ⇒ `safe`。

    Args:
        would_drop: 预算裁剪**若启用**会移除的工具名（shadow 账目里的 `dropped`）
        used_tools: 本轮真实执行过的工具名（来自对话工具循环）

    Returns:
        `{"used_tools": [...], "used_dropped": [...], "verdict": "safe"|"counterexample"}`
        —— 两个列表都排序，便于日志对拍与用例断言。
    """
    drop_set = {str(x).strip() for x in (would_drop or ()) if str(x).strip()}
    used_set = {str(x).strip() for x in (used_tools or ()) if str(x).strip()}
    hit = sorted(drop_set & used_set)
    return {
        "used_tools": sorted(used_set),
        "used_dropped": hit,
        "verdict": "counterexample" if hit else "safe",
    }



def protect_enabled() -> bool:
    """裁剪保护是否生效（读模块级常量，便于 monkeypatch 注入）"""
    return bool(CP_TOOLSET_PRUNE_PROTECT)


def default_token_budget() -> int:
    """默认 token 预算（≤0 = 不裁剪）"""
    try:
        return int(CP_TOOLSET_SCHEMA_TOKEN_BUDGET)
    except Exception:  # noqa: BLE001
        return 0


#: 受保护的风险档（v1.4 §7：`risk >= high`）
PROTECTED_RISKS: Tuple[str, ...] = ("high", "critical")

#: 【2026-11-29 Owner】永不裁工具：跑验证 + 交互原语。
#: 【为什么按名字保护】预算/名额不足时，这四个一旦被裁掉，模型要么无法跑测试/lint、
#: 要么无法向人提问或交付卡片 —— 损失远大于多带几个辅助工具。它们多半是 low/L0，
#: 靠 risk/confirm 推断**永远保不住**，所以单独列名单；且**优先于**"显式声明可裁"的逃逸口。
#: 【2026-12-10 加 read_spill】它是 E0-2「大输出落盘」的**唯一读回入口**：
#: 裁掉它，模型就再也读不回被自己溢出到盘上的结果 —— 用"省一点 token"换"机制自伤"，
#: 这不是权衡，是缺陷。实测（2026-12-10，同口径必须同量具）：
#:   真实分词器 tools_tokens = 9033；pruner 自己的估算 全量 = 7217、
#:   裁掉 [compress, read_spill] 后 = 6898 ⇒ 这两个只值 **~319 估算 token（≈4%）**，
#:   而窗口是 65536 ⇒ 省下的是 0.5%。为这点收益丢文件打包 + 溢出读回，明显亏。
ALWAYS_KEEP: frozenset[str] = frozenset({
    "run_tests", "run_lint", "ask_user_question", "present", "read_spill",
})

#: 受保护的确认级别序号（v1.4 §7：`confirm_level >= L2`）
PROTECTED_CONFIRM_RANK: int = 2
PROTECTED_CONFIRM_LEVELS: Tuple[str, ...] = ("L2", "L3")

#: token 估算口径：**与 `agent/context/assembler.py::estimate_tokens` 同一公式**
#: （字符数 // 3，CJK 密集场景偏保守）。这里不 import 那个模块，是为了不把上下文
#: 装配整包（含记忆/技能检索）拉进裁剪热路径 —— 公式只有一行，重复的代价远小于
#: 一条意外的重依赖链（D3）。
_CHARS_PER_TOKEN = 3


# ════════════════════════════════════════════════════════════
#  判据本体（纯函数；无 IO、无缓存、无副作用）
# ════════════════════════════════════════════════════════════


def _risk_rank(risk: Any) -> int:
    """风险档 → 序号（`low`=0 … `critical`=3）；**未知 ⇒ -1**

    值域取自 `agent.lines.models.RISKS`（单一真相源，惰性 import 避免 import 环）。
    未知返回 -1 会被 :func:`is_prune_protected` 解读为"不可判定" ⇒ **保护**。
    """
    text = str(risk or "").strip().lower()
    try:
        from agent.lines.models import RISKS  # noqa: PLC0415
        return RISKS.index(text)
    except Exception:  # noqa: BLE001  值域不可得 ⇒ 不可判定（保护）
        return -1


def _confirm_rank(level: Any) -> int:
    """确认级别 → 序号（`L0`=0 … `L3`=3）；**未知 ⇒ -1**

    值域与序号都取自 `agent.lines.models`（`CONFIRM_LEVELS` / `confirm_level_rank`），
    本模块**不复制**这张表 —— 只把"阈值 2"作为规格常量声明（`PROTECTED_CONFIRM_RANK`）。
    """
    try:
        from agent.lines.models import confirm_level_rank  # noqa: PLC0415
        return int(confirm_level_rank(str(level or "")))
    except Exception:  # noqa: BLE001
        return -1


def is_prune_protected(*, risk: Any, confirm_level: Any,
                       explicitly_prunable: bool = False,
                       name: str = "") -> bool:
    """该工具是否**不得**被裁剪（纯函数，判据的唯一实现）

    Args:
        risk: 风险档（`low/medium/high/critical`）；空/未知 ⇒ 判"受保护"
        confirm_level: 确认级别（`L0`–`L3`）；空/未知 ⇒ 判"受保护"
        explicitly_prunable: 调用方**显式声明可裁**的逃逸口；仅当它是 `True`
            时才可能返回 `False`（未知风险也不例外 —— 显式声明优先于推断）
        name: 工具名；在 `ALWAYS_KEEP` 名单里 ⇒ 无条件保护（优先于逃逸口）

    Returns:
        `True` = 不参与裁剪
    """
    if name and str(name) in ALWAYS_KEEP:
        return True
    if explicitly_prunable:
        return False
    r = _risk_rank(risk)
    c = _confirm_rank(confirm_level)
    if r < 0 or c < 0:
        # 不可判定 ⇒ 保护（见模块 docstring 的"失败方向"）
        return True
    return r >= _risk_rank("high") or c >= PROTECTED_CONFIRM_RANK


@dataclass(frozen=True)
class ProtectionVerdict:
    """一条保护判定（**带原因**，供 trace / 测试断言"为什么"）"""

    name: str
    protected: bool
    reason: str
    risk: str = ""
    confirm_level: str = ""
    declared_prunable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "protected": bool(self.protected),
            "reason": self.reason,
            "risk": self.risk,
            "confirm_level": self.confirm_level,
            "declared_prunable": bool(self.declared_prunable),
        }


def _confirm_level_of(obj: Any) -> str:
    """从 `ToolMeta` / `CapabilityRecord` / 任意对象取**生效**确认级别

    三条取值路径（**不新增第三套口径**）：
      1. `effective_confirm_level`（`ToolMeta` 的属性，已裁定 override）；
      2. `confirm_level` 字段（`CapabilityRecord` 若将来带上）；
      3. 用 `agent.lines.models.derive_confirm_level(plane, effect, risk)` **派生**
         —— 与 TASK-06 进闸门的那条判据是**同一个函数**。
    """
    for attr in ("effective_confirm_level", "confirm_level"):
        raw = str(getattr(obj, attr, "") or "").strip().upper()
        if raw in PROTECTED_CONFIRM_LEVELS or raw in ("L0", "L1"):
            return raw
    try:
        from agent.lines.models import derive_confirm_level  # noqa: PLC0415
        return derive_confirm_level(
            str(getattr(obj, "plane", "") or ""),
            str(getattr(obj, "effect", "") or ""),
            str(getattr(obj, "risk", "") or ""),
        )
    except Exception:  # noqa: BLE001  派生不可得 ⇒ 留空 ⇒ 判"不可判定 ⇒ 保护"
        return ""


def protection_for(*, name: str, risk: Any, confirm_level: Any,
                   explicitly_prunable: bool = False) -> ProtectionVerdict:
    """判据 + 人类可读原因的组装（trace 与测试用）"""
    protected = is_prune_protected(risk=risk, confirm_level=confirm_level,
                                   explicitly_prunable=explicitly_prunable,
                                   name=str(name or ""))
    r = str(risk or "").strip().lower()
    c = str(confirm_level or "").strip().upper()
    if str(name or "") in ALWAYS_KEEP:
        why = "不参与裁剪：在永不裁名单（跑验证 / 交互原语，2026-11-29 Owner）"
        return ProtectionVerdict(name=str(name or ""), protected=True, reason=why,
                                 risk=r or "", confirm_level=c or "",
                                 declared_prunable=bool(explicitly_prunable))
    if not protected and explicitly_prunable:
        why = "调用方显式声明可裁（逃逸口）"
    elif not protected:
        why = f"可裁：risk={r or '未知'} < high 且 confirm_level={c or '未知'} < L2"
    elif r in PROTECTED_RISKS:
        why = f"不参与裁剪：risk={r} ≥ high（v1.4 §7）"
    elif c in PROTECTED_CONFIRM_LEVELS:
        why = f"不参与裁剪：confirm_level={c} ≥ L2（v1.4 §7）"
    else:
        why = (f"不参与裁剪：风险不可判定（risk={r or '空'}, "
               f"confirm_level={c or '空'}）⇒ 按未知处理")
    return ProtectionVerdict(name=str(name or ""), protected=protected, reason=why,
                             risk=r, confirm_level=c,
                             declared_prunable=bool(explicitly_prunable))


def protection_of_meta(meta: Any, *, prunable: bool = False) -> ProtectionVerdict:
    """`agent.lines.models.ToolMeta` → 判定"""
    return protection_for(name=str(getattr(meta, "name", "") or ""),
                          risk=getattr(meta, "risk", ""),
                          confirm_level=_confirm_level_of(meta),
                          explicitly_prunable=prunable)


def protection_of_record(record: Any, *, prunable: bool = False) -> ProtectionVerdict:
    """`agent.capregistry.spec.CapabilityRecord`（或任何带 plane/effect/risk 的视图）

    `CapabilityRecord` 目前**没有** `confirm_level` 字段（TASK-04 的能力规格里
    确认分级归 TASK-06 的工具侧），故这里走 :func:`_confirm_level_of` 的第 3 条路径
    按 `derive_confirm_level` 派生 —— 与闸门用的**同一个函数**，不是第二套口径。
    """
    return protection_for(name=str(getattr(record, "tool_name", "") or ""),
                          risk=getattr(record, "risk", ""),
                          confirm_level=_confirm_level_of(record),
                          explicitly_prunable=prunable)


def lookup_protection(name: str, *,
                      meta: Optional[Mapping[str, Any]] = None,
                      prunable: Iterable[str] = ()) -> ProtectionVerdict:
    """按工具名判定（缺省现查 `load_tool_meta()`；查不到 ⇒ **保护**）"""
    prunable_set = set(prunable or ())
    if meta is None:
        try:
            from agent.lines.models import load_tool_meta  # noqa: PLC0415
            meta = load_tool_meta()
        except Exception:  # noqa: BLE001  元数据不可得 ⇒ 全部按未知处理（保护）
            meta = {}
    m = (meta or {}).get(str(name or ""))
    if m is None:
        return protection_for(name=name, risk="", confirm_level="",
                              explicitly_prunable=str(name or "") in prunable_set)
    return protection_of_meta(m, prunable=str(name or "") in prunable_set)


def protected_of_names(names: Iterable[str], *,
                       meta: Optional[Mapping[str, Any]] = None,
                       prunable: Iterable[str] = ()) -> Dict[str, ProtectionVerdict]:
    """批量判定：`{名字: 判定}`（顺序由调用方的 `names` 决定，保留以便对拍）"""
    return {str(n): lookup_protection(str(n), meta=meta, prunable=prunable)
            for n in names}


# ════════════════════════════════════════════════════════════
#  token 预算裁剪的**规划**（不落地、不写文件；返回可断言的账）
# ════════════════════════════════════════════════════════════


def estimate_def_tokens(tool_def: Any) -> int:
    """单个 tool_def 的 token 粗估（序列化长度 // 3，见 `_CHARS_PER_TOKEN`）"""
    try:
        text = json.dumps(tool_def, ensure_ascii=False, sort_keys=True)
    except Exception:  # noqa: BLE001  不可序列化 ⇒ 按空壳估（不阻塞裁剪）
        text = str(tool_def)
    return max(1, len(text) // _CHARS_PER_TOKEN)


def tool_def_name(tool_def: Any) -> str:
    """从 OpenAI 格式 tool_def 取工具名（取不到 ⇒ 空串 ⇒ 判"未知 ⇒ 保护"）"""
    if not isinstance(tool_def, Mapping):
        return ""
    func = tool_def.get("function")
    if isinstance(func, Mapping):
        return str(func.get("name") or "")
    return str(tool_def.get("name") or "")


@dataclass
class BudgetPlan:
    """一次 token 预算裁剪的完整账目（**含"裁剪确实发生了"的证据**）

    【为什么要把 `dropped` 与 `protected` 分开记账】只报"高危一个都没被裁"是
    **假绿**：若裁剪根本没生效（例如预算给得过大、或判据把所有人都判成受保护），
    这句话同样成立。故本结构强制同时披露 `dropped`（真的被裁掉的）与
    `protected_kept`（**因为受保护而得以保留**的），并给出
    :meth:`misprune_rate` —— 它的分母是"本可被裁的受保护项"，分子是"实际被裁的
    受保护项"，即任务书 E8 的**裁剪误伤率**。
    """

    budget_tokens: int = 0
    used_tokens: int = 0
    kept: Tuple[str, ...] = ()
    dropped: Tuple[str, ...] = ()
    #: 受保护且**因此**没被裁的名字（本来按排序会落进裁剪区）
    protected_kept: Tuple[str, ...] = ()
    #: 受保护却仍被裁掉的（**恒为空**；非空即违规，测试锁死这条不变量）
    protected_dropped: Tuple[str, ...] = ()
    #: 受保护总数（含那些本来也轮不到裁的）—— 误伤率的分母口径说明见 `misprune_rate`
    protected_total: int = 0
    applied: bool = False
    reason: str = ""
    reasons: Dict[str, str] = field(default_factory=dict)

    @property
    def over_budget(self) -> bool:
        """受保护项太多、裁完可裁项仍超预算 ⇒ **如实暴露**（不静默牺牲高危）"""
        return bool(self.applied and self.used_tokens > self.budget_tokens > 0)

    def misprune_rate(self) -> float:
        """裁剪误伤率 = 被裁的受保护项 / 进入裁剪区的受保护项（无受保护项 ⇒ 0.0）"""
        denom = len(self.protected_kept) + len(self.protected_dropped)
        if denom <= 0:
            return 0.0
        return len(self.protected_dropped) / denom

    def to_dict(self) -> Dict[str, Any]:
        return {
            "budget_tokens": int(self.budget_tokens),
            "used_tokens": int(self.used_tokens),
            "kept_count": len(self.kept),
            "dropped": list(self.dropped),
            "protected_kept": list(self.protected_kept),
            "protected_dropped": list(self.protected_dropped),
            "protected_total": int(self.protected_total),
            "applied": bool(self.applied),
            "over_budget": self.over_budget,
            "misprune_rate": self.misprune_rate(),
            "reason": self.reason,
        }


def plan_token_budget(items: Sequence[Any], *,
                      budget_tokens: int,
                      name_of: Callable[[Any], str],
                      tokens_of: Callable[[Any], int],
                      protected_of: Callable[[Any], ProtectionVerdict],
                      ) -> Tuple[Tuple[Any, ...], BudgetPlan]:
    """按 token 预算裁剪一个**已排序**的列表（保序裁剪：从尾部往前裁）

    语义（v1.4 §7）：
      · 预算 ≤ 0 ⇒ **不裁剪**（`applied=False`，等价于"开关关闭"）；
      · 否则从**尾部**（调用方认为最不重要的那一端）逐个裁，**跳过受保护项**；
      · 受保护项一律保留 ⇒ 可能超预算（`over_budget=True`），**不得**为了满足
        预算去牺牲高危工具：那正是 E8 要清零的"误裁"。

    Args:
        items: 已按重要性降序排好的列表（保序裁剪依赖这个前提）
        budget_tokens: 预算上限（token）；≤0 = 不裁剪
        name_of / tokens_of / protected_of: 三个访问器（纯函数式，便于用真实数据喂）

    Returns:
        `(keep_items, plan)` —— `keep_items` 与 `items` **同序**
    """
    ordered = list(items)
    total = sum(int(tokens_of(x)) for x in ordered)
    names = [name_of(x) for x in ordered]
    verdicts = [protected_of(x) for x in ordered]
    plan = BudgetPlan(budget_tokens=int(budget_tokens or 0), used_tokens=total,
                      kept=tuple(names), protected_total=sum(
                          1 for v in verdicts if v.protected))
    if budget_tokens <= 0:
        plan.applied = False
        plan.reason = "预算 ≤ 0 ⇒ 不裁剪（开关关闭口径）"
        return tuple(ordered), plan

    keep = [True] * len(ordered)
    used = total
    dropped_names = []
    protected_kept = []
    # 从尾部往前，跳过受保护项
    for idx in range(len(ordered) - 1, -1, -1):
        if used <= budget_tokens:
            break
        if verdicts[idx].protected:
            protected_kept.append(names[idx])
            continue
        keep[idx] = False
        used -= int(tokens_of(ordered[idx]))
        dropped_names.append(names[idx])

    kept_items = tuple(x for i, x in enumerate(ordered) if keep[i])
    plan.applied = bool(dropped_names)
    plan.kept = tuple(names[i] for i in range(len(ordered)) if keep[i])
    # 记账时**从后往前**得到的名单反过来，保持与 `items` 同序（可对拍）
    plan.dropped = tuple(sorted(dropped_names, key=names.index))
    plan.protected_kept = tuple(sorted(protected_kept, key=names.index))
    plan.used_tokens = used
    plan.reason = (f"预算 {budget_tokens} token：裁掉 {len(plan.dropped)} 个可裁工具；"
                   f"{len(plan.protected_kept)} 个受保护工具因判据被保留"
                   if plan.applied else
                   f"未超预算（{used} ≤ {budget_tokens}）⇒ 未裁剪")
    for name, v in zip(names, verdicts):
        plan.reasons[name] = v.reason
    return kept_items, plan


def prune_tool_defs_for_budget(tool_defs: Sequence[Any], *,
                               budget_tokens: int,
                               meta: Optional[Mapping[str, Any]] = None,
                               prunable: Iterable[str] = (),
                               protect: bool = True,
                               ) -> Tuple[list, BudgetPlan]:
    """OpenAI 格式 tool_defs 的 token 预算裁剪（受保护项一律不裁）

    这是 `agent/tool_schema_pruner.py` 的**唯一**预算裁剪入口（本模块提供实现，
    裁剪器只做接线），以保证判据与排序口径只有一份。

    Args:
        protect: `False` ⇒ **关闭保护**（回滚口径，等价于"所有工具都可裁"）。
            保护关闭时 `protected_kept` 恒空、`misprune_rate()` 恒 0 —— 但那是
            "没有保护"而不是"没误伤"，故 `BudgetPlan.to_dict()` 里同时带
            `applied` 与 `dropped`，让调用方分得清这两种情况。
    """
    defs = list(tool_defs or [])

    def _verdict(td: Any) -> ProtectionVerdict:
        name = tool_def_name(td)
        if not protect:
            return ProtectionVerdict(name=name, protected=False,
                                     reason="裁剪保护已关闭（CP_TOOLSET_PRUNE_PROTECT=0）")
        return lookup_protection(name, meta=meta, prunable=prunable)

    kept, plan = plan_token_budget(
        defs,
        budget_tokens=budget_tokens,
        name_of=tool_def_name,
        tokens_of=estimate_def_tokens,
        protected_of=_verdict,
    )
    return list(kept), plan

# ════════════════════════════════════════════════════════════
#  shadow 观测台账（2026-12-10 · P0 toolset-budget-shadow-gate）
# ════════════════════════════════════════════════════════════
#
# 【为什么必须落盘】shadow 的放行判据是"被裁的永远是这一轮用不到的工具"。
# 2026-12-05 起裁决（safe / counterexample）已经算出来了，但只去了两个地方：
#   ① `context_stats`（纯内存，**进程重启即清空**，部署一次就归零）；
#   ② stderr 日志（每次部署一个文件、没有索引）。
# 于是 Owner 2026-12-05 定的"继续 shadow 累计一周"在实现上**攒不住**：
# 2026-12-10 实测 907 个部署日志里只捞到 9 轮观测、1 条反例。
# 台账把每轮观测压成一行 JSONL（一行一轮，字段与 shadow_verdict 同口径），
# 读侧由 `scripts/audit/toolset_budget_shadow_report.py` 汇总成放行判据。
#
# 【边界】只写观测、不改裁剪行为：SHADOW 开关与预算仍由 env/覆盖层决定；
# 写入是旁路（best-effort，异常只吞掉、绝不打断对话）。
# 回滚 = 删掉该 JSONL；没有它只是"又回到攒不住"，不影响工具集。

#: 台账相对仓库根的路径（运行期数据，随 data/ 一起被带走、不进 git）。
#: 【为什么放 data/monitoring】它在 DATA_NEVER 里（**不进带走包**）且已归类：既不会被
#: data 顶层归类闸当「新增名」点名（口径 §24/§27），也不会把运行期观测塞进产物。
#: 代价 = clone 不带历史观测；可接受，这是运行期观测，不是产品资产。
SHADOW_LEDGER_RELPATH = os.path.join("data", "monitoring", "toolset_budget_shadow.jsonl")
#: 超过这个字节数就裁剪（保留最近 SHADOW_LEDGER_KEEP_LINES 行）
SHADOW_LEDGER_MAX_BYTES = 4 * 1024 * 1024
#: 裁剪后保留的行数
SHADOW_LEDGER_KEEP_LINES = 2000


def shadow_ledger_path(path: Optional[Any] = None) -> Path:
    """台账路径（传 path 覆盖；默认 <repo>/data/monitoring/toolset_budget_shadow.jsonl）"""
    if path:
        return Path(path)
    return Path(__file__).resolve().parents[2] / SHADOW_LEDGER_RELPATH


def _trim_shadow_ledger(target: Path) -> None:
    """超过上限就把文件裁到最近 N 行（原子替换；失败静默）"""
    try:
        if target.stat().st_size <= SHADOW_LEDGER_MAX_BYTES:
            return
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = lines[-SHADOW_LEDGER_KEEP_LINES:]
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        os.replace(str(tmp), str(target))
    except Exception:  # noqa: BLE001 裁剪失败不影响下一次写入
        return


def record_shadow_observation(*, budget: int = 0, tool_count: int = 0,
                              would_drop: Iterable[Any] = (),
                              used_tools: Iterable[Any] = (),
                              used_tokens: int = 0,
                              verdict: Optional[Mapping[str, Any]] = None,
                              source: str = "chat",
                              path: Optional[Any] = None,
                              now: Optional[float] = None,
                              ) -> Optional[Dict[str, Any]]:
    """记录一轮 shadow 观测（追加一行 JSONL）。

    Args:
        would_drop: 预算**若启用**会裁掉的工具名（shadow plan 的 `dropped`）
        used_tools: 本轮真实执行过的工具名；`verdict` 没给时用它现算是 safe 还是反例
        verdict: 调用方已经算好的 `shadow_verdict(...)` 结果（给了就照抄，不重算）
        path / now: 用例注入点（生产不传）

    Returns:
        落盘的那条记录（dict）；任何异常都返回 None —— 台账是旁路，不得打断对话。
    """
    try:
        drop = sorted({str(x).strip() for x in (would_drop or ()) if str(x).strip()})
        used = [str(x).strip() for x in (used_tools or ()) if str(x).strip()]
        judged = dict(verdict) if isinstance(verdict, Mapping) else shadow_verdict(drop, used)
        ts = float(now if now is not None else time.time())
        record = {
            "ts": ts,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts)),
            "source": str(source or "chat"),
            "budget": int(budget or 0),
            "tool_count": int(tool_count or 0),
            "used_tokens": int(used_tokens or 0),
            "would_drop": drop,
            "would_drop_count": len(drop),
            "used_tools_count": len(used),
            "used_dropped": list(judged.get("used_dropped") or []),
            "verdict": str(judged.get("verdict") or "safe"),
        }
        target = shadow_ledger_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        _trim_shadow_ledger(target)
        return record
    except Exception:  # noqa: BLE001 观测失败绝不影响对话
        return None


def record_round_from_steps(*, plan: Optional[Mapping[str, Any]] = None,
                            steps: Optional[Iterable[Any]] = None,
                            source: str = "chat",
                            path: Optional[Any] = None,
                            now: Optional[float] = None,
                            ) -> Optional[Dict[str, Any]]:
    """从**本轮 steps**里取真实调用过的工具，连同 shadow 计划落一行台账。

    【为什么需要它（2026-12-12）】台账上线（12-10）后一直**没有生产调用方**：
    9 行全是探针写的（used_tools 全 None）⇒ 判据「≥14 轮 would_drop 恒空」永远到不了，
    「继续攒」实际上没在攒。真正的观测点是编排器每轮：那里同时握着
      ① 本轮 shadow 计划（钳制前会裁谁），② 本轮真的执行了哪些工具。
    本函数把两者对拍成一行，判定沿用 shadow_verdict（同一口径，不另算一套）。

    Args:
        plan: BudgetPlan.to_dict()（必须带 shadow=True；真裁的轮次不记）
        steps: 编排器的 _current_steps（tool_call / tool_result 交替）
        source/path/now: 来源标注与用例注入点

    Returns:
        落盘记录；**不是 shadow 轮 / 本轮没调工具 / 任何异常** 一律 None ——
        纯文本轮没有用量可对拍，记进去会把判据刷成一堆无意义的 safe。
    """
    try:
        if not isinstance(plan, Mapping) or not plan.get("shadow"):
            return None
        used = [str(s.get("tool") or "") for s in (steps or ())
                if isinstance(s, Mapping) and s.get("type") == "tool_call" and s.get("tool")]
        if not used:
            return None
        dropped = [str(x) for x in (plan.get("dropped") or [])]
        return record_shadow_observation(
            budget=int(plan.get("budget_tokens") or 0),
            tool_count=int(plan.get("kept_count") or 0) + len(dropped),
            would_drop=dropped,
            used_tools=used,
            used_tokens=int(plan.get("used_tokens") or 0),
            source=source, path=path, now=now)
    except Exception:  # noqa: BLE001 旁路观测，绝不影响对话
        return None


def read_shadow_observations(*, path: Optional[Any] = None,
                             limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """读台账（按文件顺序，旧→新）。坏行跳过，不抛。"""
    out: List[Dict[str, Any]] = []
    target = shadow_ledger_path(path)
    try:
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rec = json.loads(raw)
                except Exception:  # noqa: BLE001 半行/坏行只跳过
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
    except FileNotFoundError:
        return []
    except Exception:  # noqa: BLE001 读失败按空台账（报告侧会显示"没有观测"）
        return out
    if limit is not None and int(limit) > 0:
        out = out[-int(limit):]
    return out

