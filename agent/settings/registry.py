"""开关注册表——**开关中心的唯一事实源**（TASK-S7-01 步骤 1）

【不易（本模块的地位）】
    云枢的开关散落在 `.env`（环境变量）与 `config.yaml` 两处，且读取点分布在
    一百多个模块里。本模块把它们**收拢成一张表**（`REGISTRY`），UI、`resolve()`
    与权限分级都以这张表为准。手写清单会漂移，故本表受两条机械约束守护
    （见 `tests/unit/test_settings_registry.py`）：

    1. **零缺口**：`scripts/scan_settings.py` 用 AST 从代码机械提取全部 env 读取点，
       提取结果必须 100% 落在本表内（缺口 = 测试失败）；
    2. **零重造**：`agent/monitoring/observability_config.py` 的
       `OBSERVABILITY_VALIDATION_RULES`（既有 path/校验/默认/说明；条数以该表为准）必须
       100% 被本表以 `config_path` 合并，且默认值逐条一致（缺一条 = 测试失败）。

【风险三级（唯一分级口径，与任务书 §二.步骤 1 逐字对齐）】
    | 级 | 含义 | 判定口径 |
    |---|---|---|
    | **A** | 可直接切 | 可观测采样/日志级别/非关键行为开关 |
    | **B** | 需二次认证 + 双人确认 | 自愈自动执行、熔断/回滚、关闭沙箱、审批豁免、自动合入、成本刹车阈值、**关闭即降低防护**的安全防线开关 |
    | **C** | 只读脱敏 | 密钥/凭据/口令、`*_URL`/外部端点、绝对路径；**永不返回明文** |

    B 级口径的补充说明（如实声明）：任务书列举的 B 类之外，本表把
    「关闭即降低防护的安全防线开关」也归入 B（如注入防线、egress 守卫、
    策略签名校验、审计链开关、租户隔离降级）。理由：这些开关的**切换动作
    本身就是一次安全姿态变更**，与「关沙箱」同性质。该口径在验收报告里已登记。

【变易（加开关只加一行）】
    新增开关 = 在 `REGISTRY` 里加一行 `_a/_b/_c/_p(...)`；`resolve()`、API 与前端
    零改动。分类只有六种（`CATEGORIES`），加分类需同步前端标签表。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ════════════════════════════════════════════════════════════
#  分类（六类，与任务书 §二.步骤 1 一致）
# ════════════════════════════════════════════════════════════

CAT_SELF_HEALING = "self_healing_security"      # 自愈与安全
CAT_LEARNING = "learning_evolution"             # 学习与进化
CAT_ORCHESTRATION = "orchestration_planning"    # 编排与规划
CAT_SKILLS = "skills_retrieval"                 # 技能与检索
CAT_OBSERVABILITY = "observability_threshold"   # 可观测与阈值
CAT_EXTERNAL = "external_secrets"               # 外部依赖与密钥

#: 分类 → 人读标签（前端只展示本表给的标签，不自造）
CATEGORY_LABELS: Dict[str, str] = {
    CAT_SELF_HEALING: "自愈与安全",
    CAT_LEARNING: "学习与进化",
    CAT_ORCHESTRATION: "编排与规划",
    CAT_SKILLS: "技能与检索",
    CAT_OBSERVABILITY: "可观测与阈值",
    CAT_EXTERNAL: "外部依赖与密钥",
}

#: 分类展示顺序
CATEGORY_ORDER: Tuple[str, ...] = (
    CAT_SELF_HEALING, CAT_LEARNING, CAT_ORCHESTRATION,
    CAT_SKILLS, CAT_OBSERVABILITY, CAT_EXTERNAL,
)

# ════════════════════════════════════════════════════════════
#  风险级
# ════════════════════════════════════════════════════════════

RISK_A = "A"        # 可直接切
RISK_B = "B"        # 需二次认证 + 双人确认
RISK_C = "C"        # 只读脱敏

RISK_LABELS: Dict[str, str] = {
    RISK_A: "A 可直接切",
    RISK_B: "B 需二次认证 + 双人确认",
    RISK_C: "C 只读脱敏",
}

#: 风险级 → 是否要求二次认证（B 级；A/C 级不要求）
SECOND_FACTOR_RISKS = frozenset({RISK_B})

#: 生效方式
EFFECT_HOT = "hot"                  # 下次读取即生效
EFFECT_RESTART = "needs_restart"    # 需重启进程
EFFECT_NEXT_TASK = "next_task"      # 下一任务/下一轮生效

EFFECT_LABELS: Dict[str, str] = {
    EFFECT_HOT: "下次读取即生效",
    EFFECT_RESTART: "需重启进程后生效",
    EFFECT_NEXT_TASK: "下一任务生效",
}

# ════════════════════════════════════════════════════════════
#  校验器
# ════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Validator:
    """值校验器（UI 据此渲染控件，API 据此拒绝非法值）

    kind:
        - `bool` 布尔
        - `int` / `float` 数值（可带 min/max）
        - `str` 任意字符串
        - `enum` 枚举（choices 非空）
        - `path` 路径（只读展示，不接受 UI 修改）
        - `regex` 正则约束
    """

    kind: str
    min: Optional[float] = None
    max: Optional[float] = None
    choices: Tuple[str, ...] = ()
    #: 每个可选值的**一句说明**（键 = choices 里的值）。UI 在单选控件下方按当前值显示，
    #: 保证「开关注上相应说明」不只覆盖开关本身，也覆盖每个选项（enum 光有值名看不出差别）。
    choice_notes: Dict[str, str] = field(default_factory=dict)
    pattern: str = ""
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"kind": self.kind}
        if self.min is not None:
            out["min"] = self.min
        if self.max is not None:
            out["max"] = self.max
        if self.choices:
            out["choices"] = list(self.choices)
        if self.choice_notes:
            out["choice_notes"] = dict(self.choice_notes)
        if self.pattern:
            out["pattern"] = self.pattern
        if self.note:
            out["note"] = self.note
        return out


BOOL_V = Validator("bool")


def _range_validator(minimum: float, maximum: float, *, kind: str = "float",
                     note: str = "") -> Validator:
    return Validator(kind, min=minimum, max=maximum, note=note)


def _int_range(minimum: float, maximum: float) -> Validator:
    return Validator("int", min=minimum, max=maximum)


def _enum(*choices: str, notes: Optional[Dict[str, str]] = None) -> Validator:
    """枚举校验器；`notes` = 每个选项的一句说明（键必须是 choices 里的值，写错会在
    `tests/unit/test_settings_registry.py::test_枚举选项说明与选项一一对应` 处报错）。"""
    return Validator("enum", choices=tuple(choices), choice_notes=dict(notes or {}))


# ════════════════════════════════════════════════════════════
#  SettingSpec
# ════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class SettingSpec:
    """一个开关的完整元数据（UI 上屏、权限分级、审计载荷的唯一来源）

    Attributes:
        key: 稳定键（URL 安全）。有 env 名时即 env 名；仅 config 项时为点分路径。
        category: 六分类之一（`CATEGORY_LABELS` 的键）。
        type: `bool|int|float|str|path`。
        default: **声明默认值**；`None` 表示「代码逻辑/配置文件决定」，
            不由本表编造（口径纪律：缺位记 None，不以 0 冒充）。
        risk: `A|B|C`。
        description: 人读说明（UI 必须展示，不允许空）。
        env_name: 环境变量名（无则空）。
        config_path: `config.yaml` / `observability_config` 的点分路径（无则空）。
        needs_restart: 是否必须重启进程才能生效。
        owner_module: 归属模块（相对仓库根，UI 展示"属于哪个子系统"）。
        validator: 值校验器。
        secret: 是否密钥类（C 级；值永不返回明文）。
        impact: 影响面（B 级二次确认面板展示）。
        rollback: 回滚方式说明。
        apply_mode: 生效方式（`EFFECT_*`）；为空时由 `needs_restart` 推导。
        dynamic_prefix: 动态家族前缀（如 `SKILLS_ASSESS_`），非空表示本条目
            代表一族动态开关，UI 只展示不改。
    """

    key: str
    category: str
    type: str
    default: Any
    description: str
    risk: str = RISK_A
    env_name: str = ""
    config_path: str = ""
    #: **备用路径**（同一开关被模块按"主路径为 None 才读备用"的次序读取时使用）。
    #:
    #: 为什么需要（L4 残余偏差收口，2026-09-23）：个别开关的读取链是**双路径**，
    #: 例如 agent/skills_mgmt/lifecycle.py:164-168 先读
    #: skills_mgmt.scale.upgrade_threshold，为 None 时才读
    #: learning.lifecycle.upgrade_threshold。config_path 是单值字段，
    #: 若只登主路径，则"运维只写了备用路径"时开关中心会显示 default，
    #: 而模块实际用备用值 —— 那是**残余谎报**。
    #: 纪律：只在**确实读到**备用路径时才填（与 config_path 同一条取证标准），
    #: 且备用路径必须写进 description（由用例守护）。
    config_path_aliases: Tuple[str, ...] = ()
    needs_restart: bool = False
    owner_module: str = ""
    validator: Validator = field(default_factory=lambda: BOOL_V)
    secret: bool = False
    impact: str = ""
    rollback: str = ""
    apply_mode: str = ""
    dynamic_prefix: str = ""

    def __post_init__(self) -> None:
        """★ fail-fast：任何一条元数据不完整/非法都在**建表时**抛错

        Why 放在 dataclass 而不是只放在 `_build_registry()`：
        单测与其它模块可能直接构造 `SettingSpec`（如合成 config-only 项），
        把校验放进结构体本身，才不会出现"绕过建表检查的半成品条目"。
        """
        if not str(self.description or "").strip():
            raise ValueError(f"开关 {self.key or '<无 key>'} 缺少说明（description 必填）")
        if not self.key:
            raise ValueError("开关缺少 key")
        if self.risk not in RISK_LABELS:
            raise ValueError(f"开关 {self.key} 风险级非法：{self.risk}")
        if self.category not in CATEGORY_LABELS:
            raise ValueError(f"开关 {self.key} 分类非法：{self.category}")
        if self.type not in ("bool", "int", "float", "str", "path"):
            raise ValueError(f"开关 {self.key} 类型非法：{self.type}")
        if not (self.env_name or self.config_path or self.dynamic_prefix):
            raise ValueError(
                f"开关 {self.key} 既无 env_name 也无 config_path / dynamic_prefix")
        for alias in self.config_path_aliases:
            if not str(alias or "").strip():
                raise ValueError(f"开关 {self.key} 的备用 config 路径不得为空")
            if alias == self.config_path:
                raise ValueError(
                    f"开关 {self.key} 的备用 config 路径与主路径相同：{alias}")
        if self.apply_mode and self.apply_mode not in EFFECT_LABELS:
            raise ValueError(f"开关 {self.key} 生效方式非法：{self.apply_mode}")

    # ── 派生属性 ──

    @property
    def editable(self) -> bool:
        """是否允许 UI 修改（风险级 + 是否只读族的判定在 resolver 里最终裁决）"""
        return self.risk in (RISK_A, RISK_B) and not self.dynamic_prefix

    @property
    def env_only(self) -> bool:
        """仅支持环境变量（有 env_name 但无 config_path）"""
        return bool(self.env_name) and not bool(self.config_path)

    @property
    def effect(self) -> str:
        if self.apply_mode:
            return self.apply_mode
        return EFFECT_RESTART if self.needs_restart else EFFECT_HOT

    @property
    def effect_label(self) -> str:
        return EFFECT_LABELS.get(self.effect, self.effect)

    @property
    def requires_second_factor(self) -> bool:
        return self.risk in SECOND_FACTOR_RISKS

    @property
    def requires_dual_approval(self) -> bool:
        return self.risk in SECOND_FACTOR_RISKS

    def _public_default(self) -> Any:
        """默认值的对外投影。

        **C 级（只读脱敏）一律不投影默认值原文（返回 None）**：C 级涵盖密钥 /
        路径 / 端点，其 default 可能是真实可用值；且当 `.env` 里的值恰好等于
        默认值（按默认配置填写的常见情形）时，`masking.assert_no_plaintext`
        会在投影里命中该字符串并抛错，使 `GET /api/cp/settings` **必现 500**
        （2026-09-13 实测：`ERROR_REPORTING_FILE_PATH` 触发，原因是此前只对
        `secret=True` 屏蔽，路径类 C 级项 `secret=False` 被漏掉）。
        故按"C 级永不返回明文"的统一纪律处理；A/B 级照常投影（可编辑项
        的默认值有 UI 价值）。
        """
        if self.risk == RISK_C:
            return None
        return self.default

    def to_public_dict(self) -> Dict[str, Any]:
        """元数据投影（**不含值**；值由 resolver 注入，C 级永不含明文）"""
        return {
            "key": self.key,
            "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "type": self.type,
            "default": self._public_default(),
            "risk": self.risk,
            "risk_label": RISK_LABELS.get(self.risk, self.risk),
            "description": self.description,
            "env_name": self.env_name,
            "config_path": self.config_path or "",
            "config_path_aliases": list(self.config_path_aliases),
            "env_only": self.env_only,
            "needs_restart": bool(self.needs_restart),
            "effect": self.effect,
            "effect_label": self.effect_label,
            "editable": self.editable,
            "secret": bool(self.secret),
            "owner_module": self.owner_module,
            "validator": self.validator.to_dict(),
            "requires_second_factor": self.requires_second_factor,
            "requires_dual_approval": self.requires_dual_approval,
            "impact": self.impact,
            "rollback": self.rollback,
            "dynamic_prefix": self.dynamic_prefix,
        }


# ════════════════════════════════════════════════════════════
#  构造助手（加开关只加一行）
# ════════════════════════════════════════════════════════════

_ENV_LIKE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"

_BOOL_SUFFIXES = (
    "_ENABLED", "_DRY_RUN", "_AUTO_RECORD", "_DEEP_SCAN", "_USE_ONNX",
    "_REQUIRE_SIGNATURE", "_ALLOW_DEGRADE", "_HIDE_SNIPPET", "_ENFORCE_PUBLISH",
    "_ARCHIVE", "_MIRROR", "_WATCH", "_GUARD", "_AUDIT", "_LOG", "_PROMETHEUS",
    "_LOGGING", "_GENERATE", "_FIT", "_AUTOGEN", "_EVENTS", "_SAMPLE_RATE",
)
_INT_SUFFIXES = (
    "_DAYS", "_HOURS", "_SECONDS", "_MS", "_MIN", "_COUNT", "_SIZE", "_LEN",
    "_TOKENS", "_SAMPLES", "_RETRIES", "_ROUNDS", "_INTERVAL", "_TTL", "_CAP",
    "_BATCH", "_PORT", "_TOP_N", "_PER_TOOL", "_MAX_DAILY", "_SCAN_LIMIT",
    "_GENERATIONS", "_RETENTION_WEEKS", "_SAMPLES_DIR", "_WINDOW_DAYS",
)
_FLOAT_SUFFIXES = (
    "_RATIO", "_RATE", "_PCT", "_SCORE", "_THRESHOLD", "_ALPHA", "_SIM",
    "_BACKOFF", "_RISE_PCT", "_DROP_PCT", "_FREQUENCY", "_POWER",
)
_PATH_SUFFIXES = (
    "_PATH", "_DIR", "_ROOT", "_STORE", "_FILE", "_LOG_PATH", "_ENDPOINT",
    "_COEFFICIENTS", "_PRICES", "_PATTERNS", "_DIRS", "_RECIPIENTS",
    "_MODEL", "_VARIANT", "_PROTOCOL", "_EXPORTER", "_BACKEND", "_MODE",
    "_STRATEGY", "_EVALUATOR", "_LEVEL", "_SCOPE", "_CHANNEL", "_ICON",
    "_USERNAME", "_HOST", "_FROM", "_KEY", "_DSN", "_TOKEN", "_CODE",
    "_CLI", "_WORKSPACE", "_PROVIDER", "_TYPE", "_LAYERS",
)


def _infer_type(key: str, default: Any) -> str:
    """类型推断（显式默认值优先；无默认值时按命名后缀推断）

    推断只影响 UI 控件与入参校验的严格度，不改变任何既有行为。
    """
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, int):
        return "int"
    if isinstance(default, float):
        return "float"
    if isinstance(default, str):
        return "str"
    if key.endswith(_BOOL_SUFFIXES):
        return "bool"
    if key.endswith(_FLOAT_SUFFIXES):
        return "float"
    if key.endswith(_INT_SUFFIXES):
        return "int"
    if key.endswith(_PATH_SUFFIXES):
        return "str"
    return "str"


def _infer_validator(key: str, type_: str, default: Any) -> Validator:
    if type_ == "bool":
        return BOOL_V
    if type_ == "int":
        return Validator("int")
    if type_ == "float":
        return Validator("float")
    if key.endswith(("_PATH", "_DIR", "_ROOT", "_STORE", "_FILE")):
        return Validator("path", note="路径项：UI 只读展示")
    return Validator("str")


def _mk(key: str, category: str, default: Any, description: str, *,
        risk: str = RISK_A, env_name: Optional[str] = None,
        config_path: str = "", config_path_aliases: Tuple[str, ...] = (),
        needs_restart: bool = False,
        owner: str = "", secret: bool = False, impact: str = "",
        rollback: str = "", validator: Optional[Validator] = None,
        type_: str = "", apply_mode: str = "",
        dynamic_prefix: str = "") -> SettingSpec:
    """内部构造器（三个语义化助手 `_a/_b/_c` 都走这里）"""
    name = env_name
    if name is None:
        name = key if key and all(ch in _ENV_LIKE for ch in key) else ""
    resolved_type = type_ or _infer_type(key, default)
    return SettingSpec(
        key=key, category=category, type=resolved_type, default=default,
        description=description, risk=risk, env_name=name,
        config_path=config_path, config_path_aliases=tuple(config_path_aliases),
        needs_restart=needs_restart,
        owner_module=owner, validator=validator or _infer_validator(
            key, resolved_type, default),
        secret=secret, impact=impact, rollback=rollback,
        apply_mode=apply_mode, dynamic_prefix=dynamic_prefix)


def _a(key: str, category: str, default: Any, description: str,
       **kw: Any) -> SettingSpec:
    """A 级：可直接切"""
    return _mk(key, category, default, description, risk=RISK_A, **kw)


def _b(key: str, category: str, default: Any, description: str,
       **kw: Any) -> SettingSpec:
    """B 级：需二次认证 + 双人确认"""
    kw.setdefault("impact", f"影响面：{description}（切换即改变系统风险姿态）")
    kw.setdefault("rollback", f"回滚：POST /api/cp/settings/{key}/reset 清除覆盖层")
    return _mk(key, category, default, description, risk=RISK_B, **kw)


def _c(key: str, category: str, default: Any, description: str,
       **kw: Any) -> SettingSpec:
    """C 级：只读脱敏（密钥/端点/路径）"""
    return _mk(key, category, default, description, risk=RISK_C, **kw)


def _secret(key: str, category: str, description: str, *,
            default: Any = None, env_name: Optional[str] = None,
            owner: str = "") -> SettingSpec:
    """C 级密钥类（值永不返回明文，UI 只显示"是否已配置"+掩码）"""
    return _c(key, category, default, description, secret=True,
              env_name=env_name, owner=owner)


# ════════════════════════════════════════════════════════════
#  注册表本体
# ════════════════════════════════════════════════════════════
# 纪律：本表**逐条**对应代码里的真实读取点（由 scripts/scan_settings.py 机械
#       提取后人工补类别/风险/说明）。`owner` 是该开关的读取点所在模块。

_REGISTRY_ROWS: List[SettingSpec] = [
    # ────────────────────────────────────────────────────────
    #  一、自愈与安全（S4/S6 域的治理与防护开关）
    # ────────────────────────────────────────────────────────

    # 自愈执行面（B：自愈自动执行）
    _b("CP_HEALING_LEVELS_ENABLED", CAT_SELF_HEALING, True,
       "自愈分级（L0-L5）总开关；关闭后自愈动作只出建议不执行",
       owner="agent/self_healing/levels.py"),
    _b("APPROVAL_ENABLED", CAT_SELF_HEALING, True,
       "技能管理审批门总开关；关闭等于审批豁免（所有变更直接放行）",
       owner="agent/skills_mgmt/approval.py",
       impact="影响面：技能/资产变更是否还需人类审批"),
    _b("CP_APPROVAL_CSRF_ENABLED", CAT_SELF_HEALING, True,
       "审批面 CSRF 防护开关；关闭即降低审批入口防伪能力",
       owner="agent/security/approval_session.py"),
    _b("CP_APPROVAL_REQUIRE_AUTHORITATIVE", CAT_SELF_HEALING, False,
       "审批是否强制要求权威身份来源（关闭时允许降级身份审批）",
       owner="agent/server_routes/routes_approval.py"),
    _b("CP_APPROVAL_LINK_TTL_SECONDS", CAT_SELF_HEALING, None,
       "一次性审批链接时效上限（秒）；放宽即延长可重放窗口",
       owner="agent/security/approval_session.py",
       validator=_range_validator(30, 900, note="§5.7⑦ 硬上限 900s")),
    _b("CP_APPROVAL_SESSION_TTL_SECONDS", CAT_SELF_HEALING, None,
       "审批会话时效（秒）；放宽即延长会话窗口",
       owner="agent/security/approval_session.py",
       validator=_range_validator(60, 3600)),
    _secret("CP_APPROVAL_SECOND_FACTOR_CODE", CAT_SELF_HEALING,
            "二次认证校验码（S4-01 审批面）；只读脱敏，永不返回明文",
            owner="agent/security/approval_session.py"),

    # 安全防线（B：关闭即降低防护）
    _b("CP_POLICY_GATEWAY_ENABLED", CAT_SELF_HEALING, False,
       "策略网关（Policy as Code 执行点）总开关",
       owner="agent/permission_system.py"),
    _b("CP_POLICY_BUILTIN_INVARIANTS", CAT_SELF_HEALING, True,
       "内置策略不变量校验；关闭后不再拒绝违反不变量的策略",
       owner="agent/policy/store.py"),
    _b("CP_POLICY_REQUIRE_SIGNATURE", CAT_SELF_HEALING, False,
       "策略文件是否强制验签；关闭即接受未签名策略",
       owner="agent/policy/signing.py"),
    _b("CP_POLICY_TAINT_ENABLED", CAT_SELF_HEALING, True,
       "污点传播（Taint）防护总开关",
       owner="agent/policy/taint.py"),
    _b("CP_POLICY_TAINT_DEEP_SCAN", CAT_SELF_HEALING, False,
       "污点深度扫描；关闭后只做浅层标记",
       owner="agent/policy/taint.py"),
    _b("CP_POLICY_TAINT_TTL_SECONDS", CAT_SELF_HEALING, None,
       "污点标记存活时长（秒）",
       owner="agent/policy/taint.py"),
    _b("CP_POLICY_EGRESS_GUARD", CAT_SELF_HEALING, True,
       "egress 外发守卫总开关（含数据外带拦截）",
       owner="agent/guardrails/egress_guard.py"),
    _b("CP_GUARDRAILS_EGRESS_CHAIN", CAT_SELF_HEALING, True,
       "egress 拦截链（多级校验）开关",
       owner="agent/guardrails/egress_chain.py"),
    _b("CP_GUARDRAILS_GUARD_CONTEXT", CAT_SELF_HEALING, False,
       "注入防线：上下文侧防护开关",
       owner="agent/guardrails/injection_defense.py"),
    _b("CP_GUARDRAILS_GUARD_TOOL", CAT_SELF_HEALING, True,
       "注入防线：工具侧防护开关",
       owner="agent/guardrails/injection_defense.py"),
    _b("CP_GUARDRAILS_INSTRUCTION_DATA", CAT_SELF_HEALING, True,
       "指令/数据分离防护开关",
       owner="agent/guardrails/instruction_data.py"),
    # 【裁定 D-20260921-09（2026-09-21）】本项默认值**以代码为准** ⇒ True。
    # 依据：agent/guardrails/foreign_taint.py:267-269 _env_flag(name, default="1")
    # 在 :290 以 _env_flag(ENV_ENABLED) 取值 ⇒ 开关未设置时 enabled=True；
    # 且注册表默认值**从不写入 os.environ**（bootstrap.py:52-56 未发现覆盖层
    # 即直接返回；resolver.py:381-385 仅当覆盖层存在条目才写 env）。
    # 旧值 False 会让设置面板显示"污点账已关"而它实际是开的 —— 声明与事实相反，
    # 故按代码对齐（只改默认值，不动描述文案与 owner）。
    _b("CP_GUARDRAILS_FOREIGN_TAINT", CAT_SELF_HEALING, True,
       "外部来源污点标记总开关",
       owner="agent/guardrails/foreign_taint.py"),
    _b("CP_GUARDRAILS_FOREIGN_TAINT_MAX_MARKS", CAT_SELF_HEALING, None,
       "单条内容允许的最大污点标记数",
       owner="agent/guardrails/foreign_taint.py", validator=Validator("int")),
    _b("CP_GUARDRAILS_FOREIGN_TAINT_TTL_SECONDS", CAT_SELF_HEALING, None,
       "外部污点标记存活时长（秒）",
       owner="agent/guardrails/foreign_taint.py", validator=Validator("int")),
    _b("CP_GUARDRAILS_BOUNDARY_TTL_SECONDS", CAT_SELF_HEALING, None,
       "「永不自动化五类」单次确认凭据时效（秒）；放宽即延长确认窗口",
       owner="agent/guardrails/boundary_words.py",
       validator=_range_validator(10, 60, kind="int", note="60s 硬上限")),
    _b("CP_GUARDRAILS_BOUNDARY_WORDS", CAT_SELF_HEALING, True,
       "边界词（五类永不自动化动作）检测开关",
       owner="agent/guardrails/boundary_words.py"),

    # ── TASK-07 安全接线（SSRF / 注入隔离 / 沙箱收口）新增开关 ──
    # 【为什么全部登记为 B 级】它们都是"关闭即降低防护姿态"的开关：关掉
    # `CP_SSRF_GUARD` 等于出站可以打 `169.254.169.254`（云元数据）；
    # 关掉 `CP_GUARDRAILS_MARK_TOOL_RESULTS` 等于让 `check_text` 退回"恒放行"
    # （注入隔离变摆设）；把 `CP_SANDBOX_SHELL_MODE` 置 off 等于 shell 回到无沙箱。
    _b("CP_SSRF_GUARD", CAT_SELF_HEALING, True,
       "SSRF 守卫总开关（出站目标判定的唯一口径）；关闭即允许访问私有/元数据网段",
       owner="agent/guardrails/ssrf_guard.py",
       impact="影响面：全部出站的地址判定（含云元数据 169.254.169.254 / 环回 / 内网段）"),
    _b("CP_SSRF_STRICT_DNS", CAT_SELF_HEALING, False,
       "SSRF 严格 DNS 模式：解析不出结论时也拒绝出站（默认关：解析失败通常只是网络不通）",
       owner="agent/guardrails/ssrf_guard.py"),
    _b("CP_SSRF_ALLOW_HOSTS", CAT_SELF_HEALING, None,
       "SSRF 白名单（逗号分隔的域名；支持 *.suffix）。用于确有必须访问的内网服务的部署",
       owner="agent/guardrails/ssrf_guard.py"),
    _b("CP_BROWSER_REMOTE_ALLOW_HOSTS", CAT_SELF_HEALING, None,
       "右坞「交互浏览器」的内网白名单（逗号分隔；host / *.suffix / IP / CIDR）。"
       "只影响右坞浏览器，不改全局 SSRF 判定（web 工具/LLM 抓取仍按 CP_SSRF_* 口径）",
       owner="agent/browser_remote.py",
       impact="影响面：右坞「交互」浏览器可访问的内网/本机地址；其余出站判定不变"),
    _b("CP_SSRF_DNS_TIMEOUT", CAT_SELF_HEALING, None,
       "SSRF 守卫的 DNS 解析超时（秒）；过大即把出站请求的等待时间拉长",
       owner="agent/guardrails/ssrf_guard.py",
       validator=_range_validator(1, 30, kind="float")),
    _b("CP_GUARDRAILS_MARK_TOOL_RESULTS", CAT_SELF_HEALING, True,
       "工具结果强制写外来污点账；关闭后 check_text 会退回恒放行（注入隔离形同虚设）",
       owner="agent/guardrails/untrusted_ingest.py",
       impact="影响面：网页/MCP/检索三类外来内容是否进入污点账"),
    _b("CP_SANDBOX_SHELL_MODE", CAT_SELF_HEALING, "shadow",
       "shell_execute 的沙箱档位：off（不接线）/ shadow（只告警）/ enforce（命中即拒绝）",
       owner="agent/tools/shell_tools.py"),
    # ── E0-1 权限预设 + OS 级沙箱（2026-11-24）────────────────────────────
    # 【为什么是 B 级】改档等于改「模型能写哪里」这条安全边界：full-access 回到无围栏，
    # read-only 连工作区都不可写。二次认证 + 审计与其它"降低防护姿态"的开关同档。
    # 【默认 full-access】机制落地不改变现网/CI 行为；生产切 workspace-write 由 Owner 拍板
    # （hot 生效，reset 即回滚）。设计与边界见 docs/plan/2026-11-24-e0-1-permission-preset-design.md。
    _b("CP_PERMISSION_PRESET", CAT_SELF_HEALING, "full-access",
       "权限预设：read-only（只读，文件/命令都不可写）/ workspace-write（只可写工作区与私有临时目录，"
       "Windows 用受限令牌 + 写身份 ACL 强制）/ full-access（不围栏，现状）",
       owner="agent/sandbox/preset.py",
       validator=_enum("read-only", "workspace-write", "full-access", notes={
           "read-only": "文件工具拒绝一切写；受限子进程不携带写身份，工作区/临时目录都写不进。",
           "workspace-write": "文件写只允许工作区根与私有临时目录；shell 用 Windows 受限令牌强制，"
                              "越界写被 OS 拒绝（fail-closed）。",
           "full-access": "不加围栏（仅保留既有的保护目录/凭据边界与危险命令模式匹配）。",
       }),
       impact="影响面：write_file/edit/apply_patch/workspace_delete 的可写边界、shell_execute 与 "
              "run_program 子进程的写权限；读取与网络不受影响"),
    _c("CP_PERMISSION_SANDBOX_ROOT", CAT_SELF_HEALING, None,
       "沙箱工作区根（默认空 = 仓库根）；仅影响权限预设的写边界与 ACL 授权范围",
       owner="agent/sandbox/preset.py", validator=Validator("path")),
    # ── E0-2 上下文工程：大输出 spill（2026-11-24）────────────────────────
    # 【为什么不设 B 级】这三条不改变"谁能做什么"，只改变"大结果以什么形态进上下文"；
    # 关掉 = 回到硬截断。阈值/预览有硬区间（Validator），写错也会被服务层拒。
    _mk("CP_SPILL_ENABLED", CAT_ORCHESTRATION, True,
        "工具结果超过阈值时落盘并回 {spilled, locator, preview}（可用 read_spill 分段取回）；"
        "关闭即回到原来的硬截断",
        owner="agent/context/spill.py"),
    _mk("CP_SPILL_THRESHOLD_BYTES", CAT_ORCHESTRATION, 100000,
        "触发 spill 的结果字节阈值（4KB–1MB）；过小会把正常结果也落盘",
        owner="agent/context/spill.py",
        validator=_range_validator(4096, 1048576, kind="int")),
    _mk("CP_SPILL_PREVIEW_BYTES", CAT_ORCHESTRATION, 8000,
        "spill 信封里的预览字符预算（头 4/5 + 尾 1/5）",
        owner="agent/context/spill.py",
        validator=_range_validator(512, 65536, kind="int")),
    # ── E3-1 持久终端 PTY（2026-11-27）──────────────────────────────────
    # 【为什么"开终端"是 B 级】打开它就是给模型一条**完整交互 shell**：绕过 shell_execute
    #   的一次性命令模式匹配，也绕过权限预设对子进程的限制 ⇒ 与"降低防护姿态"同类。
    #   默认关；受限档（非 full-access）即使打开也一律拒绝（见 agent/pty_session.py）。
    _b("CP_TERMINAL_ENABLED", CAT_SELF_HEALING, False,
       "持久终端（PTY）会话：terminal 工具的 open/send/read/signal/close/list。"
       "默认关；打开后仍要求权限预设为 full-access（受限档一律拒绝）",
       owner="agent/pty_session.py"),
    _mk("CP_TERMINAL_MAX_SESSIONS", CAT_ORCHESTRATION, 4,
        "同时存活的终端会话上限（1–16）；超限时 open 回可执行提示",
        owner="agent/pty_session.py",
        validator=_range_validator(1, 16, kind="int")),
    _mk("CP_TERMINAL_BUFFER_CHARS", CAT_ORCHESTRATION, 200000,
        "单会话输出环形缓冲的字符上限（4096–2000000）；被裁掉的部分用 trimmed_from 如实告知",
        owner="agent/pty_session.py",
        validator=_range_validator(4096, 2000000, kind="int")),
    _mk("CP_TERMINAL_IDLE_SECONDS", CAT_ORCHESTRATION, 1800,
        "终端会话空闲自动回收的秒数（30–86400）",
        owner="agent/pty_session.py",
        validator=_range_validator(30, 86400, kind="int")),
    # ── E4-1 脚本编排（P4，2026-11-27）──────────────────────────────────
    # 【为什么"开脚本编排"是 B 级】打开它等于给模型一条「写程序调工具」的通路：
    #   独立 node 子进程 + 宿主执行工具，一次 run 最多 50 次工具调用 / 120s / 1MiB 输出。
    #   每次调用仍过全部闸门，但爆炸半径比单次工具调用大一个量级 ⇒ 与"开终端"同档。
    #   默认关；受限权限预设即使打开也一律拒绝（agent/orchestration/runtime.py 是唯一判据）。
    _b("CP_ORCH_SCRIPT_ENABLED", CAT_SELF_HEALING, False,
       "脚本编排（run_orchestration_script）：一次 run 内用 JavaScript 程序化调工具/派子代理。"
       "默认关；打开后仍要求权限预设为 full-access",
       owner="agent/orchestration/runtime.py",
       impact="影响面：模型可写程序批量调工具（白名单 = （主线装配集 ∪ allow_tools）∩ 模型可见工具，"
              "仅 effect∈{read,write,execute}、确认级 L0–L2、非治理平面；CP_ORCH_ALLOW_NON_READ=0 回滚为只读静态清单），"
              "L1/L2 由本次 run 审批的整 run 一次性授权；单次 run 的墙钟/内存/输出/调用次数均受上限约束"),
    _mk("CP_ORCH_NODE_PATH", CAT_ORCHESTRATION, "node",
        "脚本编排使用的 node 可执行文件（默认 PATH 里的 node）；缺失回 no_node，"
        "不降级成在服务进程内 eval 执行",
        owner="agent/orchestration/runtime.py"),
    _mk("CP_ORCH_TIMEOUT_SEC", CAT_ORCHESTRATION, 120,
        "单次脚本编排的墙钟上限（1–600 秒）；越界杀整棵进程树并回 timeout",
        owner="agent/orchestration/runtime.py",
        validator=_range_validator(1, 600, kind="int")),
    _mk("CP_ORCH_MAX_CALLS", CAT_ORCHESTRATION, 50,
        "单次脚本编排的工具调用次数上限（1–200）；越界回 cap_calls",
        owner="agent/orchestration/runtime.py",
        validator=_range_validator(1, 200, kind="int")),
    _mk("CP_ORCH_MAX_PARALLEL", CAT_ORCHESTRATION, 4,
        "单次脚本编排内可同时在飞的工具子调用条数（1–10）；对标 DSH run_code 的 "
        "maxParallelSubCalls，只有脚本里用 Promise.all 才会并行",
        owner="agent/orchestration/runtime.py",
        validator=_range_validator(1, 10, kind="int")),
    _a("CP_ORCH_ALLOW_NON_READ", CAT_ORCHESTRATION, True,
       "脚本编排白名单放宽（Owner 2026-12-30 授权，默认开）：写/网络等 L0–L2 工具可进脚本白名单；"
       "置 0/false/no/off ⇒ 逐字回滚到只读静态清单旧口径（主线装配集 ∩ 16 个只读工具 ∩ allow_tools）",
       owner="agent/orchestration/whitelist.py"),
    _mk("CP_ORCH_MAX_OUTPUT", CAT_ORCHESTRATION, 1048576,
        "单次脚本编排的 stdout+stderr 字节上限（4KB–8MB）；越界回 cap_output",
        owner="agent/orchestration/runtime.py",
        validator=_range_validator(4096, 8388608, kind="int")),
    _mk("CP_ORCH_MAX_MEMORY_MB", CAT_ORCHESTRATION, 512,
        "单次脚本编排的 node 堆上限（64–2048 MB）；越界终止并回 cap_memory",
        owner="agent/orchestration/runtime.py",
        validator=_range_validator(64, 2048, kind="int")),
    _mk("CP_ORCH_RESULT_CHARS", CAT_ORCHESTRATION, 8000,
        "回给脚本的单次工具结果字符上限（512–64000）；超出截断并标记 truncated",
        owner="agent/orchestration/runtime.py",
        validator=_range_validator(512, 64000, kind="int")),
    # ── P5 / E5-1 会话事件溯源（Phase B 双写 / Phase C 读灰度，2026-11-27）──
    # 【为什么是 A 级】两条都**不改权限姿态**：默认关 = 今天的行为；打开双写只是多一份
    #   追加副本（事件写失败只记指标、不影响消息落盘）；shadow 档只对拍不改读结果。
    #   回滚 = 开关改回默认（事件目录可删，messages.jsonl 从未被改写）。
    _a("CP_SESSION_EVENTS_WRITE", CAT_ORCHESTRATION, False,
       "会话事件双写：新消息在写 messages.jsonl 之后再追加一条事件到 "
       "data/session_events/<sid>.jsonl（append-only；写失败只记 session_events_write_failed，"
       "不影响消息落盘）。默认关",
       owner="agent/session_events.py"),
    _mk("CP_SESSION_EVENTS_READ", CAT_ORCHESTRATION, "off",
        "会话读链路的灰度档：off（默认，读 messages.jsonl）/ shadow（读 events 仅对拍，"
        "差异只记日志、计数与「每日零差异报告」，返回值仍是 messages）/ events（以事件为准，"
        "只对 CP_SESSION_EVENTS_READ_SESSIONS 白名单内会话生效；放行条件 = 白名单 + 连续 30 天"
        "shadow 零差异，见 scripts/audit/session_events_shadow_report.py；非法值回落 off）",
        owner="agent/session_events.py",
        validator=_enum("off", "shadow", "events", notes={
            "off": "读 messages.jsonl（今天的行为）。",
            "shadow": "同时读 events 做对拍：差异只记 session_events 日志/计数/每日报告，输出不变。",
            "events": "以 events 为准（仅白名单会话）；事件为空而消息非空时回落 messages 并计数。",
        })),
    _mk("CP_SESSION_EVENTS_READ_SESSIONS", CAT_ORCHESTRATION, "",
        "events 档的会话白名单（逗号/换行分隔的合法会话 id；空 = 这里不提供）。"
        "与白名单文件 data/session_events/_read_whitelist.txt（D1 生成器 "
        "--write-whitelist-file 写入，每行一个 id）合并生效，上限 MAX_READ_WHITELIST=5000；"
        "名单外的会话即使 CP_SESSION_EVENTS_READ=events 也一律回落 messages.jsonl",
        owner="agent/session_events.py",
        validator=Validator("str")),
    # ── E4-5 Inspector 会话轨迹（2026-11-28）────────────────────────────
    # 【为什么是 A 级】纯只读查看器：关 = 今天的行为（路由回 disabled、不读会话）；
    #   打开也不改任何写入/权限，只把既有消息按白名单投影出来。回滚 = 关开关。
    _mk("CP_WORKTREE_PANEL_ENABLED", CAT_OBSERVABILITY, False,
        "git worktree 只读面板：GET /api/git/worktrees 回 worktree 列表 + 各自 status 计数与 "
        "diff --stat（只读，不建/不删/不提交）；默认关",
        owner="agent/server_routes/routes_changes.py"),
    # 【为什么是 B 级】写仓库：POST /api/git/worktrees 建 worktree（分支 yunshu/<name>）、
    #   POST /api/git/worktrees/commit 在该 worktree 里 git add -A + commit。
    #   **不推送、不改远程、不删 worktree**；比只读面板多一个量级的爆炸半径 ⇒ 默认关、需 Owner 点头。
    _b("CP_WORKTREE_WRITE_ENABLED", CAT_SELF_HEALING, False,
       "worktree 写路径（建 worktree + 本地提交，不推送）：与只读面板分开的第二把钥匙；默认关",
       owner="agent/server_routes/routes_changes.py",
       impact="影响面：服务进程会在仓库 .worktrees/ 下建目录与分支、在该 worktree 里创建提交；"
              "不涉及远程推送与删除"),
    _mk("CP_INSPECTOR_ENABLED", CAT_OBSERVABILITY, False,
        "会话轨迹 Inspector：GET /api/sessions/<sid>/trajectory 只读回消息与步骤摘要；"
        "默认关（关时前端显示未启用）",
        owner="agent/server_routes/routes_session_insight.py"),
    # ── E4-5 会话导入（2026-11-28）─────────────────────────────────────
    # 【为什么是 A 级】默认关 = 今天的行为（路由回 disabled，**连上传文件都不读**）；
    #   打开预览也只是解析内存里的导出并回计数，不写会话库；真写另有一道
    #   CP_SESSION_IMPORT_WRITE_ENABLED。回滚 = 关开关（已导入的会话可单独删除）。
    _mk("CP_SESSION_IMPORT_ENABLED", CAT_ORCHESTRATION, False,
        "会话导入（POST /api/sessions/import）：解析外部导出（白名单格式 "
        "yunshu.session.v1 / deepseek.export.v1 / dsh.session.v1 / claude.session.v1）或本机来源（DSH / Claude / Trae）并只读预览；默认关",
        owner="agent/server_routes/routes_session_import.py"),
    _mk("CP_SESSION_IMPORT_WRITE_ENABLED", CAT_ORCHESTRATION, False,
        "会话导入的写路径：仅当此开关打开且请求带 confirm=1 时才建会话 + 写消息；默认关",
        owner="agent/server_routes/routes_session_import.py"),
    # ── E3-4 语音输入（STT）与思考过程翻译（CoT）（2026-11-28）──────────
    # 【为什么是 A 级】两者都是"旁路增强"：默认关 = 今天的行为；打开后只增加
    #   一个外发音频的入口（STT）与一个额外花 token 的只读翻译（CoT），不改权限。
    _mk("CP_STT_ENABLED", CAT_ORCHESTRATION, False,
        "语音输入（POST /api/voice/transcribe）：音频 -> 文本；默认关，关时路由回 disabled",
        owner="agent/voice/stt.py"),
    _mk("CP_STT_BASE_URL", CAT_ORCHESTRATION, "",
        "语音识别上游的 OpenAI 兼容端点（如 https://api.openai.com/v1）；空 = 未配置",
        owner="agent/voice/stt.py"),
    _mk("CP_STT_MODEL", CAT_ORCHESTRATION, "whisper-1",
        "语音识别模型名（缺省 whisper-1）", owner="agent/voice/stt.py"),
    _secret("CP_STT_API_KEY", CAT_ORCHESTRATION,
            "语音识别上游密钥（只从 env/.env 读；UI 只显示是否已配置）",
            owner="agent/voice/stt.py"),
    _mk("CP_STT_LANGUAGE", CAT_ORCHESTRATION, "zh",
        "语音识别语言提示（空 = 交给上游自动判断）", owner="agent/voice/stt.py"),
    _mk("CP_COT_TRANSLATE_ENABLED", CAT_ORCHESTRATION, False,
        "思考过程翻译（POST /api/context/translate）：把思考/步骤文本译成 zh/en（内存缓存、不改对话）；默认关",
        owner="agent/context/cot_translate.py"),
    # ── E4-5 第六批 会话分享 LiveShare（2026-11-28）──────────────────────
    # 【为什么是 A 级】默认关 = 今天的行为（公开读面 404、管理面 disabled）；
    #   打开后只增加一个**只读、按令牌、可撤销、有 TTL** 的公开读面，
    #   不新增写面（写/管理仍在登录态下）。回滚 = 关开关（分享记录可留可删）。
    _mk("CP_LIVESHARE_ENABLED", CAT_ORCHESTRATION, False,
        "会话分享（LiveShare）：GET /api/liveshare/messages 公开只读（持分享令牌；"
        "鉴权中间件按 /api/liveshare/* 前缀放行）+ 登录态的建/撤销/查状态；默认关",
        owner="agent/server_routes/routes_liveshare.py"),
    _mk("CP_LIVESHARE_TTL_SECONDS", CAT_ORCHESTRATION, 86400,
        "会话分享的默认有效期（秒，300–604800）；请求可用 ttl_seconds 覆盖，最终仍夹在该区间",
        owner="agent/liveshare.py",
        validator=_range_validator(300, 604800, kind="int")),
    # ── E0-2③ 图片/截图 offload（2026-11-26）─────────────────────────────
    # 【为什么是 A 级】只改"图片以什么形态进上下文"，不改权限；关掉 = 回到把 base64
    #   塞进上下文（一次截图就可能顶穿窗口，这条开关是事故时的回滚位）。
    _mk("CP_IMAGE_OFFLOAD", CAT_ORCHESTRATION, True,
        "工具结果里的 base64 图片落盘到 agent/data/images/，结果只留占位 + "
        "image:<locator>（可用 read_spill 取元数据与 OCR）；关闭即把 base64 塞回上下文",
        owner="agent/context/image_offload.py"),
    _mk("CP_IMAGE_OFFLOAD_MIN_CHARS", CAT_ORCHESTRATION, 4000,
        "多长的 base64 图片才 offload（512–4000000 字符）；太小的图留在结果里更省事",
        owner="agent/context/image_offload.py",
        validator=_range_validator(512, 4000000, kind="int")),
    # ── E0-2④ token-meter 驱动压缩（2026-11-26）──────────────────────────
    # 【为什么是 A 级】只改变"什么时候触发压缩"，不改变谁能做什么；关掉 = 回到只按
    #   记忆窗口（最近 200 条正文）口径，行为与改动前逐字一致。
    # 【为什么默认开】水位闸门让它保守（实测过阈值 **且** 比上次压缩水位长够 10% 才压），
    #   而它补的正是代理指标的盲区：真正装进请求的系统提示/工具 schema 不算在记忆池里。
    _mk("CP_TOKEN_METER", CAT_ORCHESTRATION, True,
        "压缩触发同时参考实测装配量（系统提示+工具 schema+历史，tiktoken 实量）："
        "实测占用过阈值且比上次压缩水位长够 growth 倍才压；关闭即只按记忆窗口口径",
        owner="memory/token_meter.py"),
    # ── 2026-12-29 工作台流式对话自动转向量 ──────────────────────────────
    # 【为什么是 A 级】只对检索/完整·流式档的成功且真实模型产出追加一条 type=conversation
    #   向量；关掉（0/off）即回到 2026-12-29 之前（流式只写对话缓冲、不写向量）。
    #   full 档由编排器写、本开关不影响也不重复；plain 默认不写（避免把短闲聊全套嵌进库）。
    _mk("CP_CHAT_VECTOR_AUTO", CAT_ORCHESTRATION, "retrieval,full_stream",
        "工作台流式对话自动写向量记忆的模式白名单：逗号分隔 plain/retrieval/full_stream；"
        "未设置或空 = 默认 retrieval,full_stream；0/off/false/none/disabled = 全关；"
        "1/true/on/yes/all = 全部流式模式；full 由编排器写、不受影响。",
        owner="plugins/chat.py", validator=Validator("str")),
    # ── E0-4 工具治理小件（2026-11-24）────────────────────────────────────
    # 【为什么是 A 级】只影响模型看到的提示与元数据，不改变工具可执行性与权限；
    # 关掉即回到逐字旧行为。通用工具超时另有机制（agent/timeout_budget.py），不在此重复登记。
    _mk("CP_TOOL_REPEAT_REMINDER", CAT_ORCHESTRATION, True,
        "同一工具 + 完全相同的参数重复调用时，在结果里附 `_repeat` 提醒并记审计（不阻断）",
        owner="agent/tools/governance.py"),
    # ── E0-4① 每步时钟 time-context（2026-11-26）──────────────────────────
    # 【为什么默认关】时间戳会改变「同一问题同一答案」的复现性（排障/回归先关它），
    #   且注入的是提示词内容 ⇒ 默认关、开了才有行为。注入点只有一个（易变尾簇）。
    _mk("CP_TIME_CONTEXT", CAT_ORCHESTRATION, False,
        "在工作台的易变尾簇里注入「现在几点 + 本轮已进行多久」（每轮刷新，不进缓存前缀）；"
        "默认关：关掉即逐字旧行为，提示词里不出现时间",
        owner="agent/time_context.py"),
    _mk("CP_TOOL_REPEAT_THRESHOLDS", CAT_ORCHESTRATION, "3,5,8",
        "重复提醒的触发次数（逗号分隔，升序去重；至少两个且 ≥2，非法回落 3,5,8）",
        owner="agent/tools/governance.py", validator=Validator("str")),
    _mk("CP_TOOL_REPEAT_WINDOW_SECONDS", CAT_ORCHESTRATION, 300,
        "重复计数的滑动窗口（秒，10–3600）；窗口外重新计数",
        owner="agent/tools/governance.py",
        validator=_range_validator(10, 3600, kind="int")),
    # ── E0-3 会话检查点 + workspace 变更快照（2026-11-25）────────────────
    # 【为什么是 A 级】只决定"要不要把本轮改动落一份可对照的快照"，不改权限/不改工具语义；
    # 置 0 即完全停止快照（已落盘的检查点仍可读）。
    _mk("CP_CHECKPOINT_ENABLED", CAT_ORCHESTRATION, True,
        "会改工作区的工具成功后，后台抓一次 workspace 变更快照（git status/diff + 整文件捕获）",
        owner="agent/context/checkpoint.py"),
    _mk("CP_CHECKPOINT_MAX_FILES", CAT_ORCHESTRATION, 50,
        "单次快照最多捕获的文件数（1–500）",
        owner="agent/context/checkpoint.py",
        validator=_range_validator(1, 500, kind="int")),
    _mk("CP_CHECKPOINT_MAX_FILE_BYTES", CAT_ORCHESTRATION, 1048576,
        "单文件捕获上限（字节，4KiB–16MiB）；超过只记 size/sha256 不存内容",
        owner="agent/context/checkpoint.py",
        validator=_range_validator(4096, 16777216, kind="int")),
    _mk("CP_CHECKPOINT_DEBOUNCE_SECONDS", CAT_ORCHESTRATION, 120,
        "同进程两次快照的最小间隔（秒，10–3600）；防止连续写工具把机器拖慢",
        owner="agent/context/checkpoint.py",
        validator=_range_validator(10, 3600, kind="int")),
    # 【E1-3 余项·保留策略（2026-11-26）】data/checkpoints 无界增长会吃磁盘：
    # 每次快照后按「最多 N 份 + 最多 N 天」清理（永远保留最新一份）。
    _mk("CP_CHECKPOINT_KEEP", CAT_ORCHESTRATION, 50,
        "最多保留多少份检查点（5–500；最新一份永远保留）",
        owner="agent/context/checkpoint.py",
        validator=_range_validator(5, 500, kind="int")),
    _mk("CP_CHECKPOINT_MAX_AGE_DAYS", CAT_ORCHESTRATION, 30,
        "检查点最长保留天数（1–365；超龄的清掉，最新一份永远保留）",
        owner="agent/context/checkpoint.py",
        validator=_range_validator(1, 365, kind="int")),
    _b("CP_TOOL_SANDBOX_ALLOWED_ENFORCE", CAT_SELF_HEALING, True,
       "受限会话内是否消费 YAML 的 sandbox_allowed=false（拒绝该能力）",
       owner="agent/tool_gate.py"),
    _b("CP_ESCAPE_GUARD", CAT_SELF_HEALING, False,
       "逃逸（escape）拦截守卫开关",
       owner="agent/observability/escape.py"),
    _b("MEMORY_TENANCY_ALLOW_DEGRADE", CAT_SELF_HEALING, False,
       "多租户隔离降级（关闭隔离强校验）；开启即降低租户隔离强度",
       owner="agent/memory/tenancy.py"),
    _b("CP_SUBAGENT_CRED_TTL_MAX", CAT_SELF_HEALING, None,
       "子智能体凭证最大存活时长（秒）",
       owner="agent/subagent/credentials.py", validator=Validator("float")),
    _b("YUNSHU_FEATURE_SANDBOX", CAT_SELF_HEALING, False,
       "工作区沙箱特性开关；关闭沙箱即放宽文件/命令隔离",
       # 【2026-10-15】原 owner 指向 routes_workspace.py；该未接线模块已退役，
       # 开关的活体读取点在 plugins/system_tools.py（沙箱访问拒绝分支）。
       owner="plugins/system_tools.py"),

    # 【2026-10-03 登记 · 由 settings-registry-gap-guard 在 PR CI 上检出】
    # 本批新增了两个运行期姿态开关，但漏了登记 —— 该门禁当场报「缺口 2 条」并阻断。
    # 两者都用 _b（B 级：需二次认证 + 双人确认），因为改它们都会改变系统安全姿态。
    _b("YUNSHU_ROUTE_ASSEMBLY_STRICT", CAT_SELF_HEALING, True,
       "路由装配失败的处置：True=有失败即拒绝启动；设为 0/false/no/off 则打印失败清单后继续",
       owner="agent/route_assembly.py"),
    _b("YUNSHU_OPEN_API_ENDPOINTS", CAT_EXTERNAL, "",
       "对外开放的端点清单（形如 GET /api/status,POST /api/chat）；默认为空=不开放任何能力。每项都会被 /api/open/* 以 API Key 鉴权+限流+配额暴露，填错等于扩大攻击面",
       owner="agent/api_gateway_flask.py"),
    # 【2026-11-22 插件化安全收口 P0/P1】第三方插件包在宿主主进程 import，与宿主同权限；
    # 在进程隔离/签名完成前默认关闭。三个开关都由 agent/extensions/plugin_policy.py 读取。
    _b("CP_PLUGIN_PACKAGES_ENABLED", CAT_EXTERNAL, False,
       "第三方插件包安装/加载总开关；默认关（关时 /api/extensions/install|toggle 对 plugin 返回 403）。"
       "开启前必须同时配来源白名单，否则仍拒绝一切安装",
       owner="agent/extensions/plugin_policy.py"),
    _b("CP_PLUGIN_INSTALL_ALLOWLIST", CAT_EXTERNAL, "",
       "第三方插件包允许的来源（逗号分隔，如 github:owner/repo,local:/path）；空 = 一个都不允许。"
       "只做精确匹配，不做 URL 前缀匹配",
       owner="agent/extensions/plugin_policy.py"),
    _b("CP_PLUGIN_CLIENT_UI_ENABLED", CAT_EXTERNAL, False,
       "插件自带前端 UI（client_slot）总开关；默认关。开启即允许插件 JS 在宿主页面同源执行"
       "（可读 localStorage 里的 API 令牌），隔离完成前不要打开",
       owner="agent/extensions/plugin_policy.py"),
    _b("CP_PLUGIN_MAX_CONCURRENT", CAT_EXTERNAL, 4,
       "每个插件允许的并发请求数（0 = 关闭插件级并发闸门）；默认 4，上限 64",
       owner="agent/extensions/plugin_policy.py",
       validator=_int_range(0, 64)),
    _b("CP_PLUGIN_PROCESS_ISOLATION", CAT_EXTERNAL, True,
       "第三方插件包是否在独立子进程加载/执行（默认开）。关 = 回退旧的进程内 import，"
       "仅用于排障；进程内模式没有超时硬杀，安全边界更弱",
       owner="agent/extensions/plugin_policy.py"),
    _b("CP_PLUGIN_PROCESS_TIMEOUT_SEC", CAT_EXTERNAL, 30,
       "单次插件工具调用超时（秒）；超时即杀插件子进程。范围 1–300",
       owner="agent/extensions/plugin_policy.py",
       validator=_int_range(1, 300)),
    _b("CP_PLUGIN_SANDBOX", CAT_EXTERNAL, "off",
       "第三方插件包子进程的 OS 级沙箱：off=仅进程边界（默认）/ appcontainer=Windows AppContainer"
       "（默认无网络、无用户目录；不可用即拒绝启动，不回退无沙箱）",
       owner="agent/extensions/plugin_policy.py",
       validator=_enum("off", "appcontainer", notes={
           "off": "仅进程边界：隔离崩溃/超时/环境变量，不隔离文件与网络",
           "appcontainer": "Windows AppContainer：默认无网络、读不到用户目录；需 ACL 授权",
       })),
    _b("CP_PLUGIN_SANDBOX_MEMORY_MB", CAT_EXTERNAL, 512,
       "AppContainer 插件子进程内存上限（MB）；默认 512，范围 64–8192。仅 CP_PLUGIN_SANDBOX=appcontainer 时生效",
       owner="agent/extensions/plugin_policy.py",
       validator=_int_range(64, 8192)),
    _b("CP_PLUGIN_SANDBOX_MAX_PROCESSES", CAT_EXTERNAL, 8,
       "AppContainer 插件子进程可派生进程数上限；默认 8，范围 1–64。仅 CP_PLUGIN_SANDBOX=appcontainer 时生效",
       owner="agent/extensions/plugin_policy.py",
       validator=_int_range(1, 64)),
    _b("CP_PLUGIN_SANDBOX_CPU_SEC", CAT_EXTERNAL, 60,
       "AppContainer 插件 Job 累计 CPU 时间上限（秒）；默认 60，范围 1–3600。仅 CP_PLUGIN_SANDBOX=appcontainer 时生效",
       owner="agent/extensions/plugin_policy.py",
       validator=_int_range(1, 3600)),
    _b("CP_PLUGIN_SIGNATURE_MODE", CAT_EXTERNAL, "enforce",
       "第三方插件包签名校验模式：off=不验签（仅排障）/ warn=失败只记日志仍放行 / "
       "enforce=缺失或失败一律拒绝安装与加载。默认 enforce；非法值也按 enforce（fail-closed）",
       owner="agent/extensions/plugin_policy.py",
       validator=_enum("off", "warn", "enforce", notes={
           "off": "仅排障：等于放弃供应链校验，不要在生产开启",
           "warn": "灰度：验签失败仍放行，只写日志；不阻断",
           "enforce": "默认：缺失/篡改/未知或撤销 key 一律拒绝",
       })),
    # ── E4-4 扩展市场索引/推荐（2026-11-27）─────────────────────────────
    # 【URL 用 _c】外部依赖端点（只读脱敏）；默认保持仓库既有地址，置空 = 只用内置 + 本地缓存。
    _c("CP_EXTENSION_MARKET_INDEX_URL", CAT_EXTERNAL,
       "https://raw.githubusercontent.com/nzt47/yunshu-extensions/main/index.json",
       "社区扩展索引 JSON 的地址（只读脱敏）；空 = 不拉远程。只允许 https，"
       "每次抓取都过 ssrf_guard、禁跟随 3xx、有 1MiB 字节上限",
       owner="agent/extensions/market.py"),
    _b("CP_EXTENSION_MARKET_RECOMMEND_ENABLED", CAT_EXTERNAL, False,
       "扩展市场「官方推荐位」与 bundle 一键装的展示开关；默认关（关时 search/recommend 的 "
       "featured/bundles 为空、抽屉不渲染推荐区）。只影响展示，安装仍走双闸 + 验签",
       owner="agent/extensions/market.py"),
    # 【P5 container 执行档（2026-10-09）】容器通道的开关/镜像/CLI。开启即安全姿态变更
    # （委派改在容器内执行）⇒ 用 _b；镜像与 CLI 属外部依赖端点，用 _c（只读脱敏）。
    _b("CP_SUBAGENT_CONTAINER_ENABLED", CAT_SELF_HEALING, False,
       "子代理容器执行档总开关；开启即允许执行器用 docker run 跑委派"
       "（网络 none / 根只读 / 丢弃全部 capability / 非 root）",
       owner="agent/subagent/container_backend.py",
       impact="影响面：开启后子代理委派在容器内执行；需本机 Docker CLI + daemon 在跑"),
    _c("CP_SUBAGENT_CONTAINER_IMAGE", CAT_EXTERNAL, "",
       "子代理容器执行档镜像名（只读脱敏；空 = 未配置，容器档 fail-closed）",
       owner="agent/subagent/container_backend.py"),
    _c("CP_SUBAGENT_CONTAINER_CLI", CAT_EXTERNAL, "",
       "子代理容器执行档 CLI（默认 docker；只读脱敏）",
       owner="agent/subagent/container_backend.py"),
    # 【2026-10-03 登记 · 阶段 2 / R3（审计 H-3）】统一响应信封与 RFC 9457 错误模型。
    # 用 _b：关掉它等于让 API 面的 404/405/500 回落 HTML —— 而那正是前端
    # "测试绿、线上炸"的形态（两套客户端都在按 JSON 解析）。属安全/正确性姿态。
    _b("YUNSHU_RFC9457_ERRORS", CAT_SELF_HEALING, True,
       "API 面的错误响应是否用 RFC 9457（application/problem+json）；"
       "设为 0/false/no/off 则回落到 Flask 的 HTML 错误页（仅供排障时临时对照，"
       "生产不应关闭：前端客户端按 JSON 解析错误体）",
       owner="agent/api_envelope.py"),

    # 熔断与回滚（B：熔断/回滚）
    _b("ROLLBACK_SUCCESS_DROP_PCT", CAT_SELF_HEALING, 20.0,
       "成功率下降阈值（%）：超过即触发自动回滚",
       owner="agent/skills_mgmt/rollback.py",
       validator=_range_validator(0, 100)),
    _b("ROLLBACK_ERROR_RISE_PCT", CAT_SELF_HEALING, 50.0,
       "错误率上升阈值（%）：超过即触发自动回滚",
       owner="agent/skills_mgmt/rollback.py",
       validator=_range_validator(0, 1000)),
    _b("ROLLBACK_LATENCY_RISE_PCT", CAT_SELF_HEALING, 50.0,
       "延迟上升阈值（%）：超过即触发自动回滚",
       owner="agent/skills_mgmt/rollback.py",
       validator=_range_validator(0, 1000)),
    _b("ROLLBACK_WINDOW_MIN", CAT_SELF_HEALING, 1440,
       "回滚判定观察窗口（分钟）",
       owner="agent/skills_mgmt/rollback.py", validator=Validator("int")),
    _b("ROLLBACK_MAX_DAILY", CAT_SELF_HEALING, 2,
       "每日自动回滚次数上限（熔断刹车）",
       owner="agent/skills_mgmt/rollback.py", validator=Validator("int")),
    _c("ROLLBACK_STATE_PATH", CAT_SELF_HEALING, None,
       "回滚状态文件路径（绝对路径，只读）",
       owner="agent/skills_mgmt/rollback.py"),

    # 自动合入 / 自改写（B：自动合入类）
    _b("SKILLS_REVIEW_ENFORCE_PUBLISH", CAT_SELF_HEALING, None,
       "技能发布强制走评审门（关闭即允许未经评审发布）；config.yaml 路径 "
       "skills_mgmt.review.enforce_before_publish"
       "（agent/skills_mgmt/review_gate.py:158-161）",
       owner="agent/skills_mgmt/review_gate.py",
       config_path="skills_mgmt.review.enforce_before_publish"),
    _b("WF_SKILL_AUTO_UPGRADE_ENABLED", CAT_SELF_HEALING, None,
       "工作流技能自动升级（自动合入）开关",
       owner="agent/orchestrator/lifecycle_manager.py"),
    _b("VALUE_GUARD_ENABLED", CAT_SELF_HEALING, True,
       "价值守卫（技能价值闸门）开关；关闭即不再拦截低价值技能",
       owner="agent/skills_mgmt/value_guard.py"),
    _b("SKILL_CLEANUP_ENABLED", CAT_SELF_HEALING, False,
       "技能清理调度器总开关（自动归档/删除不再使用的技能）；config.yaml 路径 "
       "skills_mgmt.cleanup.enabled（agent/skills_mgmt/cleanup_scheduler.py:69/80）",
       owner="agent/skills_mgmt/cleanup_scheduler.py",
       config_path="skills_mgmt.cleanup.enabled"),
    _b("META_EDIT_MAX_FILES_PER_ROUND", CAT_SELF_HEALING, 1,
       "元编辑（核心自改写）每轮最大改动文件数",
       owner="agent/skills_mgmt/edit_policy.py", validator=Validator("int")),
    _b("META_EDIT_MAX_SKILLS_PER_ROUND", CAT_SELF_HEALING, None,
       "元编辑每轮最大技能数",
       owner="agent/skills_mgmt/meta_editor.py", validator=Validator("int")),
    _b("META_EDIT_MAX_TOKENS_PER_ROUND", CAT_SELF_HEALING, None,
       "元编辑每轮 token 上限",
       owner="agent/skills_mgmt/meta_editor.py", validator=Validator("int")),
    _b("META_EDIT_EVAL_MIN_SCORE", CAT_SELF_HEALING, None,
       "元编辑改动必须达到的最低评测分",
       owner="agent/skills_mgmt/meta_editor.py", validator=Validator("float")),
    _b("META_EDIT_STALL_ROUNDS", CAT_SELF_HEALING, None,
       "元编辑连续无进展轮数上限（超过即停）",
       owner="agent/skills_mgmt/meta_editor.py", validator=Validator("int")),
    _b("META_EDIT_BLOCKED_PATTERNS", CAT_SELF_HEALING, "",
       "元编辑禁止触碰的文件模式（逗号分隔）",
       owner="agent/skills_mgmt/edit_policy.py"),
    _b("META_EDIT_WHITELIST_DIRS", CAT_SELF_HEALING, "",
       "元编辑允许改动的目录白名单（逗号分隔）",
       owner="agent/skills_mgmt/edit_policy.py"),

    # ── S7-02 自修复 L1（补丁 PR）的 CP_REPAIR_* 策略上限 ──
    # 来源：`agent/repair/policy.py::policy_from_env()`（`ENV_PREFIX = "CP_REPAIR_"`）。
    # 风险口径：**放宽自动改动面 / 自动迭代轮数**的归 B（与 META_EDIT_* 同性质——
    # 自动化自改写类）；纯预算与读取参数（token 预算、超时、切片半径、读历史条数）归 A。
    # 注：这批开关的 env 名是「**二级转发家族**」形态（`_env_int(env, name, …)` →
    # `_env_text` 里 `ENV_PREFIX + name`）。机械提取器为此专门实现了转发链解析，
    # 并由 `tests/unit/test_settings_registry.py::test_two_level_family_chain_is_resolved`
    # 钉死——否则整族会以 `<unresolved>` **静默消失**在 UI 之外（S7-02 合并后实测命中）。
    _b("CP_REPAIR_MAX_CHANGED_FILES", CAT_SELF_HEALING, 3,
       "自动修复单个补丁最多改动的文件数（放宽即扩大自动改动面）",
       owner="agent/repair/policy.py", validator=_int_range(1, 100)),
    _b("CP_REPAIR_MAX_LINES_PER_FILE", CAT_SELF_HEALING, 120,
       "自动修复单文件最多改动行数（放宽即扩大自动改动面）",
       owner="agent/repair/policy.py", validator=_int_range(1, 10000)),
    _b("CP_REPAIR_MAX_ROUNDS", CAT_SELF_HEALING, 2,
       "自动修复最多迭代轮数（放宽即扩大自动改动面）",
       owner="agent/repair/policy.py", validator=_int_range(1, 20)),
    _a("CP_REPAIR_BUDGET_TOKENS", CAT_SELF_HEALING, 60000,
       "自动修复单次 token 预算", owner="agent/repair/policy.py",
       validator=_int_range(1, 10_000_000)),
    _a("CP_REPAIR_TIMEOUT_SECONDS", CAT_SELF_HEALING, 600.0,
       "自动修复单次超时（秒）", owner="agent/repair/policy.py",
       validator=_range_validator(1, 86400)),
    _a("CP_REPAIR_SLICE_RADIUS", CAT_SELF_HEALING, 40,
       "代码切片上下文半径（行）", owner="agent/repair/policy.py",
       validator=_int_range(0, 10000)),
    _a("CP_REPAIR_HISTORY_COMMITS", CAT_SELF_HEALING, 10,
       "读取历史提交条数（诊断用）", owner="agent/repair/policy.py",
       validator=_int_range(0, 1000)),

    # 安全告警（A：观测类）
    _a("CP_SECURITY_ALERTS_ENABLED", CAT_SELF_HEALING, True,
       "越权/安全告警聚合开关", owner="agent/security/alerts.py"),
    _a("CP_SECURITY_ALERT_THRESHOLD", CAT_SELF_HEALING, None,
       "安全告警触发阈值（次数）", owner="agent/security/alerts.py",
       validator=Validator("int")),
    _a("CP_SECURITY_ALERT_WINDOW_SECONDS", CAT_SELF_HEALING, None,
       "安全告警统计窗口（秒）", owner="agent/security/alerts.py",
       validator=Validator("float")),
    _a("CP_ESCAPE_WATCH", CAT_SELF_HEALING, None,
       "逃逸观测（只观察不拦截）开关",
       owner="agent/observability/escape.py"),

    # 安全域的只读路径 / 密钥（C）
    _secret("CP_POLICY_SIGNING_KEY", CAT_SELF_HEALING,
            "策略签名私钥路径（只读；永不返回明文）",
            owner="agent/policy/signing.py"),
    _secret("CP_POLICY_PUBLIC_KEY", CAT_SELF_HEALING,
            "策略验签公钥路径（只读）", owner="agent/policy/signing.py"),
    _c("CP_POLICY_FILE", CAT_SELF_HEALING, None,
       "策略文件路径（只读）", owner="agent/policy/store.py"),
    _c("CP_POLICY_DECISION_LOG", CAT_SELF_HEALING, None,
       "策略决策日志路径（只读）", owner="agent/policy/decisions.py"),
    _a("CP_POLICY_DECISION_LOG_ENABLED", CAT_SELF_HEALING, True,
       "策略决策日志（回放数据源）开关", owner="agent/policy/decisions.py"),
    _a("CP_POLICY_OBSERVE", CAT_SELF_HEALING, True,
       "策略决策可观测（观测者）开关", owner="agent/policy/engine.py"),
    _a("CP_POLICY_OBSERVE_SCOPE", CAT_SELF_HEALING, "all",
       "策略观测范围（all / governance）", owner="agent/policy/engine.py",
       validator=_enum("all", "governance")),
    _a("CP_POLICY_CACHE_SIZE", CAT_SELF_HEALING, None,
       "策略判定缓存条目上限", owner="agent/policy/engine.py",
       validator=Validator("int")),
    _c("CP_POLICY_INBOX_PATH", CAT_SELF_HEALING, None,
       "审批收件箱文件路径（只读）", owner="agent/policy/inbox.py"),
    _c("CP_POLICY_INBOX_BACKEND", CAT_SELF_HEALING, "jsonl",
       "审批收件箱后端（jsonl / sqlite）", owner="agent/policy/inbox.py",
       validator=_enum("jsonl", "sqlite")),
    _a("CP_POLICY_INBOX_DEDUPE_SECONDS", CAT_SELF_HEALING, None,
       "审批收件箱去重窗口（秒）", owner="agent/policy/inbox.py",
       validator=Validator("float")),

    # ── S11-01 原生扩展导入顺序固化（进程入口级崩溃防护）──────────────
    # 【读取点（唯一）】`agent/utils/native_preimport.py::is_enabled()` 内的
    #   `raw = os.environ.get(_ENV_KEY)`，`_ENV_KEY = "CP_NATIVE_PREIMPORT_ENABLED"`。
    #   **未设置**（`raw is None`）⇒ 代码里按**开启**处理 ⇒ 本表默认值取 `True`
    #   （bool），与真实读取点一致（`scripts/scan_settings.py` 机械核对读取点）。
    # 【语义】关闭 = 跳过 `numpy → pyarrow → pandas → sklearn` 的定序预导入，
    #   回到"谁先用到谁触发原生初始化"的旧行为（= 本模块引入之前的行为）。
    # 【生效方式】进程入口读取，故 needs_restart=True（改了必须重启进程）。
    # 【风险级裁定：B（拿不准取更严）】支撑依据与反例一并写清，便于复核：
    #   · 支撑 B：关闭后**长寿命进程**（app_server）若在已加载 torch / onnxruntime
    #     等重型原生库之后才首次 `import sentence_transformers`
    #     （→sklearn→pandas→pyarrow），可能被 `pyarrow\arrow.dll` 的原生初始化打成
    #     `0xC0000005 ACCESS_VIOLATION`：**进程被系统直接终止、没有 traceback**。
    #     这与同表 `CP_ARCHIVE_LOCK_ENABLED` / `CP_EVENTS_LOCK_ENABLED` /
    #     `CP_TRACE_LOCK_ENABLED` 的「关掉即失去完整性/存活强保护」**同型**，而那些
    #     条目按下方既有「风险级裁定口径（保守优先）」注释定为 B。
    #   · 反例（已考虑，未采纳）：同表 `CP_MODEL_FALLBACK_ENABLED` 定为 A —— 但关掉
    #     它只让调用**显式失败**、进程照常存活，不产生静默崩溃，故不同型。
    #   · 结论：A 降 B 只多一次确认成本；B 降 A 则可能让"关掉崩溃防护"变成随手可切。
    #     该裁定已随 S11-01 交付报告显式声明（口径变更需可追溯）。
    _b("CP_NATIVE_PREIMPORT_ENABLED", CAT_SELF_HEALING, True,
       "原生扩展导入顺序固化开关（默认开）；关闭后不做 numpy→pyarrow→pandas→"
       "sklearn 的定序预导入，长寿命进程可能被 arrow.dll 原生初始化打成 0xC0000005",
       owner="agent/utils/native_preimport.py", needs_restart=True),

    _c("CP_WATCHDOG_LOCK_PATH", CAT_SELF_HEALING, None,
       "看门狗单例锁文件路径（只读）",
       owner="agent/self_healing/watchdog_singleton.py"),
    _c("CP_HEALING_INCIDENTS_DIR", CAT_SELF_HEALING, None,
       "自愈事故卡目录（只读）", owner="agent/self_healing/levels.py"),
    _c("CP_RELEASE_BUNDLES_DIR", CAT_SELF_HEALING, None,
       "发布包（release bundle，回滚原子单位）目录（只读）",
       owner="agent/self_healing/release_bundle.py"),
    _c("CP_SAGA_JOURNAL_DIR", CAT_SELF_HEALING, None,
       "Saga 事务日志目录（只读）", owner="agent/self_healing/saga.py"),
    _c("CP_SUBAGENT_WORKSPACE", CAT_SELF_HEALING, None,
       "子智能体工作区路径（绝对路径，只读）",
       owner="agent/subagent/executor.py"),
    _c("YUNSHU_AGENT_LINES_DIR", CAT_ORCHESTRATION, None,
       "主线档案目录覆盖（绝对路径，只读；测试隔离用）",
       owner="agent/lines/registry.py"),
    _secret("CP_SUBAGENT_AGENT_CLI", CAT_SELF_HEALING,
            "子智能体 agent CLI 可执行路径（只读脱敏）",
            owner="agent/subagent/channel.py"),
    # 【S5 通信 · 回调反向通道（2026-10-09）】出站默认关闭（只写审计，行为逐字不变）；
    # 开启即允许执行器把委派结果 POST 到白名单内 host —— 是一次安全姿态变更，故用 _b。
    _b("CP_SUBAGENT_CALLBACK_HTTP", CAT_SELF_HEALING, False,
       "子代理回调的 HTTP 出站总开关；开启即允许向 CP_SUBAGENT_CALLBACK_ALLOW "
       "白名单 host 投递委派结果（默认关闭 = 只写审计）",
       owner="agent/subagent/callback_channel.py",
       impact="影响面：开启后执行器会把委派结果 POST 到白名单内 host（出站网络动作）"),
    _c("CP_SUBAGENT_CALLBACK_OUTBOX_DIR", CAT_SELF_HEALING, "",
   "子代理回调 outbox 目录（离线回退：HTTP 投递失败落本地 jsonl，可用 "
   "callback_outbox.replay 稍后重放）；空=关闭（逐字旧行为）（只读）",
   owner="agent/subagent/callback_outbox.py"),
_c("CP_SUBAGENT_CALLBACK_ALLOW", CAT_SELF_HEALING, "",
       "子代理回调 host 白名单（逗号分隔；精确 host 或 .example.com 后缀；只读）",
       owner="agent/subagent/callback_channel.py"),
    _secret("CP_SUBAGENT_CALLBACK_TOKEN", CAT_SELF_HEALING,
            "子代理回调入站/出站共享令牌（只读脱敏；绝不回显）",
            owner="agent/subagent/callback_channel.py"),
    # CP_SUBAGENT_CALLBACK_TIMEOUT / CP_SUBAGENT_CALLBACK_MAX_RETRIES 不在本表——
    # 它们由 _merge_observability_specs() 从 observability_config 的
    # subagent.callback_* 规则合并（默认值/说明同源，见 _OC_MERGE）。
    _a("CP_SUBAGENT_MAX_TURNS", CAT_SELF_HEALING, None,
       "子智能体单任务最大轮数", owner="agent/subagent/channel.py",
       validator=Validator("int")),
    # 【P5 本地推理档（2026-10-09）】断网场景的第三执行通道。默认关闭：关着时通道
    # 选择与改动前逐字相同；开启即允许执行器走本地 Ollama（不再是远端 API 调用）。
    # 【E2-1 运行中控制（2026-11-26）】默认**开启**：list/inbox 只读，send/interrupt 走
    # effect=write 的治理档；关闭时工具回 code=disabled、三条路由 404（一处环境变量回滚）。
    # 【E2-2 Team 任务板（2026-11-26）】默认开启：认领/交接只改 owner/租约，不改委派状态；
    # 关掉 ⇒ 4 条 /api/subagent/board* 路由 404（看板落盘本身不受影响）。
    # 【E0-2 ② 工具结果裁剪（2026-11-26）】spill 之后的第二道预算闸：超阈值留头 70%/尾 30%。
    _b("CP_TOOL_RESULT_PRUNER", CAT_SELF_HEALING, True,
       "工具结果裁剪开关；开启时超过 CP_TOOL_RESULT_PRUNE_CHARS 的长文本字段只留头尾",
       owner="agent/context/tool_result_pruner.py",
       impact="影响面：开启后超长工具结果中段不进上下文（标记注明被裁字符数；要全文请用更窄参数重跑或 read_spill）"),
    _a("CP_TOOL_RESULT_PRUNE_CHARS", CAT_SELF_HEALING, 32000,
       "工具结果裁剪阈值（字符，4000–200000）",
       owner="agent/context/tool_result_pruner.py",
       validator=Validator("int")),
    _b("CP_TEAM_BOARD_ENABLED", CAT_SELF_HEALING, True,
       "Team 任务板开关（认领/释放/交接 + 看板读面）；置 0/false/off 关闭 = 4 条 board 路由 404",
       owner="agent/subagent/task_board.py",
       impact="影响面：开启后界面/脚本可认领与交接委派任务（只改看板元信息，不触发执行）"),
    _b("CP_SUBAGENT_CONTROL_ENABLED", CAT_SELF_HEALING, True,
       "运行中子代理控制总开关（list/send/interrupt/inbox + 三条只读/写路由）；"
       "置 0/false/off 关闭 = 工具回 disabled、路由 404",
       owner="agent/subagent/runs.py",
       impact="影响面：开启后模型/界面可给运行中的子代理追加指令或协作式打断（写动作按治理轴审批）"),
    _mk("CP_WORKFLOW_COMPILER_DAILY_TOKEN_LIMIT", CAT_ORCHESTRATION, 200000,
        "流程编译器每日 token 上限（0=不限制；默认 200000）；超限返回 COMPILER_BUDGET_EXCEEDED（默认关开关下不生效）",
        owner="agent/workflow_learning/compiler.py",
        validator=_range_validator(0, 10000000, kind="int")),
    _mk("CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT", CAT_ORCHESTRATION, 100,
        "流程编译器每日 LLM 调用上限（0=禁止；默认 100）；超限返回 COMPILER_BUDGET_EXCEEDED（默认关开关下不生效）",
        owner="agent/workflow_learning/compiler.py",
        validator=_range_validator(0, 10000, kind="int")),
    _b("CP_WORKFLOW_COMPILER_ENABLED", CAT_ORCHESTRATION, False,
        "流程编译器（Phase 2；默认关）：开时才允许把自然语言意图编译为声明式 IR（LLM 只在编译期；候选 IR 必须过 validator；不自动执行）",
        owner="agent/workflow_learning/compiler.py",
        impact="影响面：开启后可由调用方触发编译（默认无自动入口）；不改变运行期工作流执行语义"),
    _b("CP_SUBAGENT_PERSIST_ENABLED", CAT_SELF_HEALING, False,
        "子代理运行记录落盘（P2-4 P0a；默认关）：开时 register/finish 写 data/subagent_runs/<run_id>/meta.json，"
        "启动读回只读历史（上次 running → interrupted，不自动恢复；不能 send/interrupt）",
        owner="agent/subagent/runs.py",
        impact="影响面：开启后子代理运行历史跨重启可读；只读，不改变执行/恢复语义"),
    _b("CP_SUBAGENT_PERSIST_TTL_DAYS", CAT_SELF_HEALING, 7,
        "子代理落盘历史保留天数（P2-4 收口；默认 7，夹在 1..365；仅 CP_SUBAGENT_PERSIST_ENABLED=1 时有数据）："
        "prune 时按 started_at 清过期历史（内存 + meta.json）",
        owner="agent/subagent/runs.py",
        impact="影响面：调小会更快清理历史 meta（超期 run 不再出现在历史、不可冷恢复）；调大保留更久"),
    _b("CP_SUBAGENT_PERSIST_MAX_PER_TREE", CAT_SELF_HEALING, 200,
        "每棵子代理树保留的已结束落盘历史条数上限（P2-4 收口；默认 200，夹在 1..2000）："
        "超出的按 started_at 淘汰最旧（每树独立计数；只计 persisted 且非 running）",
        owner="agent/subagent/runs.py",
        impact="影响面：调小会更快淘汰旧历史（最旧的超限 run 不再可查、不可冷恢复）；调大保留更多"),
    _b("CP_SUBAGENT_MAX_DEPTH", CAT_SELF_HEALING, 1,
        "子代理命名树深度上限（P2-4 P0c；默认 1）：lead/<name> = 1，lead/<name>/<child> = 2；"
        "超限的委派直接拒绝（subagent_tree_limit / E_SUBAGENT_TREE_LIMIT），不排队",
        owner="agent/subagent/runs.py",
        impact="影响面：调大后允许子代理再委派子代理（层数增加，成本/审计面扩大）"),
    _b("CP_PROMPT_TIER_ROUTING", CAT_SELF_HEALING, False,
        "分档提示词路由开关（2026-12-28；默认关）：on/1/true 时编排器按所选模型应用"
        "规划档/快速档提示词脚手架；关闭时提示词逐字不变",
        owner="agent/prompt_tiers.py",
        impact="影响面：开启后快速档模型追加显式执行脚手架（约 +119 tokens），关闭恢复五块基线"),
    _b("CP_SUBAGENT_MAX_ACTIVE_PER_TREE", CAT_SELF_HEALING, 8,
        "每棵子代理树同时运行中的 run 上限（P2-4 P0c；默认 8，对齐 DSH）：超限直接拒绝、不排队",
        owner="agent/subagent/runs.py",
        impact="影响面：调大后允许同一树内更多并发子代理（并发成本与资源占用上升）"),
    _b("CP_SUBAGENT_RESUME_ENABLED", CAT_SELF_HEALING, False,
        "子代理冷恢复开关（P2-4 P1；默认关）：开时 subagent_control action=resume 可显式恢复"
        "已完成/中断的历史 run（新 run 记 resumed_from；不继承旧授权/凭据/审批，按当前权限重算）",
        owner="agent/subagent/resume.py",
        impact="影响面：开启后模型/界面可让历史子代理再跑一轮（产生新成本与副作用；不自动复活）"),
    _a("CP_SUBAGENT_LOCAL_ENABLED", CAT_SELF_HEALING, False,
       "子代理本地推理档总开关；开启即允许执行器使用本地 Ollama（断网可跑），"
       "默认关闭 = 通道选择与改动前逐字相同",
       owner="agent/subagent/local_inference.py",
       impact="影响面：开启后子代理可走本地推理（不依赖远端 API）；需本机 Ollama 服务在跑"),
    _a("CP_SUBAGENT_LOCAL_ENGINE", CAT_SELF_HEALING, "ollama",
       "子代理本地推理引擎（当前仅 ollama 有真实实现；vLLM 未实现，选它会被拒）",
       owner="agent/subagent/local_inference.py"),
    _c("CP_SUBAGENT_LOCAL_MODEL", CAT_SELF_HEALING, "",
       "子代理本地推理模型名（如 qwen2.5:7b）；空 = 用 core.local_llm 的内置默认",
       owner="agent/subagent/local_inference.py"),
    _c("CP_SUBAGENT_LOCAL_API_BASE", CAT_SELF_HEALING, "",
       "子代理本地推理端点（本地回环地址，只读脱敏）；空 = 用引擎内置默认",
       owner="agent/subagent/local_inference.py"),
    # ── 集中式工具闸门（agent/tool_gate.py，接入点 = agent/tools/__init__.py::call()）──
    _b("CP_TOOL_GATE_ENABLED", CAT_SELF_HEALING, True,
       "集中式工具闸门总开关；置 0/false 等于关掉闸门的显式拒绝判定",
       owner="agent/tool_gate.py"),
    _b("CP_TOOL_GATE_STRICT", CAT_SELF_HEALING, False,
       "工具闸门严格模式：把 PermissionGateway 的 RBAC/ABAC 接进工具主链路（默认关闭）",
       owner="agent/tool_gate.py",
       impact="影响面：开启后未在角色白名单内的工具会被拒；请先确认角色清单与作息相关的 ABAC 规则"),
    # 【B 级理由】审批边界开关：它决定"requires_approval 的工具调用是被拒绝还是只告警"。
    #   默认**开启**（2026-09-17 反转）：审批闭环接通后，拦截是一条能走通的路径——
    #   闸门幂等挂单 → 人工在「治理 → 审批收件箱」裁决 → 模型原样重试即放行（单次有效）。
    #   此前默认关闭的唯一理由是"审批 UI 未接到工具调用上 ⇒ 拦截=永远失败"，该理由已消失。
    #   回滚 = 置 0/false/no/off（一处环境变量，不写数据文件）。
    _b("CP_TOOL_GATE_APPROVAL_ENFORCE", CAT_SELF_HEALING, True,
       "工具闸门审批边界开关：默认开启 ⇒ 描述符 trust.requires_approval 与治理平面 "
       "needs_approval 的工具调用走审批闭环（挂单 → 人工裁决 → 原样重试即放行，单次有效）；"
       "置 0/false/no/off = 退回「只告警不拦截」",
       owner="agent/tool_gate.py",
       impact="影响面：开启=审批边界生效（critical 工具如 shell_execute 需人工确认一次）；"
              "关闭=边界只告警不拦截"),
    # 【B 级理由】确认分级开关（TASK-06）：它决定 13 个 risk: high 工具是否真的逐次
    #   确认。默认**开启** —— 默认关闭等于"13 个 high 完全不触发确认"这个缺陷仍在。
    _b("CP_TOOL_CONFIRM_LEVEL_ENFORCE", CAT_SELF_HEALING, True,
       "工具侧确认分级 L0–L3 强制开关（TASK-06 / v1.4 §10.2）：默认开启 ⇒ "
       "data/tool_definitions/*.yaml 派生出的 confirm_level 生效（L0 免确认、"
       "L1 摘要确认可批量、L2 逐次确认单次有效、L3 默认禁止须显式预授权；"
       "13 个 risk: high 工具首次进入确认流）；置 0/false/no/off = 退回旧口径"
       "（只有 plane=govern / effect=extend / risk=critical 挂单）",
       owner="agent/tool_gate.py",
       impact="影响面：开启=write_file/edit/git/apply_patch/run_program 等 13 个 "
              "risk: high 工具的调用会要求人工确认（交互路径挂单，非交互路径直接拒绝）；"
              "关闭=退回改动前的二值口径。实测当前部署没有定时任务（0 条），"
              "故不存在「夜间任务集体失败」的既有风险",
       rollback="回滚：置 CP_TOOL_CONFIRM_LEVEL_ENFORCE=0（立即回到旧口径，不写数据文件）；"
                "或先置 CP_TOOL_CONFIRM_LEVEL_SHADOW=1 只告警不拦截"),
    # 【A 级理由】影子模式是"更宽"而非"更严"的开关：打开它只会让拦截变少（只告警），
    #   属于迁移期观测手段，不改变风险姿态，故不需要二次认证。
    _a("CP_TOOL_CONFIRM_LEVEL_SHADOW", CAT_SELF_HEALING, False,
       "工具侧确认分级影子模式（TASK-06 §6 迁移第一步）：置 1/true/yes/on ⇒ "
       "只记录「若按新规则将会要求确认」（告警 + 审计 decision=shadow_alert），"
       "不实际拦截。用于在真正开启拦截前先观察一个周期的命中面",
       owner="agent/tool_gate.py",
       impact="影响面：开启=分级判定只告警不拦截（不改变任何调用结果）；关闭=按 "
              "confirm_level 实际拦截",
       rollback="回滚：置 CP_TOOL_CONFIRM_LEVEL_SHADOW=0"),
    # ── 服务账号（第四类主体；agent/security/service_account.py，TASK-06）──
    # 【A 级理由（2026-09-22 新增）】这是"逐工具名单"，不是"整层关掉"：
    #   · 每个工具一行，**单次改动的爆炸半径就是一个工具**；一次点错不会放掉别的能力；
    #   · 真正"整层放宽"的两个入口仍是 **B 级**（CP_TOOL_GATE_APPROVAL_ENFORCE /
    #     CP_TOOL_CONFIRM_LEVEL_ENFORCE）—— 最粗那根杠杆没有被降级；
    #   · B 级要求**两位不同的人工**（`second_approver_must_differ`）。本机是单操作者
    #     部署，登记成 B 只会得到一个"永远批不过"的死按钮 —— 那比 A 级更坏：
    #     人会以为功能坏了，转而直接改 .env（绕过全部留痕）。
    #   · 变更仍受 `settings.change` 矩阵约束：**只有 human 放行**（auto / sub_agent /
    #     service_account 一律拒）⇒ 云枢无法给自己松绑；每次改动进审计链。
    _a("CP_TOOL_CONFIRM_LEVEL_EXEMPT", CAT_SELF_HEALING, "",
       "确认分级豁免名单（逗号分隔的工具名 / 能力 id）：列出的能力免「摘要确认」，"
       "不再进审批收件箱。界面入口：治理面板的「能力地图」与主线管理里的逐工具徽章开关",
       env_name="CP_TOOL_CONFIRM_LEVEL_EXEMPT", owner="agent/tool_gate.py",
       impact="影响面：只放大分级层里的「摘要确认」——权限策略黑名单 / 描述符 "
              "requires_approval（shell_execute、run_sandbox、ext_* 等仍要人工确认）/ "
              "伦理硬规则（禁 rm -rf /、格式化、关机…）/ RBAC 严格模式全部不受影响；"
              "子代理自己发出的工具调用仍各自过闸门",
       rollback="回滚：POST /api/cp/settings/CP_TOOL_CONFIRM_LEVEL_EXEMPT/reset 清除覆盖层，"
                "或把值置空（= 一个都不豁免）"),
    # 【2026-10-13 新增】权限档位：把"这次会话里要不要一条条点审批"变成一个用户可切的档，
    #   对齐 DSH 的 sandbox/permission modes。判在 agent/tool_gate.py（黑名单之后、审批之前）。
    #   登记为 A 级：它只改"这次会话的授权姿态"，不改任何能力本身；三个真正放宽整层的
    #   开关（CP_TOOL_GATE_APPROVAL_ENFORCE / CP_TOOL_CONFIRM_LEVEL_ENFORCE /
    #   CP_TOOL_GATE_STRICT）仍是各自的原级别。
    _a("CP_TOOL_PERMISSION_MODE", CAT_SELF_HEALING, "auto",
       "工具权限档位（对齐 DSH）：read_only 仅可查看（只放行只读能力）/ "
       "workspace 工作区修改（读写免审批，执行命令仍逐次确认）/ "
       "auto 自动审查（既有 L0–L3 分级，默认）/ full 完全权限（跳过全部审批）。"
       "界面入口：对话头部的权限档位选择器",
       env_name="CP_TOOL_PERMISSION_MODE", owner="agent/tool_gate.py",
       impact="影响面：直接决定本次会话里多少工具需要人工审批。full 会跳过 L1–L3、"
              "描述符 requires_approval 与兜底审批（权限策略黑名单、受限会话 sandbox_allowed、"
              "伦理硬规则不受影响）——这是主动放宽自己的授权，请只在可信环境使用。",
       rollback="回滚：POST /api/cp/settings/CP_TOOL_PERMISSION_MODE/reset 清除覆盖层，"
                "或把值设为 auto"),
    _c("CP_SERVICE_ACCOUNTS_PATH", CAT_SELF_HEALING,
       "data/service_accounts.json",
       "service_account 凭据文件路径（加密落盘，Fernet；只记账号 scope、"
       "已签发 jti 与吊销黑名单，不存令牌原文）。缺省在仓库 data/ 下；"
       "测试应指向临时目录（D6 不碰生产数据）",
       owner="agent/security/service_account.py"),
    _secret("CP_SERVICE_ACCOUNT_KEY", CAT_SELF_HEALING,
            "service_account 令牌的 HMAC-SHA256 签名密钥。未配置 ⇒ 本进程生成临时密钥，"
            "该进程签发的 SA 令牌在重启后一律失效（不放宽任何权限，故按可用性优先"
            "并留 WARNING）。生产使用必须显式配置",
            owner="agent/security/service_account.py"),
    _secret("CP_SERVICE_ACCOUNT_ENCRYPT_KEY", CAT_SELF_HEALING,
            "service_account 凭据文件的 Fernet 加密密钥（标准 Fernet key，"
            "即 cryptography.fernet.Fernet.generate_key() 的产物）。未配置 ⇒ "
            "凭据明文落盘并在日志告警（不放宽任何权限判定）。"
            "【不易】未复用 Yunshu_ENCRYPT_KEY：该名含小写，"
            "scripts/scan_settings.py 的常量模式 ^[A-Z][A-Z0-9_]*$ 解析不了它，"
            "用作读取点会使零缺口守卫多出一个 <unresolved> 家族",
            owner="agent/security/service_account.py"),
    # 【A 级理由】这是"让一个谎报成功的工具恢复可用"的开关，方向是**更严**（默认 0
    #   = 拒绝创建任务），打开它不会放宽任何权限，只会让一个已声明的能力真的生效。
    _a("CP_SCHEDULER_ACTION_EXECUTION", CAT_SELF_HEALING, False,
       "定时任务 action 是否真的会被执行（TASK-06 E13）。实测："
       "agent/scheduling.py::_execute_task 的 action 分支是 pass ⇒ 工具面 "
       "schedule_task 创建的任务会按时触发但不执行任何动作（谎报成功）。"
       "默认 0 ⇒ schedule_task 直接返回 error_code=NOT_IMPLEMENTED 并拒绝创建，"
       "使模型不再收到「成功」。注意：本开关只在代码里 "
       "agent/scheduling.ACTION_EXECUTION_IMPLEMENTED=True（action 分支真的接线）后才生效；"
       "当前该常量仍为 False，故即使置 1 也不会恢复创建。",
       owner="agent/scheduling.py",
       impact="影响面：默认 0=schedule_task 不可用（拒绝创建，返回 NOT_IMPLEMENTED）；"
              "置 1=恢复创建定时任务，但动作是否真的执行取决于 action 分支是否已实现"),
    # 【B 级理由】可调用性过滤开关：它决定"声明为不可被 LLM 调用的工具是否真的从模型
    #   可见集里消失"。默认**开启**，且当前唯一被判否的 process_distill_run 本就是
    #   internal ⇒ 打开前后模型可见集完全相同（零行为变化，见
    #   tests/unit/test_tool_callability.py 的不变量断言）。回滚 = 置 0/false/no/off。
    _b("CP_TOOL_CALLABILITY_ENFORCE", CAT_SELF_HEALING, True,
       "工具可调用性过滤开关：默认开启 ⇒ data/tool_definitions/*.yaml 里 "
       "llm_callable=false / callable_mode=manual / 被权限策略拒绝的工具不进模型可见集"
       "（口径见 agent/lines/callability.py）；置 0/false/no/off = 退回「只隐藏 internal」",
       owner="agent/tools/__init__.py",
       impact="影响面：开启=按声明隐藏不可调用工具（当前与只隐藏 internal 等价）；"
              "关闭=声明只进清单、不影响模型可见集"),
    _a("CP_TOOL_APPROVAL_TTL_SEC", CAT_SELF_HEALING, 900,
       "工具审批单的有效期（秒）：人工批准后须在该窗口内完成那次调用，超时即失效需重新审批；"
       "默认 900（与审批会话 ≤15min 口径一致）",
       owner="agent/tool_approval.py"),
# 【2026-09-22 集成补登记：L2 跨进程消费互斥引入的新读取点】
# 该键由 `agent/tool_approval.py::_lock_timeout_seconds()` 读取（默认 5.0；负数/非法回落默认）。
# 必须登记的原因是可机械核验的：`tests/unit/test_settings_registry.py::TestMechanicalZeroGap`
# 要求"每个 os.environ 读取点都在登记表里"，否则开关中心与登记表之间会出现**无声缺口**
# （本次集成实测：L2 引入该键后那两条零缺口用例立刻变红，正是这个机制在起作用）。
_a("CP_TOOL_APPROVAL_LOCK_TIMEOUT_SEC", CAT_SELF_HEALING, 5.0,
   "审批消费台账跨进程锁的等锁上限（秒）：超过该时长仍拿不到锁即按 fail-closed 处理"
   "（不得静默放行）；默认 5.0，置 0 = 不等待（立即失败）",
   owner="agent/tool_approval.py"),
    _c("CP_TOOL_APPROVAL_USES_PATH", CAT_SELF_HEALING,
       "data/tool_approval_uses.jsonl",
       "工具审批消费台账路径（append-only，记录哪张审批单已被哪次调用消费）；"
       "审批流记录本身是决策权威，本台账只解决「批准不可重放」",
       owner="agent/tool_approval.py"),
    _a("CP_PERMISSION_DEFAULT_ROLE", CAT_SELF_HEALING, "guest",
       "严格模式下使用的角色（owner/admin/developer/guest）；非法值回退缺省值。"
       "【TASK-06（E15）】缺省值由 owner 改为 guest —— owner 的 allowed_tools 是 "
       "[\"*\"]（放行一切），使严格模式在缺省配置下形同虚设；治理面缺省必须是最小权限。"
       "需要旧行为请显式设为 owner",
       owner="agent/tool_gate.py"),
    _a("CP_PERMISSION_SESSION_SOURCE", CAT_SELF_HEALING, "cli",
       "严格模式下上报的会话来源（cli/web/api/scheduled），供 ABAC 的 session_source_in 规则判定",
       owner="agent/tool_gate.py"),
    # ────────────────────────────────────────────────────────
    #  能力层（TASK-05）：非 LLM 入口 + Loader + 知识库审计台账
    # ────────────────────────────────────────────────────────
    # 【B 级理由】它决定"整个 /capabilities/* 面（含 POST /capabilities/invoke）
    #   是否可达"。开启＝多出一组能触发真实能力执行的 HTTP 端点；关闭＝完全回到
    #   改动前（404）。默认**开启**是 E1 的要求（"关掉 LLM 后三条链路仍可用"
    #   必须在默认配置下成立），回滚只需置 0/false/no/off。
    _b("CP_CAPABILITY_API_ENABLED", CAT_SELF_HEALING, True,
       "能力层非 LLM 入口开关：默认开启 ⇒ /capabilities/tools、/capabilities/invoke、"
       "/capabilities/skills/search、/capabilities/<name>、/capabilities/health 可用；"
       "置 0/false/no/off ⇒ 这些端点全部不存在（404），平台行为回到改动前",
       owner="agent/server_routes/routes_capabilities.py",
       impact="影响面：是否对外暴露可查询/可调用能力的 HTTP 面（POST /capabilities/invoke "
              "会经 tools.call() 真实执行工具，闸门/审批/限流照常生效）"),
    # 【B 级理由】它决定"哪些传输层 Loader 参与能力调用"。全部禁掉会让
    #   location=remote 的能力一律 unhealthy（本地能力不受影响）。
    _a("CP_CAPABILITY_LOADER_DISABLED", CAT_SELF_HEALING, "",
       "禁用的 Loader 列表（逗号分隔，取值 local/stdio/sse/http）；空串=全部启用。"
       "用于逐 Loader 独立熔断与定位问题（TASK-05 §6 的回滚方案）",
       owner="agent/capregistry/loader.py",
       impact="影响面：被禁的传输层承载的能力会标 unhealthy（不阻断平台启动）"),
    _c("CP_CAPABILITY_STDIO_SERVER", CAT_SELF_HEALING,
       "mcp_services/yunshu_mcp_server.py",
       "stdio Loader 驱动 MCP 服务端的脚本路径（相对仓库根或绝对路径）",
       owner="agent/capregistry/loader.py"),
    _a("CP_CAPABILITY_STDIO_PREWARM", CAT_SELF_HEALING, 0,
       "stdio Loader 的预热池大小（常驻子进程数，0=按需启动 1 个）",
       owner="agent/capregistry/loader.py"),
    _c("CP_CAPABILITY_ENDPOINTS", CAT_SELF_HEALING, "",
       "远端 MCP 端点表：`kind:name=url` 逗号分隔（kind ∈ sse/http），"
       "如 `http:weather=http://127.0.0.1:9000/mcp`；空串=无远端端点登记",
       owner="agent/capregistry/loader.py"),
    _a("CP_CAPABILITY_HTTP_TIMEOUT", CAT_SELF_HEALING, 20,
       "远端 Loader（stdio/sse/http）的单次请求超时秒数",
       owner="agent/capregistry/loader.py", validator=Validator("int")),
    # 【A 级理由】它是**防护性上限**，不是能力开关：调大只会让单次响应更大更慢。
    #   为什么需要它：10,000 条合成扩容压测实测无条件全量信封 p99 = 2244ms
    #   （远超 v1.4 附录 C 的 100ms），而主键查询 p99 仅 0.001ms
    #   ⇒ 退化的是"一次全量序列化"，不是"查询"。故默认分页 500 条。
    _a("CP_CAPABILITY_DEFAULT_PAGE", CAT_SELF_HEALING, 500,
       "/capabilities/tools 的默认分页大小（1..2000）：未显式传 limit 时按此截断，"
       "响应里以 data.truncated=true 明示被截断（不静默）；调大即放大单次响应体与耗时",
       owner="agent/server_routes/routes_capabilities.py",
       validator=Validator("int")),
    # 【B 级理由】它决定"非交互来源（cron/CI）遇审批边界时是明确失败还是悬挂等单"。
    #   开启＝方案 A（返回明确错误码 denied，不产生永远等不到的单号）；
    #   关闭＝回到既有行为（挂单后非交互调用永远拿不到结果，即 TASK-05 记录的确定缺陷）。
    _b("CP_CAPABILITY_NONINTERACTIVE_APPROVAL", CAT_SELF_HEALING, True,
       "非交互调用的审批处置开关（TASK-05 方案 A）：默认开启 ⇒ 身份为 "
       "system/service_account 的调用遇到审批边界时返回明确错误码 denied + 可操作说明，"
       "不产生悬挂审批单；置 0 = 回到既有的『挂单后非交互调用等不到结果』行为",
       owner="agent/capregistry/invoke.py",
       impact="影响面：cron/CI 调用高危工具时是明确失败还是静默悬空"),
    _c("CP_KNOWLEDGE_AUDIT_LOG", CAT_SELF_HEALING, "data/audit/knowledge_audit.jsonl",
       "知识库审计的结构化审计台账路径（append-only JSONL；CI 面与 Agent 面共用）",
       owner="agent/knowledge/audit_entry.py"),
    _a("CP_SUBAGENT_DEFAULT_TOOLS",
       CAT_SELF_HEALING,
       "read_file,search_files,list_directory,get_file_info,grep,write_file,run_sandbox",
       "委派默认授予子代理的工具子集（逗号分隔；空串 = 不授予任何工具，退化为纯推理委派）；"
       "写/执行类按 2026-12-26 调查边界再过滤（write_file 只能写隔离调查目录、run_sandbox 纯计算）",
       owner="agent/tools/subagent_tools.py"),
    # 【B 级理由】它是"一次调用起 N 个真实子代理"的**爆炸半径上限**：调高即按倍数放大
    #   成本与副作用（与 CP_REPAIR_MAX_ROUNDS / META_EDIT_MAX_* 同类，故取更严的 B）。
    _b("CP_FAN_OUT_MAX_TASKS", CAT_SELF_HEALING, 16,
       "单次 fan_out（并行多线委派）最多派发的任务数（越界/非法值回退默认 16）",
       owner="agent/tools/fan_out_tools.py", validator=Validator("int"),
       impact="影响面：并发子代理数量与成本放大倍数（单次调用的爆炸半径）"),
     # 【A 级理由】它只影响「要不要逐任务显式授权」，不改任何工具的能力边界；
     # 2026-12-26 调查边界先剔除了写/执行/治理类，当前主线工具已无可扣留项；
     # 开关保留，供未来非调查的 needs_approval 工具使用（届时仍默认关）。
     _a("CP_SUBAGENT_FANOUT_ALLOW_APPROVAL_TOOLS", CAT_SELF_HEALING, "0",
       "fan_out 全局放行「需确认」工具（1/true/yes/on 开启；默认 0 = 每个任务必须显式 "
       "allow_approval_tools=true 才授予）。注：2026-12-26 子代理调查边界会先剔除写/执行/"
       "治理类工具，当前主线工具已无可扣留项；本开关保留给未来非调查的 needs_approval 工具",
       owner="agent/tools/fan_out_tools.py"),
    _c("APPROVAL_RECORDS_PATH", CAT_SELF_HEALING, None,
       "审批记录落盘路径（只读）", owner="agent/skills_mgmt/approval.py"),
    _c("SKILLS_REVIEW_AUDIT_FILE", CAT_SELF_HEALING, None,
       "技能评审审计文件路径（只读）；config.yaml 路径 "
       "skills_mgmt.review.audit_file（agent/skills_mgmt/review_gate.py:175-178）",
       owner="agent/skills_mgmt/review_gate.py",
       config_path="skills_mgmt.review.audit_file"),
    _c("VALUE_GUARD_RULES_PATH", CAT_SELF_HEALING, None,
       "价值守卫规则文件路径（只读）",
       owner="agent/skills_mgmt/value_guard.py"),
    _a("VALUE_GUARD_LLM_ENABLED", CAT_SELF_HEALING, False,
       "价值守卫是否额外调用 LLM 判定（增加成本）",
       owner="agent/skills_mgmt/value_guard.py"),
    _a("CP_EVENTS_AUDIT_MIRROR", CAT_SELF_HEALING, True,
       "治理类事件镜像写入链式审计（S2-02 联动表）",
       owner="agent/observability/events.py"),
    _b("AUDIT_CHAIN_ENABLED", CAT_SELF_HEALING, True,
       "链式审计（SQLite append-only）总开关；关闭等于审计链失效",
       owner="agent/audit/facade.py",
       impact="影响面：全部治理动作是否入链、verify_chain 是否还有意义"),
    _b("AUDIT_UI_ENABLED", CAT_SELF_HEALING, True,
       "UI 侧操作留痕开关；关闭后 UI 治理动作不再留痕",
       owner="agent/audit/ui_middleware.py"),
    _a("AUDIT_DUAL_WRITE", CAT_SELF_HEALING, True,
       "审计双写（链式 + 旧 JSONL 轨道）开关",
       owner="agent/audit/facade.py"),
    _a("AUDIT_LEGACY_WRITE", CAT_SELF_HEALING, True,
       "旧 JSONL 审计轨道写入开关", owner="agent/audit/migration.py"),
    _a("AUDIT_TRACE_EVENTS", CAT_SELF_HEALING, True,
       "trace 事件写入审计的开关",
       owner="agent/observability/trace_v2.py"),
    _a("AUDIT_UI_MAX_BODY_BYTES", CAT_SELF_HEALING, 1048576,
       "UI 审计记录的最大请求体字节数（超出即截断）",
       owner="agent/audit/ui_middleware.py", validator=Validator("int")),
    _a("AUDIT_UI_SKIP_PREFIXES", CAT_SELF_HEALING, "",
       "UI 审计跳过的路径前缀（逗号分隔）",
       owner="agent/audit/ui_middleware.py"),
    _c("AUDIT_DB_PATH", CAT_SELF_HEALING, None,
       "链式审计 SQLite 数据库路径（只读）",
       owner="agent/audit/facade.py"),
    _c("AUDIT_ROOTS_PATH", CAT_SELF_HEALING, None,
       "每日 Merkle 根文件路径（只读）", owner="agent/audit/facade.py"),
    _secret("AUDIT_SIGNING_KEY", CAT_SELF_HEALING,
            "审计链签名私钥路径（只读；永不返回明文）",
            owner="agent/audit/facade.py"),

    # ────────────────────────────────────────────────────────
    #  二、学习与进化
    # ────────────────────────────────────────────────────────

    # 【裁定 D-20260922-01（2026-09-22）】本两项登记默认值与代码事实**相反**
    # （声明 False / 代码 True）⇒ 按代码对齐为 True，只改登记值，不动业务默认。
    # 依据：agent/evolution/injector.py:112-114 —— get_evolution_config() 取值
    #   "enabled": _env_bool("EVOLUTION_ENABLED", _yaml_bool(cfg, "enabled", True))
    #   "llm_generate": _env_bool("EVOLUTION_LLM_GENERATE", _yaml_bool(cfg, "llm_generate", True))
    # ⇒ config.yaml 的 evolution 节缺项时两者均为 True。
    # 为何改登记值是安全的（与裁定 D-20260921-09 同口径）：注册表的 default
    # **从不写入 os.environ**——bootstrap.py:58-76 只遍历**覆盖层里已存在的键**，
    # resolver.py:376-385 只把 resolved.value（覆盖层值）写 env；
    # 全仓唯一会用 spec.default 作运行态落点的是 resolver.py:426（reset 时回写
    # ObservabilityConfig），它受 _is_observability_path(spec) 把关 —— 即
    # config_path 必须命中 observability_rule_paths() 的既有规则路径之一。
    # 【L1 更正】本两项在 L1 之后**已有** config_path（见下），故"无 config_path"
    # 不再是豁免理由；真正的豁免理由是：evolution.enabled / evolution.llm_generate
    # **不在** observability_rule_paths() 里 ⇒ _is_observability_path 仍为 False，
    # resolve() 只经 _config_lookup 读 config.yaml，**绝不写**任何运行态。
    # 故本表 default 只影响**展示与来源判定**
    # （resolve() 的 value/display_value、「当前值」来源标注）。
    # 【L1（2026-09-22）】补登记 config_path：get_evolution_config() 真实读
    #   config.yaml **顶层** evolution: 段（injector.py:106 data.get("evolution")），
    #   故 evolution.enabled / evolution.llm_generate / evolution.storage_path
    #   三条是真实读取路径，登记它们之后 resolve() 的 source 才能如实显示 config。
    #   注意：现网 config.yaml 并**没有**顶层 evolution:（只有 learning.evolution，
    #   而它无读取方）⇒ 今天这三项的取值与来源**不变**（仍是 default）；
    #   一旦有人在 config.yaml 补上该段，UI 会立刻如实跟随（这正是本项修复的目的）。
    _b("EVOLUTION_ENABLED", CAT_LEARNING, True,
       "技能进化总开关（自动产出候选技能）；"
       "真实默认 True，出处 agent/evolution/injector.py:112（config.yaml 无 evolution.enabled 时）",
       owner="agent/evolution/injector.py",
       config_path="evolution.enabled"),
    _b("EVOLUTION_LLM_GENERATE", CAT_LEARNING, True,
       "进化候选是否用 LLM 生成（关闭则只做启发式变异）；"
       "真实默认 True，出处 agent/evolution/injector.py:113-114"
       "（config.yaml 无 evolution.llm_generate 时）",
       owner="agent/evolution/injector.py",
       config_path="evolution.llm_generate"),
    _b("EVOLUTION_SCHEDULE_ENABLED", CAT_LEARNING, False,
       "离线进化调度器开关（按 cron 自动跑进化轮）",
       owner="agent/skills_mgmt/offline_evolver.py"),
    _b("EVOLUTION_DYNAMIC_BUDGET", CAT_LEARNING, False,
       "进化预算动态调整（按历史收益自适应）",
       owner="agent/skills_mgmt/offline_evolver.py"),
    _a("EVOLUTION_ARCHIVE_AUTO_RECORD", CAT_LEARNING, True,
       "进化谱系自动记录（不改行为，只留痕）",
       owner="agent/skills_mgmt/enhancer.py"),
    _a("EVOLUTION_CRON_EXPR", CAT_LEARNING, "",
       "离线进化调度表达式（cron）；下一次调度轮生效",
       owner="agent/skills_mgmt/offline_evolver.py",
       apply_mode=EFFECT_NEXT_TASK),
    _a("EVOLUTION_DEFAULT_EVALUATOR", CAT_LEARNING, "heuristic",
       "进化默认评测器（heuristic / 其他注册评测器）",
       owner="agent/skills_mgmt/offline_evolver.py"),
    _a("EVOLUTION_PARENT_STRATEGY", CAT_LEARNING, "",
       "亲本选择策略", owner="agent/skills_mgmt/parent_selection.py"),
    _a("EVOLUTION_BUDGET_MIN", CAT_LEARNING, None,
       "进化单轮最小预算（token）",
       owner="agent/skills_mgmt/offline_evolver.py"),
    _a("EVOLUTION_MAX_TOKENS_PER_ROUND", CAT_LEARNING, 500000,
       "进化单轮最大 token 预算",
       owner="agent/skills_mgmt/offline_evolver.py"),
    _a("EVOLUTION_PER_SKILL_TOKEN_BUDGET", CAT_LEARNING, None,
       "进化单个技能的 token 预算",
       owner="agent/skills_mgmt/offline_evolver.py"),
    _a("EVOLUTION_CHILD_PENALTY_N", CAT_LEARNING, None,
       "子代惩罚基数（防止谱系过度繁殖）",
       owner="agent/skills_mgmt/parent_selection.py", validator=Validator("int")),
    _a("EVOLUTION_CHILD_PENALTY_POWER", CAT_LEARNING, None,
       "子代惩罚指数", owner="agent/skills_mgmt/parent_selection.py",
       validator=Validator("int")),
    _a("EVOLUTION_ARCHIVE_ACTIVE_GENERATIONS", CAT_LEARNING, 10,
       "进化谱系保留的活跃代数",
       owner="agent/skills_mgmt/lineage.py", validator=Validator("int")),
    _c("EVOLUTION_ARCHIVE_PATH", CAT_LEARNING, None,
       "进化谱系归档路径（只读）", owner="agent/skills_mgmt/lineage.py"),
    _c("EVOLUTION_ARCHIVE_OLD_PATH", CAT_LEARNING, None,
       "进化谱系旧归档路径（迁移兼容，只读）",
       owner="agent/skills_mgmt/lineage.py"),
    _c("EVOLUTION_STORAGE_PATH", CAT_LEARNING, None,
       "进化存储根路径（只读）", owner="agent/evolution/injector.py",
       config_path="evolution.storage_path"),

    # 【L5（2026-09-23）】补登记 config_path：四个调度器（evolution_scheduler /
    #   feedback_agent / lifecycle / precipitate）都是**同型三层读取**
    #   （env > config.yaml <段>.<key> > 硬编码默认），此前 config_path 为空
    #   ⇒ UI 只显示 default，与模块真实取值相反。逐键读取点见各条描述里的
    #   「文件:行号」；对拍见 scripts/audit_settings_config_path_parity.py。
    _b("LEARNING_EVOLVER_ENABLED", CAT_LEARNING, False,
       "在线进化调度器开关（自动跑进化轮）；config.yaml 路径 "
       "learning.evolver.enabled"
       "（agent/skills_mgmt/evolution_scheduler.py:63-66）",
       owner="agent/skills_mgmt/evolution_scheduler.py",
       config_path="learning.evolver.enabled"),
    _b("LEARNING_FEEDBACK_AGENT_ENABLED", CAT_LEARNING, False,
       "反馈智能体调度器开关（自动消化用户反馈）；config.yaml 路径 "
       "learning.feedback_agent.enabled"
       "（agent/skills_mgmt/feedback_agent.py:73-76）",
       owner="agent/skills_mgmt/feedback_agent.py",
       config_path="learning.feedback_agent.enabled"),
    _b("LEARNING_LIFECYCLE_ENABLED", CAT_LEARNING, False,
       "技能生命周期调度器开关（自动归档/升级）；config.yaml 路径 "
       "learning.lifecycle.enabled（agent/skills_mgmt/lifecycle.py:75-78）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="learning.lifecycle.enabled"),
    _b("LEARNING_PRECIPITATE_ENABLED", CAT_LEARNING, False,
       "经验沉淀调度器开关（自动把经验沉淀为技能）；config.yaml 路径 "
       "learning.precipitate_enabled"
       "（agent/skills_mgmt/precipitate.py:49-51，★直接挂在 learning 下，"
       "不是 learning.precipitate.enabled）",
       owner="agent/skills_mgmt/precipitate.py",
       config_path="learning.precipitate_enabled"),
    _a("LEARNING_EVOLVER_DRY_RUN", CAT_LEARNING, True,
       "在线进化演练模式（true=只演练不落地）；config.yaml 路径 "
       "learning.evolver.dry_run"
       "（agent/skills_mgmt/evolution_scheduler.py:104-107）",
       owner="agent/skills_mgmt/evolution_scheduler.py",
       config_path="learning.evolver.dry_run"),
    _a("LEARNING_FEEDBACK_AGENT_DRY_RUN", CAT_LEARNING, True,
       "反馈智能体演练模式（true=只演练不落地）；config.yaml 路径 "
       "learning.feedback_agent.dry_run"
       "（agent/skills_mgmt/feedback_agent.py:114-117）",
       owner="agent/skills_mgmt/feedback_agent.py",
       config_path="learning.feedback_agent.dry_run"),
    _a("LEARNING_LIFECYCLE_DRY_RUN", CAT_LEARNING, True,
       "技能生命周期演练模式（true=只演练不落地）；config.yaml 路径 "
       "learning.lifecycle.dry_run（agent/skills_mgmt/lifecycle.py:187-190）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="learning.lifecycle.dry_run"),
    _a("LEARNING_EVOLVER_INTERVAL_DAYS", CAT_LEARNING, None,
       "在线进化调度间隔（天）；config.yaml 路径 learning.evolver.interval_days"
       "（agent/skills_mgmt/evolution_scheduler.py:84-88）",
       owner="agent/skills_mgmt/evolution_scheduler.py",
       config_path="learning.evolver.interval_days",
       apply_mode=EFFECT_NEXT_TASK),
    _a("LEARNING_FEEDBACK_AGENT_INTERVAL_HOURS", CAT_LEARNING, None,
       "反馈智能体调度间隔（小时）；config.yaml 路径 "
       "learning.feedback_agent.interval_hours"
       "（agent/skills_mgmt/feedback_agent.py:94-98）",
       owner="agent/skills_mgmt/feedback_agent.py",
       config_path="learning.feedback_agent.interval_hours",
       apply_mode=EFFECT_NEXT_TASK),
    _a("LEARNING_LIFECYCLE_INTERVAL_HOURS", CAT_LEARNING, None,
       "技能生命周期调度间隔（小时）；config.yaml 路径 "
       "learning.lifecycle.interval_hours"
       "（agent/skills_mgmt/lifecycle.py:95-99）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="learning.lifecycle.interval_hours",
       apply_mode=EFFECT_NEXT_TASK),
    _a("LEARNING_PRECIPITATE_INTERVAL_HOURS", CAT_LEARNING, None,
       "经验沉淀调度间隔（小时）；config.yaml 路径 "
       "learning.precipitate.interval_hours"
       "（agent/skills_mgmt/precipitate.py:68-72）",
       owner="agent/skills_mgmt/precipitate.py",
       config_path="learning.precipitate.interval_hours",
       apply_mode=EFFECT_NEXT_TASK),
    _a("LEARNING_LIFECYCLE_UNUSED_DAYS", CAT_LEARNING, None,
       "技能多久未使用才进入归档候选（天）；config.yaml 路径 "
       "learning.lifecycle.unused_days（agent/skills_mgmt/lifecycle.py:118-122）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="learning.lifecycle.unused_days"),
    _a("LEARNING_LIFECYCLE_ARCHIVE_DAYS", CAT_LEARNING, None,
       "技能归档保留天数；config.yaml 路径 learning.lifecycle.archive_days"
       "（agent/skills_mgmt/lifecycle.py:141-145）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="learning.lifecycle.archive_days"),
    _a("LEARNING_LIFECYCLE_UPGRADE_THRESHOLD", CAT_LEARNING, None,
       "技能升级判定阈值；config.yaml 路径 skills_mgmt.scale.upgrade_threshold"
       "（备用路径 learning.lifecycle.upgrade_threshold，见 "
       "agent/skills_mgmt/lifecycle.py:164-168：前者为 None 才读后者；"
       "两条路径都登记，取值次序与模块一致）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="skills_mgmt.scale.upgrade_threshold",
       config_path_aliases=("learning.lifecycle.upgrade_threshold",)),
    _c("LEARNING_EVOLVER_AUDIT_FILE", CAT_LEARNING, None,
       "在线进化审计文件路径（只读）；config.yaml 路径 "
       "learning.evolver.audit_file"
       "（agent/skills_mgmt/evolution_scheduler.py:121-124）",
       owner="agent/skills_mgmt/evolution_scheduler.py",
       config_path="learning.evolver.audit_file"),
    _c("LEARNING_FEEDBACK_AGENT_AUDIT_FILE", CAT_LEARNING, None,
       "反馈智能体审计文件路径（只读）；config.yaml 路径 "
       "learning.feedback_agent.audit_file"
       "（agent/skills_mgmt/feedback_agent.py:131-134）",
       owner="agent/skills_mgmt/feedback_agent.py",
       config_path="learning.feedback_agent.audit_file"),
    _c("LEARNING_LIFECYCLE_AUDIT_FILE", CAT_LEARNING, None,
       "技能生命周期审计文件路径（只读）；config.yaml 路径 "
       "learning.lifecycle.audit_file（agent/skills_mgmt/lifecycle.py:204-207）",
       owner="agent/skills_mgmt/lifecycle.py",
       config_path="learning.lifecycle.audit_file"),
    _c("LEARNING_PRECIPITATE_AUDIT_FILE", CAT_LEARNING, None,
       "经验沉淀审计文件路径（只读）；config.yaml 路径 "
       "learning.precipitate.audit_file（agent/skills_mgmt/precipitate.py:88-91）",
       owner="agent/skills_mgmt/precipitate.py",
       config_path="learning.precipitate.audit_file"),

    # 成本刹车阈值（B：成本刹车阈值）
    # 【L5（2026-09-23）】补登记 config_path。注意两者层级不同：
    #   CP_BUDGET_BRAKE_ENABLED 读 config.yaml **顶层** budget.enabled；
    #   LEARNING_BUDGET_* 读 learning.budget.<key>，且其优先级是
    #   env > config.yaml learning.budget > models.yaml cost_limits > 硬编码默认
    #   （agent/learning_budget.py:90-125 的三段式），config.yaml 只是其中一层。
    _b("CP_BUDGET_BRAKE_ENABLED", CAT_LEARNING, False,
       "成本刹车（预算制动）总开关；config.yaml 路径 budget.enabled"
       "（agent/monitoring/cost_brake.py:351/356/508）",
       owner="agent/monitoring/cost_brake.py",
       config_path="budget.enabled"),
    _b("LEARNING_BUDGET_MODE", CAT_LEARNING, None,
       "学习预算模式（如 normal / strict / off）；config.yaml 路径 "
       "learning.budget.mode（agent/learning_budget.py:107-110）",
       owner="agent/learning_budget.py",
       config_path="learning.budget.mode"),
    _b("LEARNING_BUDGET_MAX_DAILY_TOKENS", CAT_LEARNING, None,
       "学习预算每日 token 上限（成本刹车阈值）；config.yaml 路径 "
       "learning.budget.max_daily_tokens（agent/learning_budget.py:107-110）",
       owner="agent/learning_budget.py",
       config_path="learning.budget.max_daily_tokens"),
    _b("LEARNING_BUDGET_MAX_SINGLE_ACTION_TOKENS", CAT_LEARNING, None,
       "学习预算单动作 token 上限（成本刹车阈值）；config.yaml 路径 "
       "learning.budget.max_single_action_tokens"
       "（agent/learning_budget.py:107-110）",
       owner="agent/learning_budget.py",
       config_path="learning.budget.max_single_action_tokens"),
    _b("LEARNING_BUDGET_RECOVERY_SECONDS", CAT_LEARNING, None,
       "预算耗尽后的恢复等待时长（秒）；config.yaml 路径 "
       "learning.budget.recovery_seconds（agent/learning_budget.py:107-110）",
       owner="agent/learning_budget.py",
       config_path="learning.budget.recovery_seconds"),

    # 学习观测 / 阈值（A）
    # 【L1（2026-09-22）】补登记 config_path：本族 6 项在 `novelty_hooks.py` 里都是
    #   三层取值（env > config.yaml > 硬编码默认），config 段为
    #   `learning.sensor_learning.<key>`（novelty_hooks.py:74-81 _cfg_value() 逐条读取）。
    #   此前 config_path 为空 ⇒ UI 只显示 default，**与模块真实取值相反**：
    #   例 `SENSOR_LEARNING_ENABLED` 登记默认 False 而 config.yaml:145 显式 false、
    #   `SENSOR_LEARNING_DRIFT_THRESHOLD` 登记默认 None 而 config.yaml:148 显式 0.3。
    #   补登记只改 resolve() 的取值/来源标注（真实生效值由 novelty_hooks 自己算，不变）。
    _a("SENSOR_LEARNING_ENABLED", CAT_LEARNING, False,
       "传感器学习（新颖度探测）总开关；config.yaml 路径 learning.sensor_learning.enabled"
       "（agent/learning/novelty_hooks.py:84-89）",
       owner="agent/learning/novelty_hooks.py",
       config_path="learning.sensor_learning.enabled"),
    _a("SENSOR_LEARNING_DRIFT_THRESHOLD", CAT_LEARNING, None,
       "新颖度漂移阈值；config.yaml 路径 learning.sensor_learning.drift_threshold"
       "（agent/learning/novelty_hooks.py:92-104）",
       owner="agent/learning/novelty_hooks.py",
       config_path="learning.sensor_learning.drift_threshold"),
    _a("SENSOR_LEARNING_BASELINE_RETENTION_WEEKS", CAT_LEARNING, None,
       "新颖度基线保留周数；config.yaml 路径 "
       "learning.sensor_learning.baseline_retention_weeks"
       "（agent/learning/novelty_hooks.py:107-118）",
       owner="agent/learning/novelty_hooks.py",
       config_path="learning.sensor_learning.baseline_retention_weeks"),

    # ── 感知采集（2026-11-12）：watch_dirs + 周期采集 ──
    # 【为什么要登记】三项读取点都是 2026-11-12 新增的（agent/sensor_config.py、
    #   agent/learning/perception_cycle.py）。零缺口门（scripts/scan_settings.py --check）
    #   会把未登记的 env 读取点判红，CI 的「设置注册表」作业同口径。
    # 【为什么 watch_dirs 需要重启】FileWatcher 的 watchdog Observer 在启动期按目录
    #   建 watch（sensor/body_sensor.py::_init_file_watcher），热改白名单不会重新 schedule。
    _a("SENSOR_WATCH_DIRS", CAT_LEARNING, None,
       "感知文件监听的目录清单（逗号或分号分隔）；优先级 env > Config overrides > "
       "config.yaml sensor.watch_dirs > 默认（knowledge、data/inbox）。"
       "data/learning/ 会被强制剔除（监听学习产物 = 自激：每轮感知给自己造一条文件变更）。"
       "空/全部被剔除 ⇒ FileWatcher 不启动（覆盖读数会如实显示 watcher_running=false）"
       "（agent/sensor_config.py）",
       owner="agent/sensor_config.py",
       config_path="sensor.watch_dirs", needs_restart=True),
    _a("SENSOR_PERCEPTION_ENABLED", CAT_LEARNING, True,
       "感知周期采集总开关（默认开）：关掉后文件事件不再 drain、快照 diff 不再跑，"
       "感知侧学习只剩周级行为漂移事件（agent/learning/perception_cycle.py）",
       owner="agent/learning/perception_cycle.py"),
    _a("SENSOR_PERCEPTION_INTERVAL_SECONDS", CAT_LEARNING, 300,
       "感知周期采集间隔（秒，默认 300 = 5 分钟，最小 30）：每轮 drain FileWatcher 缓冲区；"
       "改动在下一次注册时生效（agent/learning/perception_cycle.py::tick_seconds）",
       owner="agent/learning/perception_cycle.py"),
    _a("SENSOR_CHANGE_DETECT_INTERVAL_SECONDS", CAT_LEARNING, 1800,
       "快照 diff（ChangeDetector.collect）节流（秒，默认 1800 = 30 分钟，最小 60）："
       "设备/进程枚举是 WMI 重活，过密只会把 novelty 记忆刷成进程增减噪音"
       "（agent/learning/perception_cycle.py::change_detect_seconds）",
       owner="agent/learning/perception_cycle.py"),
    _a("SENSOR_CHANGE_DETECT_SLOW_INTERVAL_SECONDS", CAT_LEARNING, 3600,
       "快照 diff 的贵分片（设备 WMI / 磁盘分区扫描）刷新间隔（秒，默认 3600，最小 300）："
       "便宜分片（进程/服务/注册表/环境/系统信息，实测 ~0.5s）仍按上一项 30 分钟一轮；"
       "本项决定设备插拔这类重活多久看一次（agent/learning/perception_cycle.py::"
       "change_detect_slow_seconds）",
       owner="agent/learning/perception_cycle.py"),
    # 【L5（2026-09-23）】补登记 config_path：三项都在 orchestrator.py 里读
    #   config.yaml（config 段见各条描述），此前留空 ⇒ UI 只显示 default。
    _a("LEARNING_REFLECTION_PERSIST", CAT_LEARNING, True,
       "反思产物是否写入检索面（持久化）；config.yaml 路径 "
       "learning.reflection_persist（agent/orchestrator/orchestrator.py:2810-2811）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="learning.reflection_persist"),
    _a("LEARNING_CONTEXT_ASSEMBLER_ENABLED", CAT_LEARNING, True,
       "ContextAssembler 旁路注入开关（三层记忆组装）；config.yaml 路径 "
       "learning.context_assembler.enabled"
       "（agent/orchestrator/orchestrator.py:3796-3798）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="learning.context_assembler.enabled"),
    _a("CRITIC_EVALUATION_ENABLED", CAT_LEARNING, None,
       "批评者（Critic）评测开关；config.yaml 路径 "
       "features.critic_evaluation_enabled"
       "（agent/orchestrator/orchestrator.py:2812-2813）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="features.critic_evaluation_enabled"),
    _a("PROMPT_OPT_THRESHOLD", CAT_LEARNING, None,
       "提示词优化触发阈值", owner="agent/cognitive/prompt_optimizer.py",
       validator=Validator("float")),
    _a("PROMPT_OPT_ABS_MIN_SCORE", CAT_LEARNING, None,
       "提示词优化绝对最低分", owner="agent/cognitive/prompt_optimizer.py",
       validator=Validator("float")),
    _a("PROMPT_OPT_MAX_VARIANTS", CAT_LEARNING, None,
       "提示词优化最大候选变体数",
       owner="agent/cognitive/prompt_optimizer.py", validator=Validator("int")),
    _a("PROMPT_OPT_FAILURE_BUCKET", CAT_LEARNING, None,
       "失败桶聚合条数上限",
       owner="agent/cognitive/prompt_optimizer.py", validator=Validator("int")),
    _a("PROMPT_OPT_FAILURE_TTL", CAT_LEARNING, None,
       "失败样本存活时长（秒）",
       owner="agent/cognitive/failure_bucket.py", validator=Validator("int")),
    _a("PROMPT_OPT_FAILURE_STORE", CAT_LEARNING, "memory",
       "失败样本存储后端（memory / redis）",
       owner="agent/cognitive/failure_bucket.py",
       validator=_enum("memory", "redis")),
    _a("REFLECTOR_LESSON_VERIFIABLE_TYPES", CAT_LEARNING,
       "general,analyze,query",
       "反思教训可验证类型白名单（逗号分隔）",
       owner="agent/cognitive/prompt_optimizer.py"),
    # 【L1】同上：三项在 novelty_hooks.py 里也是 env > config.yaml learning.sensor_learning.*
    #   三层取值（_audit_path/_draft_dir/_memory_dir），故登记真实 config 路径。
    _c("SENSOR_LEARNING_AUDIT_FILE", CAT_LEARNING, None,
       "新颖度审计文件路径（只读）；config.yaml 路径 "
       "learning.sensor_learning.audit_file"
       "（agent/learning/novelty_hooks.py:129-134）",
       owner="agent/learning/novelty_hooks.py",
       config_path="learning.sensor_learning.audit_file"),
    _c("SENSOR_LEARNING_DRAFT_DIR", CAT_LEARNING, None,
       "新颖度草稿目录（只读）；config.yaml 路径 "
       "learning.sensor_learning.draft_dir"
       "（agent/learning/novelty_hooks.py:121-126）",
       owner="agent/learning/novelty_hooks.py",
       config_path="learning.sensor_learning.draft_dir"),
    _c("SENSOR_LEARNING_MEMORY_DIR", CAT_LEARNING, None,
       "新颖度记忆目录（只读）；config.yaml 路径 "
       "learning.sensor_learning.memory_dir"
       "（agent/learning/novelty_hooks.py:137-142）",
       owner="agent/learning/novelty_hooks.py",
       config_path="learning.sensor_learning.memory_dir"),

    # ────────────────────────────────────────────────────────
    #  三、编排与规划
    # ────────────────────────────────────────────────────────

    _a("PLANNING_ENABLED", CAT_ORCHESTRATION, True,
       "规划引擎总开关（chat 主链路是否启用规划）",
       owner="agent/orchestrator/lifecycle_manager.py"),
    _a("PLANNING_WIRE_ENABLED", CAT_ORCHESTRATION, False,
       "规划引擎接入主链路的灰度开关（复杂任务走 PlanningCore）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="planning.wire_enabled", needs_restart=True),
    _a("PLANNING_WIRE_MIN_COMPLEXITY", CAT_ORCHESTRATION, "COMPLEX",
       "触发规划的最低复杂度（TRIVIAL/SIMPLE/NORMAL/COMPLEX）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="planning.wire_min_complexity",
       validator=_enum("TRIVIAL", "SIMPLE", "NORMAL", "COMPLEX")),
    _a("PLANNING_WIRE_TIMEOUT_SECONDS", CAT_ORCHESTRATION, 30,
       "规划调用超时（秒）；超时回退 LLM",
       owner="agent/orchestrator/orchestrator.py",
       config_path="planning.wire_timeout_seconds", validator=Validator("int")),
    # 【L5（2026-09-23）】补登记 config_path：本族 8 项在 orchestrator.py 里都是
    #   三层取值（env > config.yaml > 硬编码默认），config 段逐条如下。
    #   此前 config_path 为空 ⇒ resolver 永不去读 config.yaml ⇒ UI 只显示 default，
    #   与模块真实取值相反（谎报）。补登记只改 resolve() 的来源/取值标注，
    #   模块自己的生效值由 orchestrator 自己算，**不变**（逐键对拍见
    #   scripts/audit_settings_config_path_parity.py 的 --json 结果）。
    _a("ORCHESTRATOR_REJECT_ENABLED", CAT_ORCHESTRATION, None,
       "意图拒答（reject）机制开关；config.yaml 路径 "
       "orchestrator.reject.enabled（agent/orchestrator/orchestrator.py:2690-2694）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.reject.enabled"),
    _a("ORCHESTRATOR_REJECT_THRESHOLD", CAT_ORCHESTRATION, None,
       "拒答判定阈值；config.yaml 路径 orchestrator.reject.threshold"
       "（agent/orchestrator/orchestrator.py:2690-2694）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.reject.threshold",
       validator=Validator("float")),
    _a("ORCHESTRATOR_LLM_MIN_CONFIDENCE", CAT_ORCHESTRATION, None,
       "LLM 意图判定最低置信度（低于则走规则层）；config.yaml 路径 "
       "orchestrator.reject.llm_min_confidence"
       "（agent/orchestrator/orchestrator.py:2690-2694）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.reject.llm_min_confidence",
       validator=Validator("float")),
    _a("ORCHESTRATOR_SEMANTIC_LAYER_ENABLED", CAT_ORCHESTRATION, None,
       "语义层（相似度路由）开关；config.yaml 路径 "
       "orchestrator.semantic_layer.enabled"
       "（agent/orchestrator/orchestrator.py:1879-1887）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.semantic_layer.enabled"),
    _a("ORCHESTRATOR_SEMANTIC_MIN_SCORE", CAT_ORCHESTRATION, None,
       "语义层最低命中分；config.yaml 路径 orchestrator.semantic_layer.min_score"
       "（agent/orchestrator/orchestrator.py:1879-1887）。"
       "【P0-1 · 2026-09-28】RRF 路径上它只作为调用方阈值传给 loader，实际门槛由 loader 的"
       "标定闸门决定（有界相似度 >= _RRF_QUALITY_MIN，或 BM25 rank1 + 裕度 + 证据非单点偶然）；"
       "编排层不再用它复判；非 RRF 的单路 fallback 路径仍按原语义过滤。",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.semantic_layer.min_score",
       validator=Validator("float")),
    _a("ORCHESTRATOR_WF_LEARN_ENABLED", CAT_ORCHESTRATION, None,
       "工作流学习层开关；config.yaml 路径 "
       "workflow_learning.learn_from_interaction.enabled"
       "（agent/orchestrator/orchestrator.py:2132-2134）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="workflow_learning.learn_from_interaction.enabled"),
    _a("ORCHESTRATOR_WORKFLOW_LEARNING_LAYER_ENABLED", CAT_ORCHESTRATION, None,
       "工作流学习层（新版接线）开关；config.yaml 路径 "
       "orchestrator.workflow_learning_layer.enabled"
       "（agent/orchestrator/orchestrator.py:1938-1946）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.workflow_learning_layer.enabled"),
    _a("ORCHESTRATOR_WORKFLOW_LEARNING_MIN_SCORE", CAT_ORCHESTRATION, None,
       "工作流学习命中最低分；config.yaml 路径 "
       "orchestrator.workflow_learning_layer.min_score"
       "（agent/orchestrator/orchestrator.py:1938-1946）",
       owner="agent/orchestrator/orchestrator.py",
       config_path="orchestrator.workflow_learning_layer.min_score",
       validator=Validator("float")),
    _a("ORCHESTRATOR_TRAFFIC_REPORT_INTERVAL", CAT_ORCHESTRATION, 50,
       "路由流量报告输出间隔（次）",
       owner="agent/orchestrator/routing_observability.py"),
    _a("CONTEXT_USAGE_CHECK_INTERVAL", CAT_ORCHESTRATION, 30,
       "上下文用量检查间隔（秒）",
       owner="agent/orchestrator/orchestrator.py", validator=Validator("int")),
    _a("LLM_CALL_TIMEOUT", CAT_ORCHESTRATION, 60,
       "单次 LLM 调用超时（秒）",
       owner="agent/orchestrator/orchestrator.py", validator=Validator("int")),

    # ────────────────────────────────────────────────────────
    #  【跨任务补登】S9-01 新增 2 个 env 未登记（2026-09-13）
    #
    #  背景：S9-01（对话编排答非所问与跨轮串台修复）新增了这两个读取点但未登记；
    #  合并试跑时被零缺口硬守卫抓出（`missing=['ORCHESTRATOR_TURN_STATE_MAX_SESSIONS',
    #  'ORCHESTRATOR_WF_MATERIAL_MAX_CHARS']`）。
    #  ⚠️ 为什么 S9-01 自己没发现：它开发时 master 的守卫**本来就是红的**
    #  （另有 `<unresolved>` 与 39 条未登记 env），新缺口藏在既有噪声里。
    #  这正是"守卫要长期保持常绿"的理由 —— 红着的守卫会掩盖新违规。
    #  类型/默认值逐条取自真实读取点（`os.environ.get(<字面量>, "<默认>")`），
    #  两个都在**模块导入期**读取 ⇒ needs_restart=True。
    # ────────────────────────────────────────────────────────
    _a("ORCHESTRATOR_TURN_STATE_MAX_SESSIONS", CAT_ORCHESTRATION, 256,
       "会话级 turn state 的保留会话数上限（LRU 淘汰，默认 256）",
       owner="agent/orchestrator/turn_state.py", needs_restart=True),
    _a("ORCHESTRATOR_WF_MATERIAL_MAX_CHARS", CAT_ORCHESTRATION, 6000,
       "工作流素材注入的最大字符数（默认 6000，超出即截断）",
       owner="agent/orchestrator/orchestrator.py", needs_restart=True),
    _a("AUTONOMY_DEFAULT_LEVEL", CAT_ORCHESTRATION, None,
       "自主性默认等级（config.yaml autonomy.default_level）",
       owner="agent/autonomy.py", config_path="autonomy.default_level"),
    _a("CP_ACR_DIFFICULTY_FIT", CAT_ORCHESTRATION, False,
       "ACR 难度拟合（用难度校正成本系数）",
       owner="agent/eval/calibration.py"),
    _c("CP_UTC_COEFFICIENTS", CAT_ORCHESTRATION, None,
       "UTC 成本系数表路径（只读）", owner="agent/observability/utc.py"),
    _c("CP_UTC_PRICES", CAT_ORCHESTRATION, None,
       "UTC 价格表路径（只读）", owner="agent/observability/utc.py"),
    _c("CP_UTC_CACHED_PRICE_RATIO", CAT_ORCHESTRATION, None,
       "缓存命中 token 的计费比例（相对未命中输入价，只读）；默认 0.1，非法值回落默认"
       "（与 prometheus 的 cached 单价同口径）",
       owner="agent/observability/utc.py"),
    _a("CP_UTC_CNY_PRICING", CAT_ORCHESTRATION, True,
       "成本按 DeepSeek 官方人民币价目计费（高峰/空闲两档，改完立即生效）；"
       "关闭后回落美元价目表（回滚开关）",
       owner="agent/observability/utc.py"),
    _c("CP_UTC_ANCHOR_MODEL", CAT_ORCHESTRATION, None,
       "UTC 锚模型（成本口径基准，只读）；config.yaml 路径 llm.model"
       "（agent/observability/utc.py:356，docstring :325 自述三层优先级）",
       owner="agent/observability/utc.py",
       config_path="llm.model"),
    _a("CP_MODEL_FALLBACK_ENABLED", CAT_ORCHESTRATION, False,
       "模型降级链开关（主力模型不可用时回退）；本键只有 env 一层，"
       "config.yaml 无对应路径（agent/observability/model_degrade.py:57）",
       owner="agent/observability/model_degrade.py"),
    _a("CP_MODEL_FALLBACK_CHAIN", CAT_ORCHESTRATION, "",
       "模型降级链（逗号分隔的模型名，config 层可为列表或逗号串）；"
       "config.yaml 路径 llm.fallback_chain"
       "（agent/observability/model_degrade.py:84/89）",
       owner="agent/observability/model_degrade.py",
       config_path="llm.fallback_chain"),
    _a("LLM_CACHE_CONTROL_ENABLED", CAT_ORCHESTRATION, True,
       "LLM 响应缓存控制开关",
       owner="agent/tool_calling.py"),
    _a("CHAT_RESPONSE_CACHE", CAT_ORCHESTRATION, False,
       "工作台响应缓存（默认关）：同一问题在「轻量档 + 单轮无历史 + 无检索注入 + "
       "该轮无工具调用」下第二次起直接回放上次答案、整轮不调模型；进程级 + TTL 1h。"
       "检索/完整/多轮/带工具的轮次一律不读不写（结果依赖会话状态）"
       "（plugins/chat.py::workbench_sse）",
       owner="plugins/chat.py"),

    # ── TASK-08 子工作流 D：超时上界与重试预算 ──
    # 【为什么这几条归 B】把它们调到 0 就等于**关掉一道防护**
    #   （上界/预算本身就是防「无限阻塞」与「重试放大」的防线），
    #   与该分类既有的「关闭即降低防护的安全防线开关」口径一致。
    _b("CP_TOOL_HANDLER_TIMEOUT_SEC", CAT_ORCHESTRATION, 1800.0,
       "工具 handler 墙钟上界（秒）；0=不限。默认 1800 严格高于全部工具自述上限"
       "（test_tools 900 / lint 600 / git·shell 120），只把「无限」变「有界」",
       owner="agent/timeout_budget.py"),
    _b("CP_RETRY_MAX_ATTEMPTS", CAT_ORCHESTRATION, 6,
       "跨层总重试预算（次，只计重试不计首次尝试）；把工具/错误处理/MCP 三层"
       "相乘的重试放大收敛为任务级单一预算，超出即 deadline_exceeded",
       owner="agent/timeout_budget.py"),
    _b("CP_RETRY_DEADLINE_SEC", CAT_ORCHESTRATION, 60.0,
       "重试窗口总耗时上界（秒）；自第一次重试起算，0=不设耗时上界",
       owner="agent/timeout_budget.py"),
    _a("CP_RETRY_JITTER_FACTOR", CAT_ORCHESTRATION, 0.1,
       "工具调用重试与 MCP 重试的抖动系数（与 LLM 主链路 jitter_factor 对齐）",
       owner="agent/timeout_budget.py"),
    _a("CP_MCP_CALL_TIMEOUT_SEC", CAT_ORCHESTRATION, 30.0,
       "MCP adapter 调用上界兜底（秒）；仅在 McpServerConfig.timeout 缺省时生效",
       owner="agent/timeout_budget.py"),
    # ── E4-3 MCP resources / prompts（2026-11-27）────────────────────────
    # 【为什么是 A 级】只读能力；工具本身默认停用（YAML enabled: false）⇒ 打开它
    #   不改变防护姿态。本键只是"资源/模板进上下文"的字节闸门：超限回 too_large
    #   且不落盘（与图片 offload 同口径）。
    _a("CP_MCP_RESOURCE_MAX_BYTES", CAT_ORCHESTRATION, 262144,
       "单个 MCP resource/prompt 进入上下文的字节上限（超过回 too_large，不落盘）",
       owner="agent/tools/mcp_resource_tools.py",
       validator=_range_validator(1024, 16777216, kind="int")),
    _c("VISUAL_WORKFLOWS_STORE", CAT_ORCHESTRATION, None,
       "可视化工作流存储路径（只读）",
       owner="agent/server_routes/routes_visual_workflows.py"),
    _c("CP_EVAL_ANCHOR_DIR", CAT_ORCHESTRATION, None,
       "评测锚（L0/L2 Core-50）目录（只读）", owner="agent/eval/anchor.py"),
    _c("REPLAY_STORAGE_ROOT", CAT_ORCHESTRATION, None,
       "回放存储根路径（只读）", owner="agent/monitoring/replay_storage.py"),
    _c("CP_DIGESTION_CASE_DIR", CAT_ORCHESTRATION, None,
       "判定集（cases）目录（只读）", owner="agent/digestion/cases.py"),
    _a("CP_DIGESTION_CASE_BACKEND", CAT_ORCHESTRATION, "jsonl",
       "判定集存储后端", owner="agent/digestion/cases.py",
       validator=_enum("jsonl", "sqlite")),
    _a("CP_DIGESTION_SEED_PACK", CAT_ORCHESTRATION, "",
       "判定集种子包标识", owner="agent/digestion/cases.py"),
    _a("CP_DIGESTION_PROMOTE_DIR", CAT_ORCHESTRATION, "",
       "消化晋升产物目录", owner="agent/digestion/internalize.py"),
    _a("CP_DIGESTION_REPROBE_ENABLED", CAT_ORCHESTRATION, False,
       "消化复探（reprobe）开关", owner="agent/digestion/gate.py"),
    # ── S7-04 探活设施 + S7-06 判定集成本台账（合并后补齐登记）──
    # 说明：这 5 项由 S7-04 / S7-06 交付引入；本注册表在**合并态复跑零缺口门**时
    #       如实报出缺口（`CP_DIGESTION_LIVENESS_*` / `CP_DIGESTION_CASE_COST_DIR`），
    #       故在此补登记——这正是零缺口门"合并后仍有守护力"的证据。
    _b("CP_DIGESTION_LIVENESS_ENABLED", CAT_SKILLS, False,
       "native 能力探活调度总开关（默认关闭；开启即按周期自动执行抽样探活）",
       owner="agent/digestion/probe.py",
       impact="影响面：是否自动周期性发起 native 能力探活"
              "（只读测量，但属自动化执行类）"),
    _a("CP_DIGESTION_LIVENESS_PROBE_SIZE", CAT_SKILLS, 5,
       "单次探活的抽样规模（非法值回退默认 5）",
       owner="agent/digestion/probe.py", validator=_int_range(1, 1000)),
    _a("CP_DIGESTION_LIVENESS_MAX_TARGETS", CAT_SKILLS, 20,
       "单周期探活的能力数上限（预算上限；非法值回退默认 20）",
       owner="agent/digestion/probe.py", validator=_int_range(1, 10000)),
    _c("CP_DIGESTION_LIVENESS_DIR", CAT_SKILLS, None,
       "探活基线台账目录（只读；默认 <判定集根>/_liveness）",
       owner="agent/digestion/probe.py"),
    _c("CP_DIGESTION_CASE_COST_DIR", CAT_SKILLS, None,
       "判定集构建成本台账目录（只读；默认 <判定集根>/_case_cost）",
       owner="agent/digestion/case_cost.py"),
    _a("PREFLIGHT_FAKE_FAIL", CAT_ORCHESTRATION, "",
       "预检演练：强制失败注入（仅测试/演练用）",
       owner="agent/preflight/__main__.py"),

    # ────────────────────────────────────────────────────────
    #  四、技能与检索
    # ────────────────────────────────────────────────────────

    _a("SKILL_RERANKER_ENABLED", CAT_SKILLS, True,
       "技能检索重排开关", owner="agent/skills_mgmt/reranker.py"),
    _a("SKILL_RERANKER_MODEL", CAT_SKILLS, "",
       "技能重排模型名", owner="agent/skills_mgmt/reranker.py"),
    _a("SKILL_RERANKER_MIN_SCORE", CAT_SKILLS, None,
       "重排最低命中分", owner="agent/skills_mgmt/reranker.py",
       validator=Validator("float")),
    _a("SKILL_RERANKER_USE_ONNX", CAT_SKILLS, True,
       "重排是否使用 ONNX 运行时", owner="agent/skills_mgmt/reranker.py"),
    _a("SKILL_RERANKER_ONNX_VARIANT", CAT_SKILLS, "",
       "ONNX 变体（模型精度/量化档）", owner="agent/skills_mgmt/reranker.py"),
    _a("SKILL_RERANKER_TIMEOUT", CAT_SKILLS, None,
       "重排总超时（秒）", owner="agent/skills_mgmt/reranker.py"),
    _a("SKILL_RERANKER_RERANK_TIMEOUT", CAT_SKILLS, None,
       "单次重排调用超时（秒）", owner="agent/skills_mgmt/reranker.py"),
    _a("SKILL_RERANKER_HOT_RELOAD_INTERVAL", CAT_SKILLS, 30,
       "重排模型热更新检测间隔（秒）",
       owner="agent/skills_mgmt/reranker.py", validator=Validator("int")),
    _a("SKILL_RERANKER_MAX_CONCURRENCY", CAT_SKILLS, None,
       "重排最大并发", owner="agent/skills_mgmt/reranker_utils.py",
       validator=Validator("int")),
    _a("SKILL_NEGATIVE_INTENT_ENABLED", CAT_SKILLS, True,
       "负向意图（不该用技能的场景）识别开关",
       owner="agent/skills_mgmt/negative_intent_detector.py"),
    _a("SKILL_NEGATIVE_INTENT_THRESHOLD", CAT_SKILLS, None,
       "负向意图判定阈值",
       owner="agent/skills_mgmt/negative_intent_detector.py",
       validator=Validator("float")),
    _a("SKILL_INSTALL_MAX_RETRIES", CAT_SKILLS, 3,
       "技能安装最大重试次数",
       owner="agent/skills_mgmt/creator.py", validator=Validator("int")),
    _a("SKILL_INSTALL_RETRY_BACKOFF", CAT_SKILLS, 0.5,
       "技能安装重试退避基数（秒）",
       owner="agent/skills_mgmt/creator.py", validator=Validator("float")),
    # 【L5（2026-09-23）】补登记 config_path：六项都取自同一段
    #   config.yaml skills_mgmt.cleanup（cleanup_scheduler.py:69，逐个叶子见描述）。
    _a("SKILL_CLEANUP_UNUSED_DAYS", CAT_SKILLS, 90,
       "技能多久未使用进入清理候选（天）；config.yaml 路径 "
       "skills_mgmt.cleanup.unused_days"
       "（agent/skills_mgmt/cleanup_scheduler.py:69/87-88）",
       owner="agent/skills_mgmt/cleanup_scheduler.py",
       config_path="skills_mgmt.cleanup.unused_days", validator=Validator("int")),
    _a("SKILL_CLEANUP_ARCHIVED_DAYS", CAT_SKILLS, 180,
       "已归档技能保留天数；config.yaml 路径 "
       "skills_mgmt.cleanup.archived_days"
       "（agent/skills_mgmt/cleanup_scheduler.py:69/89-90）",
       owner="agent/skills_mgmt/cleanup_scheduler.py",
       config_path="skills_mgmt.cleanup.archived_days", validator=Validator("int")),
    _a("SKILL_CLEANUP_INTERVAL_HOURS", CAT_SKILLS, 24,
       "技能清理调度间隔（小时）；下一次调度轮生效；config.yaml 路径 "
       "skills_mgmt.cleanup.interval_hours"
       "（agent/skills_mgmt/cleanup_scheduler.py:69/81-82）",
       owner="agent/skills_mgmt/cleanup_scheduler.py",
       config_path="skills_mgmt.cleanup.interval_hours", validator=Validator("int"),
       apply_mode=EFFECT_NEXT_TASK),
    _a("SKILL_CLEANUP_UNUSED_DRY_RUN", CAT_SKILLS, True,
       "未使用技能清理演练模式；config.yaml 路径 "
       "skills_mgmt.cleanup.unused_dry_run"
       "（agent/skills_mgmt/cleanup_scheduler.py:69/85-86）",
       owner="agent/skills_mgmt/cleanup_scheduler.py",
       config_path="skills_mgmt.cleanup.unused_dry_run"),
    _a("SKILL_CLEANUP_ORPHANS_DRY_RUN", CAT_SKILLS, True,
       "孤儿技能清理演练模式；config.yaml 路径 "
       "skills_mgmt.cleanup.orphans_dry_run"
       "（agent/skills_mgmt/cleanup_scheduler.py:69/83-84）",
       owner="agent/skills_mgmt/cleanup_scheduler.py",
       config_path="skills_mgmt.cleanup.orphans_dry_run"),

    # 工具路由 / 检索阈值
    _a("AGENT_HYBRID_RERANKER", CAT_SKILLS, False,
       "工具路由是否启用混合重排",
       owner="agent/tool_router_reranker.py"),
    # 【E1-D】原登记：「工具路由混合检索的向量模型」/ 默认 `""` —— **与代码事实相反**。
    #   代码把它当**布尔开关**读（唯一判据 _resolve_embedding_env_override：
    #   0/false/no/off ⇒ 关，1/true/yes/on ⇒ 开，其余 ⇒ 未表态），
    #   向量模型名另有固定常量（_DEFAULT_MODEL），本 env **不参与选型**。
    #   默认值取代码事实：env 缺席时 HybridRetriever.__init__ 照常预热 ⇒ 启用；
    #   风险级保持 A（它降级的是**能力**——退化为纯 BM25 这条既有、被测试覆盖的
    #   路径——不是拆除任何防护闸门，与同族 AGENT_HYBRID_RERANKER 同级）。
    _a("AGENT_HYBRID_EMBEDDING", CAT_SKILLS, True,
       "混合检索向量腿开关（不是模型名；向量模型是固定常量，本环境变量不选型）。"
       "默认启用。关法：置 0/false/no/off —— 关到「抑制预热」这一层："
       "HybridRetriever 构造时不再启动 EmbeddingIndex.preheat 子进程，本次进程不拉模型"
       "（省约 18s/450MB），检索退化为纯 BM25（degraded=True，下发集相应变小）；"
       "但不是硬禁用：若另有调用方直接触发 EmbeddingIndex.search/preheat"
       "（内部会 _ensure_worker），向量腿仍会被拉起。置 1/true/yes/on 与默认同为启用。",
       owner="agent/tool_router_hybrid.py"),
    _a("AGENT_HYBRID_ALPHA", CAT_SKILLS, None,
       "混合检索权重系数（RRF/线性融合）",
       owner="agent/tool_router_hybrid.py", validator=Validator("float")),
    _a("AGENT_RERANKER_MODEL", CAT_SKILLS, "",
       "工具路由重排模型名", owner="agent/tool_router_reranker.py"),
    _a("AGENT_RERANKER_TOP_N", CAT_SKILLS, None,
       "工具路由重排保留条数", owner="agent/tool_router_reranker.py",
       validator=Validator("int")),
    _a("AGENT_RERANKER_MIN_SCORE", CAT_SKILLS, None,
       "工具路由重排最低分", owner="agent/tool_router_reranker.py",
       validator=Validator("float")),
    _a("KNOWLEDGE_MIN_SCORE", CAT_SKILLS, None,
       "知识检索最低命中分", owner="agent/knowledge/search.py",
       validator=Validator("float")),
    _a("KNOWLEDGE_RERANK_MIN_SCORE", CAT_SKILLS, None,
       "知识检索重排最低分", owner="agent/knowledge/search.py",
       validator=Validator("float")),
    _a("KNOWLEDGE_RERANK_TOP_N", CAT_SKILLS, None,
       "知识检索重排保留条数", owner="agent/knowledge/search.py",
       validator=Validator("int")),
    _a("KNOWLEDGE_RRF_K", CAT_SKILLS, None,
       "知识检索 RRF 融合参数 K", owner="agent/knowledge/search.py",
       validator=Validator("int")),
    _a("KNOWLEDGE_SENSITIVE_HIDE_SNIPPET", CAT_SKILLS, False,
       "敏感内容是否隐藏检索片段", owner="agent/knowledge/search.py"),
    _a("KNOWLEDGE_TIMING_SAMPLE_RATE", CAT_SKILLS, None,
       "知识检索耗时采样率", owner="agent/knowledge/search.py",
       validator=_range_validator(0.0, 1.0)),
    _c("KNOWLEDGE_ROOT", CAT_SKILLS, None,
       "知识库根目录（只读）", owner="agent/knowledge/ingest.py"),
    # 【裁定 D-20260922-01】登记 False / 代码 True ⇒ 按代码对齐（同 D-20260921-09 口径）。
    # 依据：agent/tool_fewshot_store.py:44
    #   FEWSHOT_ENABLED = _env_bool("FEWSHOT_ENABLED", True)
    # ⇒ env 未设置时模块常量即为 True。详情见本文件「学习与进化」段的裁定注释。
    #
    # 【L1（2026-09-22）核实结论：本族**不读** config.yaml，故 config_path 必须留空】
    #   逐条证据：agent/tool_fewshot_store.py:31-48 只有 _env_int/_env_bool 两个读取器，
    #   全部取值来自 os.environ，模块内**没有**任何 yaml 解析或 config.yaml 打开；
    #   模块 docstring（同文件:11-13）也自述【变易】"配置走 .env: FEWSHOT_*"。
    #   ⇒ 补 config_path 会让 UI 声称该值来自 config.yaml 而实际无人读它（新的假来源）。
    #   → 此处按纪律改**说明**（如实标注"仅环境变量"），不改路径。
    _a("FEWSHOT_ENABLED", CAT_SKILLS, True,
       "工具少样本（few-shot）示例注入开关；仅环境变量（该模块不读 config.yaml）；"
       "真实默认 True，出处 agent/tool_fewshot_store.py:44",
       owner="agent/tool_fewshot_store.py"),
    _a("FEWSHOT_PER_TOOL", CAT_SKILLS, None,
       "每个工具注入的示例条数；仅环境变量（该模块不读 config.yaml）",
       owner="agent/tool_fewshot_store.py",
       validator=Validator("int")),
    _a("FEWSHOT_WINDOW_DAYS", CAT_SKILLS, None,
       "少样本统计窗口（天）；仅环境变量（该模块不读 config.yaml）",
       owner="agent/tool_fewshot_store.py",
       validator=Validator("int")),
    _a("FEWSHOT_MAX_INPUT_LEN", CAT_SKILLS, None,
       "少样本输入最大长度；仅环境变量（该模块不读 config.yaml）",
       owner="agent/tool_fewshot_store.py",
       validator=Validator("int")),
    _a("FEWSHOT_MAX_OUTPUT_LEN", CAT_SKILLS, None,
       "少样本输出最大长度；仅环境变量（该模块不读 config.yaml）",
       owner="agent/tool_fewshot_store.py",
       validator=Validator("int")),
    # 【裁定 D-20260922-01】登记 False / 代码 True ⇒ 按代码对齐（同 D-20260921-09 口径）。
    # 依据：agent/tool_schema_pruner.py:78-79
    #   SCHEMA_PRUNE_ADDITIONAL_PROPS = _env_bool("SCHEMA_PRUNE_ADDITIONAL_PROPS", True)
    #   SCHEMA_PRUNE_DEPRECATED       = _env_bool("SCHEMA_PRUNE_DEPRECATED", True)
    # ⇒ env 未设置时两项裁剪均**开启**（与旧登记值所暗示的"关闭"相反）。
    #
    # 【L1（2026-09-22）核实结论：本族**不读** config.yaml，故 config_path 必须留空】
    #   逐条证据：agent/tool_schema_pruner.py:63-79 只有 _env_int/_env_bool 两个读取器，
    #   全部取值来自 os.environ，模块内**没有**任何 yaml 解析或 config.yaml 打开；
    #   模块 docstring（同文件:12-14）也自述【变易】"裁剪规则 4 个旋钮可配(.env)"。
    #   ⇒ 同 FEWSHOT 族：改**说明**（如实标注"仅环境变量"），不改路径。
    _a("SCHEMA_PRUNE_DEPRECATED", CAT_SKILLS, True,
       "工具 schema 裁剪：移除废弃字段；仅环境变量（该模块不读 config.yaml）；"
       "真实默认 True，出处 agent/tool_schema_pruner.py:79",
       owner="agent/tool_schema_pruner.py"),
    _a("SCHEMA_PRUNE_ADDITIONAL_PROPS", CAT_SKILLS, True,
       "工具 schema 裁剪：移除 additionalProperties；仅环境变量（该模块不读 config.yaml）；"
       "真实默认 True，出处 agent/tool_schema_pruner.py:78",
       owner="agent/tool_schema_pruner.py"),
    _a("SCHEMA_DESC_MAX_LEN", CAT_SKILLS, None,
       "工具描述最大长度；仅环境变量（该模块不读 config.yaml）",
       owner="agent/tool_schema_pruner.py",
       validator=Validator("int")),
    _a("SCHEMA_PROP_DESC_MAX_LEN", CAT_SKILLS, None,
       "工具参数描述最大长度；仅环境变量（该模块不读 config.yaml）",
       owner="agent/tool_schema_pruner.py",
       validator=Validator("int")),
    # 【B 级理由】裁剪保护（TASK-08 E8 / v1.4 §7）：它决定**高危工具能不能被裁掉**。
    #   默认**开启**；关闭即允许 token 预算裁剪 / 主线名额截断把 `risk >= high`
    #   或 `confirm_level >= L2` 的工具（实测 20 个：write_file / edit / git /
    #   shell_execute / workspace_delete …）静默从模型可见集里拿掉 —— 风险姿态变宽，
    #   故按 B 级（需二次认证 + 双人确认）登记。回滚 = 置 0/false/no/off。
    _b("CP_TOOLSET_PRUNE_PROTECT", CAT_SKILLS, True,
       "工具裁剪保护（TASK-08 E8）：默认开启 ⇒ risk >= high 或 "
       "confirm_level >= L2 的工具不参与裁剪（工具级 token 预算裁剪与主线名额"
       "截断两处共用同一判据）；置 0/false/no/off = 退回无保护的旧裁剪行为",
       owner="agent/capregistry/pruning.py",
       impact="影响面：开启=实测 20 个受保护工具（13 个 risk: high + 3 个 critical "
              "+ 其余 L2/L3）在预算或名额不足时一律保留，工具数可能略超 max_tools；"
              "关闭=高危工具可能被静默裁掉（模型会改用可见的低危工具拼等价效果）",
       rollback="回滚：置 CP_TOOLSET_PRUNE_PROTECT=0（立即退回旧口径，不写数据文件）"),
    # 【A 级理由】默认 0 = **不按预算裁剪**（本仓库此前没有工具级 token 预算裁剪，
    #   保持既有行为零变化）；设成非零只是显式启用一条已有路径，不改变权限与治理
    #   姿态，且受上面那条保护开关约束 ⇒ A 级。
    _a("CP_TOOLSET_SCHEMA_TOKEN_BUDGET", CAT_SKILLS, 0,
       "工具 schema 的 token 预算上限（TASK-08 E8）：>0 ⇒ 超预算时从尾部裁掉"
       "可裁工具；≤0（默认）= 不裁剪。受保护工具（risk >= high 或 "
       "confirm_level >= L2）一律不裁，故实际占用可能略超预算",
       owner="agent/capregistry/pruning.py",
       # 【2026-12-10】pruning 在**模块导入时**把该值读成常量（default_token_budget
       #   返回的是常量），改覆盖层只写 os.environ ⇒ 不重启就是"显示已改、实际没变"。
       #   如实标成 needs_restart，避免下一次踩假生效。
       needs_restart=True,
       validator=Validator("int")),
    # 【A 级理由】影子模式**不改变任何裁剪结果**（工具集与不开时逐字相同），只是多记一份账；
    #   属于"先观察再开"的迁移手段，不改变风险姿态 ⇒ A 级。
    _a("CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW", CAT_SKILLS, False,
       "工具 schema token 预算的影子模式：置 1/true/yes/on ⇒ 只计算「若按 "
       "CP_TOOLSET_SCHEMA_TOKEN_BUDGET 会裁掉哪些工具」并写进日志与 "
       "context_breakdown.tools_budget_shadow，不真的裁（工具集不变）",
       owner="agent/capregistry/pruning.py",
       impact="影响面：开启=工具集与裁剪结果不变，仅多一条计划日志与一个只读读数；"
              "关闭=无变化",
       rollback="回滚：置 CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW=0",
       needs_restart=True,   # 同 BUDGET：shadow_enabled() 读模块常量，重启才换档
       validator=BOOL_V),
    _c("MEMORY_IDENTITY_ROOT", CAT_SKILLS, None,
       "身份记忆根目录（只读）", owner="agent/memory/identity.py"),
    _c("MEMORY_SNAPSHOT_ROOT", CAT_SKILLS, None,
       "记忆快照根目录（只读）", owner="agent/memory/forgetting.py"),
    _a("MEMORY_SNAPSHOT_RETENTION_DAYS", CAT_SKILLS, None,
       "记忆快照保留天数（遗忘机制的保留期）",
       owner="agent/memory/forgetting.py", validator=Validator("int")),
    _a("SKILLS_FUSION_WEIGHT_TFIDF", CAT_SKILLS, None,
       "技能检索融合权重：TF-IDF 分支（三权重之和归一）；config.yaml 路径 "
       "skills_mgmt.retrieval.fusion.weights.tfidf"
       "（agent/skills_mgmt/loader.py:1024-1034）",
       owner="agent/skills_mgmt/loader.py",
       config_path="skills_mgmt.retrieval.fusion.weights.tfidf",
       validator=Validator("float")),
    _a("SKILLS_FUSION_WEIGHT_VECTOR", CAT_SKILLS, None,
       "技能检索融合权重：向量分支；config.yaml 路径 "
       "skills_mgmt.retrieval.fusion.weights.vector"
       "（agent/skills_mgmt/loader.py:1024-1034）",
       owner="agent/skills_mgmt/loader.py",
       config_path="skills_mgmt.retrieval.fusion.weights.vector",
       validator=Validator("float")),
    _a("SKILLS_FUSION_WEIGHT_BM25", CAT_SKILLS, None,
       "技能检索融合权重：BM25 分支；config.yaml 路径 "
       "skills_mgmt.retrieval.fusion.weights.bm25"
       "（agent/skills_mgmt/loader.py:1024-1034）",
       owner="agent/skills_mgmt/loader.py",
       config_path="skills_mgmt.retrieval.fusion.weights.bm25",
       validator=Validator("float")),
    _c("MEMORY_LAYERS_ROOT", CAT_SKILLS, None,
       "分层记忆根目录（只读）", owner="agent/memory/layered_store.py"),
    _a("MEMORY_LAYERS_AUDIT", CAT_SKILLS, False,
       "分层记忆审计留痕开关", owner="agent/memory/layered_store.py"),
    _a("MEMORY_FORGET_MIN_SAMPLES", CAT_SKILLS, None,
       "遗忘判定最小样本数（<20 只披露不考核）",
       owner="agent/memory/forgetting.py", validator=Validator("float")),
    _a("MEMORY_FORGET_SUCCESS_RATIO", CAT_SKILLS, None,
       "遗忘判定成功率阈值", owner="agent/memory/forgetting.py",
       validator=Validator("float")),
    _a("MEMORY_FORGET_WINDOW_DAYS", CAT_SKILLS, None,
       "遗忘判定窗口（天）", owner="agent/memory/forgetting.py",
       validator=Validator("float")),
    _a("MEMORY_AUDIT_SCAN_LIMIT", CAT_SKILLS, None,
       "记忆审计单次扫描条数", owner="agent/memory/forgetting.py",
       validator=Validator("float")),

    # 评测锚 / 消化阈值
    _a("EVAL_STAGE1_RATIO", CAT_SKILLS, None,
       "评测一阶段抽样比例", owner="agent/skills_mgmt/evaluator.py",
       validator=_range_validator(0.0, 1.0)),
    _a("EVAL_STAGE1_MAX_SAMPLES", CAT_SKILLS, None,
       "评测一阶段最大样本数", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("int")),
    _a("EVAL_STAGE1_MIN_SCORE", CAT_SKILLS, None,
       "评测一阶段最低分门槛", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("float")),
    _a("EVAL_STAGE1_BUDGET_TOKENS", CAT_SKILLS, None,
       "评测一阶段 token 预算", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("int")),
    _a("EVAL_STAGE2_BUDGET_TOKENS", CAT_SKILLS, None,
       "评测二阶段 token 预算", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("int")),
    _a("EVAL_BUDGET_TOKENS", CAT_SKILLS, None,
       "评测总 token 预算", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("int")),
    _a("EVAL_CONSISTENCY_RUNS", CAT_SKILLS, None,
       "一致性评测重复次数", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("int")),
    _a("EVAL_TIMEOUT_SEC", CAT_SKILLS, None,
       "评测单次超时（秒）", owner="agent/skills_mgmt/evaluator.py",
       validator=Validator("int")),
    _c("EVAL_SAMPLES_DIR", CAT_SKILLS, None,
       "评测样本目录（只读）", owner="agent/skills_mgmt/evaluator.py"),
    _a("DISTILL_FEEDBACK_TOP_N", CAT_SKILLS, None,
       "蒸馏反馈取前 N 条", owner="agent/knowledge/distill_feedback.py",
       validator=Validator("int")),
    _a("DISTILL_FEEDBACK_MIN_FREQUENCY", CAT_SKILLS, None,
       "蒸馏反馈最低出现频次", owner="agent/knowledge/distill_feedback.py",
       validator=Validator("int")),
    _a("DISTILL_FEEDBACK_INTERVAL_DAYS", CAT_SKILLS, None,
       "蒸馏反馈调度间隔（天）；下一次调度轮生效",
       owner="agent/knowledge/distill_feedback.py", validator=Validator("int"),
       apply_mode=EFFECT_NEXT_TASK),
    _a("CP_DIGESTION_SHADOW_ENABLED", CAT_SKILLS, False,
       "消化影子（shadow）模式开关",
       owner="agent/digestion/shadow.py"),
    _a("CP_DIGESTION_GRAY_ENABLED", CAT_SKILLS, False,
       "消化灰度（gray）放量开关", owner="agent/digestion/shadow.py"),
    _a("CP_DIGESTION_SHADOW_BUDGET_RATIO", CAT_SKILLS, None,
       "影子模式预算占比", owner="agent/digestion/shadow.py",
       validator=_range_validator(0.0, 1.0)),
    _a("CP_DIGESTION_SHADOW_BUDGET_CAP", CAT_SKILLS, None,
       "影子模式预算上限（token）", owner="agent/digestion/shadow.py",
       validator=Validator("int")),
    _a("CP_DIGESTION_SHADOW_MIN_BUDGET", CAT_SKILLS, None,
       "影子模式最小预算（token）", owner="agent/digestion/shadow.py",
       validator=Validator("int")),
    _a("CP_DIGESTION_SHADOW_DIR", CAT_SKILLS, "",
       "影子模式产物目录", owner="agent/digestion/shadow.py"),
    _b("CP_DIGESTION_INTERNALIZE_ENABLED", CAT_SKILLS, False,
       "内化引擎开关（把消化产物晋升为 native 能力）",
       owner="agent/digestion/internalize.py"),
    _a("CP_DIGESTION_NATIVE_UNIT_COST_CENTS", CAT_SKILLS, None,
       "native 能力单位成本（分）", owner="agent/digestion/internalize.py",
       validator=Validator("float")),
    _a("CP_DIGESTION_NATIVE_INVESTMENT_CENTS", CAT_SKILLS, None,
       "native 能力投资额（分）", owner="agent/digestion/internalize.py",
       validator=Validator("float")),

    # ────────────────────────────────────────────────────────
    #  五、可观测与阈值
    # ────────────────────────────────────────────────────────

    # 【2026-12-06 带走包每日备份】定时 / 校验 / 保留 / 告警四件事的配置面。
    # 全部可改：改完下一次备份生效（时刻在调度任务注册时读取，TRIGGER 后一天生效）。
    _a("CP_TAKEAWAY_BACKUP_ENABLED", CAT_OBSERVABILITY, False,
       "带走包每日备份开关（默认关；手动成功一次后再开）",
       owner="agent/subagent/takeaway_backup.py"),
    _a("CP_TAKEAWAY_BACKUP_AT", CAT_OBSERVABILITY, "03:00",
       "每日备份触发时刻（HH:MM，本地时区）",
       owner="agent/subagent/takeaway_backup.py",
       validator=Validator("regex", pattern=r"^([01]?[0-9]|2[0-3]):[0-5][0-9]$")),
    _a("CP_TAKEAWAY_BACKUP_DIR", CAT_OBSERVABILITY, "D:/yunshu-backups",
       "备份产物目录（绝对路径或相对仓库根；同机目录，不是异机备份）",
       owner="agent/subagent/takeaway_backup.py", validator=Validator("str")),
    _a("CP_TAKEAWAY_BACKUP_KEEP_DAILY", CAT_OBSERVABILITY, 7,
       "日备保留天数（每个自然日留最新一份；1..90）",
       owner="agent/subagent/takeaway_backup.py", validator=_int_range(1, 90)),
    _a("CP_TAKEAWAY_BACKUP_KEEP_WEEKLY", CAT_OBSERVABILITY, 4,
       "周备保留周数（每个 ISO 周留最新一份；0..52）",
       owner="agent/subagent/takeaway_backup.py", validator=_int_range(0, 52)),
    _a("CP_TAKEAWAY_BACKUP_INCLUDE_ENV", CAT_OBSERVABILITY, True,
       "定时包是否带 .env（带=目标机恢复即可用；同时意味着每个包都含明文密钥）",
       owner="agent/subagent/takeaway_backup.py"),
    _a("CP_TAKEAWAY_BACKUP_EXTRA_ITEMS", CAT_OBSERVABILITY, "health,replays,collab",
       "定时备份的额外条目（逗号分隔；full 默认集之外再加。2026-12-16 起默认含 collab=协作台账只进备份；lifetrace 默认不进日备）",
       owner="agent/subagent/takeaway_backup.py"),
    _a("CP_TAKEAWAY_BACKUP_ENCRYPT", CAT_OBSERVABILITY, False,
       "备份加密开关（尚未实现：true 时构建 fail-closed，不假装已加密）",
       owner="agent/subagent/takeaway_backup.py"),
    # 每月恢复演练（2026-12-07）：演练只读现网、不启第二个服务；每天触发、只有 DRILL_DAY 真跑
    _a("CP_TAKEAWAY_BACKUP_DRILL_ENABLED", CAT_OBSERVABILITY, True,
       "每月自动恢复演练开关（对最近一次备份解包 + 逐文件校验 + SQLite quick_check）",
       owner="agent/subagent/takeaway_backup.py"),
    _a("CP_TAKEAWAY_BACKUP_DRILL_DAY", CAT_OBSERVABILITY, 1,
       "每月恢复演练的日期（1..28；调度器没有 day_of_month ⇒ 按日触发 + 日期判断）",
       owner="agent/subagent/takeaway_backup.py", validator=_int_range(1, 28)),
    _a("CP_TAKEAWAY_BACKUP_DRILL_AT", CAT_OBSERVABILITY, "04:00",
       "每月恢复演练的触发时刻（HH:MM，本地时区；只有 DRILL_DAY 那天真跑）",
       owner="agent/subagent/takeaway_backup.py",
       validator=Validator("regex", pattern=r"^([01]?[0-9]|2[0-3]):[0-5][0-9]$")),

    _a("CP_EVENTS_ENABLED", CAT_OBSERVABILITY, True,
       "事件存储（events.jsonl）开关",
       owner="agent/observability/events.py"),
    _a("CP_EVENTS_DIR", CAT_OBSERVABILITY, "",
       "事件存储目录（测试隔离用）", owner="agent/observability/events.py"),
    _a("CP_EVENTS_ARCHIVE", CAT_OBSERVABILITY, True,
       "事件跨天归档开关", owner="agent/observability/events.py"),
    _a("AGENT_PERF_SAMPLE", CAT_OBSERVABILITY, 100,
       "性能采样率/采样基数（AGENT_PERF_* 性能观测）",
       owner="agent/utils/perf_monitor.py", validator=Validator("int")),
    _a("AGENT_PERF_LOGGING", CAT_OBSERVABILITY, False,
       "性能日志输出开关", owner="agent/utils/perf_monitor.py"),
    _a("AGENT_PERF_PROMETHEUS", CAT_OBSERVABILITY, False,
       "性能指标推送 Prometheus 开关", owner="agent/utils/perf_monitor.py"),
    _a("CONTEXT_ASSEMBLER_LOG_LEVEL", CAT_OBSERVABILITY, "",
       "上下文组装器日志级别",
       owner="agent/context/assembler.py",
       validator=_enum("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")),
    _a("MCP_LOG_LEVEL", CAT_OBSERVABILITY, "INFO",
       "MCP 执行器日志级别", owner="agent/mcp_executor.py",
       validator=_enum("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")),
    _a("LOCK_PROFILE", CAT_OBSERVABILITY, False,
       "锁竞争剖析开关", owner="agent/monitoring/lock_profiler.py"),
    _a("LOCK_PROFILE_BATCH", CAT_OBSERVABILITY, 500,
       "锁剖析批量上报条数", owner="agent/monitoring/lock_profiler.py",
       validator=Validator("int")),
    _c("LOCK_PROFILE_LOG", CAT_OBSERVABILITY, None,
       "锁剖析输出文件路径（只读）",
       owner="agent/monitoring/lock_profiler.py"),
    _a("LOCK_WATCHDOG_ENABLED", CAT_OBSERVABILITY, False,
       "锁看门狗开关（检测长时间持锁）",
       owner="agent/monitoring/lock_watchdog.py"),
    _a("LOCK_WATCHDOG_HOLD_MS", CAT_OBSERVABILITY, None,
       "锁持有时长告警阈值（毫秒）",
       owner="agent/monitoring/lock_watchdog.py", validator=Validator("int")),
    _a("LOCK_WATCHDOG_WAIT_MS", CAT_OBSERVABILITY, None,
       "锁等待时长告警阈值（毫秒）",
       owner="agent/monitoring/lock_watchdog.py", validator=Validator("int")),
    _a("ETCD_ENABLED", CAT_OBSERVABILITY, False,
       "etcd 配置中心开关", owner="agent/config/etcd_config_client.py"),
    _c("ETCD_HOST", CAT_OBSERVABILITY, "localhost",
       "etcd 主机（外部依赖，只读）",
       owner="agent/config/etcd_config_client.py"),
    _c("ETCD_PORT", CAT_OBSERVABILITY, 2379,
       "etcd 端口（外部依赖，只读）",
       owner="agent/config/etcd_config_client.py"),

    # 追踪（tracing）兼容入口的 env 覆盖项（A：可观测采样/日志级别）
    # 说明：`_TracingConfigCompat` 的每个属性都是「env 优先 > observability 配置树」
    #       的两级读取。其中 `TRACING_ENV` / `TRACING_LOG_LEVEL` /
    #       `TRACING_SAMPLER_RATIO` 三项已由 `_merge_observability_specs()` 以
    #       `tracing.*` 配置路径合并（带 env_name），此处**不重复登记**；
    #       下面五项在配置树里没有对应 path，故单独登记。
    _a("TRACING_SAMPLER", CAT_OBSERVABILITY, "ratio",
       "追踪采样策略（ratio / rate_limit 等）",
       owner="agent/monitoring/observability_config.py"),
    _a("TRACING_SAMPLER_RATE_LIMIT", CAT_OBSERVABILITY, 100,
       "追踪限流式采样每秒上限（span/s）",
       owner="agent/monitoring/observability_config.py",
       validator=Validator("int")),
    _a("TRACING_EXPORTER", CAT_OBSERVABILITY, "console",
       "追踪导出器（console / otlp / jaeger 等）",
       owner="agent/monitoring/observability_config.py"),
    _a("TRACING_EXPORTER_ENDPOINT", CAT_OBSERVABILITY, "",
       "追踪导出端点（staging/production 默认走 OTLP 端点）",
       owner="agent/monitoring/observability_config.py"),
    _a("TRACING_EXPORTER_PROTOCOL", CAT_OBSERVABILITY, "grpc",
       "追踪导出协议（grpc / http）",
       owner="agent/monitoring/observability_config.py",
       validator=_enum("grpc", "http")),
    _a("TRACING_DATA_RETENTION_DAYS", CAT_OBSERVABILITY, 7,
       "追踪数据保留天数",
       owner="agent/monitoring/observability_config.py",
       validator=Validator("int")),

    # ────────────────────────────────────────────────────────
    #  六、外部依赖与密钥（C 级：只读脱敏）
    # ────────────────────────────────────────────────────────

    _secret("LLM_API_KEY", CAT_EXTERNAL, "LLM 服务 API Key（只读脱敏）",
            owner="agent/orchestrator/lifecycle_manager.py"),
    # 【2026-09-13 补登（自伤回归）】P0 修复（commit bbc5d821）给
    # `EnvConfigManager` 加了 `.env` 目标覆盖口 `CP_ENV_FILE`，用于让测试把写入
    # 重定向到临时文件（此前测试会把**仓库根真实 `.env`** 的 `LLM_API_KEY`
    # 覆盖成 `sk-test-key`，静默打坏在跑的服务）。**当时漏了登记本表** ⇒
    # 零缺口硬守卫变红（`missing=['CP_ENV_FILE']`），由 S10-05 的"勘误"首先发现。
    # 定为 **C 级**（绝对路径项，只读脱敏）：它能改变"密钥/配置从哪个文件读"，
    # 属于**配置完整性相关**的部署级旋钮，不应从 UI 随手切换；
    # 默认空串 = 与以往行为完全一致（仍读仓库根 `.env`）。
    _c("CP_ENV_FILE", CAT_EXTERNAL, "",
       "`.env` 目标文件覆盖（空=仓库根 .env；测试隔离用；路径项，UI 只读展示）",
       owner="agent/env_config_manager.py", validator=Validator("path")),
    # 【2026-10-06 补登】与 CP_ENV_FILE 同一族：给「运行期网络配置文件」一个**调用期**解析的覆盖口。
    # 为什么必须有它：测试地板此前只能在「导入期改进程级模块属性」这条路上做，而那条路实测在
    # CI 的某些 worker 里会失效（见 docs/closeout/契约治理重构_第五轮_P1front第四批_20261005.md
    # §3 与 §4.10）—— 失效意味着**单测会去创建/改写仓库内的运行期配置**。
    # 默认空串 = 与以往行为完全一致（仍读 agent/data/network_config.json）。
    _c("CP_NETWORK_CONFIG_FILE", CAT_EXTERNAL, "",
       "网络配置文件目标覆盖（空=仓库内 agent/data/network_config.json；测试隔离用；路径项，UI 只读展示）",
       owner="agent/network_config.py", validator=Validator("path")),
    # 【2026-10-07 补登】管理后台 RBAC（用户/角色）持久化文件覆盖口。M-31 裁决「补成持久化」
    # 后写端点会落盘；没有这个覆盖口，单测会去创建/改写仓库内的 data/admin_rbac.json
    # （与 CP_NETWORK_CONFIG_FILE 同族：调用期解析 + 测试地板）。
    _c("CP_ADMIN_RBAC_FILE", CAT_EXTERNAL, "",
       "管理后台 RBAC 持久化文件覆盖（空=仓库内 data/admin_rbac.json；测试隔离用；路径项，UI 只读展示）",
       owner="plugins/admin_api.py", validator=Validator("path")),
    _secret("OPENAI_API_KEY", CAT_EXTERNAL, "OpenAI API Key（只读脱敏）",
            owner="agent/orchestrator/lifecycle_manager.py"),
    _secret("DEEPSEEK_API_KEY", CAT_EXTERNAL, "DeepSeek API Key（只读脱敏）",
            owner="agent/process_distill/service.py"),
    _secret("FLASK_API_TOKEN", CAT_EXTERNAL,
            "云枢 HTTP 面访问令牌（只读脱敏）", owner="agent/server_auth.py"),
    # 【2026-10-01】管理后台口令。此前**写死源码**（"123456"）故无需登记；
    # 改为可配置后必须登记，否则 scripts/scan_settings.py --check 会报缺口（CI 实测捕获）。
    # 只读脱敏：口令不进 UI，改它请编辑 .env 后重启。
    _secret("YUNSHU_ADMIN_PASSWORD", CAT_EXTERNAL,
            "管理后台口令（只读脱敏；缺省回落演示默认值并告警）",
            owner="plugins/admin_api.py"),
    _secret("SMTP_PASSWORD", CAT_EXTERNAL,
            "SMTP 口令（只读脱敏）：审计日报用；也是报警通道口令的回落层"
            "（通道页写入 CP_ALERT_SMTP_PASSWORD）",
            owner="agent/knowledge/audit_job.py"),
    _b("LLM_MODEL", CAT_EXTERNAL, "",
       "主力 LLM 模型名（变更影响全部输出与成本口径）",
       owner="agent/orchestrator/lifecycle_manager.py"),
    _b("LLM_PROVIDER", CAT_EXTERNAL, "openai",
       "LLM 提供方（变更影响全部调用链）",
       owner="agent/orchestrator/lifecycle_manager.py"),
    _c("LLM_BASE_URL", CAT_EXTERNAL, "",
       "LLM 服务 Base URL（外部端点，只读）",
       owner="agent/orchestrator/lifecycle_manager.py"),
    _c("OPENAI_BASE_URL", CAT_EXTERNAL, "",
       "OpenAI 兼容端点 Base URL（提示词消融评测回退读取，只读）",
       owner="agent/eval/prompt_ablation.py"),
    _c("DEEPSEEK_BASE_URL", CAT_EXTERNAL, "",
       "DeepSeek 服务 Base URL（外部端点，只读）",
       owner="agent/process_distill/service.py"),
    _c("REDIS_URL", CAT_EXTERNAL, "redis://localhost:6379/0",
       "Redis 连接串（外部依赖，只读）",
       owner="agent/cognitive/failure_bucket.py"),
    _c("LOKI_URL", CAT_EXTERNAL, "http://localhost:3100",
       "Loki 日志服务地址（外部依赖，只读）",
       owner="agent/monitoring/loki.py"),
    # 【2026-11-14】这几个键是**知识审计日报**的口径，同时也是**报警通道的回落层**：
    # 报警通道页写入的是 CP_ALERT_SMTP_*（见本表 CAT_EXTERNAL 末尾那组），
    # 这里**不由通道页写**——否则"配报警通道"会顺手改掉审计邮件的去���（串台）。
    _c("SMTP_HOST", CAT_EXTERNAL, "",
       "SMTP 主机（只读）：知识审计日报邮件用；也是报警通道的回落层"
       "（通道页写入 CP_ALERT_SMTP_HOST）",
       owner="agent/knowledge/audit_job.py"),
    _c("SMTP_PORT", CAT_EXTERNAL, 587,
       "SMTP 端口（只读）：审计日报用；也是报警通道的回落层（CP_ALERT_SMTP_PORT）",
       owner="agent/knowledge/audit_job.py"),
    _c("SMTP_USERNAME", CAT_EXTERNAL, "",
       "SMTP 用户名（只读脱敏）：审计日报用；也是报警通道的回落层（CP_ALERT_SMTP_USERNAME）",
       owner="agent/knowledge/audit_job.py"),
    _c("MAIL_FROM", CAT_EXTERNAL, "",
       "审计邮件发件人（只读）；也是报警通道发件人的回落层（CP_ALERT_SMTP_FROM）",
       owner="agent/knowledge/audit_job.py"),
    _c("MAIL_RECIPIENTS", CAT_EXTERNAL, "",
       "审计邮件收件人（只读）；也是报警通道收件人的回落层（CP_ALERT_SMTP_TO）",
       owner="agent/knowledge/audit_job.py"),
    _secret("SENTRY_DSN", CAT_EXTERNAL, "Sentry DSN（只读脱敏）",
            owner="agent/error_reporting_config.py"),
    _c("SENTRY_ENVIRONMENT", CAT_EXTERNAL, "development",
       "Sentry 环境标识（只读）", owner="agent/error_reporting_config.py"),
    _c("SENTRY_RELEASE", CAT_EXTERNAL, "", "Sentry 发布版本（只读）",
       owner="agent/error_reporting_config.py"),
    _c("SENTRY_SERVER_NAME", CAT_EXTERNAL, "yunshu-backend",
       "Sentry 服务名（只读）", owner="agent/error_reporting_config.py"),
    _a("SENTRY_MIN_LEVEL", CAT_EXTERNAL, "error",
       "Sentry 上报最低级别", owner="agent/error_reporting_config.py",
       validator=_enum("debug", "info", "warning", "error", "fatal")),
    _a("SENTRY_SAMPLE_RATE", CAT_EXTERNAL, 1.0,
       "Sentry 事件采样率（可观测采样，A 级）",
       owner="agent/error_reporting_config.py",
       validator=_range_validator(0.0, 1.0)),
    _a("SENTRY_TRACES_SAMPLE_RATE", CAT_EXTERNAL, 0.0,
       "Sentry 链路采样率（可观测采样，A 级）",
       owner="agent/error_reporting_config.py",
       validator=_range_validator(0.0, 1.0)),
    _a("ERROR_REPORTING_FILE_ENABLED", CAT_EXTERNAL, True,
       "错误上报：文件通道开关",
       owner="agent/error_reporting_config.py"),
    _a("ERROR_REPORTING_FILE_LEVEL", CAT_EXTERNAL, "error",
       "错误上报：文件通道级别", owner="agent/error_reporting_config.py",
       validator=_enum("debug", "info", "warning", "error", "critical")),
    _a("ERROR_REPORTING_CONSOLE_LEVEL", CAT_EXTERNAL, "warning",
       "错误上报：控制台级别", owner="agent/error_reporting_config.py",
       validator=_enum("debug", "info", "warning", "error", "critical")),
    _c("ERROR_REPORTING_FILE_PATH", CAT_EXTERNAL, "./logs/digital_life_errors.log",
       "错误上报：文件路径（只读）", owner="agent/error_reporting_config.py"),
    _a("ERROR_REPORTING_SLACK_ENABLED", CAT_EXTERNAL, False,
       "错误上报：Slack 通道开关",
       owner="agent/error_reporting_config.py"),
    _a("ERROR_REPORTING_SLACK_LEVEL", CAT_EXTERNAL, "warning",
       "错误上报：Slack 通道级别", owner="agent/error_reporting_config.py",
       validator=_enum("debug", "info", "warning", "error", "critical")),
    _c("ERROR_REPORTING_SLACK_WEBHOOK_URL", CAT_EXTERNAL, "",
       "错误上报：Slack Webhook（外部端点，只读脱敏）",
       owner="agent/error_reporting_config.py", secret=True),
    _c("ERROR_REPORTING_SLACK_CHANNEL", CAT_EXTERNAL, "#digital-life-alerts",
       "错误上报：Slack 频道（只读）", owner="agent/error_reporting_config.py"),
    _c("ERROR_REPORTING_SLACK_USERNAME", CAT_EXTERNAL, "Digital Life Bot",
       "错误上报：Slack 机器人名（只读）",
       owner="agent/error_reporting_config.py"),
    _c("ERROR_REPORTING_SLACK_ICON", CAT_EXTERNAL, ":robot_face:",
       "错误上报：Slack 图标（只读）", owner="agent/error_reporting_config.py"),
    _a("ERROR_REPORTING_WEBHOOK_ENABLED", CAT_EXTERNAL, False,
       "错误上报：通用 Webhook 通道开关",
       owner="agent/error_reporting_config.py"),
    _a("ERROR_REPORTING_WEBHOOK_LEVEL", CAT_EXTERNAL, "error",
       "错误上报：Webhook 通道级别", owner="agent/error_reporting_config.py",
       validator=_enum("debug", "info", "warning", "error", "critical")),
    _a("ERROR_REPORTING_WEBHOOK_TIMEOUT", CAT_EXTERNAL, 5,
       "错误上报：Webhook 超时（秒）",
       owner="agent/error_reporting_config.py", validator=Validator("int")),
    _c("ERROR_REPORTING_WEBHOOK_URL", CAT_EXTERNAL, "",
       "错误上报：Webhook 地址（外部端点，只读脱敏）；"
       "同时也是报警通道 webhook 的回落层（报警通道页写入的是 CP_ALERT_WEBHOOK_URL）",
       owner="agent/error_reporting_config.py", secret=True),

    # ────────────────────────────────────────────────────────
    #  【2026-11-14 · alarm-channel-env-sync】报警通道的 .env 镜像键
    #
    #  口径（改要同批改 agent/extensions/channel_env_bridge.py 与用例）：
    #  - **唯一写入方是「消息中心 → 消息通道」页**（经 ChannelInstaller.configure_channel
    #    → EnvConfigManager.apply_many），因此在开关中心一律 C 级只读；
    #  - 值留空 ⇒ **从 .env 删除该键**（不写空串占位），读取回落到旧键与默认值；
    #  - 读取次序：通道本地配置 > 本组键 > 旧键（SMTP_* / ERROR_REPORTING_WEBHOOK_URL）> 默认；
    #  - 只有**主通道**（id 与内置模板同名：email_smtp / webhook）映射本组键，
    #    同类型第 2 条起的通道只在本机登记（否则两条通道抢同一组键互相覆盖）；
    #  - 口令类字段 UI 留空 = 不改（清空必须显式），日志/审计只出现**键名**。
    # ────────────────────────────────────────────────────────
    _c("CP_ALERT_SMTP_HOST", CAT_EXTERNAL, "",
       "报警通道（邮件）的 SMTP 主机：由消息通道页写入 .env，此处只读；"
       "空 = 未配置 ⇒ 回落旧键 SMTP_HOST 与默认值"
       "（agent/extensions/channel_env_bridge.py）",
       owner="agent/extensions/channel_env_bridge.py"),
    _c("CP_ALERT_SMTP_PORT", CAT_EXTERNAL, 587,
       "报警通道（邮件）的 SMTP 端口：由消息通道页写入 .env，此处只读；"
       "465 = 隐式 TLS，587 = STARTTLS；空 = 回落 SMTP_PORT / 587"
       "（agent/extensions/channel_env_bridge.py）",
       owner="agent/extensions/channel_env_bridge.py"),
    _c("CP_ALERT_SMTP_USERNAME", CAT_EXTERNAL, "",
       "报警通道（邮件）的 SMTP 用户名：由消息通道页写入 .env，此处只读；"
       "空 = 回落 SMTP_USERNAME"
       "（agent/extensions/channel_env_bridge.py）",
       owner="agent/extensions/channel_env_bridge.py"),
    _secret("CP_ALERT_SMTP_PASSWORD", CAT_EXTERNAL,
            "报警通道（邮件）的 SMTP 口令（授权码）：由消息通道页写入 .env，此处只读脱敏"
            "（agent/extensions/channel_env_bridge.py）",
            owner="agent/extensions/channel_env_bridge.py"),
    _c("CP_ALERT_SMTP_FROM", CAT_EXTERNAL, "",
       "报警通道（邮件）的发件人：由消息通道页写入 .env，此处只读；"
       "空 = 回落 MAIL_FROM（再空则用 SMTP 用户名）"
       "（agent/extensions/channel_env_bridge.py）",
       owner="agent/extensions/channel_env_bridge.py"),
    _c("CP_ALERT_SMTP_TO", CAT_EXTERNAL, "",
       "报警通道（邮件）的收件人（逗号分隔）：由消息通道页写入 .env，此处只读；"
       "空 = 回落 MAIL_RECIPIENTS（再空则该通道发不出去，会记投递失败并报警）"
       "（agent/extensions/channel_env_bridge.py）",
       owner="agent/extensions/channel_env_bridge.py"),
    _c("CP_ALERT_WEBHOOK_URL", CAT_EXTERNAL, "",
       "报警通道（Webhook）的地址：由消息通道页写入 .env，此处只读脱敏；"
       "空 = 回落 ERROR_REPORTING_WEBHOOK_URL 与默认值"
       "（agent/extensions/channel_env_bridge.py）",
       owner="agent/extensions/channel_env_bridge.py", secret=True),
    _secret("CP_ALERT_WEBHOOK_SIGN_SECRET", CAT_EXTERNAL,
            "报警通道（Webhook）的加签密钥（飞书/钉钉自定义机器人开启签名校验时用）："
            "由消息通道页写入 .env，此处只读脱敏；空 = 该机器人未开加签"
            "（agent/extensions/channel_env_bridge.py 读，agent/extensions/channels_installer.py 用它算 sign）",
            owner="agent/extensions/channel_env_bridge.py"),

    # ────────────────────────────────────────────────────────
    #  【L5】扫描根扩容后补登记的「表外」开关（2026-09-23）
    # ────────────────────────────────────────────────────────
    # 背景：scripts/scan_settings.py 的扫描根原为 ("agent",)，于是 agent/ 之外的
    # 真实生产读取点**从未进过任何候选清单**（审计
    # docs/closeout/开关登记表_config口径审计_20260922.md §5.2 把这条列为已知假阴形态，
    # §七.1 已核实 planning/core.py 真的读 config.yaml 的 learning.experience_persist）。
    # 本轮把扫描根扩到「全仓生产代码」后，机械提取一次性暴露下列键；按零缺口纪律
    # **逐条核实读取点**后补登记（不是为了让扫描变绿而放水：每条都带读取点行号）。
    # 标「只有 env 一层」的键，其归属模块里**没有** config.yaml 读取
    # ⇒ config_path 必须留空（补了就是新的假来源）。
    _a("LEARNING_EXPERIENCE_PERSIST", CAT_LEARNING, False,
       "学习经验是否落盘（reflector 经验/教训写入 data/reflection/）；"
       "config.yaml 路径 learning.experience_persist"
       "（planning/core.py:462-464 读 config、:468 读 env）"
       "—— ★ 它此前根本不在登记表里：扫描根只有 agent/，看不到 planning/",
       owner="planning/core.py",
       config_path="learning.experience_persist"),
    _a("SENSOR_LEARNING_CHANGE_LOG_MAX_ENTRIES", CAT_LEARNING, 10000,
       "感知侧 change_log.json 的容量上限（超出即滚动裁剪最旧条目）；"
       "config.yaml 路径 learning.sensor_learning.change_log_max_entries"
       "（sensor/novelty.py:111 读 env、:118 读 config，默认 10000）",
       owner="sensor/novelty.py",
       config_path="learning.sensor_learning.change_log_max_entries",
       validator=Validator("int")),
    _a("YUNSHU_DISABLE_WINDOW_SENSOR", CAT_LEARNING, False,
       "开发/沙箱环境屏蔽窗口传感器（win32gui 依赖链在受限环境会产生访问噪音）；"
       "只有 env 一层（sensor/registry.py:122 与 app_server.py:605 两处同口径读取，"
       "全仓无对应 config.yaml 路径 ⇒ config_path 留空）",
       owner="sensor/registry.py"),
    _a("BM25_K1", CAT_SKILLS, 1.5,
       "BM25 词频饱和参数 k1（记忆向量库检索用；模块导入时一次性读取）；"
       "只有 env 一层（memory/vector_store/vector_store.py:49）",
       owner="memory/vector_store/vector_store.py", validator=Validator("float")),
    _a("BM25_B", CAT_SKILLS, 0.5,
       "BM25 文档长度归一参数 b（0.75 对短文档虚高，项目实测降到 0.5；"
       "设 BM25_B=0.75 可回滚原行为）；只有 env 一层"
       "（memory/vector_store/vector_store.py:50）",
       owner="memory/vector_store/vector_store.py", validator=Validator("float")),
    _c("CP_CAPABILITY_ENDPOINT", CAT_EXTERNAL, "http://127.0.0.1:5678",
       "能力服务地址（cloudshu CLI 客户端用；未设则用内置默认）；"
       "只有 env 一层（cloudshu/cli.py:354-356）",
       owner="cloudshu/cli.py"),
    _secret("CP_API_TOKEN", CAT_EXTERNAL,
            "能力服务访问令牌（cloudshu CLI；只读脱敏，永不返回明文）；"
            "只有 env 一层（cloudshu/cli.py:357）",
            owner="cloudshu/cli.py"),
    _secret("API_TOKEN", CAT_EXTERNAL,
            "能力服务访问令牌的兼容别名（CP_API_TOKEN 未设时兜底；只读脱敏）；"
            "只有 env 一层（cloudshu/cli.py:358）",
            owner="cloudshu/cli.py"),
    # 【S5 通信 · 静态对端 + 心跳（PR-E，2026-10-09）】对端**只来自这一条静态白名单**：
    # JSON 数组或 name=url,name=url。解析器 agent/subagent/peers.py **刻意不做**
    # DNS/SRV/mDNS/注册中心等任何服务发现（出站目标可涌现 = 无法拦截的 SSRF 面）。
    # C 级：对端回调地址是外部端点，属"只读脱敏"口径；默认空串 = 一个对端都不配。
    _c("CP_SUBAGENT_PEERS", CAT_EXTERNAL, "",
       "子代理静态对端清单（JSON 数组或 name=url,name=url；空=无对端）；"
       "不做任何服务发现/探测，对端地址不构成对外的密钥面（只读）",
       owner="agent/subagent/peers.py"),
    # 心跳周期；**缺失即不注册**（peers.py 不写死数字默认，宁可显式"未接线"）。
    _c("CP_SUBAGENT_PEER_HEARTBEAT_SEC", CAT_EXTERNAL, None,
       "子代理对端心跳周期（秒）；缺失=不注册周期任务（显式未接线，无写死默认）；"
       "启动期接入属后续（只读）",
       owner="agent/subagent/peers.py", validator=Validator("int")),
    # 【S5 portability · 离线包下载（2026-10-10）】运维在联网机用
    # scripts/build_offline_pack.py --pack-dir 预构建 <name>.tar.gz；产品面按此目录
    # 交付下载（GET /api/subagent/<name>/offline_pack）。默认空 = 不提供下载
    # （fail-closed，不假装有包）。C 级：目录路径属部署配置，只读。
    _c("CP_SUBAGENT_OFFLINE_PACK_DIR", CAT_EXTERNAL, "",
       "分身子代理离线包（<name>.tar.gz）所在目录；空=不提供下载（只读）",
       owner="agent/subagent/offline_pack.py"),
    # 【2026-12-05】带走包（母体完整迁移 / 分身包）的交付目录。构建产物是
    # <profile>/out/<name>.tar.gz；只读（C 级）：改它等于改"下载从哪拿"。
    _c("CP_TAKEAWAY_PACK_DIR", CAT_EXTERNAL, "data/exports/takeaway",
       "带走包（母体迁移/分身包）构建与下载目录；相对路径按仓库根解析（只读）",
       owner="agent/subagent/takeaway_build.py"),
    # 【2026-12-12 inbound-message-channel】外部入站（Telegram 长轮询，只读问答）。
    # 四个键一组：开关 / 令牌 / 白名单 / 限流。
    # · 全部 needs_restart：轮询线程只在启动时读一次配置（改完重启才生效，别显示假生效）。
    # · 启用与白名单按 B 级（它们就是"谁能从外面进来"的暴露面）；令牌按密钥类（C 级脱敏）。
    _b("CP_INBOUND_TELEGRAM_ENABLED", CAT_EXTERNAL, False,
       "外部入站（Telegram 长轮询）总开关；开启后白名单用户可只读问答（不能写、不能审批）",
       owner="agent/inbound/telegram.py", needs_restart=True),
    _c("CP_INBOUND_TELEGRAM_BOT_TOKEN", CAT_EXTERNAL, "",
       "Telegram Bot API 令牌；形状不对即整条通道关闭（永不打印、不进日志）",
       secret=True, owner="agent/inbound/telegram.py", needs_restart=True),
    _b("CP_INBOUND_TELEGRAM_ALLOW", CAT_EXTERNAL, "",
       "入站白名单：逗号分隔 user:<id> / chat:<id> / 裸 <id>；空=谁都不许（fail-closed）",
       owner="agent/inbound/telegram.py", needs_restart=True),
    _b("CP_INBOUND_TELEGRAM_RATE", CAT_EXTERNAL, 1.0,
       "同一 chat 的最小处理间隔（秒，默认 1=每秒最多 1 条）；调小即放宽外部压力上限",
       owner="agent/inbound/telegram.py", needs_restart=True),
    # 【S4 cognitive_loop · 分身侧规划/反思/修订环（2026-10-10）】默认关（"0"）；开启后
    # 执行器在**通道咽喉**包一层有界环（plan→act→reflect→revise），四档后端同时受益。
    # 【2026-12-10 Owner 定：改成 A 级可切】它只是开关：开启会增加母体侧 LLM 调用（成本），
    # 不改变任何密钥/端点/暴露面 —— 原来按 C 级"只读脱敏"处理，等于让用户永远开不了。
    _a("CP_SUBAGENT_COGNITIVE_LOOP", CAT_ORCHESTRATION, "0",
       "子代理认知闭环开关（1/true/yes/on 开启；默认关=逐字旧行为）；开启会增加母体侧 LLM 调用（成本）",
       owner="agent/subagent/cognitive_loop.py"),
    # 【S4 cognitive_loop · 跨 workspace 共享教训池（2026-10-11，方案 A）】默认关。
    # 开启后把教训写入/回读一个按 (tenant, subject) 隔离的共享 lessons.jsonl；
    # 无作用域/目录不可用 ⇒ fail-closed 退化为仅同 workspace 流水。
    # 【2026-12-10 Owner 定：改成 B 级可编辑】它是开关，但开了会让学习记录**跨 workspace 共享**
    # （数据边界变化）⇒ 走二次认证 + 双人确认；不再当"永久只读"。
    _b("CP_SUBAGENT_COGNITIVE_SHARED_LESSONS", CAT_ORCHESTRATION, "0",
       "子代理跨 workspace 共享教训池开关（1/true/yes/on 开启；默认关=仅同 workspace 流水）；"
       "开启后学习记录会跨 workspace 共享（数据边界变化）",
       owner="agent/subagent/cognitive_lessons.py"),
    _c("CP_SUBAGENT_COGNITIVE_LESSONS_DIR", CAT_EXTERNAL, "",
       "共享教训池目录（内含 lessons.jsonl）；空=未配置 ⇒ 不读不写（fail-closed，只读）",
       owner="agent/subagent/cognitive_lessons.py"),
    # 【S4 cognitive_loop · 提升闸门（二期，2026-10-12）】candidate→shared 需 N 个**不同
    # instance_id** 的独立确认（或人工 promote）；instance 身份优先取显式 CP_SUBAGENT_INSTANCE_ID。
    # 两个变量都只读；instance_id 只用于"独立确认"去重，不参与可见性（可见性仍由 tenant/subject 定）。
    _c("CP_SUBAGENT_INSTANCE_ID", CAT_EXTERNAL, "",
       "云枢母体部署实例稳定标识（cognitive_loop 独立确认去重；生产多实例部署应显式设置；空=按主机名+仓库根兜底）（只读）",
       owner="agent/subagent/cognitive_lessons.py"),
    _c("CP_SUBAGENT_COGNITIVE_PROMOTION_N", CAT_ORCHESTRATION, "3",
       "共享教训 candidate→shared 所需的独立实例确认数（0=只走人工批准）（只读）",
       owner="agent/subagent/cognitive_lessons.py"),
    # 【S4 tools_skills · 运行期工具声明（2026-10-12）】插件/MCP 工具在运行期注册但没有
    # YAML 声明，assembler 对未声明工具刻意 fail-closed。本文件是唯一放行凭据（运维显式声明
    # plane/effect/risk），第三方不得自证边界；空 = 关闭（逐字旧行为）。
    # 【S4 model · 跨 provider（2026-10-12）】base_url 决定提示词/上下文往哪发，故与回调
    # 通道同款 SSRF 口径：必须显式声明 host 白名单；空 = 跨 provider 一律拒绝（回退母体）。
    # 【2026-12-10 Owner 定：改成 B 级可编辑】它是**安全边界**（放行哪些外部 host），但不是密钥/端点原文
    # ⇒ 走二次认证 + 双人确认，而不是"永久只读"（原来 C 级时用户在界面上永远改不了）。
    _b("CP_SUBAGENT_LLM_ALLOW", CAT_EXTERNAL, "",
       "分身跨 provider 的 base_url host 白名单（逗号分隔；精确 host 或 .后缀）；"
       "空=禁止跨 provider（回退母体实例，绝不静默换 provider）",
       owner="agent/subagent/llm_factory.py"),
    _c("CP_SUBAGENT_RUNTIME_TOOL_DECLS", CAT_EXTERNAL, "",
       "运行期工具声明文件（JSON：{工具名: {plane, effect, risk, tags?, description?}}）；"
       "只有已注册且在此显式声明的插件/MCP 工具才进入分身装配候选；空=关闭（只读）",
       owner="agent/subagent/runtime_tool_decls.py"),
    _b("CP_MCP_SERVER_TOOLS", CAT_EXTERNAL, "",
       "MCP 服务对外暴露的工具白名单（逗号分隔；未设则用内置默认集）；"
       "放宽即扩大对外暴露面（与「关闭即降低防护」同性质，故取 B）；"
       "只有 env 一层（mcp_services/yunshu_mcp_server.py:223）",
       owner="mcp_services/yunshu_mcp_server.py"),
    _a("CP_MCP_SERVER_LOG_LEVEL", CAT_OBSERVABILITY, "INFO",
       "MCP 服务进程日志级别；只有 env 一层"
       "（mcp_services/yunshu_mcp_server.py:539）",
       owner="mcp_services/yunshu_mcp_server.py",
       validator=_enum("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")),
    _a("ENV", CAT_OBSERVABILITY, "development",
       "运行环境标识（development / production）：production 时 MCP 服务日志只留 ERROR，"
       "否则 DEBUG；只有 env 一层（mcp_services/log_config.py:44/92/119）",
       owner="mcp_services/log_config.py"),
    _a("LOG_LEVEL", CAT_OBSERVABILITY, "INFO",
       "启动入口日志级别（main.py 的调试分支与 file_monitor 服务启动时读取）；"
       "只有 env 一层（main.py:94、file_monitor.py:24，两处同口径）",
       owner="main.py"),
    _a("LOG_REQUEST_PRINT", CAT_OBSERVABILITY, True,
       "Flask 接口日志是否打印请求/响应详情（设 0/false/no 降噪，退回 logger.debug）；"
       "只有 env 一层（app_server.py:371）",
       owner="app_server.py"),
    _a("MONITOR_ROOT", CAT_OBSERVABILITY, "",
       "文件监控服务的监控根目录（Docker 部署用；未设则取该文件所在目录）；"
       "只有 env 一层（file_monitor.py:35）",
       owner="file_monitor.py", validator=Validator("path")),
    _c("COVERAGE_XML", CAT_OBSERVABILITY, "",
       "文件监控服务读取的覆盖率报告路径（未设则为 MONITOR_ROOT/coverage.xml）；"
       "只有 env 一层（file_monitor.py:44）",
       owner="file_monitor.py", validator=Validator("path")),
    # B 级：放宽即扩大暴露面 —— 该服务 5 条路由（/、/api/dashboard、/api/config、
    # /api/health、/api/mock-dashboard）**全部无鉴权**，dashboard 会吐出仓库文件清单、
    # git 作者与提交日期、覆盖率与阶段分布。
    _b("CP_FILE_MONITOR_HOST", CAT_OBSERVABILITY, "127.0.0.1",
       "文件监控服务的监听地址。默认回环；设为 0.0.0.0 即向同网段暴露无鉴权 dashboard"
       "（file_monitor.py:51 / main()）",
       owner="file_monitor.py",
       validator=_enum("127.0.0.1", "0.0.0.0", "localhost", "::1"),
       impact="影响面：置 0.0.0.0 后，同网段任意设备可无凭据读取仓库文件清单、"
              "git 作者与提交日期、覆盖率分布；确需跨机访问请置于反向代理+鉴权之后"),

    # ────────────────────────────────────────────────────────
    #  开关中心自身（元开关：覆盖层路径）
    # ────────────────────────────────────────────────────────
    _c("CP_UI_SETTINGS_PATH", CAT_OBSERVABILITY, "data/ui_settings.json",
       "开关中心覆盖层文件路径（只读；测试与多实例部署用它隔离覆盖层）",
       owner="agent/settings/overrides.py"),
    # 【2026-11-20】规范守卫的检查历史（面板趋势行）落盘路径覆盖口：调用期解析，
    # 测试/多实例部署用它隔离（默认 data/ui_guard_history.jsonl，运行期状态不入库）。
    _c("UI_GUARD_HISTORY_PATH", CAT_OBSERVABILITY, "data/ui_guard_history.jsonl",
       "规范守卫检查历史文件覆盖（只读；测试与多实例部署用它隔离趋势数据）",
       owner="agent/ui_guard/history.py"),

    # ────────────────────────────────────────────────────────
    #  动态家族（前缀 + 运行时后缀；UI 只读展示）
    # ────────────────────────────────────────────────────────
    # 【L5（2026-09-23）】动态族的 config.yaml 路径**带运行时后缀**
    #   （skills_mgmt.assess.<key> 之类），而 SettingSpec.config_path 是**单值字段**：
    #   填任何固定路径都是**伪造来源**（UI 会声称值来自那个路径，而代码从不读它）。
    #   故这 5 族一律**只改 description**（如实写明路径模板 + 读取点 + 为什么留空），
    #   config_path 保持空字符串，并由 tests/unit/test_settings_registry.py::
    #   TestDynamicFamiliesDeclarePathsInDescription 钉住
    #   「描述里有路径模板 + config_path 必须为空」这两个方向。
    SettingSpec(
        key="SKILLS_ASSESS_<KEY>", category=CAT_SKILLS, type="bool",
        default=None, description=(
            "技能评估项动态开关族：SKILLS_ASSESS_<KEY> 覆盖 "
            "config.yaml skills_mgmt.assess.<key>（逐项开关，UI 只读展示）；"
            "路径模板 skills_mgmt.assess.<key>，后缀 <key> 由运行期变量拼出"
            "（agent/skills_mgmt/assessor.py:90 的 os.environ.get("
            "\"SKILLS_ASSESS_\" + key.upper())，取值见 :103-106），"
            "故 config_path 为空：单值字段表达不了动态后缀，填固定路径即伪造来源"),
        risk=RISK_A, env_name="", dynamic_prefix="SKILLS_ASSESS_",
        owner_module="agent/skills_mgmt/assessor.py"),
    SettingSpec(
        key="SKILLS_DIGEST_<KEY>", category=CAT_SKILLS, type="bool",
        default=None, description=(
            "技能摘要项动态开关族：SKILLS_DIGEST_<KEY>（历史键兼容，UI 只读展示）；"
            "它是一个兜底层：仅在 SKILLS_ASSESS_<KEY> 未设置时才读"
            "（agent/skills_mgmt/assessor.py:94），config.yaml 侧对应 "
            "skills_mgmt.digest.<旧key>（assessor.py:104-106，"
            "旧 key 映射见 _ASSESS_LEGACY_KEYS）；后缀由运行期变量拼出，"
            "故 config_path 为空（填固定路径即伪造来源）"),
        risk=RISK_A, env_name="", dynamic_prefix="SKILLS_DIGEST_",
        owner_module="agent/skills_mgmt/assessor.py"),
    SettingSpec(
        key="SKILL_CLEANUP_<NAME>", category=CAT_SKILLS, type="bool",
        default=None, description=(
            "技能清理动态开关族：SKILL_CLEANUP_<NAME>（由 _ENV_PREFIX + 后缀拼接，"
            "常见实例已逐条登记，UI 只读展示）；路径模板 "
            "skills_mgmt.cleanup.<小写后缀>（agent/skills_mgmt/cleanup_scheduler.py:69 "
            "取段、:74-77 按后缀取叶子），后缀由运行期变量拼出，"
            "故 config_path 为空（填固定路径即伪造来源）"),
        risk=RISK_A, env_name="", dynamic_prefix="SKILL_CLEANUP_",
        owner_module="agent/skills_mgmt/cleanup_scheduler.py"),

    # ────────────────────────────────────────────────────────
    #  特性开关族（TASK-03 第 6 步；阶段灰度开关，UI 只读展示）
    # ────────────────────────────────────────────────────────
    # Why 只登记**一个动态家族**、不为每个特性开关注册一条 env_name 行：
    #   特性开关的 env 名是 `YUNSHU_FEATURE_` + 开关名**拼接**出来的
    #   （agent/settings/feature_flags.py::_env_text），代码里不存在任何
    #   `os.getenv("YUNSHU_FEATURE_XXX")` 字面量。若逐个登记字面量行，它们
    #   会全部命中 `test_registry_has_no_phantom_switches`（"注册了但代码没读"）
    #   而变红。一次登记家族 ⇒ 新增开关只需在 FEATURES 表加一行，
    #   这也是 E13「新增开关成本量化」的结论，规范见 docs/rfc/特性开关规范.md。
    # 具体开关清单、灰度默认比例、归属阶段由 FEATURES 表声明，并由
    #   tests/unit/test_feature_flags.py 做双向守卫（表 ↔ 注册表 ↔ config.yaml）。
    SettingSpec(
        key="YUNSHU_FEATURE_<NAME>", category=CAT_ORCHESTRATION, type="bool",
        default=None, description=(
            "特性开关族（阶段灰度）：YUNSHU_FEATURE_<NAME> 覆盖 "
            "config.yaml 的 features.<name>；YUNSHU_FEATURE_<NAME>_ROLLOUT 控制 "
            "灰度比例 0-100。统一求值入口 "
            "agent.settings.feature_flags.feature_enabled()；UI 只读展示；"
            "路径模板 features.<name>（agent/settings/feature_flags.py:87-88 的 "
            "config_path 属性、:253/273 的 _config_lookup），<name> 由运行期变量拼出，"
            "故 config_path 为空（填固定路径即伪造来源）"),
        risk=RISK_A, env_name="", dynamic_prefix="YUNSHU_FEATURE_",
        owner_module="agent/settings/feature_flags.py"),

    # ────────────────────────────────────────────────────────
    #  SLO 周报调度 与 成本校准件（2026-09-13）
    # ────────────────────────────────────────────────────────
    _a("CP_SLO_SCHEDULE_ENABLED", CAT_OBSERVABILITY, True,
       "SLO 指标周报定时生成开关（零 token，默认开启；每周自动生成并存档到 "
       "docs/zh/周报存档/，置 false 可停）",
       owner="agent/monitoring/slo_report_scheduler.py",
       config_path="slo_report.enabled", needs_restart=True),
    _c("CP_SLO_SCHEDULE_OUT_DIR", CAT_OBSERVABILITY, "docs/zh/周报存档",
       "SLO 周报存档目录（只读展示）；config.yaml 路径 slo_report.out_dir"
       "（agent/monitoring/slo_report_scheduler.py:117）",
       owner="agent/monitoring/slo_report_scheduler.py",
       config_path="slo_report.out_dir",
       validator=Validator("path")),
    _c("CP_SLO_SCHEDULE_AUDIT_FILE", CAT_OBSERVABILITY,
       "data/slo_report_audit.jsonl",
       "SLO 周报运行审计文件（只读展示）；config.yaml 路径 slo_report.audit_file"
       "（agent/monitoring/slo_report_scheduler.py:122）",
       owner="agent/monitoring/slo_report_scheduler.py",
       config_path="slo_report.audit_file",
       validator=Validator("path")),
    # S7-03 成本校准引入的 env 读取点（此前未登记，2026-09-13 零缺口门抓出）
    _c("CP_UTC_CALIBRATION_FILE", CAT_OBSERVABILITY, None,
       "成本校准件路径（S7-03 实测校准结果；只读展示）",
       owner="agent/observability/cost_calibration.py",
       validator=Validator("path")),
    SettingSpec(
        key="CP_SLO_SCHEDULE_<KEY>", category=CAT_OBSERVABILITY, type="int",
        default=None, description=(
            "SLO 周报调度参数族：CP_SLO_SCHEDULE_<KEY>（DAYS / DAY_OF_WEEK / "
            "HOUR / MINUTE；由 _ENV_PREFIX + 后缀拼接，UI 只读展示）；"
            "路径模板 slo_report.<小写后缀>"
            "（agent/monitoring/slo_report_scheduler.py:64 取段、:72/:83 按后缀取叶子），"
            "后缀由运行期变量拼出，故 config_path 为空（填固定路径即伪造来源）"),
        risk=RISK_A, env_name="", dynamic_prefix="CP_SLO_SCHEDULE_",
        owner_module="agent/monitoring/slo_report_scheduler.py"),

    # ────────────────────────────────────────────────────────
    #  零 token 维护作业（2026-10-17）
    # ────────────────────────────────────────────────────────
    _a("ZERO_TOKEN_JOBS_ENABLED", CAT_OBSERVABILITY, True,
       "零 token 维护作业总开关（默认开；=0/false/no/off 时不注册 09:00-18:00 的"
       "只读维护作业：记忆审查/知识库巡检/覆盖自检/清单自检/健康快照）",
       owner="agent/maintenance/zero_token_jobs.py",
       config_path="", needs_restart=True),

    # ────────────────────────────────────────────────────────
    #  LLM 禁用时段（2026-11-20）
    # ────────────────────────────────────────────────────────
    _a("LLM_IDLE_GATE_ENABLED", CAT_OBSERVABILITY, False,
       "LLM 禁用时段闸门的初始开关（仅在 data/llm_gate_config.json 不存在时生效）："
       "置 1/true 后，按配置的禁用时段（默认工作日 09:00-12:00、14:00-18:00，"
       "中国法定节假日除外）拒绝所有 LLM 请求（含用户对话）；"
       "运行期请用工作台顶栏开关/配置弹窗，保存后写入 data/llm_gate_config.json 并即时生效",
       owner="agent/llm_idle_gate.py",
       config_path="", needs_restart=False),
    _c("LLM_GATE_CONFIG_FILE", CAT_OBSERVABILITY, "data/llm_gate_config.json",
       "LLM 禁用时段配置文件路径（运行期状态；默认 data/llm_gate_config.json，"
       "测试可用环境变量覆盖）",
       owner="agent/llm_idle_gate.py",
       validator=Validator("path")),

    # ────────────────────────────────────────────────────────
    #  扩展通道事件接线（2026-10-19）
    # ────────────────────────────────────────────────────────
    _a("CP_CHANNEL_EVENTS", CAT_OBSERVABILITY, True,
       "扩展通道事件接线总开关（默认开；=0/false/no/off 时告警触发/恢复与任务完成/失败"
       "都不再发往「消息中心」里已启用的通道）",
       owner="agent/extensions/channel_bridge.py",
       config_path="", needs_restart=False),
    _a("CP_CHANNEL_EVENT_ALERTS", CAT_OBSERVABILITY, True,
       "通道事件细分：监控告警触发/恢复是否出站（默认开；总开关关闭时本项无效）。"
       "改完热生效，消息中心「事件出站」卡片可切换",
       owner="agent/extensions/channel_bridge.py",
       config_path="", needs_restart=False),
    _a("CP_CHANNEL_EVENT_TASK_FAILED", CAT_OBSERVABILITY, True,
       "通道事件细分：定时任务失败是否出站（默认开；总开关关闭时本项无效）",
       owner="agent/extensions/channel_bridge.py",
       config_path="", needs_restart=False),
    _a("CP_CHANNEL_EVENT_TASK_COMPLETED", CAT_OBSERVABILITY, True,
       "通道事件细分：定时任务完成是否出站（默认开；任务自身 notify_on_complete "
       "仍是一道前置门，本项只用于「全局静音成功通知」）",
       owner="agent/extensions/channel_bridge.py",
       config_path="", needs_restart=False),

    # ────────────────────────────────────────────────────────
    #  数据生命周期治理（TASK-S8-01，2026-09-13）
    # ────────────────────────────────────────────────────────
    _a("CP_RETENTION_ENABLED", CAT_OBSERVABILITY, False,
       "数据保留策略归档调度开关（默认关闭；开启后每周日 03:00 注册一次归档任务）",
       owner="agent/retention/scheduler.py",
       config_path="retention.enabled", needs_restart=True),
    _a("CP_RETENTION_DRY_RUN", CAT_OBSERVABILITY, True,
       "保留策略是否只做 dry-run（默认 true＝只列清单与体积、不落盘；"
       "无论此值如何，本进程首跑强制 dry-run）",
       owner="agent/retention/archiver.py",
       config_path="retention.dry_run", needs_restart=True),
    _b("CP_RETENTION_DELETE_SOURCE", CAT_OBSERVABILITY, False,
       "归档后是否删除源文件（默认 false＝只归档不删除；"
       "开启后仍需过 PurgeGuard：红线类/记忆类/未标可删/有指标依赖一律拒绝）",
       owner="agent/retention/guard.py",
       config_path="retention.delete_source", needs_restart=True),
    # 【L5（2026-09-23）】retention 段 8 个叶子此前只登记 7 个，本条是漏掉的那个
    #   （同族漏一个的典型形态）：policy.py 同一次读取里读了 section.get("archive_dir")，
    #   而本条 config_path 为空 ⇒ UI 只显示 default。
    _c("CP_RETENTION_ARCHIVE_DIR", CAT_OBSERVABILITY, "data/archive",
       "冷归档根目录（默认 data/archive；只读展示）；config.yaml 路径 "
       "retention.archive_dir（agent/retention/policy.py:637-638）",
       owner="agent/retention/policy.py",
       config_path="retention.archive_dir",
       validator=Validator("path")),
    _a("CP_RETENTION_CLASSES", CAT_OBSERVABILITY, "",
       "保留策略限定数据类（逗号分隔；空＝全部 12 类）",
       owner="agent/retention/policy.py",
       config_path="retention.classes", needs_restart=True),
    _a("CP_RETENTION_DAY_OF_WEEK", CAT_OBSERVABILITY, 6,
       "保留策略归档触发星期（0=周一 … 6=周日；Python weekday 语义）",
       owner="agent/retention/scheduler.py",
       config_path="retention.day_of_week", needs_restart=True,
       validator=_int_range(0, 6)),
    _a("CP_RETENTION_HOUR", CAT_OBSERVABILITY, 3,
       "保留策略归档触发小时（0-23）",
       owner="agent/retention/scheduler.py",
       config_path="retention.hour", needs_restart=True,
       validator=_int_range(0, 23)),
    _a("CP_RETENTION_MINUTE", CAT_OBSERVABILITY, 0,
       "保留策略归档触发分钟（0-59）",
       owner="agent/retention/scheduler.py",
       config_path="retention.minute", needs_restart=True,
       validator=_int_range(0, 59)),

    # ────────────────────────────────────────────────────────
    #  【跨任务补登】S8-05 裁定台账目录（2026-09-13）
    #  `agent/digestion/resolutions.py` 读了 `CP_RESOLUTION_DIR` 但未登记，导致
    #  `test_settings_registry.py::test_zero_gap_between_scan_and_registry` 在 master
    #  上变红（"零缺口"是硬守卫，见该文件模块头 §1/§2）。此处只**机械补登**，
    #  默认值与语义逐字取自该模块（`DEFAULT_RESOLUTION_DIR`、路径项只读展示），
    #  **不改 S8-05 的任何行为**；归属仍为 `agent/digestion/resolutions.py`（S8-05）。
    # ────────────────────────────────────────────────────────
    _c("CP_RESOLUTION_DIR", CAT_SELF_HEALING, "data/descriptors",
       "裁定台账目录覆盖（默认 data/descriptors；路径项，UI 只读展示）",
       owner="agent/digestion/resolutions.py",
       validator=Validator("path")),

    # ────────────────────────────────────────────────────────
    #  【跨任务补登】S8-02 / S8-03 / S8-04 新增 env 未登记（2026-09-13）
    #
    #  背景：S8-02（并发与运维加固）、S8-03（灰度容器隔离）、S8-04（LLM-judge）
    #  各自新增了 env 读取点，但**未登记进本表** ⇒ master 上的硬守卫
    #  `tests/unit/test_settings_registry.py::TestMechanicalZeroGap` 变红
    #  （extracted=370 / registered=331，缺 39；同一守卫此前已补过 S8-05 的
    #  `CP_RESOLUTION_DIR`，但只补了那一条）。本次**机械补登**：
    #  类型 / 默认值 / 语义逐条取自各模块的**真实读取点**（`os.getenv`、
    #  `_env_flag/_env_int/_env_float` 的 default 实参与对应常量），
    #  **不改任何行为、不改任何默认值**。
    #
    #  【风险级裁定口径（保守优先）】不作 A 级（"可直接切"）的情形：
    #    · 关掉**完整性强保护**（跨进程锁）会让写入交错/损坏 ⇒ **B**；
    #    · 打开/放宽**成本护栏**（judge 预算与断食联动、接管预算）⇒ **B**；
    #    · 打开**真实流量接管**（本系统最高危动作）⇒ **B**（代码侧另要求显式比例）；
    #    · **路径 / 密钥文件位置**（台账目录、.env、密钥文件）⇒ **C**（只读脱敏）。
    #    其余纯数值上限 / 超时 / 非安全开关保持 A。
    #    ⚠️ 若后续复核认为某条应升/降级，请**连依据一起改**，不要只改级别。
    #
    #  【needs_restart 口径】仅在**构造期读取一次**的项（事件库 / Trace 库 /
    #  决策日志在实例化时读）标 `True`；每次调用都读的项保持 `False`。
    # ────────────────────────────────────────────────────────

    # ── S8-02 跨进程锁与决策日志轮转 ─────────────────────────
    _b("CP_ARCHIVE_LOCK_ENABLED", CAT_OBSERVABILITY, True,
       "归档跨进程锁开关（默认开）；关闭后并发归档不再互斥，可能损坏归档产物",
       owner="agent/skills_mgmt/log_archiver.py"),
    _a("CP_ARCHIVE_LOCK_TIMEOUT_SEC", CAT_OBSERVABILITY, 5.0,
       "归档锁有限等待上限（秒，默认 5.0）；等不到即走既有降级路径",
       owner="agent/skills_mgmt/log_archiver.py"),
    _b("CP_EVENTS_LOCK_ENABLED", CAT_OBSERVABILITY, True,
       "事件库跨进程锁开关（默认开）；关闭后多写者不再互斥（测试/应急用）",
       owner="agent/observability/events.py", needs_restart=True),
    _a("CP_EVENTS_LOCK_TIMEOUT_SEC", CAT_OBSERVABILITY, 2.0,
       "事件库取锁有限等待（秒，默认 2.0）；等不到转排队降级",
       owner="agent/observability/events.py", needs_restart=True),
    _a("CP_EVENTS_PENDING_MAX", CAT_OBSERVABILITY, 10000,
       "事件库待写队列上限（默认 10000），满即按既有降级路径处理",
       owner="agent/observability/events.py", needs_restart=True),
    _a("CP_EVENTS_CORRUPT_LOG_EVERY", CAT_OBSERVABILITY, 100,
       "事件损坏告警限流：第 1 条必报，其后每 N 条报一次（默认 100）",
       owner="agent/observability/events.py", needs_restart=True),
    _b("CP_TRACE_LOCK_ENABLED", CAT_OBSERVABILITY, True,
       "统一 Trace 跨进程锁开关（默认开）；关闭后并发写不再互斥",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_TRACE_LOCK_TIMEOUT_SEC", CAT_OBSERVABILITY, 2.0,
       "统一 Trace 取锁有限等待（秒，默认 2.0）",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_TRACE_QUEUE_MAXSIZE", CAT_OBSERVABILITY, 20000,
       "统一 Trace 写入队列上限（默认 20000）",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_TRACE_RING_BUFFER_MAXLEN", CAT_OBSERVABILITY, 1000,
       "统一 Trace 降级时内存 ring buffer 容量（默认 1000）",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_TRACE_DEGRADED_RETRY_SEC", CAT_OBSERVABILITY, 2.0,
       "统一 Trace 降级后重试退避间隔（秒，默认 2.0）",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_TRACE_WAL_AUTOCHECKPOINT", CAT_OBSERVABILITY, 1000,
       "统一 Trace SQLite WAL 自动 checkpoint 页数（默认 1000；0=关闭）",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_TRACE_CORRUPT_LOG_EVERY", CAT_OBSERVABILITY, 100,
       "统一 Trace 损坏告警限流：第 1 次必报，其后每 N 次报一次（默认 100）",
       owner="agent/observability/trace_v2.py", needs_restart=True),
    _a("CP_POLICY_DECISION_LOG_MAX_BYTES", CAT_SELF_HEALING, 0,
       "策略决策日志轮转阈值（字节，默认 0=不轮转；S8 原则：默认保守）",
       owner="agent/policy/decisions.py", needs_restart=True),
    _a("CP_POLICY_DECISION_LOG_ROTATE_DAILY", CAT_SELF_HEALING, False,
       "策略决策日志是否按天轮转（默认关）",
       owner="agent/policy/decisions.py", needs_restart=True),
    _a("CP_POLICY_DECISION_LOG_KEEP_BYTES", CAT_SELF_HEALING, 0,
       "策略决策日志轮转时保留字节数（默认 0）",
       owner="agent/policy/decisions.py", needs_restart=True),
    _a("CP_POLICY_DECISION_LOG_DAILY_CHECK_SECONDS", CAT_SELF_HEALING, 60.0,
       "策略决策日志按天轮转的检查间隔（秒，默认 60.0）",
       owner="agent/policy/decisions.py", needs_restart=True),
    # 【S8-02 补登：三态开关】`None` 默认值是刻意的——语义为 **auto**
    # （仅轮转开启时才取跨进程锁）；"1" 强制取 / "0" 强制不取。
    # 该开关一度**读得到但扫不出**（读取助手 `_env_optional_flag` 不在
    # `scan_settings.KNOWN_READ_HELPERS` 内）⇒ 零缺口硬守卫假阴性；
    # 已同时补名单（见 scripts/scan_settings.py）。
    _a("CP_POLICY_DECISION_LOG_LOCK_APPENDS", CAT_SELF_HEALING, None,
       "策略决策日志 append 是否取跨进程锁（未设置=auto：仅轮转开启时取；1=强制；0=强制不取）",
       owner="agent/policy/decisions.py", needs_restart=True),

    # ── S8-03 灰度容器隔离与真实接管 ─────────────────────────
    _a("CP_DIGESTION_ISOLATION_MEMORY_MB", CAT_SKILLS, 256,
       "灰度隔离子进程内存上限 MB（默认 256，下限 16）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_CPUS", CAT_SKILLS, 1.0,
       "灰度隔离子进程 CPU 配额（默认 1.0，下限 0.1）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_PIDS_LIMIT", CAT_SKILLS, 64,
       "灰度隔离子进程 PID 上限（默认 64，下限 8）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_TMPFS_MB", CAT_SKILLS, 32,
       "灰度隔离 tmpfs 上限 MB（默认 32，下限 4）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_TIMEOUT_S", CAT_SKILLS, 30.0,
       "灰度隔离子进程超时（秒，默认 30.0，下限 0.5）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_MAX_OUTPUT_BYTES", CAT_SKILLS, 65536,
       "灰度隔离子进程输出上限字节（默认 65536）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_KEEP_WORK_DIR", CAT_SKILLS, False,
       "隔离探测后是否保留工作目录（默认否；开启会留下临时产物）",
       owner="agent/digestion/isolation.py"),
    _a("CP_DIGESTION_ISOLATION_PROBE_TTL_S", CAT_SKILLS, 60.0,
       "隔离能力探测结果缓存 TTL（秒，默认 60.0）",
       owner="agent/digestion/isolation.py"),
    _b("CP_DIGESTION_REAL_TAKEOVER", CAT_SKILLS, False,
       "灰度真实流量接管总开关（默认关；最高危动作，代码另要求显式接管比例）",
       owner="agent/digestion/takeover.py"),
    _b("CP_DIGESTION_REAL_TAKEOVER_BUDGET_CAP", CAT_SKILLS, 50,
       "真实接管预算上限（默认 50）；放开即放宽接管的成本护栏",
       owner="agent/digestion/takeover.py"),
    _b("CP_DIGESTION_REAL_TAKEOVER_MIN_BUDGET", CAT_SKILLS, 1,
       "真实接管所需最小预算余额（默认 1）；调低即放宽接管准入",
       owner="agent/digestion/takeover.py"),
    _b("CP_DIGESTION_REAL_TAKEOVER_FAIL_THRESHOLD", CAT_SKILLS, 3,
       "真实接管连续失败熔断阈值（默认 3）；调高即放宽熔断",
       owner="agent/digestion/takeover.py"),
    _c("CP_DIGESTION_TAKEOVER_DIR", CAT_SKILLS, "",
       "真实接管台账目录（缺省由代码按运行时数据目录解析；路径项，UI 只读展示）",
       owner="agent/digestion/takeover.py", validator=Validator("path")),

    # ── S8-04 真实 LLM-judge 与成本护栏 ──────────────────────
    _b("CP_DIGESTION_JUDGE_ENABLED", CAT_SKILLS, False,
       "真实 LLM-judge 总开关（默认关）；打开即产生真实模型调用成本",
       owner="agent/digestion/judge_runtime.py"),
    _b("CP_DIGESTION_JUDGE_DAILY_BUDGET_CENTS", CAT_SKILLS, 100.0,
       "judge 每日预算上限（分，默认 100.0）；调高即放宽 judge 成本护栏",
       owner="agent/digestion/judge_runtime.py"),
    _b("CP_DIGESTION_JUDGE_FOLLOW_FASTING", CAT_SKILLS, True,
       "judge 是否联动成本断食（默认是）；关闭后断食期间 judge 仍会花钱",
       owner="agent/digestion/judge_runtime.py"),
    _a("CP_DIGESTION_JUDGE_THRESHOLD", CAT_SKILLS, 0.85,
       "judge 软性判定阈值（默认 0.85，与 v7.2 §4.5 一致）",
       owner="agent/digestion/judge_runtime.py"),
    _a("CP_DIGESTION_JUDGE_PROVIDER", CAT_SKILLS, "",
       "judge 模型提供方（空=自动；取值见模型适配层 provider 清单）",
       owner="agent/digestion/shadow.py"),
    _a("CP_DIGESTION_JUDGE_MODEL", CAT_SKILLS, "",
       "judge 模型名（空=自动；需与 provider 匹配）",
       owner="agent/digestion/shadow.py"),
    _a("CP_DIGESTION_JUDGE_CHARS_PER_TOKEN", CAT_SKILLS, 4.0,
       "judge 成本估算的字符/token 系数（默认 4.0）",
       owner="agent/digestion/judge_runtime.py"),
    _c("CP_DIGESTION_JUDGE_SECRET_FILE", CAT_SKILLS, "",
       "judge 密钥文件位置（空=不启用文件取密钥；路径项，UI 只读展示）",
       owner="agent/digestion/judge_runtime.py", validator=Validator("path")),
    _c("CP_DIGESTION_JUDGE_DOTENV", CAT_SKILLS, "",
       "judge 读取的 .env 路径覆盖（空=默认；路径项，UI 只读展示）",
       owner="agent/digestion/judge_runtime.py", validator=Validator("path")),

    # ── SET-REG：本轮实施批新增 env 的横切补登记（17 条；零缺口守卫收口）──────
    #
    # 【成因】本轮 20+ 张卡各自新增 env 开关（读取点随卡进了生产代码），但没有一张卡
    #   把它们登记进本表 ⇒ `tests/unit/test_settings_registry.py::TestMechanicalZeroGap`
    #   实测 `2 failed, 54 passed`，缺口恰好下列 17 个名字（`432 registered` vs
    #   `449 extracted`）。这是**横切债**，不属任何单张卡，故在此统一收口。
    #
    # 【取证口径】每条 `default` 都从**读取点的第二个实参 / 回退分支**逐字读出，
    #   文件:行号写在各条 description 里 —— **不猜**（猜错会让 UI 显示一个错误的默认值，
    #   比不登记更坏）。`None` = "默认由代码逻辑决定"，不以 0/""/False 冒充。
    #   `owner` = 该 env 的**读取点所在模块**（不是消费方）。
    #   `needs_restart` 取"读取时机"：进程/实例构造时读一次 ⇒ True；每次调用都读 ⇒ False。
    #
    # 【风险分级】这 17 条分属**限流 / 日志落盘 / 检索轨 / 提示词装配**四域，均不触碰
    #   安全边界（C2.md §2.2 原文："限流是性能判据不是安全判据"）⇒ 除路径项按 C 级
    #   （只读脱敏）外一律 A 级；**无 B 级**（没有一条"关闭即降低防护"）。

    # · C2 卡：HTTP 入口并发闸门（读取点 agent/rate_limiter.py:1264-1287；
    #   装配点 app_server.py:414-419 于进程启动构造一次）
    # 【主审计 2026-09-26 升降级裁定：A → **B**（SET-REG 原定 A，我改判）】
    #   理由：本表自己的 B 级判据（:19）是「**关闭即降低防护**的安全防线开关」，
    #   且本表已有一条**同形先例** —— CP_ARCHIVE_LOCK_ENABLED 是 B，理由正是
    #   「并发保护总开关，关闭后不再互斥」。本键**关掉即完全拆除背压**（不装中间件、
    #   行为回到无闸门现状），与那条是同一形态。
    #   SET-REG 引的是 C2.md §2.2「限流是性能判据不是安全判据」—— 那句话说的是
    #   **怎么判断限流器有没有生效**，不是**关掉它的风险有多大**。
    #   本审计把「服务存活」列为最高优先项（§1.4 / P-1 / A1）⇒ 拆除背压属该风险类。
    #   本表口径写明「风险级裁定口径（**保守优先**）」⇒ 取 B。
    #   数值上限（MAX_CONCURRENT / MAX_QUEUE / QUEUE_TIMEOUT）**仍为 A**，
    #   依据本表 :2267「其余纯数值上限 / 超时 / 非安全开关保持 A」。
    #   【单机单人部署的副作用（如实登记）】本部署只有一名操作者 ⇒ B 级的
    #   「二次认证 + 双人确认」在 UI 路径上**实际不可完成**；应急仍可直接改 .env /
    #   主机环境变量（与 CP_ARCHIVE_LOCK_ENABLED 同）。这是**有意的摩擦**，不是缺陷；
    #   若复核认为不值当，把本行 _b 改回 _a 即可（只此一行）。
    _b("CP_HTTP_CONCURRENCY_GATE", CAT_ORCHESTRATION, True,
       "HTTP 入口并发闸门总开关（默认开）；置 0/false/no/off ⇒ build_http_gate_from_env() "
       "返回 None、不装 WSGI 中间件，行为回到无闸门现状 [C2；agent/rate_limiter.py:1275]"
       "【主审计改判 B：关闭即拆除背压】",
       owner="agent/rate_limiter.py", needs_restart=True),
    _a("CP_HTTP_MAX_CONCURRENT", CAT_ORCHESTRATION, 8,
       "HTTP 入口同时执行的请求上限（默认 8 = waitress threads=16 的一半，给健康采集/"
       "后台留余量）；非法值回退默认并告警 [C2；agent/rate_limiter.py:1279]",
       owner="agent/rate_limiter.py", needs_restart=True),
    _a("CP_HTTP_QUEUE_TIMEOUT", CAT_ORCHESTRATION, 20.0,
       "HTTP 闸门处最大等待秒数（默认 20.0，对齐 15s 前端预算 + 余量）；等满仍拿不到额度 ⇒ "
       "429 SERVER_BUSY_TIMEOUT；0 ⇒ 不排队立即拒 [C2；agent/rate_limiter.py:1280]",
       owner="agent/rate_limiter.py", needs_restart=True),
    _a("CP_HTTP_MAX_QUEUE", CAT_ORCHESTRATION, 0,
       "HTTP 闸门等待队列上限（默认 0 = 不限，只靠 queue_timeout 兜底）；>0 ⇒ 队列满即 "
       "429 SERVER_BUSY [C2；agent/rate_limiter.py:1281]",
       owner="agent/rate_limiter.py", needs_restart=True),

    # · C2 卡：工具层并发闸门（读取点 agent/rate_limiter.py:1290-1310；
    #   装配点 agent/tools/__init__.py:30 于模块导入构造一次）
    # 【主审计 2026-09-26 升降级裁定：A → **B**】与上面 CP_HTTP_CONCURRENCY_GATE 同一条
    #   依据（关闭即拆除背压、同形先例 CP_ARCHIVE_LOCK_ENABLED 为 B、本表「保守优先」口径）。
    #   注意置 0 后 max_concurrent **逐字回到改动前的 100** ⇒ 实际并发面比 16 宽松 6 倍，
    #   这不是「只判速率」，而是**把工具层并发保护整体还原到未加固状态**。
    _b("CP_TOOL_CONCURRENCY_GATE", CAT_ORCHESTRATION, True,
       "工具层并发闸门总开关（默认开）；置 0 ⇒ 只判速率、不占并发额度，max_concurrent "
       "逐字回到构造默认 100（= 改动前）[C2；agent/rate_limiter.py:1305]"
       "【主审计改判 B：关闭即拆除背压】",
       owner="agent/rate_limiter.py", needs_restart=True),
    _a("CP_TOOL_MAX_CONCURRENT", CAT_ORCHESTRATION, 16,
       "同时执行的工具调用上限（默认 16，与 LLM 池/线程数同量级，非主约束；闸门关闭时"
       "该字段无实际作用）[C2；agent/rate_limiter.py:1307]",
       owner="agent/rate_limiter.py", needs_restart=True),
    _a("CP_TOOL_LEVEL_BUCKET", CAT_ORCHESTRATION, True,
       "L2/L3 确认级低容量桶（默认开）；置 0 ⇒ 只留分类桶（分类桶键与数值一字未改）"
       " [C2；agent/rate_limiter.py:1309]",
       owner="agent/rate_limiter.py", needs_restart=True),
    _a("CP_TOOL_RATE_WAIT_MAX", CAT_ORCHESTRATION, 12.0,
       "工具调用遇到令牌桶限流时的有界自动等待上限（秒；默认 12.0，覆盖 L3 确认级桶"
       "最长 10s 回补 + 余量；0 ⇒ 立即返回「调用频率过高，请稍后重试」（旧行为））；"
       "每次限流调用现读（hot）；等待只发生在本次工具调用线程内，不设全局队列"
       " [2026-12-17；agent/rate_limiter.py::wait_for_tool_call / _tool_rate_wait_max]",
       owner="agent/rate_limiter.py", needs_restart=False),

    # · B2 卡：路由事件 jsonl sink（读取点 app_server.py:287-297 / 344-346；
    #   装配点 app_server.py:2159 __main__ 启动块，B2.md §6「后重启服务」）
    _a("CP_ROUTE_EVENT_SINK_ENABLED", CAT_OBSERVABILITY, True,
       "路由事件 sink 开关（默认开）；置 0/false/no/off ⇒ 不装配 handler（并摘掉已装的），"
       "路由日志只进 stderr、data/logs/<date>.jsonl 逐字节不变 [B2；app_server.py:294-297]",
       owner="app_server.py", needs_restart=True),
    _c("CP_ROUTE_EVENT_SINK_DIR", CAT_OBSERVABILITY, None,
       "路由事件 sink 落盘目录覆盖（缺省 None ⇒ 用 LokiClient 自带的 <repo>/data/logs；"
       "空串同样视为未覆盖；路径项，UI 只读展示）[B2；app_server.py:346]",
       owner="app_server.py", needs_restart=True),

    # · G1-B 卡：技能描述单源治理（每次调用都读 ⇒ 热生效）
    _a("CP_SKILL_DESC_FROM_FILE_TRACK", CAT_SKILLS, True,
       "技能 description 是否文件轨优先（默认开）；置 0/false/no/off ⇒ as_legacy_rows() "
       "回退主轨文案（description_zh 仍读文件轨）[G1-B；agent/skills_mgmt/registry.py:44-47]",
       owner="agent/skills_mgmt/registry.py"),

    # · G1C-U1 卡：生产 Layer-1 的索引文本并入中文 description_zh（每次调用都读 ⇒ 热生效）
    #   读取点 loader.py:88 由 _meta_to_meta_text()（:132）与倒排索引缓存键（:383）共用。
    #   【为什么是 A 级】置 0 = **逐字恢复改动前的旧行为**（只拼 name/description/tags/
    #   category），不是拆掉某道防护；但代价要写明：中文 query 的生产 Layer-1 召回会
    #   回落到 2/8（实测），即回到"迁移技能只对英文 query 可召回"的状态。
    _a("CP_SKILL_META_INCLUDE_ZH", CAT_SKILLS, True,
       "生产 Layer-1（SkillLoader 的 _meta_to_meta_text）索引文本是否并入中文 "
       "description_zh（默认开 = 新行为）；置 0/false/no/off ⇒ 逐字回到只拼 "
       "name/description/tags/category 的旧行为（中文 query 召回回落、打分与倒排索引"
       "回到改动前）[G1C-U1；agent/skills_mgmt/loader.py:88,132,383]",
       owner="agent/skills_mgmt/loader.py"),

    # · 2026-10-28：技能使用台账落盘路径（测试隔离 / 需要换盘位时覆盖）
    _c("CP_SKILL_USAGE_LOG", CAT_SKILLS, None,
       "技能使用台账（data/skill_usage_events.jsonl）的路径覆盖；缺省 None ⇒ 用默认路径。"
       "台账记录 match/load/exec 三阶段的按技能使用情况，供技能中心「近 7 日」列与"
       "「功能单位工作状况」看板消费；测试用它隔离到临时文件，避免假数据写进生产台账"
       "[2026-10-28；agent/skills_mgmt/usage_log.py:41]",
       owner="agent/skills_mgmt/usage_log.py", needs_restart=True),

    # · P0-1 补（2026-09-29）：向量腿预热 + CI 离线否决
    _a("CP_SKILL_VECTOR_PREWARM", CAT_SKILLS, True,
       "启动期是否后台预热技能检索的向量腿（默认开）。Why：SkillLoader 默认不初始化向量"
       "后端，而其两处 fast-exit 在后端未初始化时静默跳过向量腿 ⇒ 生产会长期跑在"
       "tfidf+bm25 降级态（实测：向量腿在线时中文召回 8/8，降级态 4/8）。置 0/false/no/off ⇒"
       "不预热、保持旧行为（服务照常启，检索走降级态，日志会记跳过原因）。"
       "【成本】BGE-m3 首次加载实测 87.7s ⇒ 预热在后台线程里做，不阻塞启动就绪门"
       "[P0-1；agent/skills_mgmt/service.py::warm_vector_leg]",
       owner="agent/skills_mgmt/service.py"),
    _a("SKILLS_OFFLINE", CAT_SKILLS, False,
       "技能检索的离线否决（默认关）。CI 一直在设 `SKILLS_OFFLINE=1`，但本轮实测"
       "此前没有任何代码读它（全仓只在注释里出现过）⇒ 那个声明一直是空转的。"
       "现在把它真正接上：置 1/true/yes ⇒ 启动期不预热向量腿。"
       "【不改判据】它只影响要不要预热，不参与任何打分/过滤"
       "[P0-1；agent/skills_mgmt/service.py::warm_vector_leg]",
       owner="agent/skills_mgmt/service.py"),

    # · C-8 卡（2026-11-06 Owner 点头）：L1 装配灰度 —— 只改「模型看到的使用说明来自哪一层」
    #   读取点：agent/skills_mgmt/layered.py 的 l1_enabled_for()，由 context_injector 的
    #   _load_for_injection()（inject_instruction / inject_sensitive_skill 两处）每次注入时读取
    #   ⇒ **热生效**，不必重启。默认 full = 逐字旧行为（L2 全文）。
    #   【为什么是 A 级】切 l1 只是少给示例（L1 不含示例），不拆任何防护；且失配一律回落 L2。
    _a("CP_SKILL_LAYER_MODE", CAT_SKILLS, "full",
       "上下文注入技能「使用说明」时取哪一层（默认 full = 逐字旧行为：L2 全文）。"
       "置 l1 ⇒ 只对 CP_SKILL_LAYER_L1_IDS 名单内的技能改注入 L1 能力卡"
       "（实测省 51.7% token；L1 不含示例，灰度期接受）。取值只接受 full/l1，其余（含拼错）"
       "回退 full 并留 WARNING；L1 缺卡/技能目录缺失时逐条回落 L2，不会让技能用不了。"
       "【回滚】改回 full（或清空白名单）即逐字恢复；L2 全文随时可从 "
       "GET /api/skills-mgmt/<id>/card?layer=L2 取回 [C-8；agent/skills_mgmt/layered.py:l1_enabled_for]",
       owner="agent/skills_mgmt/layered.py",
       validator=_enum(
           "full", "l1",
           notes={
               "full": "默认、回滚位。上下文注入 L2 全文（逐字旧行为，含示例）；技能内容一个字不少，"
                       "代价是 token 多（47 条技能平均比 L1 多一倍上下文）。",
               "l1": "只对 CP_SKILL_LAYER_L1_IDS 名单内的技能改注入 L1 能力卡：省约 51.7% token，"
                     "但 L1 不含示例；缺卡/目录缺失时逐条回落 full（不会让技能用不了）。",
           })),
    _c("CP_SKILL_LAYER_L1_IDS", CAT_SKILLS, "pdf,gh-cli,code-refactor,engineering-test-delivery,handoff",
       "CP_SKILL_LAYER_MODE=l1 时的灰度白名单（逗号分隔技能 id；默认 = 2026-11-06 点头的 5 条试点）。"
       "空串/只有空白 ⇒ 名单为空 ⇒ 即便 MODE=l1 也不灰任何技能（等价回滚，比改 MODE 更细的刹车）。"
       "【对拍】灰名单内 L1 必须覆盖 L2 的全部步骤/触发面，守卫用例 "
       "tests/unit/test_skill_layer_l1_canary.py 与 scripts/audit/skill_layer_coverage.py 同口径"
       " [C-8；agent/skills_mgmt/layered.py:canary_ids]",
       owner="agent/skills_mgmt/layered.py"),

    # · C-7 卡（2026-11-06）：技能 × 元生功能的**向量候选**（默认关）。
    #   读取点：agent/skills_mgmt/overlap_vector.py 的 enabled()/provider()/model_name()，
    #   由 native_functions.vector_candidates() 在每次打开「元生功能」面板时读取 ⇒ 热生效。
    _a("CP_SKILL_OVERLAP_VECTOR", CAT_SKILLS, False,
       "元生功能面板是否算「技能 × 元生功能」的向量候选（默认关）。关闭时面板只给字面口径"
       "（阈值 0.25，全语料上限 0.133 ⇒ 清单恒空，已如实说明）；打开后按 CP_SKILL_OVERLAP_VECTOR_PROVIDER"
       "取 embedding，余弦 ≥ 0.25 的 top-3 与字面候选并列呈现（不合并计数、不下调阈值）。"
       "【成本】local provider 首次加载 BGE-m3 实测 ~87.7s；结果按文本摘要缓存，重复打开面板不再重算"
       " [C-7；agent/skills_mgmt/overlap_vector.py:enabled]",
       owner="agent/skills_mgmt/overlap_vector.py"),
    _a("CP_SKILL_OVERLAP_VECTOR_PROVIDER", CAT_SKILLS, "st_bge_m3",
       "向量候选用哪一种 embedding —— 三选一、排它生效（设置中心是单选下拉，不是三个布尔）："
       "st_bge_m3（默认，sentence-transformers BGE-m3，1024 维，中文最好，首次加载 ~87.7s）、"
       "native_minilm（chromadb 自带 onnxruntime all-MiniLM-L6-v2，384 维，不拉 torch、内存最省，中文弱）、"
       "api（OpenAI 兼容 POST {base}/embeddings，无本地依赖，按量计费/需联网，需配 "
       "CP_SKILL_OVERLAP_EMBED_API_BASE 与密钥；未配端点时如实报错，不静默降级）。"
       "【为什么排它】三者向量维度/语义空间不同，同时开会把分数混在一起排序；故取值只接受这三种，"
       "空串/拼错回退 st_bge_m3，旧值 local 作为别名等价于 st_bge_m3"
       " [C-7；agent/skills_mgmt/overlap_vector.py:provider]",
       owner="agent/skills_mgmt/overlap_vector.py",
       validator=_enum(
           "st_bge_m3", "native_minilm", "api",
           notes={
               "st_bge_m3": "默认。本地 BGE-m3（1024 维），中文最好；首次加载约 87.7s，"
                            "加载后按文本缓存，重复打开面板不再重算。",
               "native_minilm": "本地 chromadb 自带 all-MiniLM-L6-v2（384 维，onnxruntime）："
                                "不拉 torch、最省内存；中文弱于 BGE-m3，维度也不同。",
               "api": "远程 OpenAI 兼容 /embeddings：无本地依赖、不占内存；按量计费、需联网，"
                      "须先配 CP_SKILL_OVERLAP_EMBED_API_BASE 与密钥，否则如实报「未配置」。",
           })),
    _a("CP_SKILL_OVERLAP_EMBED_MODEL", CAT_SKILLS, "",
       "embedding 模型名覆盖（缺省空串 ⇒ 按 provider 取默认：st_bge_m3 → BAAI/bge-m3、"
       "native_minilm → all-MiniLM-L6-v2、api → text-embedding-3-small）。换模型会让缓存键失效"
       "（缓存键含 provider+model）[C-7；agent/skills_mgmt/overlap_vector.py:model_name]",
       owner="agent/skills_mgmt/overlap_vector.py"),
    _c("CP_SKILL_OVERLAP_EMBED_API_BASE", CAT_SKILLS, "",
       "API embedding 的 OpenAI 兼容端点（如 https://api.openai.com/v1）；空串 = 未配置 ⇒ api provider 明确报错。"
       "端点属 C 级（外部地址）[C-7；agent/skills_mgmt/overlap_vector.py:_embed_api]",
       owner="agent/skills_mgmt/overlap_vector.py"),
    _secret("CP_SKILL_OVERLAP_EMBED_API_KEY", CAT_SKILLS,
            "API embedding 的密钥（C 级：只显示是否已配置，永不回明文；日志里不出现原文/指纹/长度/布尔）。"
            "仅当 CP_SKILL_OVERLAP_VECTOR_PROVIDER=api 时使用 [C-7；agent/skills_mgmt/overlap_vector.py:_embed_api]",
            owner="agent/skills_mgmt/overlap_vector.py"),

    # · §10 A-3（2026-10-02）的六个检索旋钮：**接线**（be8185b2 把 loader.py 的三个
    #   _resolve_* 助手从"没人读"接进 match()/索引路径）当时只改了代码、**漏了登记**，
    #   于是 scan_settings.py 报 6 个"代码读到但注册表未覆盖"的缺口（本次补齐）。
    #   读取点：agent/skills_mgmt/loader.py 的 _resolve_* 助手（:443-482），由 match()（:790-795）、
    #   索引路径（:621-622）与 :1958-1961 每次调用读取 ⇒ 未显式传参时才读 env、**热生效**；
    #   env 名常量见 loader.py:378-383，默认值逐条取自同一处的 _env_bool/_env_int 实参。
    #   【风险级一律 A】六项都只调"召回面/融合策略"，关闭它们不拆除任何防护，
    #   且**显式传参优先**：会话内传参即可覆盖 env，不改任何既有调用方的行为。
    _a("SKILLS_USE_INVERTED_INDEX", CAT_SKILLS, True,
       "技能检索是否走 TF-IDF 倒排索引（默认开 = loader.py:447 的 _env_bool 默认 True）。"
       "置 0/false/no/off ⇒ 回退 O(n) 全量遍历（旧行为）：匹配语义不变（仍用 _match_score 精确"
       "计算，索引序与全量遍历逐位一致），只是由 O(k) 变回 O(n)、更慢。"
       "【不改判据】它不参与打分/过滤 [§10 A-3；agent/skills_mgmt/loader.py:378,443-447]",
       owner="agent/skills_mgmt/loader.py"),
    _a("SKILLS_CANDIDATE_LIMIT", CAT_SKILLS, 0,
       "候选集上限（默认 0 = 不限制，即 loader.py:454 的 _env_int 默认 0 与下限 minimum=0；"
       "负数/非数字一律回退 0 并留 WARNING）。>0 时在倒排/全量两条路径共用：只保留打分最高的"
       "前 N 条再截 top_k —— 它是召回面收紧旋钮（调小可能把正确答案挡在候选集外）"
       " [§10 A-3；agent/skills_mgmt/loader.py:379,450-454]",
       owner="agent/skills_mgmt/loader.py",
       validator=Validator("int", min=0, note="0 = 不限制；负数/非数字回退 0")),
    _a("SKILLS_USE_VECTOR", CAT_SKILLS, False,
       "技能检索的向量路开关（默认关 = loader.py:461 的 _env_bool 默认 False）。"
       "置 1/true/yes 且融合模式为 rrf/rrf_rerank 时启用向量腿（BGE-m3）；后端未就绪或失败时"
       "仍降级（有 BM25 则 tfidf+bm25，否则 TF-IDF 单路，守【不易】兼容）。"
       "【成本】首次加载实测 87.7s，故默认关、由 CP_SKILL_VECTOR_PREWARM 预热"
       " [§10 A-3；agent/skills_mgmt/loader.py:380,457-461]",
       owner="agent/skills_mgmt/loader.py"),
    _a("SKILLS_USE_BM25", CAT_SKILLS, False,
       "BM25 路的开关（默认关 = loader.py:468 的 _env_bool 默认 False）。"
       "置 1/true/yes ⇒ 触发 tfidf+bm25（向量腿在线则三路）加权 RRF 融合：单路 BM25 无排名"
       "融合价值，故 loader.py:805-806 在 use_bm25=True 且模式为 none 时自动升级为 rrf"
       "（与 use_reranker 同模式，让运维只置一个开关即生效）"
       " [§10 A-3；agent/skills_mgmt/loader.py:382,464-468,805-806]",
       owner="agent/skills_mgmt/loader.py"),
    _a("SKILLS_USE_RERANKER", CAT_SKILLS, False,
       "Cross-Encoder 精排（Reranker）开关（默认关 = loader.py:475 的 _env_bool 默认 False）。"
       "仅在 use_vector=True 且融合模式已为 rrf 时才自动升级 rrf→rrf_rerank（两条件缺一即不生效，"
       "见 loader.py:811-812）：RRF 召回 top-N（N=2*top_k）后精排取 top_k。"
       "【成本】Cross-Encoder 逐条打分，查询时延随候选数上升 [§10 A-3；"
       "agent/skills_mgmt/loader.py:383,471-475]",
       owner="agent/skills_mgmt/loader.py"),
    _a("SKILLS_FUSION_MODE", CAT_SKILLS, "none",
       "技能检索的融合模式（默认 none = loader.py:482 的 _env_fusion_mode 实参默认“none”；"
       "大小写不敏感）。取值只接受 none/rrf/rrf_rerank（= loader.py:387 的 _FUSION_MODES），"
       "其余值回退默认并留 WARNING（记 allowed 列表）。none = 逐字等同旧版 TF-IDF 单路；"
       "rrf = 多路 RRF 融合（需 use_vector 或 use_bm25）；rrf_rerank = RRF + Cross-Encoder 精排。"
       "【不改判据】它只决定多路结果如何融合 [§10 A-3；agent/skills_mgmt/loader.py:381,427-440,478-482]",
       owner="agent/skills_mgmt/loader.py", validator=_enum("none", "rrf", "rrf_rerank")),

    # · C1 卡：LLM 客户端显式超时与重试（读取点 adapters.py:158-173；客户端懒加载，
    #   新建实例即取新值 ⇒ 不标重启，但已建实例仍持旧值）
    _a("LLM_ADAPTER_CONNECT_TIMEOUT", CAT_ORCHESTRATION, 5.0,
       "LLM 客户端建连超时秒数（默认 5.0 = adapters.py:57 _DEFAULT_CONNECT_TIMEOUT）；"
       "非法/非正值回退默认并告警 [C1；agent/model_router/adapters.py:161]",
       owner="agent/model_router/adapters.py"),
    _a("LLM_ADAPTER_READ_TIMEOUT", CAT_ORCHESTRATION, 45.0,
       "LLM 客户端读超时秒数（默认 45.0 = adapters.py:58 _DEFAULT_READ_TIMEOUT，同时用作 "
       "write/pool 值）；旧行为吃 SDK 默认 600s [C1；agent/model_router/adapters.py:162]",
       owner="agent/model_router/adapters.py"),
    _a("LLM_ADAPTER_MAX_RETRIES", CAT_ORCHESTRATION, 1,
       "LLM 客户端重试上限（默认 1 = adapters.py:59 _DEFAULT_MAX_RETRIES；可设 0 = 不重试）"
       " [C1；agent/model_router/adapters.py:170]",
       owner="agent/model_router/adapters.py"),

    # · C1 卡：技能索引主轨补位（SkillIndexCache.__init__ 读一次 ⇒ 需重启）
    _a("SKILLS_INDEX_MAIN_TRACK", CAT_SKILLS, True,
       "技能索引主轨（data/skills_mgmt.json）补位总开关（默认开）；置 0 ⇒ 只服务文件轨"
       "（回滚开关）[C1；agent/skills_mgmt/index_cache.py:98]",
       owner="agent/skills_mgmt/index_cache.py", needs_restart=True),
    _c("SKILLS_INDEX_MAIN_TRACK_PATH", CAT_SKILLS, None,
       "主轨文件路径显式覆盖（缺省 None ⇒ 由代码算 repo_path 的父目录/skills_mgmt.json；"
       "路径项，UI 只读展示）[C1；agent/skills_mgmt/index_cache.py:115-119]",
       owner="agent/skills_mgmt/index_cache.py", needs_restart=True),

    # · C1 卡：降级落盘向量库的覆盖率阈值（每次调用都读 ⇒ 热生效）
    _a("SKILL_VECTOR_FALLBACK_MIN_COVERAGE", CAT_SKILLS, 0.5,
       "降级落盘向量库的覆盖率阈值（默认 0.5；低于阈值必须显式标 degraded）。非法值回退默认"
       "并告警、取值夹到 [0,1]；只影响标记/告警，不改变返回内容"
       " [C1；agent/skills_mgmt/vector_adapter.py:88,93-101]",
       owner="agent/skills_mgmt/vector_adapter.py",
       validator=_range_validator(0.0, 1.0, note="代码把取值夹到 [0,1]")),

    # · 工作台档位一致性卡：轻量档是否再做工具减法（默认关 ⇒ 各档共用同一份 tools 段）
    _a("CP_WORKBENCH_PLAIN_TOOL_SUBSET", CAT_ORCHESTRATION, False,
       "工作台「轻量」档是否收敛到本线 boost 子集（默认关 = 各档共用同一份 tools 段，"
       "换档不再重算前缀；置 1/true/yes/on 恢复 2026-10-20 的减法）。"
       "实测依据：plain(17)→检索(26) 那一次命中 12.8%（miss≈6,946），"
       "而统一工具段只让 plain 每轮多带 9 个工具（≈3.5k token，按命中价计）"
       " [2026-11-08；plugins/chat.py::_plain_subset_enabled]",
       owner="plugins/chat.py"),

    # · 上下文「最近消息」按会话过滤（默认关；与摘要分家分开一个布尔，见 docs/handoff §11.75）
    _a("CP_CONTEXT_WINDOW_SCOPED", CAT_ORCHESTRATION, False,
       "get_context 装配的「最近消息」是否按会话过滤：默认关 = 最近 20 条（跨会话，旧行为）；"
       "置 1/true/yes/on ⇒ 只取当前会话消息（内存窗口优先，空则从 messages.jsonl 按会话筛）。"
       "与 CP_SESSION_SUMMARY_SCOPED 分开：摘要分家改的是读写哪份文件，这一条改的是这次装配看到哪些原文"
       " [2026-11-09；memory/memory_manager.py::_context_window_scoped]",
       owner="memory/memory_manager.py"),

    # · 摘要按会话分家（默认关 = 全仓一份 summary.txt；见 docs/handoff §11.74）
    _a("CP_SESSION_SUMMARY_SCOPED", CAT_ORCHESTRATION, False,
       "摘要是否按会话分家：默认关 = 全仓一份 summary.txt（逐字旧行为）；置 1/true/yes/on ⇒ "
       "压缩落 summary_<sha256(sid)[:16]>.txt，get_context/load_summary 缺省读当前会话。"
       "首压迁移：该会话没有自己的摘要时以全局摘要作基底（不丢历史要点）。"
       "热生效；回滚 = 置 0（已分的会话文件保留、不读不写）"
       " [2026-11-09；memory/memory_manager.py::_session_summary_scoped]",
       owner="memory/memory_manager.py"),

    # · 会话上下文策略（2026-12-14 会话任务管理重构；docs/context_engineering/02_phase2_设计.md §6–§8）
    _a("CP_CONTEXT_POLICY", CAT_ORCHESTRATION, "off",
       "会话窗口策略模式：off(默认，旧行为) / shadow(只记录策略判定) / on(按减法阈值 L1/L2 触发压缩)。"
       "阈值由 W−O−C−S 倒推（见 window_policy.derive_policy）；l3_rollover 由会话交接编排负责"
       " [2026-12-14；agent/context/window_policy.py]",
       owner="agent/context/window_policy.py"),
    _a("CP_CONTEXT_TURN_TRIGGER", CAT_ORCHESTRATION, 30,
       "会话上下文策略的轮次信号阈值：自上次处置 ≥N 轮 ⇒ 至少 L1（默认 30）"
       " [2026-12-14；agent/context/window_policy.py]",
       owner="agent/context/window_policy.py"),
    _a("CP_CONTEXT_TOOLCALL_TRIGGER", CAT_ORCHESTRATION, 60,
       "会话上下文策略的工具调用信号阈值：自上次处置 ≥M 次 ⇒ 至少 L1（默认 60）"
       " [2026-12-14；agent/context/window_policy.py]",
       owner="agent/context/window_policy.py"),
    _a("CP_CONTEXT_TASK_BOUNDARY_MIN_RATIO", CAT_ORCHESTRATION, 0.3,
       "会话上下文策略的任务边界换会话最低窗口占用比例：默认 0.30。小于该比例时"
       "task_boundary 不单独触发 L3（让位给 L1/L2/轮次信号；任务边界在下一轮被清掉），"
       "达到后才按 L3 换会话；0 = 恢复旧的「任务边界即换会话」行为。"
       " [2026-12-30；agent/context/window_policy.py::task_boundary_min_ratio]",
       owner="agent/context/window_policy.py"),
    _a("CP_CONTEXT_POLLUTION_MIN_RATIO", CAT_ORCHESTRATION, 0.5,
       "污染信号（连续工具失败）单独换会话的最低窗口占用比例：默认 0.50；低于比例只标 "
       "pollution_below_min_ratio、不换会话（低占用换会话会丢热前缀缓存，成本高于收益）；"
       "0 = 恢复旧的「污染即换会话」行为。"
       " [2027-01-02；agent/context/window_policy.py::pollution_min_ratio]",
       owner="agent/context/window_policy.py"),
    _a("CP_CONTEXT_ROLLOVER", CAT_ORCHESTRATION, "off",
       "L3 换会话自动执行：off(默认，只判定不建会话) / on(策略 on 判 l3_rollover 时"
       "自动：session_handoff 结构化交接 → 建新会话 → 注入首条消息 → 旧会话标记 rollover_to)。"
       "仅 CP_CONTEXT_POLICY=on 且 usage≥l3(或污染/达到最低上下文比例的任务边界) 命中；"
       "失败不影响本轮回复"
       " [2026-12-19；agent/context/rollover.py]",
       owner="agent/context/rollover.py"),
    _a("CP_SUMMARY_SPEC", CAT_ORCHESTRATION, True,
       "摘要规格：True(默认)=交接级六项硬清单 + 任务状态卡 + 用户必须保留内容；"
       "False=旧的一句式摘要策略（可回滚）"
       " [2026-12-14；memory/summarizer.py::summary_spec_enabled]",
       owner="memory/summarizer.py"),
    _a("CP_SUMMARY_MAX_RATIO", CAT_ORCHESTRATION, 0.5,
       "摘要 token 长度上限比例：summary_tokens ≤ max(400, before_tokens × 该比例)；"
       "超过则不落盘（事件 reason=summary_too_long，旧摘要不动）；0 = 关闭。"
       " 2026-12-19 Owner 授权代裁重开 context-summary-verbosity"
       " [2026-12-19；memory/summarizer.py::summary_max_ratio]",
       owner="memory/summarizer.py"),
    _a("CP_L0_TOOL_BUDGET", CAT_ORCHESTRATION, False,
       "L0 工具 schema 预算化：默认关；开启后工作台按窗口 18% 预算（夹在 1536–20000 tok）"
       "传给 prune_tool_defs(budget_tokens=...)（受保护工具不裁，账目进 prune_plan）"
       " [2026-12-14；agent/context/l0_budget.py]",
       owner="agent/context/l0_budget.py"),
    _a("CP_IN_TURN_TOOL_BUDGET", CAT_ORCHESTRATION, "off",
       "工作台单轮工具循环的轮内工具结果累计预算：off(默认，旧行为) / shadow(只记录) /"
       " on(估算 系统提示+工具 schema+loop_messages 超 window_policy 的 L1 时，把较早的 tool"
       " 结果折叠为占位，保留最近 N 条)。只改 loop_messages，不动持久化历史、不改工具配对"
       " [2026-12-15；agent/context/in_turn_budget.py]",
       owner="agent/context/in_turn_budget.py"),
    _a("CP_IN_TURN_TOOL_KEEP_RECENT", CAT_ORCHESTRATION, 4,
       "轮内工具结果预算保留最近 N 条工具结果原样（0–20，默认 4）；仅 CP_IN_TURN_TOOL_BUDGET"
       " 非 off 时生效 [2026-12-15；agent/context/in_turn_budget.py]",
       owner="agent/context/in_turn_budget.py"),

    # · 压缩复用对话前缀（默认关；实测命中 99.8%、单次压缩成本 −81%，见 docs/handoff §11.71）
    _a("CP_COMPRESS_REUSE_CHAT_PREFIX", CAT_ORCHESTRATION, False,
       "压缩（摘要）调用是否复用「本轮对话」的前缀缓存：默认关 = 逐字旧路径"
       "（摘要指令 + 最近 100 条、无 tools、命中 0/57,385）；置 1/true/yes/on ⇒ 用与本轮对话"
       "逐字相同的 system+tools+消息切片，摘要指令放末尾，实测命中 99.8%（87,552/87,701）、"
       "单次压缩成本 −81%。冷缓存时全价反而是现状的 1.85 倍 ⇒ 只复用 30 分钟内的前缀，"
       "且前缀+输出+余量装不下窗口就回落旧路径"
       " [2026-11-08；agent/chat_prefix.py::enabled]",
       owner="agent/chat_prefix.py"),

    # · 模块拓扑「自动发现」开关（默认开；白名单式：只有声明了状态源的包才上图）
    # 【为什么默认开】白名单要求包在自己的 `__init__.py` 里显式声明 `MODULE_STATUS_SOURCE`，
    #   临时目录里丢一个包**不会**自己上图 —— 所以默认开不会把拓扑变成垃圾场；
    #   而默认关就等于把「新能力面永远不上图」这个老问题原样保留。
    # 【风险级 A 的依据】只影响"拓扑上多/少几个节点"，不改变任何请求路径、鉴权或防护面；
    #   关掉只是退回 2026-11-11 之前的纯手写清单。
    # 【needs_restart=True 的依据】client 采集器在 app_server 启动时一次性注册
    #   （`register_client_status_providers`）；运行期从关切到开，节点会因为没有采集器
    #   而显示"离线" —— 那是假故障，不如要求重启。
    _a("CP_MODULE_AUTODISCOVERY", CAT_OBSERVABILITY, True,
       "模块拓扑是否启用「包自声明」自动发现：默认开 = 扫 agent/*/__init__.py，"
       "把声明了 MODULE_STATUS_SOURCE 的包并入系统监控拓扑（未声明的按「未登记」单列、"
       "不生成节点、不参与健康分）；置 0/false/no/off ⇒ 退回只有手写 DOMAINS 的旧图。"
       "重启后生效（采集器在启动期注册）"
       " [2026-11-11；agent/modules_discovery.py::enabled / agent/modules_registry.py::effective_domains]",
       owner="agent/modules_discovery.py", needs_restart=True),

    # · 报警器采集开关（默认开；把运行期问题写进事件台账，顶栏铃铛与消息中心读同一张表）
    # 【风险级 A 的依据】它只**读**既有采集面（健康探针历史 / 单位看板 / 审计链尾部），
    #   不改任何判定阈值、不触发自愈、不外发；关掉 = 顶栏铃铛停在最后一轮读数。
    # 【needs_restart=True 的依据】采集线程在 app_server 启动段拉起一次
    #   （`start_collector()`）；启动时是关的就不会有线程。
    _a("CP_ALARM_COLLECTOR", CAT_OBSERVABILITY, True,
       "是否启用「报警器」采集线程：默认开 = 每 60s 把运行期问题（健康层低于阈值 / 单位看板 warn|error / "
       "审计链尾部核验不一致）写进 data/alarms/ 事件台账，顶栏铃铛与消息中心读同一张表；"
       "置 0/false/no/off ⇒ 不采集（已有台账仍可读，只是不再更新）。"
       "数据源不可用的那一轮不报警、也不把旧告警标成恢复"
       " [2026-11-11；agent/alarms/collector.py::enabled]",
       owner="agent/alarms/collector.py", needs_restart=True),

    # · 外部 Prometheus（可选）：只有它采得到 up{}，没有它那 5 条规则只能标 no_data
    # 【为什么默认空】不配置 = 完全不参与（不造假 up、不假装在监控）；配了才有 up{} 求值。
    #   每轮采集只在配了的时候查一次 instant up（3s 超时）；查不到 ⇒ 规则源本轮整体按
    #   "不可用"处理（保留旧告警，不判恢复）。
    _a("CP_PROMETHEUS_URL", CAT_OBSERVABILITY, "",
       "外部 Prometheus 的 HTTP 地址（如 http://127.0.0.1:9090）；空 = 不启用。"
       "启用后报警器每轮额外拉一次 instant up，让 up{job=...} 类规则（5 条）从 no_data 变可求值；"
       "只拉 up，不代理其它族。拉取失败的那一轮规则源整体保留旧告警"
       " [2026-11-11；agent/alarms/prometheus_source.py]",
       owner="agent/alarms/prometheus_source.py"),

    # · CI 事件源同步（2026-11-12）：报警器读 data/ci/status.json，>2h 未同步即按不可用
    # 【为什么要有周期任务】2026-11-11 18:14 之后再没人同步 ⇒ CI 覆盖实际离线 7h，
    #   而这一状态在页面上只是 checked.ci=false（"本轮没读到"），看不出"上次是几点"。
    _a("CP_CI_SYNC_ENABLED", CAT_OBSERVABILITY, True,
       "CI 运行结论周期同步开关（默认开）：每 30 分钟跑一次 gh run list 写 "
       "data/ci/status.json，供报警器 CI 事件源判读；关闭后文件会逐渐过期（>2h 判不可用）"
       "（agent/monitoring/ci_status.py）",
       owner="agent/monitoring/ci_status.py"),
    # · 告警外发（2026-11-12）：复用 channel_bridge.dispatch_alert；默认只发 critical
    _a("CP_ALARM_NOTIFY_ENABLED", CAT_OBSERVABILITY, True,
       "告警外发总开关（默认开）：报警台账的 firing/reopen/resolved 变化会经已安装的"
       "出站通道（webhook/SMTP/IM）发出；通道没装时只推进游标、不报错。"
       "静默（silence）期间不发；每轮最多 5 条（agent/alarms/notify.py）",
       owner="agent/alarms/notify.py"),
    _a("CP_ALARM_NOTIFY_WARNING", CAT_OBSERVABILITY, False,
       "是否也外发 warning 级告警（默认关）：warning 数量天然多，全外发会变成噪音源；"
       "建议先对某个通道观察一段时间再开（agent/alarms/notify.py）",
       owner="agent/alarms/notify.py"),
    _a("CP_ALARM_NOTIFY_WARNING_DIGEST", CAT_OBSERVABILITY, True,
       "warning 摘要外发（默认开）：不再逐条发，而是每小时最多一条汇总，"
       "列出积压的 warning 键与次数；留空=开，0/false/no/off 关闭。"
       "30 分钟内无新增不发（agent/alarms/notify.py dispatch_warning_digest）",
       owner="agent/alarms/notify.py"),

    # · 日志异常基线采样（2026-11-12 v2）：探针只读基线，周期任务写基线
    _a("CP_LOG_BASELINE_INTERVAL_SECONDS", CAT_OBSERVABILITY, 1800,
       "日志异常基线采样间隔（秒，默认 1800 = 30 分钟，最小 300）：写 "
       "data/monitoring/log_anomaly_baseline.json（最多 96 样本 ≈ 48h），供 ops.logs 的"
       "「当前密度 ≥ 基线中位数 × 3」判据使用（agent/monitoring/log_anomaly.py）",
       owner="agent/monitoring/log_anomaly.py"),

    # · 外部端口存活（2026-11-12）：TCP connect → 单位看板 ops.ports（不引入 Prometheus）
    _a("CP_PORT_PROBES", CAT_OBSERVABILITY, "",
       "要探活的 host:port 列表（逗号/分号分隔，如 127.0.0.1:11434;10.0.0.5:5432）；"
       "空 = 不探任何端口（单位状态 never，不计分）。只做 TCP connect，不发应用层请求、"
       "不抓指标；连不上记 warn（逐条 target），不回对端地址（agent/monitoring/port_probe.py）",
       owner="agent/monitoring/port_probe.py"),
    # · 覆盖缺口自检（2026-11-12，monitoring-gap-detector）：每小时把"新增了但没人
    #   感知/监控/告警"的能力列出来；**只报不注册**（真正补哪一处由人决定）
    _a("CP_COVERAGE_GAP_ENABLED", CAT_OBSERVABILITY, True,
       "覆盖缺口自检总开关（默认开）：关掉后不再注册「覆盖缺口自检」周期任务，"
       "单位 ops.coverage_gaps 会因状态文件过期而停在旧读数"
       "（agent/monitoring/coverage_gaps.py）",
       owner="agent/monitoring/coverage_gaps.py"),
    _a("CP_COVERAGE_GAP_INTERVAL_SECONDS", CAT_OBSERVABILITY, 3600,
       "覆盖缺口自检周期（秒，默认 3600 = 1 小时，最小 300）：扫包声明/单位/传感器/"
       "调度/路由/工具六个声明面，落 data/monitoring/coverage_gaps.json；"
       "同一缺口只在首次出现时经外发推一次（warning）"
       "（agent/monitoring/coverage_gaps.py::interval_seconds）",
       owner="agent/monitoring/coverage_gaps.py"),
    _a("CP_CI_SYNC_INTERVAL_SECONDS", CAT_OBSERVABILITY, 1800,
       "CI 运行结论同步间隔（秒，默认 1800 = 30 分钟 = 2h 离线阈值的 1/4，最小 300）："
       "gh 失败只记警告、不抛异常（不制造「计划任务失败」噪音）"
       "（agent/monitoring/ci_status.py::interval_seconds）",
       owner="agent/monitoring/ci_status.py"),

    # · F3-1 卡：前缀缓存的易变尾簇搬家（每次调用都读 ⇒ 热生效）
    _a("YUNSHU_PROMPT_VOLATILE_TAIL", CAT_ORCHESTRATION, True,
       "是否把易变尾簇从 system message 搬到请求最后一条消息（默认开 = 新顺序，把可缓存"
       "前缀从易变块入口延长到整条请求）；置 0/false/no/off/disable ⇒ 回到旧顺序（逃生开关）"
       " [F3-1；agent/system_prompt_manager.py:79-82]",
       owner="agent/system_prompt_manager.py"),

    # · E1-F1-A 卡：工具检索 embedding worker 的**就绪等待上限**
    # 【风险级裁定：A（纯数值超时）】依据本轮主审计的口径：
    #   · 「关闭即拆除防护」的总开关 = B（本表 :19 的定义 + 同形先例 CP_ARCHIVE_LOCK_ENABLED）；
    #   · **纯数值上限/超时 = A**。本项是超时数值：调大只让「等待更久」、调小只让
    #     降级来得更早 —— 两个方向都不放宽任何防护面（既不放行调用、也不关闭判定）。
    # 【needs_restart=True 的依据】读取点在 agent/tool_router_hybrid.py 的模块级
    #   _WORKER_READY_TIMEOUT = _resolve_worker_ready_timeout_from_env()：**导入时读取一次**，
    #   与同表 BM25_K1（「模块导入时一次性读取」）同口径。
    # 【默认值 120.0 的来源】代码里的 _WORKER_READY_TIMEOUT_DEFAULT = 120.0（同一常量，
    #   不另抄一份数值）；E1-F1 实测生产默认 30 s 只剩 23.2/30 = **1.29×** 余量，
    #   而超时的后果是**静默降级为 BM25-only**（向量腿整条失效、无异常无告警），
    #   故取 ≥ 实测值的 5× 作为纵深防御；它只在预热线程里生效、不在请求路径上，
    #   所以拉长它不增加任何一次查询的时延。
    _a("AGENT_HYBRID_WORKER_READY_TIMEOUT", CAT_SKILLS, 120.0,
       "工具检索 embedding worker 的就绪等待上限（秒；代码级默认 120.0）。"
       "非法值/非正数一律回退 120.0 并留 WARNING（不静默接受垃圾值）。"
       "超时即降级为纯 BM25（向量腿整条失效）—— 故本值是「静默降级」这条路径的唯一旋钮"
       " [E1-F1-A；agent/tool_router_hybrid.py:_WORKER_READY_TIMEOUT]",
       owner="agent/tool_router_hybrid.py", needs_restart=True,
       validator=_range_validator(1.0, 3600.0, note="秒；≤0/非数字回退代码级默认 120.0")),

    # · F11-C-2 卡：工作流自动执行的「证据/偏好」两分（每次调用都读 ⇒ 热生效）
    # 【A 级理由】本开关置 0 是**恢复更严的旧行为**（门槛从 evidence=sim×confidence
    #   回到乘性的 combined=sim×confidence×priority_factor ≤ evidence，见
    #   matcher.score_candidate）⇒ 方向是**收紧**（更少工作流被自动执行），
    #   不是"关闭即拆除防护"；按本表 A 级口径（:18「可直接切」）登记，
    #   不适用 B 级（:19「关闭即降低防护」）。
    #   回滚 = 置 0/false/no/off/disable，不改代码。
    _a("WORKFLOW_LEARNING_GATE_ON_EVIDENCE", CAT_LEARNING, True,
       "工作流自动执行门槛是否按证据分(sim × confidence)比较（默认开 = 新口径，"
       "priority 只用于排序）；置 0/false/no/off/disable ⇒ 回到旧的乘性门槛 "
       "(sim × confidence × priority_factor)，即改前行为（逃生开关）"
       " [F11-C-2；agent/workflow_learning/matcher.py:gate_on_evidence]",
       owner="agent/workflow_learning/matcher.py"),

    # ────────────────────────────────────────────────────────
    #  经验库（方案「把 DSH 的历史会话提炼成经验库」P1~P4）
    #  说明：本组较新，登记是仓库机械守卫 test_settings_registry.py 的硬要求
    #  （"扫描与登记表零缺口"）；缺登记会导致该用例失败。
    # ────────────────────────────────────────────────────────

    # API 鉴权闸门（P-1 安全加固）。B 级：放宽即降低防护。
    _b("CP_API_AUTH_MODE", CAT_SELF_HEALING, "shadow",
       "全局 API 鉴权闸门档位：shadow=只记不拦 / enforce=强制 401 / off=停用。"
       "默认 shadow（界面尚有原生 fetch 未走 apiClient，直接 enforce 会打断功能）"
       " [app_server.py:_api_auth_gate]",
       owner="app_server.py",
       validator=_enum("shadow", "enforce", "off"),
       impact="影响面：置 off 后 /api/ 下未加装饰器的变更型路由将完全无鉴权"),
    _b("CP_API_AUTH_ALLOW", CAT_SELF_HEALING, "/api/health",
       "闸门豁免的路径前缀（逗号分隔）。放宽即扩大免鉴权面"
       " [app_server.py:_api_auth_gate]",
       owner="app_server.py",
       impact="影响面：每增加一个前缀，其下全部变更型接口即免鉴权"),

    # 吞噬存档：隔离副本保留天数（S5「读完即弃」）
    _b("CP_RETAIN_QUARANTINE_COPY_DAYS", CAT_SKILLS, 0,
       "外来原文隔离副本的保留天数：0（默认）= 不保留，只留 sha256 指纹 + 抽取要点 + 逐字引用；"
       "设成正数才会在 ingest 存档与转化归档里留下原文与 retain_until（查纠纷用）。"
       "调大即延长外来原文在本机的留存时间",
       owner="agent/ingestion/rewrite.py",
       impact="影响面：所有吞噬/转化归档是否落外来原文；与「读完即弃」口径相反，需显式开启",
       validator=_range_validator(0, 365, kind="int")),

    # 吞噬（ingestion）本机源探测
    _c("INGEST_SCAN_ROOTS", CAT_SKILLS, None,
       "吞噬源探测根（os.pathsep 分隔；每项可写 label=path，label 用于生态归属）。"
       "缺位时使用默认 claude/openclaw/trae 目录；只读扫描，不写来源",
       owner="agent/ingestion/sources.py"),

    # 吞噬（ingestion）URL 来源域名白名单（S3）
    _c("CP_INGEST_URL_ALLOWLIST", CAT_SKILLS, None,
       "能力获取 URL 来源的域名白名单（逗号分隔）。缺省用代码内置 GitHub/ClawHub/skills.sh 等商店列表；"
       "只接受 https；SSRF 守卫仍叠加。修改即改变可下载来源面——只加可信域名",
       owner="agent/ingestion/remote.py"),

    # 经验库检索与注入
    _c("CP_EXPERIENCE_DIR", CAT_SKILLS, None,
       "经验库运行期目录（samples/reviews/batches 落于此）；缺位时由代码默认 data/experience",
       owner="plugins/experience.py"),
    _c("CP_EXPERIENCE_CORPUS", CAT_SKILLS, None,
       "经验库语料路径（samples.ndjson）；由 yunshu learn extract 产出。"
       "缺位时由代码默认 data/experience/samples.ndjson",
       owner="agent/orchestrator/orchestrator.py"),
    _a("CP_EXPERIENCE_MIN_SCORE", CAT_SKILLS, 30.0,
       "经验检索相关性下限（BM25 原始分）。置 0 即关闭判定，"
       "此时任何查询都会返回 top-K，「命中率」指标将失去意义。"
       "⚠️ 该阈值的原标定依据已被独立复核证伪：所谓「可分间隔 24.9~36.4」"
       "实为查询长度差异而非相关性（BM25 原始分不做长度归一）；"
       "自然提问实测 7.4~19.3 落在离题提问 8.9~24.9 的内部 ⇒ 当前值会拒掉"
       "几乎全部自然提问。详见 agent/skills_mgmt/experience_index.py 中"
       "_DEFAULT_MIN_BM25_SCORE 的注释。",
       owner="agent/skills_mgmt/experience_index.py",
       validator=_range_validator(0, 1000)),
    _b("CP_EXPERIENCE_INJECT_ENABLED", CAT_SKILLS, False,
       "是否把经验库命中注入 system prompt 尾部（方案 P4）。"
       "默认关：开启会改变 system prompt 组成，属「既有公开行为不变」的例外"
       " [agent/orchestrator/orchestrator.py:_context_assembler_experience]",
       owner="agent/orchestrator/orchestrator.py",
       impact="影响面：开启后每轮按相关性下限命中经验条目并追加到 system prompt 尾部"),

    # ────────────────────────────────────────────────────────
    #  E1-4 会话智能（2026-11-26）：标题 / 全文索引
    # ────────────────────────────────────────────────────────
    _a("CP_SESSION_TITLE_ENABLED", CAT_ORCHESTRATION, True,
       "会话标题自动生成开关：一轮收尾后旁路用 LLM 起一个 ≤24 字标题"
       "（人工改名永不覆盖；LLM 不可用回退首条用户消息）。置 0/false/no/off/disable ⇒ 只保留"
       "占位/人工标题（逃生开关）"
       " [E1-4a；agent/context/session_title.py:enabled]",
       owner="agent/context/session_title.py"),
    _a("CP_SESSION_INDEX_ENABLED", CAT_ORCHESTRATION, True,
       "会话消息全文索引开关（FTS5 trigram）：dd_message 后同进程写索引；"
       "置 0/false/no/off/disable ⇒ 不写不搜（/api/session-search 回 ok=false + 固定文案）。"
       "索引是可丢弃的派生数据（data/session_index.db 不提交、可 rebuild）"
       " [E1-4b；agent/context/session_index.py:enabled]",
       owner="agent/context/session_index.py"),
    _a("CP_SESSION_INDEX_PATH", CAT_ORCHESTRATION, "",
       "会话索引库文件路径（默认空 = <repo>/data/session_index.db）。仅供测试/多实例隔离，"
       "生产不要设；改它不会迁移旧数据，需要跑 scripts/rebuild_session_index.py 重建"
       " [E1-4b；agent/context/session_index.py:db_path]",
       owner="agent/context/session_index.py"),

    # P3 会话重启恢复 P0（2026-12-25）：回合台账 + 中断候选只读端点
    _a("CP_SESSION_TURNS_ENABLED", CAT_ORCHESTRATION, False,
       "会话回合台账开关（P3 P0；默认关）：开时工作台会话回合开始/结束写 "
       "data/session_turns.jsonl，重启后 GET /api/sessions/interrupted 只读列出上次未结束的"
       "回合候选；关时零写入且端点 404。只记录、不自动续跑"
       " [agent/session_turns.py:enabled]",
       owner="agent/session_turns.py"),

    # 会话任务台账（2027-01-01 重构 Phase 0-2；默认关）
    _a("CP_TASK_LEDGER_ENABLED", CAT_ORCHESTRATION, False,
       "会话任务台账总开关（默认关）：开时工作台回合/工具/LLM 步骤写 data/tasks.db（SQLite："
       "task_events+tasks/steps/deps/commands），提供 /api/session-tasks* 查询/动作接口、启动扫描与看护、"
       "检查点与显式恢复；关时零任务库写入且 /api/session-tasks* 404"
       " [agent/tasks/service.py:enabled]",
       owner="agent/tasks/service.py"),
    _a("CP_TASKS_DB", CAT_ORCHESTRATION, "",
       "任务台账 SQLite 文件路径（默认空 = <repo>/data/tasks.db）；仅供测试/多实例隔离，生产不要改；"
       "检查点目录派生为同目录下 tasks/ckpt/"
       " [agent/tasks/service.py:default_db_path]",
       owner="agent/tasks/service.py"),
    _a("CP_TASK_SESSION_SERIAL", CAT_ORCHESTRATION, False,
       "任务台账同会话串行开关（默认关；待开关开启并有真实数据后再决定是否默认开）：开时同会话已有 "
       "running/cancelling 任务则新任务 start 返回 session_busy（子任务 kind=subagent 不受限）；"
       "关时只记录不拦截 [agent/tasks/service.py:TaskService.__init__]",
       owner="agent/tasks/service.py"),

    # grep 墙钟时间预算（2026-12-23 可配置化；默认保持 30s）
    _a("CP_GREP_TIME_BUDGET_SEC", CAT_SELF_HEALING, 30.0,
       "grep 单次内容检索的墙钟时间预算（秒）：0=不限（仍受外层 1800s 处理器超时约束），"
       "负数/非法值回退默认 30，超过 1800 按 1800 计；到点即停并返回已命中结果"
       "（timed_out/note）。只影响大搜索根的等待上限，不改检索语义"
       " [2026-12-23；agent/tools/search_tools.py:_grep_time_budget_default]",
       owner="agent/tools/search_tools.py",
       validator=_range_validator(0, 1800, kind="float")),
]
# ════════════════════════════════════════════════════════════
#  与 observability_config 既有校验表合并（**勿重复造**）
# ════════════════════════════════════════════════════════════

#: observability 配置路径 → (env_name, 校验器, 分类, 风险, 说明补充)
#: 说明：**默认值与说明文字直接取自 `OBSERVABILITY_VALIDATION_RULES`**
#:（该表是既有事实源，本表只补 UI 需要的类别/风险/env 名）。
_OC_MERGE: Dict[str, Tuple[str, Validator, str, str, str]] = {
    "tracing.env": ("TRACING_ENV", _enum("development", "staging", "production"),
                    CAT_OBSERVABILITY, RISK_A, ""),
    "tracing.log_level": ("TRACING_LOG_LEVEL",
                          _enum("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"),
                          CAT_OBSERVABILITY, RISK_A, ""),
    "tracing.sampler_ratio": ("TRACING_SAMPLER_RATIO",
                              _range_validator(0.0, 1.0),
                              CAT_OBSERVABILITY, RISK_A, ""),
    "logging.level": ("", _enum("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"),
                      CAT_OBSERVABILITY, RISK_A, ""),
    "logging.output_path": ("", Validator("path"), CAT_OBSERVABILITY, RISK_C,
                            "路径项：UI 只读展示"),
    "metrics.enabled": ("", BOOL_V, CAT_OBSERVABILITY, RISK_A, ""),
    "health_check.interval_sec": ("", _int_range(5, 3600),
                                  CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.enabled": ("", BOOL_V, CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.sample_interval_sec": ("", _int_range(1, 3600),
                                             CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.stress_test_interval_sec": ("", _range_validator(0.5, 10),
                                                   CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.history_size": ("", Validator("int"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.leak_slope_threshold": ("", Validator("float"),
                                              CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.thread_join_timeout_sec": ("", _int_range(1, 60),
                                                  CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.persist_enabled": ("", BOOL_V, CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.persist_path": ("", Validator("path"),
                                      CAT_OBSERVABILITY, RISK_C, "路径项：UI 只读展示"),
    "resource_monitor.persist_batch_size": ("", Validator("int"),
                                            CAT_OBSERVABILITY, RISK_A, ""),
    "resource_monitor.persist_max_age_hours": ("", Validator("int"),
                                                CAT_OBSERVABILITY, RISK_A, ""),
    "retry.default_max_retries": ("", Validator("int"),
                                  CAT_OBSERVABILITY, RISK_A, ""),
    "cognitive.reflection_max_retries": ("", Validator("int"),
                                         CAT_OBSERVABILITY, RISK_A, ""),
    "http.max_retries": ("", Validator("int"), CAT_OBSERVABILITY, RISK_A, ""),
    "http.timeout_sec": ("", Validator("int"), CAT_OBSERVABILITY, RISK_A, ""),
    "http.connect_timeout_sec": ("", Validator("int"),
                                 CAT_OBSERVABILITY, RISK_A, ""),
    "http.pool_size": ("", Validator("int"), CAT_OBSERVABILITY, RISK_A, ""),
    "cache.l1_max_size": ("", Validator("int"), CAT_OBSERVABILITY, RISK_A, ""),
    "tracing_cache.context_max_size": ("", Validator("int"),
                                       CAT_OBSERVABILITY, RISK_A, ""),
    "tracing_cache.span_max_size": ("", Validator("int"),
                                    CAT_OBSERVABILITY, RISK_A, ""),
    "tracing_cache.span_pool_size": ("", Validator("int"),
                                     CAT_OBSERVABILITY, RISK_A, ""),
    "scheduler.check_interval_sec": ("", Validator("int"),
                                     CAT_OBSERVABILITY, RISK_A, ""),
    "scheduler.command_timeout_sec": ("", Validator("int"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    "scheduler.max_history_lines": ("", Validator("int"),
                                    CAT_OBSERVABILITY, RISK_A, ""),
    "scheduler.heartbeat_interval_sec": ("", Validator("int"),
                                         CAT_OBSERVABILITY, RISK_A, ""),
    "scheduler.max_heartbeat_history": ("", Validator("int"),
                                        CAT_OBSERVABILITY, RISK_A, ""),
    "llm_monitor.max_records": ("", Validator("int"),
                                CAT_OBSERVABILITY, RISK_A, ""),
    "loki.push_timeout_sec": ("", Validator("int"),
                              CAT_OBSERVABILITY, RISK_A, ""),
    "loki.query_timeout_sec": ("", Validator("int"),
                               CAT_OBSERVABILITY, RISK_A, ""),
    "alert.timeout_sec": ("", Validator("int"), CAT_OBSERVABILITY, RISK_A, ""),
    "takeover.timeout_sec": ("", Validator("float"),
                             CAT_OBSERVABILITY, RISK_A, ""),
    "prometheus.max_retries": ("", Validator("int"),
                               CAT_OBSERVABILITY, RISK_A, ""),
    "chaos.thread_join_timeout_sec": ("", Validator("int"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    "search.thread_join_timeout_sec": ("", Validator("int"),
                                       CAT_OBSERVABILITY, RISK_A, ""),
    "search.config_apply_timeout_sec": ("", Validator("int"),
                                        CAT_OBSERVABILITY, RISK_A, ""),
    "search.web_search_timeout_sec": ("", Validator("int"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    "search.status_check_timeout_sec": ("", Validator("int"),
                                        CAT_OBSERVABILITY, RISK_A, ""),
    "self_healer.restart_timeout_sec": ("", Validator("int"),
                                        CAT_OBSERVABILITY, RISK_A, ""),
    "self_healer.sync_timeout_sec": ("", Validator("int"),
                                     CAT_OBSERVABILITY, RISK_A, ""),
    "self_healer.verify_timeout_sec": ("", Validator("int"),
                                       CAT_OBSERVABILITY, RISK_A, ""),
    "self_healer.thread_join_timeout_sec": ("", Validator("int"),
                                            CAT_OBSERVABILITY, RISK_A, ""),
    "time_window.max_analyze_days": ("", Validator("int"),
                                     CAT_OBSERVABILITY, RISK_A, ""),
    "knowledge.file_lock_timeout_sec": ("", Validator("int"),
                                        CAT_OBSERVABILITY, RISK_A, ""),
    # 【S5 通信 · 回调反向通道】env 名与 callback_channel.py 的读取点同源；
    # 这两条同时让硬编码边界扫描把 subagent/callback_channel.py 视为「已配置化模块」。
    "subagent.callback_timeout_sec": ("CP_SUBAGENT_CALLBACK_TIMEOUT",
                                      Validator("float"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    "subagent.callback_max_retries": ("CP_SUBAGENT_CALLBACK_MAX_RETRIES",
                                      Validator("int"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    # 【外部记忆导入】导入器是只读盘点工具，上限/超时按环境变量可调；
    # 这两条同时让硬编码边界扫描把 memory_import/ 视为「已配置化模块」。
    "memory_import.record_cap": ("CP_MEMORY_IMPORT_MAX_RECORDS",
                                 Validator("int"),
                                 CAT_OBSERVABILITY, RISK_A, ""),
    "memory_import.http_timeout_sec": ("CP_MEMORY_IMPORT_HTTP_TIMEOUT",
                                       Validator("float"),
                                       CAT_OBSERVABILITY, RISK_A, ""),
    # 【可选 LLM 摘要】次数与输入字符两个成本闸门（默认 3 次 / 12000 字符）
    "memory_import.llm_max_batches": ("CP_MEMORY_IMPORT_LLM_MAX_BATCHES",
                                      Validator("int"),
                                      CAT_OBSERVABILITY, RISK_A, ""),
    "memory_import.llm_max_chars": ("CP_MEMORY_IMPORT_LLM_MAX_CHARS",
                                    Validator("int"),
                                    CAT_OBSERVABILITY, RISK_A, ""),
}

#: takeon.timeout_sec 亦在规则表内（写法与 _OC_MERGE 的键保持一致）
_OC_OWNER = "agent/monitoring/observability_config.py"


def _merge_observability_specs() -> List[SettingSpec]:
    """把 `OBSERVABILITY_VALIDATION_RULES` 机械合并进注册表

    **默认值/说明文字/路径三件事都取自该既有表**（守不易：不重复造一份），
    本函数只补 UI 需要的 env 名、类别与风险级；校验器由 `_OC_MERGE` 声明
    （因为规则表里的校验器是**闭包**，无法安全内省，故显式列出并受单测守护：
    规则表里的每个 path 必须在本表有对应 spec，且 default 逐条相等）。
    """
    from agent.monitoring.observability_config import (
        OBSERVABILITY_VALIDATION_RULES,
    )

    specs: List[SettingSpec] = []
    for rule in OBSERVABILITY_VALIDATION_RULES:
        meta = _OC_MERGE.get(rule.path)
        if meta is None:
            # 未在合并表声明 → 仍合并（默认值/说明取自规则表），但如实标注
            meta = ("", Validator("str"), CAT_OBSERVABILITY, RISK_A,
                    "未在 _OC_MERGE 声明校验器，按只读处理")
        env_name, validator, category, risk, extra = meta
        desc = rule.description or rule.error_message or rule.path
        if extra:
            desc = f"{desc}；{extra}"
        key = env_name or rule.path
        specs.append(SettingSpec(
            key=key, category=category,
            type=_infer_type(key, rule.default), default=rule.default,
            description=desc, risk=risk, env_name=env_name,
            config_path=rule.path, owner_module=_OC_OWNER,
            validator=validator, apply_mode=EFFECT_HOT,
            needs_restart=False,
            rollback=(f"回滚：POST /api/cp/settings/{key}/reset 清除覆盖层"),
            impact=(f"影响面：{desc}（运行时配置，热生效）"
                    if risk == RISK_B else "")))
    return specs


# ════════════════════════════════════════════════════════════
#  索引（对外只读）
# ════════════════════════════════════════════════════════════

def _build_registry() -> List[SettingSpec]:
    rows = list(_REGISTRY_ROWS) + _merge_observability_specs()
    seen: Dict[str, SettingSpec] = {}
    for spec in rows:
        if spec.key in seen:
            raise ValueError(f"开关注册表键重复：{spec.key}")
        if not spec.description.strip():
            raise ValueError(f"开关 {spec.key} 缺少说明（description 必填）")
        if spec.risk not in RISK_LABELS:
            raise ValueError(f"开关 {spec.key} 风险级非法：{spec.risk}")
        if spec.category not in CATEGORY_LABELS:
            raise ValueError(f"开关 {spec.key} 分类非法：{spec.category}")
        if spec.type not in ("bool", "int", "float", "str", "path"):
            raise ValueError(f"开关 {spec.key} 类型非法：{spec.type}")
        if not spec.env_name and not spec.config_path and not spec.dynamic_prefix:
            raise ValueError(f"开关 {spec.key} 既无 env_name 也无 config_path")
        seen[spec.key] = spec
    return [seen[k] for k in sorted(seen)]


#: 全部开关（按 key 排序，稳定顺序便于 UI 与断言）
REGISTRY: Tuple[SettingSpec, ...] = tuple(_build_registry())

#: key → spec
_BY_KEY: Dict[str, SettingSpec] = {s.key: s for s in REGISTRY}

#: env_name → spec（空 env_name 不入索引）
_BY_ENV: Dict[str, SettingSpec] = {
    s.env_name: s for s in REGISTRY if s.env_name}

#: config_path → spec
_BY_CONFIG: Dict[str, SettingSpec] = {
    s.config_path: s for s in REGISTRY if s.config_path}


# ════════════════════════════════════════════════════════════
#  查询 API
# ════════════════════════════════════════════════════════════

def all_specs() -> Tuple[SettingSpec, ...]:
    """全部开关（稳定顺序）"""
    return REGISTRY


def get_spec(key: str) -> Optional[SettingSpec]:
    """按键取元数据（未知键 → None，调用方 fail-closed）"""
    if not key:
        return None
    return _BY_KEY.get(str(key))


def spec_for_env(env_name: str) -> Optional[SettingSpec]:
    return _BY_ENV.get(str(env_name or ""))


def spec_for_config(config_path: str) -> Optional[SettingSpec]:
    return _BY_CONFIG.get(str(config_path or ""))


def registered_env_names() -> set:
    """注册表覆盖的环境变量名集合（`scripts/scan_settings.py` 缺口检查用）"""
    return {s.env_name for s in REGISTRY if s.env_name}


def dynamic_prefixes() -> set:
    """声明过的动态开关家族前缀（缺口检查用）"""
    return {s.dynamic_prefix for s in REGISTRY if s.dynamic_prefix}


def categories() -> List[Dict[str, Any]]:
    """分类清单（含每类条目数，UI 直接用）"""
    counts: Dict[str, int] = {c: 0 for c in CATEGORY_ORDER}
    for spec in REGISTRY:
        counts[spec.category] = counts.get(spec.category, 0) + 1
    return [{"id": c, "label": CATEGORY_LABELS[c], "count": counts.get(c, 0)}
            for c in CATEGORY_ORDER]


def counts_by_risk() -> Dict[str, int]:
    out = {RISK_A: 0, RISK_B: 0, RISK_C: 0}
    for spec in REGISTRY:
        out[spec.risk] = out.get(spec.risk, 0) + 1
    return out


def observability_rule_paths() -> set:
    """既有校验表的路径集合（供单测做「零重造」双向断言）"""
    from agent.monitoring.observability_config import (
        OBSERVABILITY_VALIDATION_RULES,
    )
    return {r.path for r in OBSERVABILITY_VALIDATION_RULES}


__all__ = [
    # 分类
    "CAT_SELF_HEALING", "CAT_LEARNING", "CAT_ORCHESTRATION", "CAT_SKILLS",
    "CAT_OBSERVABILITY", "CAT_EXTERNAL", "CATEGORY_LABELS", "CATEGORY_ORDER",
    # 风险
    "RISK_A", "RISK_B", "RISK_C", "RISK_LABELS", "SECOND_FACTOR_RISKS",
    # 生效方式
    "EFFECT_HOT", "EFFECT_RESTART", "EFFECT_NEXT_TASK", "EFFECT_LABELS",
    # 结构与表
    "Validator", "SettingSpec", "REGISTRY", "all_specs", "get_spec",
    "spec_for_env", "spec_for_config", "registered_env_names",
    "dynamic_prefixes", "categories", "counts_by_risk",
    "observability_rule_paths", "BOOL_V",
]
