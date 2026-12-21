"""三层分层检索引擎 — Agent Skill 核心机制

文章描述的三层架构:
    第一层（元数据层）: 所有技能基础信息统一存放在 skill.md 的 front matter，
        单条约 100 TOKEN，几乎不占资源。用于快速匹配用户意图。
    第二层（使用说明层）: 匹配到技能后，才读取 skill.md 的完整 body（操作步骤），
        实现按需加载，而非全程占用上下文。
    第三层（工具资源层）: 技能 scripts/ 目录下的 Python 脚本。执行任务时，
        代码不在对话中传输，由后台直接运行，只将结果传给模型。

本模块实现:
    - match(intent, top_k): 第一层匹配 — 基于元数据索引，返回候选技能（不加载 body）
    - load_instruction(skill_id): 第二层 — 按需加载使用说明
    - get_script_paths(skill_id): 第三层 — 按需获取脚本路径
    - estimate_tokens(text): token 估算（用于预算管理）
    - get_layer_summary(): 三层架构统计信息

设计原则:
    - 按需加载: 只在需要时加载对应层的数据，大幅节省上下文
    - 可观测: 每层加载输出结构化日志（trace_id, module_name, action, duration_ms, layer, tokens）
    - 边界显性化: 匹配失败/技能不存在 → 抛出带业务码的 Error
    - token 预算: match() 返回预估 token 数，调用方可据此决定加载策略
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .file_store import SkillFileStore
from .skill_paths import adapt_instruction_paths
from .observability import logger, emit_metric, emit_counter_delta, traced_action
from .exceptions import SkillNotFoundError, SkillMgmtError
from agent.logging_utils import log_dict


def _trace_id() -> str:
    return uuid.uuid4().hex[:16]


# ════════════════════════════════════════════════════════════
#  Token 估算
# ════════════════════════════════════════════════════════════

# 经验值：中文约 1.5 字符/token，英文约 4 字符/token
# 使用简化估算：中文按 1.5，英文按 4
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def estimate_tokens(text: str) -> int:
    """估算文本的 token 数量（粗略，无需第三方依赖）

    中文: 约 1.5 字符/token
    英文: 约 4 字符/token
    """
    if not text:
        return 0
    cjk_chars = len(_CJK_RE.findall(text))
    other_chars = len(text) - cjk_chars
    # 中文部分 + 英文部分
    tokens = math.ceil(cjk_chars / 1.5) + math.ceil(other_chars / 4)
    return tokens


#: 【G1C-U1 逃生开关】索引侧元数据文本是否并入 `description_zh`（中文展示文案）。
#:
#: 为什么需要它：`description` 自 G1-B 起是**英文**（检索 + 模型可见），中文只另存
#: `description_zh`（UI 展示）。而真实用户输入绝大多数是中文 ⇒ 只拼英文 description 的
#: `meta_text` 里几乎没有中文，中文 query 的 bigram 无处可中（实测 28 条里 20 条带
#: `description_zh`，却全都不进索引）。
#:
#: 默认 **True = 新行为**（中文并进索引）；置 0/false/no/off ⇒ 逐字回到旧行为
#: （只拼 name/description/tags/category）。这是「恢复旧行为」而非拆除防护 ⇒ **A 级**。
#: 登记于 `agent/settings/registry.py`（CAT_SKILLS）。
_ENV_META_INCLUDE_ZH = "CP_SKILL_META_INCLUDE_ZH"

#: 【DET-2】候选/类别排序时"不在索引序表里"的兜底位置（排在所有已知项之后）。
#: 正常路径取不到它（候选集来自同一份 index）；它只保证任何输入都**完全确定**。
_ORDER_MISSING = 1 << 30


def _include_description_zh() -> bool:
    """索引侧是否并入 `description_zh`（默认 True；置 0/false/no/off 回旧行为）

    【口径】与 `index_cache._env_flag` / `searcher._desc_from_file_track` 同款：
    未设置或全空白 ⇒ 默认；否则 0/false/no/off 视为 False，其余非空值视为 True。
    """
    raw = os.environ.get(_ENV_META_INCLUDE_ZH)
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _meta_to_meta_text(meta: Dict[str, Any], *, name_fallback: str = "") -> str:
    """将元数据字典转为用于匹配的文本（第一层）

    【G1C-UA · 本函数是**三条检索腿**唯一的 front-matter 文本来源】

    Layer-1 有 3 条腿，各自独立实现过一份"拼哪些字段"的代码（同形实现）：
      · TF-IDF 腿 —— 本函数（`_get_inverted_index` / `match` / `_match_score`）；
      · BM25 腿   —— `bm25_searcher._skill_to_doc`；
      · 向量腿    —— `vector_adapter._build_vector_text`（front matter 部分）。
    G1C-U1 只修了第一条 ⇒ 后两条看不到中文收益。G1C-UA 把后两条**改为调用本函数**
    （不再各留一份字段列表），使 `description_zh` 的并入与否**只由本函数里的
    同一个开关 `_include_description_zh()` 决定**，三腿在结构上不可能再各走各的。
    护栏见 `tests/unit/test_three_legs_meta_zh_parity.py`。

    【参数 `name_fallback`】向量腿原有的口径是 `meta.get("name", skill_id)`
    —— name 缺失时用 skill_id 兜底（保住 skill_id 里的英文 token）。默认空串 ⇒
    name 存在时**逐字**与旧行为相同（本函数原调用方零影响）。

    【G1C-U1 · 为什么并入 `description_zh`】

    修复前只拼 `name / description / tags / category`。而 G1-B 之后 `description` 的
    **唯一权威**是英文（H-1：改中文会掉 `Use when …` 触发句式覆盖），中文只另存一列
    `description_zh`（UI 展示用）⇒ **索引文本里没有中文**，中文 query 的 bigram 一个
    都中不了。实测（`SkillLoader()` 默认形态、28 条）：8 条中文 query 只中 2 条，
    同语义的 8 条英文 query 全中。

    【为什么修索引侧，而不是"让中文 query 走对的分词"】

    索引侧与查询侧**本来就是同一个 `_tokenize`**（建索引 `_get_inverted_index`、
    查询 `match`、打分 `_match_score` 三处同源）—— 不存在 G1-A/F11-C 那种"两侧口径
    不一致"的死特征。缺的是**被索引的字段**：query 侧再怎么分词，也切不出索引里根本
    不存在的 token ⇒ 唯一有效的修法是索引侧并字段。

    【为什么取 `description_zh` 而不是主轨 description】

    中文的**唯一源**是 skill.md front matter（G1-B 口径），主轨那份是历史副本；
    G1-C 已实测"双轨 20 条满足 主轨 description == 文件轨 description_zh"。
    `meta` 正是文件轨 front matter 的解析结果 ⇒ 直接取它，不引入第二个 Reader。

    【与谁对齐】`searcher._match_score`（管理页搜索）早就是同一做法："英文描述 +
    中文 `description_zh` 无条件并入"。本条把**生产 Layer-1** 拉到同一口径。

    【影响面（不许只说好话）】本函数是**全部 28 条**技能的索引文本来源 ⇒ 本改动会给
    全部 28 条改打分（G1-C §7.2/U1 的警告）。英文 token 一个不少、命中集合只增不减
    ⇒ 英文召回**不会降**；但中文 token 进索引后，同一条技能的中文命中数上升，
    可能压过原本的英文 top1 —— 排序扰动的实测见 `docs/audit_skill_governance/G1C-U1.md`。
    """
    parts = [
        meta.get("name") or name_fallback or "",
        meta.get("description", ""),
        " ".join(meta.get("tags", []) or []),
        meta.get("category", ""),
    ]
    if _include_description_zh():
        # 中文展示文案（唯一源 = skill.md front matter）。追加在末尾：
        # `_match_score` 是 token 集合的命中率、`_get_inverted_index` 用 set 去重，
        # 位置不影响得分，只影响可读性。
        parts.append(meta.get("description_zh", ""))
    return " ".join(p for p in parts if p)


# ════════════════════════════════════════════════════════════
#  分词与匹配（第一层）
# ════════════════════════════════════════════════════════════

#: 质量门**只认**这些「有界到 [0,1] 的相似度」键（TASK-S10-03 现象B 口径）。
#: 反例（都不是相似度，不得参与阈值比较）：
#:   - ``bm25_score``：BM25Okapi 原始分**无上界**（同一技能库实测 1.2 ~ 21.0）；
#:   - ``rrf_score`` / ``rrf_normalized``：RRF 按 rank-1 归一化的**排名分**，top1 恒 ≈1.0。
#: 口径与编排层 ``orchestrator._BOUNDED_RELEVANCE_KEYS`` 逐字对齐（同键名、同语义）。
_BOUNDED_QUALITY_KEYS: tuple = ("tfidf_score", "vector_score", "rerank_score")

# 英文整词 + 连续中文串（中文不再按单字切分，见 _tokenize 的 Why）
_WORD_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+")


def _tokenize(text: str) -> List[str]:
    """混合分词：英文按词，中文按相邻二元组（bigram）

    Why（不易）: 中文按单字切分时，命中率 hits/len(query_tokens) 对
        min_score=0.3 阈值形同虚设——元技能元数据覆盖大量常用字，
        任何中文输入的单字命中率都虚高（实测"费马小定理证明"命中
        "主动建议"技能并短路返回，ContextAssembler 组装流程不触发）。
        bigram 保留相邻字序信息，任务词（解析/总结/证明）才有区分度；
        孤立单字仍保留（守向后兼容，避免短查询分词为空）。
    """
    tokens: List[str] = []
    for seg in _WORD_RE.findall((text or "").lower()):
        if len(seg) > 1 and not seg.isascii():
            # 连续中文串 → 相邻二元组（如 "解析文件" → ["解析","析文","文件"]）
            tokens.extend(seg[i:i + 2] for i in range(len(seg) - 1))
        else:
            tokens.append(seg)
    return tokens


def _match_score(meta_text: str, query_tokens: List[str]) -> float:
    """计算查询与元数据文本的匹配分"""
    if not query_tokens:
        return 0.0
    meta_tokens = _tokenize(meta_text)
    if not meta_tokens:
        return 0.0
    hits = sum(1 for t in query_tokens if t in meta_tokens)
    return hits / len(query_tokens)  # 命中率


def _record_skill_match_prometheus(layer: str, method: str, success: bool, elapsed_ms: float):
    """[变易] prometheus_client 原生指标记录（供 HPA + Grafana dashboard 消费）

    与 emit_metric 并存（向后兼容）:
        - emit_metric → BusinessMetricsCollector（自管理字典，不支持 histogram_quantile）
        - 本函数 → prometheus_client 原生（支持 HPA 的 histogram_quantile / rate()）

    HPA 消费链路:
        - skill_match_latency_ms_bucket → Prometheus Adapter → skill_match_latency_p99
        - skill_match_count_total → Prometheus Adapter → skill_match_qps
    """
    try:
        from agent.monitoring.prometheus import (
            record_skill_match_latency, record_skill_match_count
        )
        record_skill_match_latency(layer=layer, method=method, success=success, duration_ms=elapsed_ms)
        record_skill_match_count(layer=layer, method=method, success=success)
    except Exception:  # noqa: BLE001  埋点失败不影响主流程
        pass


# ════════════════════════════════════════════════════════════
#  匹配结果数据模型
# ════════════════════════════════════════════════════════════

class SkillMatch:
    """单个技能匹配结果"""

    def __init__(self, skill_id: str, name: str, description: str,
                 score: float, estimated_tokens: int,
                 category: str = "", tags: Optional[List[str]] = None,
                 version: str = "", enabled: bool = True,
                 # 以下为预留扩展字段，向后兼容（默认 None 不影响现有调用）
                 score_breakdown: Optional[Dict[str, Any]] = None,
                 # [变易] 敏感技能隔离扩展字段（默认 False 不影响现有调用）
                 is_sensitive: bool = False,
                 isolation_strategy: str = "separate_turn"):
        self.skill_id = skill_id
        self.name = name
        self.description = description
        self.score = round(score, 4)
        self.estimated_tokens = estimated_tokens
        self.category = category
        self.tags = tags or []
        self.version = version
        self.enabled = enabled
        # 预留：未来多路检索（tfidf/vector/bm25）的分项得分
        # 示例: {"tfidf": 0.8, "vector": 0.9}，当前 TF-IDF 不填充
        self.score_breakdown = score_breakdown
        # [变易] 敏感技能隔离标记（ContextInjector 分流依据）
        self.is_sensitive = is_sensitive
        self.isolation_strategy = isolation_strategy

    def to_dict(self) -> Dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "score": self.score,
            "estimated_tokens": self.estimated_tokens,
            "category": self.category,
            "tags": self.tags,
            "version": self.version,
            "enabled": self.enabled,
            "score_breakdown": self.score_breakdown,
            "is_sensitive": self.is_sensitive,
            "isolation_strategy": self.isolation_strategy,
        }


class MatchResult:
    """匹配结果集合"""

    def __init__(self, matches: List[SkillMatch], total_scanned: int,
                 elapsed_ms: float, estimated_total_tokens: int,
                 # 以下为预留扩展字段，均为关键字参数且有默认值，向后兼容
                 *, retrieval_method: str = "tfidf",
                 score_breakdown: Optional[Dict[str, List[float]]] = None,
                 reranked: bool = False,
                 fallback_used: bool = False,
                 # [变易] 全链路可观测性扩展：检索召回分块详情
                 # 每项结构: {skill_id, score, layer, tokens}
                 # 缺省 None 保证旧调用方不受影响（守不易）
                 retrieved_chunks: Optional[List[Dict[str, Any]]] = None,
                 # 【C1 裁决1】向量腿降级标记 — **纯新增字段**（默认值保持旧行为）
                 # 背景（审计 P11）：RRF 路以前恒报 retrieval_method="rrf" /
                 # fallback_used=False，上层无法感知"向量腿是空的"（adapter 内部的
                 # 降级 WARN 没有人消费）。这三个字段把 adapter 的降级事实透到上层。
                 # 【不易】不参与任何打分/排序/过滤，只做观测透出。
                 vector_leg_empty: bool = False,
                 vector_leg_degraded: bool = False,
                 vector_degrade_reason: Optional[str] = None,
                 # 【P0-1 · 2026-09-28】质量闸的**放过方式**（纯观测字段，默认空串）:
                 #   "bounded_similarity"   = 有界相似度 ≥ 阈值（主判据）；
                 #   "bm25_rank1_in_domain" = BM25 腿 rank1 + 裕度 + **域内证据**（补偿判据）；
                 #   ""                     = 本层**没有**跑质量闸（非 RRF 路径 / 闸门被关）。
                 # 【为什么不参与打分】与 vector_leg_* 同纪律：只透出事实，不改变排序/过滤；
                 #   编排层用它决定"是否还要用 H/N 复判"（P0-1 的阈值语义分层）。
                 quality_gate: str = ""):
        self.matches = matches
        self.total_scanned = total_scanned
        self.elapsed_ms = round(elapsed_ms, 2)
        self.estimated_total_tokens = estimated_total_tokens
        # 预留扩展：检索方法标识 tfidf | vector | bm25 | fused
        self.retrieval_method = retrieval_method
        # 预留扩展：分路得分汇总 {"tfidf": [...], "vector": [...]}
        self.score_breakdown = score_breakdown
        # 预留扩展：是否经过 Reranker 二次排序
        self.reranked = reranked
        # 预留扩展：是否降级（向量检索失败回退 TF-IDF 时为 True）
        self.fallback_used = fallback_used
        # 【C1 裁决1】向量腿观测字段（默认 False/None ⇒ 未接线时为旧语义）
        self.vector_leg_empty = vector_leg_empty
        self.vector_leg_degraded = vector_leg_degraded
        self.vector_degrade_reason = vector_degrade_reason
        self.quality_gate = quality_gate
        # 可观测性：检索召回分块详情，供 Precision@K 监控与幻觉率分析
        # 未提供时按 matches 自动生成（保持向后兼容）
        if retrieved_chunks is None:
            retrieved_chunks = [
                {
                    "skill_id": m.skill_id,
                    "score": m.score,
                    "layer": 1,
                    "tokens": m.estimated_tokens,
                }
                for m in matches
            ]
        self.retrieved_chunks = retrieved_chunks

    def to_dict(self) -> Dict[str, Any]:
        return {
            "matches": [m.to_dict() for m in self.matches],
            "total_scanned": self.total_scanned,
            "match_count": len(self.matches),
            "elapsed_ms": self.elapsed_ms,
            "estimated_total_tokens": self.estimated_total_tokens,
            "layer": 1,
            "retrieval_method": self.retrieval_method,
            "score_breakdown": self.score_breakdown,
            "reranked": self.reranked,
            "fallback_used": self.fallback_used,
            # [变易] 可观测性扩展字段：retrieved_chunks（默认按 matches 自动生成）
            "retrieved_chunks": self.retrieved_chunks,
            # 【C1 裁决1】向量腿降级标记（新增键，旧读者忽略即可）
            "vector_leg_empty": self.vector_leg_empty,
            "vector_leg_degraded": self.vector_leg_degraded,
            "vector_degrade_reason": self.vector_degrade_reason,
        }


# ════════════════════════════════════════════════════════════
#  三层检索引擎
# ════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
# 【2026-10-02 · 交付报告 §10 D-1】六个"写了却没人读"的检索旋钮 —— 现在真的读了
# ──────────────────────────────────────────────────────────────────────────────
# 【背景】deploy/k8s/deployment.yaml 的 ConfigMap 与多份 runbook 一直在教运维设置
#   SKILLS_USE_INVERTED_INDEX / SKILLS_CANDIDATE_LIMIT / SKILLS_USE_VECTOR /
#   SKILLS_FUSION_MODE / SKILLS_USE_BM25 / SKILLS_USE_RERANKER，
#   但全仓 agent/ 下**没有任何代码读取它们** ⇒ 设了完全没有效果（实测 candidate_limit 恒为 0）。
#   能力本身是有的（_tfidf_scan 支持 candidate_limit 截断、match() 有各路开关参数），
#   缺的只是"把 env 读进默认值"这一步。
#
# 【不易 · 行为不变的保证】六个旋钮都只在调用方**没有显式传参**时生效，而未设环境变量时的
#   回退值与改动前逐字一致（False / False / False / "none" / True / 0）
#   ⇒ 不设 env 的部署，检索行为**逐位不变**（tests/unit/test_loader_env_knobs.py 钉住）。
# 【变易】显式传参永远优先于 env：调用方说了算，env 只提供"默认值"。
# 【简易】六个 _resolve_* 是纯函数（便于单测）；解析放在入口函数体内，每次调用读一次 env
#   ⇒ 改 env 无需重启进程即生效（与 skills/searcher 每次调用读 env 的既有约定一致）。
# ══════════════════════════════════════════════════════════════════════════════

_ENV_USE_INVERTED_INDEX = "SKILLS_USE_INVERTED_INDEX"
_ENV_CANDIDATE_LIMIT = "SKILLS_CANDIDATE_LIMIT"
_ENV_USE_VECTOR = "SKILLS_USE_VECTOR"
_ENV_FUSION_MODE = "SKILLS_FUSION_MODE"
_ENV_USE_BM25 = "SKILLS_USE_BM25"
_ENV_USE_RERANKER = "SKILLS_USE_RERANKER"

_TRUTHY = ("1", "true", "yes", "on")
_FALSY = ("0", "false", "no", "off")
_FUSION_MODES = ("none", "rrf", "rrf_rerank")


def _env_bool(name: str, default: bool) -> bool:
    """读布尔型 env；未设或无法识别 ⇒ 回退 default（无法识别时记一条告警，不静默取 True）"""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in _TRUTHY:
        return True
    if val in _FALSY:
        return False
    logger.warning(log_dict({
        "module_name": "loader", "action": "env_knob.invalid_value",
        "env": name, "value": raw, "fallback": default,
        "reason": "取值无法识别为布尔，按默认值处理",
    }))
    return default


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    """读整型 env；未设 / 非数字 / 小于下限 ⇒ 回退 default"""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        val = None
    if val is None or val < minimum:
        logger.warning(log_dict({
            "module_name": "loader", "action": "env_knob.invalid_value",
            "env": name, "value": raw, "fallback": default,
            "reason": "不是 >= %d 的整数，按默认值处理" % minimum,
        }))
        return default
    return val


def _env_fusion_mode(default: str) -> str:
    """读 SKILLS_FUSION_MODE；只接受 none/rrf/rrf_rerank，其余回退 default"""
    raw = os.environ.get(_ENV_FUSION_MODE)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in _FUSION_MODES:
        return val
    logger.warning(log_dict({
        "module_name": "loader", "action": "env_knob.invalid_value",
        "env": _ENV_FUSION_MODE, "value": raw, "fallback": default,
        "allowed": list(_FUSION_MODES),
    }))
    return default


def _resolve_use_inverted_index(explicit: Optional[bool]) -> bool:
    """倒排索引开关：显式传参优先，否则读 SKILLS_USE_INVERTED_INDEX（默认 True）"""
    if explicit is not None:
        return bool(explicit)
    return _env_bool(_ENV_USE_INVERTED_INDEX, True)


def _resolve_candidate_limit(explicit: Optional[int]) -> int:
    """候选集上限：显式传参优先，否则读 SKILLS_CANDIDATE_LIMIT（默认 0=不限制；负数按 0）"""
    if explicit is not None:
        return max(int(explicit), 0)
    return _env_int(_ENV_CANDIDATE_LIMIT, 0, minimum=0)


def _resolve_use_vector(explicit: Optional[bool]) -> bool:
    """向量路开关：显式传参优先，否则读 SKILLS_USE_VECTOR（默认 False）"""
    if explicit is not None:
        return bool(explicit)
    return _env_bool(_ENV_USE_VECTOR, False)


def _resolve_use_bm25(explicit: Optional[bool]) -> bool:
    """BM25 路开关：显式传参优先，否则读 SKILLS_USE_BM25（默认 False）"""
    if explicit is not None:
        return bool(explicit)
    return _env_bool(_ENV_USE_BM25, False)


def _resolve_use_reranker(explicit: Optional[bool]) -> bool:
    """Reranker 开关：显式传参优先，否则读 SKILLS_USE_RERANKER（默认 False）"""
    if explicit is not None:
        return bool(explicit)
    return _env_bool(_ENV_USE_RERANKER, False)


def _resolve_fusion_mode(explicit: Optional[str]) -> str:
    """融合模式：显式传参优先，否则读 SKILLS_FUSION_MODE（默认 none）"""
    if explicit is not None:
        return explicit
    return _env_fusion_mode("none")


class SkillLoader:
    """三层分层检索引擎

    核心理念:
        - 第一层匹配只读元数据（~100 token/技能），不加载完整内容
        - 第二层只在匹配后按需加载使用说明
        - 第三层只在执行时按需加载脚本

    用法:
        loader = SkillLoader()
        result = loader.match("帮我解析PDF文件")  # 第一层
        for m in result.matches:
            instruction = loader.load_instruction(m.skill_id)  # 第二层
            scripts = loader.list_scripts(m.skill_id)  # 第三层
    """

    # 【变易】TF-IDF 倒排索引开关 — 默认启用，将 O(n) 全量遍历降为 O(k) k=命中数
    # 关闭时回退到全量遍历（守【不易】向后兼容）
    _DEFAULT_USE_INVERTED_INDEX = True

    def __init__(self, file_store: Optional[SkillFileStore] = None,
                 vector_adapter: Optional[Any] = None):
        self.fs = file_store or SkillFileStore()
        # 向量检索适配器（延迟创建，避免初始化时拉起 chromadb/torch）
        # 传入 None 时按需创建；显式传入便于测试 mock
        self._vector_adapter = vector_adapter
        # 【变易】TF-IDF 倒排索引缓存 — token → Set[skill_id]
        # 与 _meta_index 引用绑定：load_metadata_index(refresh=True) 后自动重建
        # _inverted_index_meta_id 记录构建时的 index 对象 id，用于检测失效
        self._inverted_index: Optional[Dict[str, set]] = None
        self._inverted_index_meta_id: Optional[int] = None
        # 【DET-2】与倒排索引同生共死的**索引序**表：{skill_id: 它在 index 里的位置}。
        # 用途见 _tfidf_scan 的"候选迭代序"一段 —— 倒排候选集是 set，而调用方
        # （match / _try_rrf_match）用的是**稳定排序**，并列项的先后 = set 迭代序
        # = 字符串哈希随机化 ⇒ 同一查询跨进程可能得到不同结果（MRR 会跳）。
        self._inverted_index_order: Optional[Dict[str, int]] = None
        # 【G1C-U1】构建倒排索引时的 CP_SKILL_META_INCLUDE_ZH 取值。
        # 【为什么必须进缓存键】索引文本随该开关变化（_meta_to_meta_text 会读它），
        # 若只看 id(index)，开关在进程内翻转后仍会命中旧倒排 ⇒ 逃生开关"看起来生效、
        # 实际不生效"。把取值纳入键 ⇒ 翻转即重建（与 searcher 每次调用读 env 同效）。
        self._inverted_index_zh_flag: Optional[bool] = None

    # ──────────────────────────────────────────────
    #  TF-IDF 倒排索引（O(n)→O(k) 加速）
    # ──────────────────────────────────────────────

    def _get_inverted_index(self, index: Dict[str, Dict[str, Any]],
                           ) -> Dict[str, set]:
        """构建/获取 TF-IDF 倒排索引 — token → Set[skill_id]

        【不易】复用 _tokenize / _meta_to_meta_text，保证分词与匹配一致
        【变易】与 _meta_index 引用绑定（id 检测），refresh 后自动重建
              【G1C-U1】缓存键再加入 `CP_SKILL_META_INCLUDE_ZH` 的取值 ——
              该开关改变索引文本，不看它会让"应急关掉后仍命中旧倒排"。
        【简易】首次调用 O(n) 构建，后续 O(1) 返回缓存

        Args:
            index: load_metadata_index() 返回的元数据索引
        Returns:
            {token: {skill_id, ...}} 倒排索引
        """
        # 检查缓存有效性：id(index) 变化说明 _meta_index 已 refresh
        include_zh = _include_description_zh()
        if self._inverted_index is not None and \
           self._inverted_index_meta_id == id(index) and \
           self._inverted_index_zh_flag == include_zh:
            return self._inverted_index

        # 重建倒排索引：遍历所有技能，对 meta_text 分词建倒排
        inverted: Dict[str, set] = {}
        # 【DET-2】顺手记下**索引序**（= 全量遍历路径 list(index.items()) 的文档序）。
        # 它是本模块里唯一"本来就存在的确定次序"，候选按它汇合 ⇒ 倒排路径与
        # 全量遍历路径的并列先后**完全一致**，且不重排任何既有腿的次序。
        skill_order: Dict[str, int] = {}
        for skill_id, meta in index.items():
            skill_order[skill_id] = len(skill_order)
            meta_text = _meta_to_meta_text(meta)
            # set 去重：同一技能同一 token 只计一次（与 _match_score 的 in 判断一致）
            for token in set(_tokenize(meta_text)):
                inverted.setdefault(token, set()).add(skill_id)

        self._inverted_index = inverted
        self._inverted_index_order = skill_order
        self._inverted_index_meta_id = id(index)
        self._inverted_index_zh_flag = include_zh
        logger.info(log_dict({'module_name': 'loader', 'action': 'inverted_index.built', 'skill_count': len(index), 'token_count': len(inverted), 'include_description_zh': include_zh}))
        # [埋点] 倒排索引重建计数（InvertedIndexRebuildFrequent 告警的唯一数据源）。
        # 【为什么埋在这里而不是调用点】这里是"唯一真正重建"的位置：上面的缓存命中
        # 分支已提前 return，能走到这里 = 一定发生了一次 O(n) 重建。
        # 【失败隔离】emit_counter_delta 内部已 try/except，绝不影响索引构建。
        emit_counter_delta("inverted_index_built_total", value=1,
                           labels={"include_zh": str(include_zh)})
        return inverted

    def _tfidf_scan(self, index: Dict[str, Dict[str, Any]],
                    query_tokens: List[str],
                    enabled_only: bool,
                    min_score: float,
                    use_inverted_index: bool,
                    # 【2026-10-02 · §10 D-1】None = "调用方未指定"，落到 SKILLS_CANDIDATE_LIMIT
                    candidate_limit: Optional[int] = None,
                    ) -> List[SkillMatch]:
        """TF-IDF 扫描 — 用倒排索引筛选候选集，再精确计算匹配分

        【不易】_match_score 计算逻辑不变，仅用倒排索引减少不必要的遍历
               候选集 = ∪(token → skill_ids)，至少有一个 query token 命中
        【变易】use_inverted_index=True 时 O(k) k=命中技能数；
               use_inverted_index=False 或 query_tokens 为空时 O(n) 全量遍历（向后兼容）
               candidate_limit>0 时按 token 命中数降序截断候选集（降级方案，精度换速度）
        【简易】提取公共逻辑，match() 和 _try_rrf_match() 共用

        Args:
            index: 元数据索引
            query_tokens: 查询分词结果
            enabled_only: 是否只匹配启用技能
            min_score: 最低匹配分阈值
            use_inverted_index: 是否启用倒排索引加速
            candidate_limit: 候选集上限（0=不限制）。>0 时按 token 命中数降序截断，
                             适用于 5000+ 技能规模降级（推荐值 200）
        Returns:
            匹配的 SkillMatch 列表（**按候选汇合序排列**，未按分数排序）

        【DET-2 · 返回序契约】本函数的返回序**必须是确定的**：
            调用方（match / _try_rrf_match）随后用 sorted(..., key=score, reverse=True)
            这个**稳定排序**取 top_k ⇒ 分数并列项的先后**完全等于本函数的返回序**。
            改前候选集是 set，迭代序 = 字符串哈希随机化 ⇒ 并列块先后随进程变；
            当 top_k 截断点落在并列块内部时，**成员**也会变。
            实测（本卡报告 DET2.md §1.3）：scripts/eval_skill_retrieval.py 的 MRR
            在 6 次运行里取到 {0.9333, 0.9519, 0.9556, 0.9630, 0.9778} 5 个不同值，
            45 条用例里 **22 条**的 top-3 列表不稳定。
            现固定为**索引序**（= 全量遍历路径的文档序）：既确定，又与
            use_inverted_index=False 路径**逐位一致**，不重排任何既有次序。
        """
        matches: List[SkillMatch] = []

        # 【2026-10-02 · §10 D-1】未显式传参时读 env（未设 env 时与改动前逐位一致）
        use_inverted_index = _resolve_use_inverted_index(use_inverted_index)
        candidate_limit = _resolve_candidate_limit(candidate_limit)

        # [埋点] 技能检索规模/开关三类 gauge —— 每次扫描刷新为"当前真实值"。
        # 【为什么是 gauge 而不是 counter】告警判据是**当前状态**（倒排索引是否启用、
        # 技能总数、当前降级上限），gauge 的"最后一次值"语义与判据一致。
        # 【为什么埋在本函数而不是配置读取处】本函数是倒排/全量两条路径的**共同入口**，
        # 无论走哪条都会把真实生效值刷出来，不会出现"开关关了但指标还停在旧值"。
        # 【失败隔离】emit_metric 内部 try/except，绝不影响检索。
        emit_metric("skill_use_inverted_index",
                    value=1 if use_inverted_index else 0,
                    kind="gauge", labels={"layer": "1"})
        emit_metric("skill_total_count",
                    value=len(index), kind="gauge", labels={"layer": "1"})
        emit_metric("skill_candidate_limit_current",
                    value=candidate_limit, kind="gauge", labels={"layer": "1"})

        # 确定候选集：倒排索引筛选 or 全量遍历
        if use_inverted_index and query_tokens:
            inverted = self._get_inverted_index(index)
            # 候选集 = 所有 query token 命中的技能并集，同时记录命中数
            candidate_hits: Dict[str, int] = {}  # skill_id → token 命中数
            for token in query_tokens:
                for sid in inverted.get(token, set()):
                    candidate_hits[sid] = candidate_hits.get(sid, 0) + 1

            # 【DET-2】候选汇合序 = **索引序**（与 _get_inverted_index 同步缓存）。
            # 为什么需要它：候选集是 set，直接迭代就是哈希序；而并列项的先后
            # 会被调用方的稳定排序原样保留到结果里 ⇒ 跨进程结果不同。
            # 为什么取索引序而不是名字字典序：索引序就是 use_inverted_index=False
            # 那条全量遍历路径**本来就在用**的文档序 ⇒ 两条路径的并列先后逐位一致，
            # 且不重排任何既有腿的次序（只把"未定义"变成"已定义"）。
            # 名字仅作最后兜底（候选不在 index 里时），保证任何输入都完全确定。
            # [埋点] 截断前的候选技能总数（CandidateLimitTruncationRatioHigh 的分母）。
            # 【为什么无论是否截断都要记】规则算的是"截断数/总数"的比例，分母缺了
            # 比例就恒为 0（或除零）⇒ 必须每次扫描都累加总数。
            # 【为什么用 emit_counter_delta 而不是 emit_metric(counter)】一次扫描的
            # 候选数可达数百上千，逐次 +1 会在热路径上做 O(n) 次加锁写。
            emit_counter_delta("tfidf_scan_candidate_total_total",
                               value=len(candidate_hits),
                               labels={"layer": "1", "success": "true"})

            _skill_pos = self._inverted_index_order or {}
            _pos = lambda sid: (_skill_pos.get(sid, _ORDER_MISSING), sid)

            # 【变易】candidate_limit 截断：按命中数降序取前 N 个（降级方案）
            # 命中数越多 → _match_score 越高 → 保留高分候选，精度损失最小
            if candidate_limit > 0 and len(candidate_hits) > candidate_limit:
                # 【DET-2】次级键同样是索引序：命中数并列时，改前由 set 迭代序决定
                # 谁被截掉 ⇒ 截断结果跨进程不同（成员差异，不只顺序）。
                sorted_ids = sorted(
                    candidate_hits.keys(),
                    key=lambda sid: (-candidate_hits[sid], _pos(sid)),
                )[:candidate_limit]
                candidate_ids = set(sorted_ids)
                logger.info(log_dict({'module_name': 'loader', 'action': 'tfidf_scan.candidate_limit_applied', 'total_candidates': len(candidate_hits), 'limit': candidate_limit, 'truncated': len(candidate_hits) - candidate_limit}))
                # [埋点] candidate_limit 真正生效一次（CandidateLimitTruncationHigh 的
                # 数据源：increase(...[5m]) > 1000 判"截断太频繁"）。
                # 埋点位置与上面的 info 日志严格同点 —— 日志能看到的截断，指标一定也算到。
                emit_metric("tfidf_scan_candidate_limit_applied_total", value=1,
                            kind="counter", labels={"layer": "1"})
                # [埋点] 被丢弃的候选**个数**（不是次数）—— 与上面的总数同口径，
                # 两者相除才是规则要的"截断比例"。
                emit_counter_delta("tfidf_scan_candidate_truncated_total",
                                   value=len(candidate_hits) - candidate_limit,
                                   labels={"layer": "1", "success": "true"})
            else:
                candidate_ids = set(candidate_hits.keys())

            # 对候选集遍历（通常 << n）——【DET-2】迭代序固定为索引序
            scan_items = [(sid, index[sid]) for sid in
                          sorted((s for s in candidate_ids if s in index), key=_pos)]
        else:
            # fallback：全量遍历（query_tokens 为空或显式关闭倒排索引）
            scan_items = list(index.items())

        for skill_id, meta in scan_items:
            if enabled_only and not meta.get("enabled", True):
                continue
            meta_text = _meta_to_meta_text(meta)
            score = _match_score(meta_text, query_tokens)
            if score < min_score:
                continue
            meta_str = json.dumps(meta, ensure_ascii=False)
            est_tokens = estimate_tokens(meta_str)
            matches.append(SkillMatch(
                skill_id=skill_id,
                name=meta.get("name", skill_id),
                description=meta.get("description", ""),
                score=score,
                estimated_tokens=est_tokens,
                category=meta.get("category", ""),
                tags=meta.get("tags", []),
                version=meta.get("version", ""),
                enabled=meta.get("enabled", True),
                is_sensitive=bool(meta.get("is_sensitive", False)),
                isolation_strategy=meta.get("isolation_strategy", "separate_turn"),
            ))
        return matches

    # ──────────────────────────────────────────────
    #  第一层：元数据匹配
    # ──────────────────────────────────────────────

    def match(self, intent: str, *, top_k: int = 5,
              enabled_only: bool = True,
              min_score: float = 0.01,
              use_vector: Optional[bool] = None,
              use_bm25: Optional[bool] = None,
              use_reranker: Optional[bool] = None,
              retrieval_weights: Optional[Dict[str, float]] = None,
              fusion_mode: Optional[str] = None,
              use_inverted_index: Optional[bool] = None,
              candidate_limit: Optional[int] = None,
              ) -> MatchResult:
        """第一层匹配入口（薄包装）：拿到结果先记一条使用台账，再原样返回。

        【为什么在这里记】2026-10-28 实测：技能命中只散落在 stderr 日志与进程内存指标里
        （L1 指标甚至没有 skill_id）⇒「某技能最近命中几次 / 命中率多少」答不出来，
        离线进化也选不出候选。台账写入是 best-effort（usage_log 内部吞异常），
        不改变匹配语义与返回对象。
        """
        result = self._match_inner(
            intent, top_k=top_k, enabled_only=enabled_only, min_score=min_score,
            use_vector=use_vector, use_bm25=use_bm25, use_reranker=use_reranker,
            retrieval_weights=retrieval_weights, fusion_mode=fusion_mode,
            use_inverted_index=use_inverted_index, candidate_limit=candidate_limit,
        )
        try:
            from .usage_log import record_match
            record_match(result, intent=intent)
        except Exception:  # noqa: BLE001 观测失败不影响匹配
            pass
        return result

    def _match_inner(self, intent: str, *, top_k: int = 5,
              enabled_only: bool = True,
              min_score: float = 0.01,
              # 以下为预留扩展点，当前不实现，仅占位（默认 False 保证向后兼容）
              # 【2026-10-02 · §10 D-1】以下六个旋钮的默认值改为 None = "未指定"，
              # 由函数体顶部的 _resolve_* 落到对应的 SKILLS_* 环境变量；未设 env 时
              # 回退值与改动前逐字一致（False/False/False/"none"/True/0）⇒ 行为不变。
              use_vector: Optional[bool] = None,
              use_bm25: Optional[bool] = None,
              use_reranker: Optional[bool] = None,
              retrieval_weights: Optional[Dict[str, float]] = None,
              fusion_mode: Optional[str] = None,
              # 【变易】TF-IDF 倒排索引开关 — 默认启用（SKILLS_USE_INVERTED_INDEX 可覆盖），O(n)→O(k) 加速
              # 关闭时回退全量遍历（守【不易】向后兼容）
              use_inverted_index: Optional[bool] = None,
              # 【变易】候选集上限（0=不限制，SKILLS_CANDIDATE_LIMIT 可覆盖）— 5000+ 技能降级方案
              # >0 时按 token 命中数降序截断，精度换速度（推荐值 200）
              candidate_limit: Optional[int] = None,
              ) -> MatchResult:
        """第一层匹配 — 当前仅 TF-IDF，接口已预留向量/BM25/Reranker 扩展点

        只读取 skill.md 的 front matter（约 100 token/技能），
        不加载 body 或脚本，大幅节省上下文成本。

        Args:
            intent: 用户意图文本（如"帮我解析PDF文件"）
            top_k: 返回前 K 个匹配
            enabled_only: 是否只匹配启用状态的技能
            min_score: 最低匹配分阈值
            use_vector: 启用向量检索（BGE-m3 via sentence-transformers）
            use_bm25: 启用 BM25 辅助检索（rank_bm25，纯 Python 无 native 依赖）
                      匹配专有名词与确定性锚点；fusion_mode="none" 时自动升 "rrf"
                      与 TF-IDF（+向量）融合；rank_bm25 未安装时静默降级
            use_reranker: 启用 Cross-Encoder 精排（BGE-reranker-v2-m3）
                         仅在 use_vector=True 且 fusion_mode="rrf" 时生效
                         失败时降级为无 rerank
            retrieval_weights: 多路融合（RRF）权重 {"tfidf","vector","bm25"}；
                      None 则用 config.yaml skills_mgmt.retrieval.fusion.weights
                      或默认 {tfidf:0.2, vector:0.6, bm25:0.2}；仅 use_bm25=True 时生效
                      （use_bm25=False 走双路无权重 _rrf_fuse，守旧版兼容）
            fusion_mode: 融合模式，可选:
                - "none"（默认）：单路检索（use_vector 决定走 TF-IDF 或向量）
                  注意：use_bm25=True 时自动升级为 "rrf"
                - "rrf": Reciprocal Rank Fusion，融合 TF-IDF + 向量（+ BM25）
                  用 score(d)=Σ w_i/(k+rank_i(d)) 融合排序（k=60 业界标准）
                  use_vector 或 use_bm25 任一启用即可触发；向量路失败时
                  有 BM25 兜底则走 tfidf+bm25，否则降级 TF-IDF 单路
                - "rrf_rerank": RRF + Cross-Encoder 精排
                  RRF 召回 top-N（N=2*top_k）→ Cross-Encoder 精排 → 取 top_k
                  仅在 use_vector=True 且 use_reranker=True 时生效
            use_inverted_index: TF-IDF 倒排索引开关（默认 True）。
                True 时用 token→skill_id 倒排索引筛选候选集，O(n)→O(k) 加速；
                False 时全量遍历（向后兼容，用于对比测试）。
                匹配语义不变：仍用 _match_score 精确计算，仅减少不必要的遍历。

        Returns: MatchResult

        【不易】fusion_mode="none" 且 use_bm25=False 时行为完全等同旧版（向后兼容）
        【变易】use_bm25=True 触发三路加权 RRF 融合（tfidf+vector+bm25）
        【简易】融合/精排算法为独立私有方法，便于单元测试与可观测性
        """
        t0 = time.time()
        tid = _trace_id()

        # 【2026-10-02 · §10 D-1】六个旋钮：显式传参优先，未传则读 SKILLS_* env（未设 env 行为不变）
        use_vector = _resolve_use_vector(use_vector)
        use_bm25 = _resolve_use_bm25(use_bm25)
        use_reranker = _resolve_use_reranker(use_reranker)
        fusion_mode = _resolve_fusion_mode(fusion_mode)
        use_inverted_index = _resolve_use_inverted_index(use_inverted_index)
        candidate_limit = _resolve_candidate_limit(candidate_limit)

        # 扩展点防御：use_vector=True 时走向量检索分支，失败降级 TF-IDF
        # 【变易】use_bm25 已实现：触发 RRF 多路融合（tfidf+bm25 或 tfidf+vector+bm25）
        fallback_used = False

        # ── BM25 自动启用 RRF 融合 ──
        # 【变易】use_bm25=True 且 fusion_mode="none" 时自动升级为 "rrf"
        #         （与 use_reranker 自动升级 rrf→rrf_rerank 同模式，让用户 use_bm25=True 即可生效）
        # BM25 需与 TF-IDF 融合才有意义（单路 BM25 无排名融合价值）
        if use_bm25 and fusion_mode == "none":
            fusion_mode = "rrf"

        # ── RRF + Rerank 融合模式 ──
        # 【变易】使用 use_reranker=True 触发 rrf_rerank 模式
        # 自动将 fusion_mode 升级为 rrf_rerank
        if use_reranker and use_vector and fusion_mode == "rrf":
            fusion_mode = "rrf_rerank"

        # ── RRF 融合模式：TF-IDF + 向量（+ BM25）多路融合 ──
        # 【变易】use_vector 或 use_bm25 任一启用即可触发 RRF（BM25 可独立于 vector 工作）
        # 失败降级到下方 TF-IDF 单路（守【不易】兼容性）
        if (use_vector or use_bm25) and fusion_mode in ("rrf", "rrf_rerank"):
            rrf_result = self._try_rrf_match(
                intent=intent,
                top_k=top_k,
                enabled_only=enabled_only,
                min_score=min_score,
                tid=tid,
                t0=t0,
                use_reranker=(fusion_mode == "rrf_rerank"),
                use_bm25=use_bm25,
                retrieval_weights=retrieval_weights,
                use_inverted_index=use_inverted_index,
                candidate_limit=candidate_limit,
            )
            if rrf_result is not None:
                return rrf_result
            # RRF 融合失败（向量路不可用或两路均空），降级 TF-IDF 单路
            fallback_used = True
            logger.warning(log_dict({'module_name': 'loader', 'action': 'match.rrf_fallback_to_tfidf', 'intent': intent[:100], 'fallback': 'tfidf'}))
            # [埋点] 检索层级降级计数（YunshuV6FallbackFrequent 的数据源）。
            # 【为什么 reason 用这个名字】必须与真实日志 action 一一对应，运维才能
            # 从指标直接跳到日志；规则里写的 extension_not_implemented 对应的是
            # v6.1 时代已被删除的分支（见改造报告），此处不硬凑假 reason。
            emit_metric("yunshu_skill_match_fallback_total", value=1, kind="counter",
                        labels={"reason": "rrf_fallback_to_tfidf", "success": "false"})

        if use_vector and fusion_mode not in ("rrf", "rrf_rerank"):
            # 尝试向量检索，失败则降级 TF-IDF
            vector_results = self._try_vector_match(
                intent=intent,
                top_k=top_k,
                enabled_only=enabled_only,
                min_score=min_score,
                tid=tid,
            )
            if vector_results is not None:
                # 向量检索成功，记录可观测性并返回
                elapsed = (time.time() - t0) * 1000
                total_tokens = sum(m.estimated_tokens for m in vector_results.matches)

                logger.info(log_dict({'module_name': 'loader', 'action': 'match.layer1.vector.ok', 'layer': 1, 'intent': intent[:100], 'total_scanned': vector_results.total_scanned, 'match_count': len(vector_results.matches), 'estimated_tokens': total_tokens, 'retrieval_method': 'vector', 'fallback_used': False, 'retrieved_chunks_count': len(vector_results.matches)}))

                emit_metric("yunshu_skill_match_latency_ms",
                            value=elapsed, kind="histogram",
                            labels={"layer": "1", "method": "vector", "success": "true"})
                emit_metric("yunshu_skill_match_count",
                            value=len(vector_results.matches), kind="gauge",
                            labels={"layer": "1", "method": "vector"})
                # [变易] prometheus_client 原生指标（供 HPA histogram_quantile / rate()）
                _record_skill_match_prometheus("1", "vector", True, elapsed)

                from .observability import report_retrieval_observability
                report_retrieval_observability(
                    vector_results.retrieved_chunks, trace_id=tid,
                )
                return vector_results
            # 向量检索失败，降级 TF-IDF
            fallback_used = True
            logger.warning(log_dict({'module_name': 'loader', 'action': 'match.vector_fallback_to_tfidf', 'intent': intent[:100], 'fallback': 'tfidf'}))
            # [埋点] 向量腿不可用导致降级（与日志同点，reason 对齐 action）
            emit_metric("yunshu_skill_match_fallback_total", value=1, kind="counter",
                        labels={"reason": "vector_fallback_to_tfidf", "success": "false"})

        # 【变易】use_bm25 已在 RRF 分支实现（自动升 rrf），此处不再警告
        # use_reranker 未生效场景：需 use_vector=True 才能精排，请求未满足时记录 warning
        if use_reranker and not use_vector:
            logger.warning(log_dict({'module_name': 'loader', 'action': 'match.reranker_not_applied', 'intent': intent[:100], 'use_reranker': use_reranker, 'reason': 'reranker requires use_vector=True', 'fallback': 'tfidf'}))
            fallback_used = True
            # [埋点] 精排未生效（调用方误传 use_reranker=True 但 use_vector=False）
            emit_metric("yunshu_skill_match_fallback_total", value=1, kind="counter",
                        labels={"reason": "reranker_requires_vector", "success": "false"})

        # 加载元数据索引（第一层，只读 front matter）
        index = self.fs.load_metadata_index()
        query_tokens = _tokenize(intent)

        # 【变易】TF-IDF 扫描 — 倒排索引加速（O(n)→O(k)），匹配语义不变
        candidates = self._tfidf_scan(
            index=index,
            query_tokens=query_tokens,
            enabled_only=enabled_only,
            min_score=min_score,
            use_inverted_index=use_inverted_index,
            candidate_limit=candidate_limit,
        )

        # 按匹配分降序排列
        candidates.sort(key=lambda m: m.score, reverse=True)
        top = candidates[:top_k]

        elapsed = (time.time() - t0) * 1000
        total_tokens = sum(m.estimated_tokens for m in top)

        logger.info(log_dict({'module_name': 'loader', 'action': 'match.layer1.ok', 'layer': 1, 'intent': intent[:100], 'total_scanned': len(index), 'match_count': len(top), 'estimated_tokens': total_tokens, 'retrieval_method': 'tfidf', 'fallback_used': fallback_used, 'retrieved_chunks_count': len(top)}))

        emit_metric("yunshu_skill_match_latency_ms",
                    value=elapsed, kind="histogram",
                    labels={"layer": "1", "success": "true"})
        emit_metric("yunshu_skill_match_count",
                    value=len(top), kind="gauge",
                    labels={"layer": "1"})
        # [变易] prometheus_client 原生指标（供 HPA histogram_quantile / rate()）
        _record_skill_match_prometheus("1", "tfidf", True, elapsed)

        result = MatchResult(
            matches=top,
            total_scanned=len(index),
            elapsed_ms=elapsed,
            estimated_total_tokens=total_tokens,
            retrieval_method="tfidf",
            fallback_used=fallback_used,
        )

        # [变易] 可观测性：将 retrieved_chunks 持久化到 trace span
        # 失败不影响主流程（report_retrieval_observability 内部已 try/except）
        from .observability import report_retrieval_observability
        report_retrieval_observability(
            result.retrieved_chunks, trace_id=tid,
        )

        # [Observability] INFO 级别：retrieved_chunks 详情，正式环境可观测
        logger.info(
            "[Observability] loader.match retrieved_chunks | trace_id=%s | "
            "count=%d | chunks=%s",
            tid, len(result.retrieved_chunks), result.retrieved_chunks,
        )

        return result

    # ──────────────────────────────────────────────
    #  向量检索扩展（use_vector=True 时调用）
    # ──────────────────────────────────────────────

    def _get_vector_adapter(self):
        """延迟创建向量适配器（首次 use_vector=True 时实例化）

        【变易】避免 SkillLoader.__init__ 拉起 chromadb/torch；
                测试可通过构造函数注入 mock 适配器
        【变易】创建后注册 upsert 到 file_store 写入钩子，
                skill.md 变更时自动增量更新向量索引
        """
        if self._vector_adapter is None:
            try:
                from .vector_adapter import SkillVectorAdapter
                adapter = SkillVectorAdapter(file_store=self.fs)
                self._vector_adapter = adapter
                # [变易] 注册写入钩子 — skill.md create/update/delete 后触发 adapter.upsert
                # 增量同步向量索引，避免索引与 skill.md 不同步
                # 包装为 lambda 忽略 action 参数（upsert 只需 skill_id，delete 也走 _remove）
                try:
                    self.fs.register_write_hook(
                        lambda sid, action: adapter.upsert(sid)
                    )
                    logger.info(log_dict({'module_name': 'loader', 'action': 'vector_adapter_hook_registered', 'hook': 'upsert'}))
                except Exception as hook_e:  # noqa: BLE001
                    # 钩子注册失败不影响向量检索主流程，仅丧失增量同步能力
                    logger.warning(log_dict({'module_name': 'loader', 'action': 'vector_adapter_hook_register_failed', 'error': str(hook_e)[:200]}))
            except Exception as e:  # noqa: BLE001
                logger.warning(log_dict({'module_name': 'loader', 'action': 'vector_adapter_init_failed', 'error': str(e)}))
                self._vector_adapter = None
        return self._vector_adapter

    def warm_vector_leg(self, *, force: bool = False) -> Dict[str, Any]:
        """预热**向量腿**（启动期一次性），返回结构化状态；**永不抛异常**。

        【P0-1 补 · 2026-09-29】为什么需要它：本类两处 fast-exit（`_try_vector_match` 与
        `_try_rrf_match`）在 `_st_backend` 与 `_native_chroma` **都为 None** 时**静默跳过**向量腿
        —— 而"新建的 `SkillVectorAdapter`"天然就是这个状态（后端要等到 `ensure_indexed()` 才初始化）。
        生产装配（`SkillsMgmtService.__init__` → `SkillLoader(file_store)`）**从不**主动初始化它
        ⇒ 进程冷启动后向量腿长期不在线、检索实际跑在 tfidf+bm25 降级态。
        实测（MINSCORE1 §3.2）：向量腿**在线**时同一条 query 中文召回 8/8、S10-03 锚绿；
        降级态才是 P0-1 那个 4/8 ⇒ 这是它的**土壤**，故本轮补上一个**显式**预热入口。

        【成本】BGE-m3 加载实测 87.7s（首次更久）⇒ 调用方必须放在**后台线程**里，不要卡启动。

        Returns:
            ``{"available": bool, "backend": str, "indexed": int, "degraded": bool,
               "reason": str, "elapsed_ms": float}``
            `available` 用的是与腿**完全同一个判据**（后端非 None），不是"我调过 init 了"。
        """
        t0 = time.time()
        out: Dict[str, Any] = {"available": False, "backend": "", "indexed": 0,
                               "degraded": False, "reason": "", "elapsed_ms": 0.0}
        try:
            adapter = self._get_vector_adapter()
            if adapter is None:
                out["reason"] = "adapter_unavailable"
                return out
            try:
                out["indexed"] = int(adapter.ensure_indexed(force=force) or 0)
            except Exception as e:  # noqa: BLE001 预热失败不改语义，只如实记录
                out["reason"] = "ensure_indexed_failed:%s" % type(e).__name__
            has_st = getattr(adapter, "_st_backend", None) is not None
            has_native = getattr(adapter, "_native_chroma", None) is not None
            out["available"] = bool(has_st or has_native)
            out["backend"] = ("sentence_transformers" if has_st
                              else ("native_chroma" if has_native else ""))
            out["degraded"] = bool(getattr(adapter, "_active_backend_degraded", False))
            if not out["available"] and not out["reason"]:
                out["reason"] = "no_backend"
            elif out["available"] and not out["reason"] and out["degraded"]:
                out["reason"] = str(getattr(adapter, "_active_degrade_reason", "") or "degraded_backend")
        except Exception as e:  # noqa: BLE001 任何意外都只记录
            out["reason"] = "warm_exception:%s" % type(e).__name__
        finally:
            out["elapsed_ms"] = round((time.time() - t0) * 1000, 1)
        return out

    def _try_vector_match(
        self,
        *,
        intent: str,
        top_k: int,
        enabled_only: bool,
        min_score: float,
        tid: str,
    ) -> Optional[MatchResult]:
        """尝试向量检索，失败返回 None（由调用方降级 TF-IDF）

        【不易】返回 None 而非抛异常，保证 match() 主流程不被向量失败拖垮
        【简易】只做查询 → SkillMatch 转换，索引构建由适配器内部延迟完成
        """
        adapter = self._get_vector_adapter()
        if adapter is None:
            logger.info(log_dict({'module_name': 'loader', 'action': 'vector.adapter_unavailable', 'intent': intent[:100], 'reason': '_get_vector_adapter returned None'}))
            return None

        logger.info(log_dict({'module_name': 'loader', 'action': 'vector.adapter_ready', 'intent': intent[:100], 'adapter_type': type(adapter).__name__}))

        # 【不易】BM25 fallback 模式不是真正的向量语义检索
        # 在 SKILLS_OFFLINE=1 的 CI 环境中，sentence_transformers/chromadb 被禁用，
        # VectorStore 会降级到 BM25 倒排索引模式。这不是用户请求 use_vector=True 时
        # 期望的向量语义检索，应返回 None 让调用方降级到 TF-IDF
        # （保持 fallback_used=True 的语义正确性，测试 test_match_fallback_flag_when_vector_requested 守卫此契约）
        if getattr(adapter, '_st_backend', None) is None and \
           getattr(adapter, '_native_chroma', None) is None:
            logger.info(log_dict({'module_name': 'loader', 'action': 'vector.skipped_bm25_fallback', 'reason': 'BM25 fallback is not real vector search'}))
            return None

        try:
            results = adapter.search(
                intent, top_k=top_k, enabled_only=enabled_only,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(log_dict({'module_name': 'loader', 'action': 'vector_search.exception', 'intent': intent[:100], 'error': str(e)}))
            return None

        logger.info(log_dict({'module_name': 'loader', 'action': 'vector_search.results', 'intent': intent[:100], 'result_count': len(results), 'top1_skill_id': results[0]['skill_id'] if results else None, 'top1_score': round(results[0]['score'], 4) if results else None}))

        if not results:
            return None

        # 加载元数据索引（用于补全 SkillMatch 字段，避免向量结果中 metadata 不全）
        index = self.fs.load_metadata_index()

        matches: List[SkillMatch] = []
        for r in results:
            skill_id = r["skill_id"]
            score = r["score"]
            if score < min_score:
                continue
            meta = index.get(skill_id, {})
            meta_str = json.dumps(meta, ensure_ascii=False)
            est_tokens = estimate_tokens(meta_str)
            matches.append(SkillMatch(
                skill_id=skill_id,
                name=meta.get("name", skill_id),
                description=meta.get("description", ""),
                score=score,
                estimated_tokens=est_tokens,
                category=meta.get("category", ""),
                tags=meta.get("tags", []),
                version=meta.get("version", ""),
                enabled=meta.get("enabled", True),
                is_sensitive=bool(meta.get("is_sensitive", False)),
                isolation_strategy=meta.get("isolation_strategy", "separate_turn"),
            ))

        if not matches:
            logger.info(log_dict({'module_name': 'loader', 'action': 'vector_search.all_filtered_by_min_score', 'min_score': min_score, 'raw_result_count': len(results)}))
            return None

        # ── 【GATE-1】单路质量闸：本路径上向量腿是**唯一**的腿 ──
        # 与 _try_rrf_match 的「单路兜底阈值检查」**同一个常量、同一比较口径、
        # 同一种处置**（低于阈值 ⇒ return None ⇒ 调用方降级 TF-IDF）。
        # 为什么必须有这条闸（RET-1R 残留 R2-1，本卡复现的原话）：
        #   RET-1R 把负样本启发式的**作用域**收敛到"字面匹配兜底后端"之后，
        #   垃圾 query（best pizza recipe / asdfghjkl / def print_hello_world function）
        #   第一次真正走进语义腿，而这条路径上**没有任何质量闸** ⇒
        #   负样本 22/23 被召回（改前 19/23）。这是**既有缺陷被放大**，不是 RET-1R 引入。
        # 为什么可以只看 matches[0]：adapter.search 已按相似度降序返回，
        #   下方的 min_score 过滤是保序过滤 ⇒ matches[0] 就是这条腿的 top1
        #   （与 _try_rrf_match 里取 vector_matches[0].score 同一取数口径）。
        if matches[0].score < self._SINGLE_PATH_MIN_TOP1:
            logger.info(log_dict({'module_name': 'loader', 'action': 'vector.single_path_low_score_rejected', 'intent': intent[:100], 'vector_top1_score': round(matches[0].score, 4), 'threshold': self._SINGLE_PATH_MIN_TOP1, 'reason': 'single vector path top1 below single-path threshold'}))
            return None

        total_tokens = sum(m.estimated_tokens for m in matches)
        logger.info(log_dict({'module_name': 'loader', 'action': 'vector_match.done', 'intent': intent[:100], 'matches_count': len(matches), 'top1_skill_id': matches[0].skill_id if matches else None, 'top1_score': round(matches[0].score, 4) if matches else None, 'retrieval_method': 'vector'}))
        return MatchResult(
            matches=matches,
            total_scanned=len(index),
            elapsed_ms=0.0,  # 外层会重新计算并覆盖
            estimated_total_tokens=total_tokens,
            retrieval_method="vector",
            fallback_used=False,
        )

    # ──────────────────────────────────────────────
    #  BM25 检索扩展（use_bm25=True 时调用）
    # ──────────────────────────────────────────────

    def _get_bm25_searcher(self):
        """延迟创建 BM25 检索器（首次 use_bm25=True 时实例化）

        【变易】避免 SkillLoader.__init__ 拉起 rank_bm25；
                测试可通过构造函数注入 mock searcher（setattr _bm25_searcher_instance）
        【简易】rank_bm25 未安装时返回 None，调用方静默降级
        """
        if not hasattr(self, "_bm25_searcher_instance"):
            try:
                from .bm25_searcher import BM25SkillSearcher
                searcher = BM25SkillSearcher()
                # 立即用当前元数据索引构建（懒加载语义：首次启用即建索引）
                index = self.fs.load_metadata_index()
                # load_metadata_index 返回 {skill_id: meta_dict}，补 id 字段后传入
                skills_for_index = []
                for skill_id, meta in index.items():
                    meta_with_id = dict(meta)
                    meta_with_id.setdefault("id", skill_id)
                    skills_for_index.append(meta_with_id)
                searcher.build_index(skills_for_index)
                self._bm25_searcher_instance = searcher
                logger.info(log_dict({'module_name': 'loader', 'action': 'bm25_searcher.init', 'indexed_count': len(index), 'available': searcher.is_available()}))
            except Exception as e:  # noqa: BLE001
                logger.warning(log_dict({'module_name': 'loader', 'action': 'bm25_searcher_init_failed', 'error': str(e)[:200]}))
                self._bm25_searcher_instance = None
        return self._bm25_searcher_instance

    def _try_bm25_match(
        self,
        *,
        intent: str,
        top_k: int,
        enabled_only: bool,
        tid: str,
    ) -> List[SkillMatch]:
        """BM25 检索，失败/不可用时返回空列表（由调用方决定是否降级）

        【不易】返回空列表而非 None，与 TF-IDF/向量路的"失败降级"语义对齐
                —— 三路融合时某路失败不阻塞，用其余两路结果
        【简易】BM25Match → SkillMatch 转换，复用元数据补全字段
        """
        searcher = self._get_bm25_searcher()
        if searcher is None or not searcher.is_available():
            logger.info(log_dict({'module_name': 'loader', 'action': 'bm25.adapter_unavailable', 'intent': intent[:100]}))
            return []

        try:
            results = searcher.search(intent, top_k=top_k)
        except Exception as e:  # noqa: BLE001
            logger.warning(log_dict({'module_name': 'loader', 'action': 'bm25_search.exception', 'intent': intent[:100], 'error': str(e)[:200]}))
            return []

        if not results:
            return []

        # 加载元数据索引补全 SkillMatch 字段（与 _try_vector_match 同模式）
        index = self.fs.load_metadata_index()
        matches: List[SkillMatch] = []
        for r in results:
            skill_id = r.skill_id
            meta = index.get(skill_id, {})
            meta_str = json.dumps(meta, ensure_ascii=False)
            est_tokens = estimate_tokens(meta_str)
            matches.append(SkillMatch(
                skill_id=skill_id,
                name=meta.get("name", skill_id),
                description=meta.get("description", ""),
                score=r.score,
                estimated_tokens=est_tokens,
                category=meta.get("category", ""),
                tags=meta.get("tags", []),
                version=meta.get("version", ""),
                enabled=meta.get("enabled", True),
                score_breakdown={"bm25_raw": round(r.score, 4)},
                is_sensitive=bool(meta.get("is_sensitive", False)),
                isolation_strategy=meta.get("isolation_strategy", "separate_turn"),
            ))

        logger.info(log_dict({'module_name': 'loader', 'action': 'bm25_match.done', 'intent': intent[:100], 'matches_count': len(matches), 'top1_skill_id': matches[0].skill_id if matches else None, 'top1_score': round(matches[0].score, 4) if matches else None}))
        return matches

    # ──────────────────────────────────────────────
    #  RRF 融合检索（use_vector=True 且 fusion_mode="rrf" 时调用）
    # ──────────────────────────────────────────────

    # RRF 公式中 k 值的业界标准（Cormack et al. 2009）：60
    # k 越大，对低位排名的容错越强；k 越小，越偏向头部排名
    _RRF_K = 60

    # 【不易】负样本质量门禁阈值：**有界相似度**低于此值判定为负样本误召回
    # 根因：RRF 只看排名，归一化分数（top1 恒为 1.0）无法反映绝对匹配质量。
    #       负样本两路都低分召回时（如 TF-IDF 0.14 + 向量 0.14），RRF 归一化后 score=0.5
    #       误判为高质量，需用原始分数兜底拦截。
    # 数据支撑（FakeModel + 100 技能数据集）:
    #   - 负样本「帮我订一张机票」TF-IDF 0.1429 + 向量 0.1429 → max=0.1429 < 0.3，拦截 ✓
    #   - 正样本「解析PDF文件」TF-IDF 0.7143 → max=0.7143 > 0.3，保留 ✓
    #   - 正样本「检查代码bug」TF-IDF/向量均 >0.5 → 保留 ✓
    # 阈值 0.3 在负样本(0.14)与正样本(0.5+)之间留有安全边际
    # 【不易·TASK-S10-03】阈值语义 = 「有界相似度阈值」，因此**只有**
    #   _BOUNDED_QUALITY_KEYS 里的键可以参与比较（见 _bounded_quality_score）：
    #   修复前把无界 BM25 原始分一起 max() ⇒ 噪声级候选（tfidf=0.1 + bm25=3.5184）过闸。
    _RRF_QUALITY_MIN = 0.3

    # 【P0-1 · 2026-09-28】**腿级候选地板** —— 与调用方的验收阈值**解耦**
    #
    # 【问题（实测钉死，见 docs/audit_skill_governance/MINSCORE1.md）】
    #   `min_score` 是**调用方的验收阈值**（语义：「低于此值视为未命中」），却一直被当作
    #   **两条腿的候选过滤器**用（本文件 :1616 / :1646）。后果有两层，都是实测的：
    #     ① 判据比较的量 `tfidf_score` = `_match_score` = **H/N_q**（query token 命中率）
    #        —— 与文档长度无关、与 query 长度**严格反比**，**不是相似度**；
    #        `0.3` ≡ 「命中 token 数 H ≥ 0.3·N_q」⇒ 中文 bigram 下**长 query 必然被拒**
    #        （实测：真库 8 条中文 query 只有 4 条召回，miss 的 zh06 命中 4 个 token、
    #          cov=0.2353，纯粹**因为 query 长**而被 0.3 挡掉；同语义英文 8/8）。
    #     ② 更隐蔽的一层：BM25 补偿判据要求 `bounded_score is not None`（见 :1855 的 ②）
    #        —— 腿被清空 ⇒ 该判据**永久失效** ⇒ 明明 BM25 rank1 就是正解、裕度 8.09，
    #        整单照样 reject。
    #   ⇒ 腿级过滤必须用**召回导向的地板**，把「收候选」与「定验收」分开。
    #
    # 【取值 0.01 的依据（不是随手调小）】
    #   ① 有标定先例：GATE-1 的 F1/C2 与 MINSCORE1 §4.1 实测 `0.01` 下腿能给出全部候选
    #      且**判据本身不放松**（闸门阈值仍是 _RRF_QUALITY_MIN=0.3，标定数据见上）；
    #   ② 量纲上它只是"非零命中"的门槛：H/N_q ≥ 0.01 ⟺ 至少有一个 query token 命中
    #      （N_q ≤ 100 时的中文/英文现实长度都满足）—— 它不承担任何质量判断；
    #   ③ 放行更多候选**不等于**放行更多结果：下游闸门（本类 `_RRF_QUALITY_MIN` + 裕度 +
    #      域内证据）才是决定"整单收不收"的地方 —— 实测负样本非空由 5/31 **降到 3/31**。
    _RRF_LEG_MIN_SCORE = 0.01

    # 【P0-1 · 2026-09-28】BM25 补偿判据的**域内证据**门槛：命中 token 在语料里的邻域规模下限。
    #
    # 【为什么需要它（这是本判据唯一的"新证据"，也是重设计的核心）】
    #   S10-03 那条噪声 query「2 加 3 等于多少？只回答数字」在**其余每一个坐标上都不劣于**
    #   真阳性 zh01「写测试时要避免哪些反模式」（实测：cov 0.1000 vs 0.0909、H 1 vs 1、
    #   bm25_t1 4.6614 vs 2.5441、裕度 1.5433 vs 1.3359、IDF 加权覆盖 0.0869 vs 0.0594、
    #   N_q 10 vs 11）⇒ **任何对这组特征单调的判据要么同时收下、要么同时拒绝**
    #   （MINSCORE1 §4.3 的 Pareto 支配；这也是那张卡"不修"的第 3 条硬理由）。
    #
    #   唯一能把两者分开的坐标是**命中 token 在语料里的邻域规模**（reach）：
    #     · zh01 的命中 token「测试」在 28 条技能里覆盖 **4** 条（测试相关技能成簇）；
    #     · 噪声的命中 token「回答」只覆盖 **1** 条（self_reflection），是**孤立碰撞**。
    #   ⇒ 语义上它判的是"**查询词汇到底在不在语料域内**"：域外查询（算术、闲聊）
    #     最多与语料发生一次孤立碰撞；真查询的主题词会在**相关技能之间反复出现**。
    #   这不是为一条样本调的阈值，而是"非孤立"这个**最小结构条件**（reach ≥ 2 或命中 ≥ 2）。
    #   【为什么不只用 reach】reach 是**语料规模相关**的：小语料里真 query 的主题词可能
    #   只落在 1 条技能上（实测合成夹具的反例）⇒ 与"命中 ≥ 2 处"取或，两者都表示
    #   "证据不是单点偶然"。
    # 【实测覆盖（16 正 + 31 负 + 噪声，见报告 §P0-1）】
    #   16 条正样本 top1 的 reach = 4/19/4/4/22/9/4/5/2/9/2/2/4/3/12/14 —— **全部 ≥ 2**；
    #   而阈值解耦后**新增的两条假阳**（噪声、`memory 概念解释`）reach 都 = 1，被本条件拦下；
    #   负样本非空 7/31 → **3/31**（基线 5/31）。
    # 【只作用于补偿判据，不作用于主判据】有界相似度 ≥ 阈值那条**完全不看它**
    #   （短而准的 query 不受影响）；本条件只加在"用 BM25 证据补偿弱有界相似度"这条路上。
    _RRF_EVIDENCE_MIN_NEIGHBORHOOD = 2

    # 【RET-1R · R-1】质量闸的**第二条判据**：BM25 腿的"判决裕度"下限（无量纲比值）。
    #
    # 现象（RET-1R 复现，见 docs/audit_skill_governance/RET1.md §2）：
    #   `match(..., use_bm25=True)` 中文命中 **4/8**，而**只用 TF-IDF 是 8/8**
    #   —— 打开 BM25 这条腿反而更差。根因：闸只拿"有界相似度"（tfidf_score =
    #   `_match_score` 的 query-token 命中率）与 0.3 比；BM25 把正解顶到 bm25_rank=1
    #   （rrf_normalized 0.9866）也**不参与**判定 ⇒ 整单 reject、返回 []。
    #
    # 为什么不是"把 _RRF_QUALITY_MIN 调小"：那是把假阴换成假阳 —— 同一批负样本的
    #   有界相似度（0.4/0.5）比被误拒的正样本（0.09~0.29）**还高**，调小阈值会先
    #   放走负样本。改判据的方向必须是"换一个**与有界相似度并列**的独立证据"。
    #
    # 为什么是"裕度"（top1/top2 比值）：BM25 原始分**无上界**（同库实测 1.2~21.0），
    #   与有界阈值比大小就是 TASK-S10-03 记录过的量纲混用；但 top1 与 top2 是**同量纲
    #   两数之比** ⇒ 无量纲、与语料规模无关，衡量"这条腿的判决有多果断"。
    #
    # 标定（RET-1R 实测：28 条技能语料、8 中文 + 8 英文正样本、18 条负样本）：
    #   · 被闸误拒的 4 条中文正样本裕度 = 1.336 / 3.247 / 2.426 / 8.088
    #   · 被闸正确拒绝的 3 条负样本裕度 = 1.028 / 1.030 / 1.028（"腿是平的"）
    #   · 裕度 ∈ [1.05, 1.30] ⇒ 中文 4/8→**8/8**、英文 8/8、负样本非空**不变**（4/18）
    #     1.2 取该安全带中点（几何中值 ≈ 1.17）
    #   · 裕度 ≥ 1.4 ⇒ 中文只到 7/8；≥ 2.5 ⇒ 6/8（等价于把新判据收紧回原样）
    # 语料/分词变化后该常量需重新标定（残留风险见 RET1.md §6）。
    _RRF_QUALITY_BM25_DECISION_RATIO = 1.2

    # 【GATE-1】「单路兜底阈值」= **向量腿是唯一证据**时的有界相似度下限（余弦，[0,1]）。
    #
    # 这一条闸**本来就是既有的**（原先只在 _try_rrf_match 里、且是就地定义的局部变量
    # SINGLE_PATH_MIN_TOP1 = 0.45）。GATE-1 只做了两件事：
    #   ① 把它**上提为类常量**（就地变量 ⇒ 唯一真相源）；
    #   ② 让**单向量路** _try_vector_match（fusion_mode="none" + use_vector=True）
    #      用**同一个常量、同一比较口径、同一种处置**（低于阈值 ⇒ return None，
    #      由调用方降级 TF-IDF）。
    # 除这两点外，阈值语义、触发条件、数值**一字未改**（口径一致，不另发明一套）。
    #
    # 【触发条件为什么在两条路径上等价】
    #   _try_rrf_match: not tfidf_matches and vector_matches and not bm25_matches
    #   ——「TF-IDF 路没有候选、只有向量路有」。而 fusion_mode="none" + use_vector=True
    #   的单向量路**根本不跑 TF-IDF 腿与 BM25 腿**（use_bm25=True 会在 match() 里
    #   把 fusion_mode 自动升为 "rrf"，故二者不可能共存）⇒ 结构上恒满足该条件。
    #
    # 数据支撑（BGE-m3；原注释给出的真机 case，GATE-1 未改）:
    #   - case_038 "今天天气真好" 向量 top1 = 0.3612 → 误召回，应拒绝
    #   - case_042 "帮我订一张机票" 向量 top1 = 0.4414 → 误召回，应拒绝
    #   - case_043 "请帮我反思" 向量 top1 = 0.6030 → 真匹配，应保留
    #   - case_007 "帮我梳理历史记忆并压缩" 向量 top1 = 0.6346 → 真匹配，应保留
    #   - case_006 "请总结一下之前的对话历史" 向量 top1 = 0.5102 → 真匹配，应保留
    # GATE-1 在单向量路上的实测（真库 28 条技能，见 docs/audit_skill_governance/GATE1.md）:
    #   - 23 条负样本 query 的向量 top1 ∈ [0.3186, 0.5042]（最大 = "跑步前要做什么热身"）
    #   - 16 条正样本 query 的向量 top1 ∈ [0.5195, 0.6876]（最小 = "optimistic update ..."）
    #   ⇒ 0.45 落在负样本簇内、正样本簇之下 ⇒ 中英召回 8/8 + 8/8 **不变**（四格数据见报告）。
    #   ⚠️ 0.45 **不能**把负样本全部挡住：5/23 仍高于该阈值（残留，见报告 §⑥）。
    #   ⚠️ 这是**既有常量**，本卡没有为了好看而调它 —— 更贴合的 0.51 需要重新标定，
    #      属于"另发明一套"，GATE-1 明确不做（见报告 §A 的方案论证）。
    _SINGLE_PATH_MIN_TOP1 = 0.45

    @staticmethod
    def _bounded_quality_score(breakdown: Optional[Dict[str, Any]]) -> Optional[float]:
        """从 ``score_breakdown`` 取「有界到 [0,1] 的相关度」，取不到返回 ``None``。

        【不易】为什么必须只认有界键（TASK-S10-03 现象B 根因，真机实测）::

            query = "2 加 3 等于多少？只回答数字"
              self_reflection  rrf_normalized=0.9954
                tfidf_score=0.1（有界余弦）  vector_score=None  bm25_score=3.5184（无界）

            修复前的质量门把各路 ``*_score`` 一股脑 max() 再与有界阈值
            ``_RRF_QUALITY_MIN=0.3`` 比大小 ⇒ **量纲混用**：无界 BM25 分（3.5184）
            恒赢，tfidf=0.1 的噪声级候选照样过闸（见
            docs/zh/CloudPivot_v7.2重构计划/TASK-S9-01_验收报告.md §3.2）。

        返回值语义：
            - 有界路**声明且命中** → ``max(有界相似度)``；
            - 有界路**声明但全部未命中**（只有 BM25 命中）→ ``None``
              （与编排层 ``_bounded_relevance`` 同口径：不可信，不构成相似度证据）；
            - **未声明**任何有界路（自定义 loader / mock breakdown）→ ``None``
              （调用方据此保持既有行为，向后兼容）。
        """
        if not isinstance(breakdown, dict):
            return None
        bounded: List[float] = []
        for key in _BOUNDED_QUALITY_KEYS:
            value = breakdown.get(key)
            if isinstance(value, bool):
                # bool 是 int 子类：True 会被当成 1.0 放行一切，必须排除
                continue
            if isinstance(value, (int, float)):
                bounded.append(float(value))
        return max(bounded) if bounded else None


    def _bounded_keys_passing(self, breakdown: Optional[Dict[str, Any]]) -> List[str]:
        """有界证据**按来源分档**后达标的键（P0-1 补 · 2026-09-29）

        Why 要分档（实测，不是口味）：
          · `vector_score` 是**真相似度**，它的下限由 GATE-1 标定为 `_SINGLE_PATH_MIN_TOP1=0.45`
            （实测把单向量路的负样本非空从 22/23 压到 12/23）—— 那是这条腿**自己的**标定值；
          · `tfidf_score` = `_match_score` = H/N_q，本仓已用多条用例证明它**不是相似度**
            （与文档长度无关、与 query 长度严格反比），沿用 `_RRF_QUALITY_MIN=0.3` 这条
            **有标定**的线（FakeModel + 100 技能：负 0.1429 / 正 0.7143）。
        把同一个 0.3 用在两者上，就是又一次量纲混用。实测后果：向量腿在线时，S10-03 噪声
        query 的 `vector_score=0.3528 ≥ 0.3` ⇒ 过闸、锚红（且**不是**腿级地板造成的：
        按 0.3 过滤也留得住 —— 实测该 query 的向量候选 0.3547~0.3718 全部 ≥0.3）。
        分档后：噪声（0.3528 < 0.45，tfidf 0.1 < 0.3）主判据不过 ⇒ 落到补偿通道，而它在
        「证据非单点偶然」上也不成立 ⇒ 拒绝；而 16 条正样本的 `vector_score` 实测 0.52~0.69
        **全部 ≥0.45** ⇒ 一条不误伤。
        """
        if not isinstance(breakdown, dict):
            return []
        per_key_min = {
            "vector_score": max(self._RRF_QUALITY_MIN, self._SINGLE_PATH_MIN_TOP1),
            "tfidf_score": self._RRF_QUALITY_MIN,
            "rerank_score": self._RRF_QUALITY_MIN,
        }
        passing: List[str] = []
        for key, threshold in per_key_min.items():
            value = breakdown.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue   # bool 是 int 子类，True 会当 1.0 放行一切，必须排除
            if float(value) >= threshold:
                passing.append(key)
        return passing

    def _evidence_neighborhood(self, index: Dict[str, Dict[str, Any]],
                               query_tokens: List[str],
                               top1: "SkillMatch") -> Tuple[int, List[str]]:
        """命中 token 在语料里的**邻域规模**（P0-1 · 2026-09-28）

        reach = |∪ 倒排索引[t]|，t 取「既在 query 里、又出现在 top1 的索引文本里」的 token。
        「查询词汇在语料域内」的可计算代理：域外查询最多与语料发生**一次孤立碰撞**
        （reach = 1），而真查询的主题词会在相关技能之间反复出现（reach ≥ 2）。

        【为什么用倒排索引而不是重扫】`_get_inverted_index` 本来就要为 tfidf 腿构建并缓存
        （token → set[skill_id]），这里直接复用 ⇒ 零额外 I/O；且**与腿的失败/命中口径同源**
        （同一 `_tokenize` / `_meta_to_meta_text`），不会出现"打分用一个口径、判据用另一个"。

        Returns:
            (reach, matched_tokens)；无法计算（索引缺该技能 / 无命中）时返回 (0, [])。
        """
        try:
            meta = index.get(top1.skill_id) or {}
            doc_tokens = set(_tokenize(_meta_to_meta_text(meta)))
        except Exception:  # noqa: BLE001 结构异常 ⇒ 视作"无域内证据"，不抛给主链路
            return 0, []
        matched = [t for t in query_tokens if t in doc_tokens]
        if not matched:
            return 0, []
        inv = self._get_inverted_index(index)
        neighborhood: set = set()
        for token in matched:
            neighborhood |= inv.get(token, set())
        return len(neighborhood), matched

    @staticmethod
    def _bm25_decision_ratio(matches: Optional[List["SkillMatch"]]) -> Optional[float]:
        """BM25 腿 top1/top2 的**无量纲比值**（"判决裕度"）；候选 < 2 条时返回 None。

        【RET-1R · R-1】这是让"BM25 的证据"进入质量闸的**唯一**入口，
        与 `_bounded_quality_score`（有界相似度）并列，而不是替换它：

            · 有界相似度：`max(tfidf_score, vector_score, rerank_score) >= 0.3`
              —— 原判据，**本次未改**（阈值、键集合、取值口径全部逐字不变）；
            · BM25 判决裕度：top1 是 BM25 腿 rank1 **且** top1/top2 >= 1.2
              —— 新增判据，常量与标定数据见 `_RRF_QUALITY_BM25_DECISION_RATIO`。

        为什么不直接用 `bm25_score`：BM25Okapi 原始分**无上界**（同库实测 1.2~21.0），
        与有界阈值 0.3 比大小 = 量纲混用（无界分恒赢 ⇒ 噪声级候选过闸，TASK-S10-03）。
        比值是同量纲两数之比 ⇒ 无量纲，可与"相似度阈值"并列而不混量纲。

        Returns:
            float >= 1.0，或 None（该路候选不足 2 条 / 分数非正 ⇒ 不构成证据）
        """
        if not matches or len(matches) < 2:
            return None
        try:
            top1_score = float(matches[0].score)
            top2_score = float(matches[1].score)
        except (TypeError, ValueError):
            return None
        if top2_score <= 0:
            return None
        return top1_score / top2_score

    def _rrf_fuse(
        self,
        tfidf_matches: List[SkillMatch],
        vector_matches: List[SkillMatch],
        *,
        k: int = _RRF_K,
    ) -> List[SkillMatch]:
        """Reciprocal Rank Fusion — 融合两路检索结果

        RRF 公式: score(d) = Σ 1/(k + rank_i(d))，rank 从 1 开始

        特性:
            - 不依赖原始分数量纲（TF-IDF 与 cosine 相似度量级不同），仅看排名
            - 两路都命中的技能分数累加，自然获得提升
            - 单路命中的技能保留单次贡献，作为补充召回

        Args:
            tfidf_matches: TF-IDF 路检索结果（按 score 降序）
            vector_matches: 向量路检索结果（按 similarity 降序）
            k: RRF 平滑参数，默认 60

        Returns:
            融合后的 SkillMatch 列表（按 RRF 分数降序），
            每个 SkillMatch 的 score 字段为 RRF 归一化分数（0~1），
            score_breakdown 透出 {"tfidf": rank, "vector": rank, "rrf": score}
        """
        # skill_id -> (融合分, 原始 SkillMatch, 各路排名)
        fused: Dict[str, Dict[str, Any]] = {}

        # 【可观测性】_rrf_fuse 入口日志：记录两路候选数与 k 值
        # 排查排序异常时, 配合 _try_rrf_match 的 rrf.paths_before_fuse 日志定位输入
        logger.debug(log_dict({'module_name': 'loader', 'action': '_rrf_fuse.input', 'tfidf_count': len(tfidf_matches), 'vector_count': len(vector_matches), 'k': k}))

        # TF-IDF 路贡献
        # 【变易】记录原始分数 tfidf_score，供融合后负样本质量门禁使用
        #         RRF 只看排名，归一化分数无法反映绝对匹配质量，需原始分数兜底
        for rank, m in enumerate(tfidf_matches, start=1):
            contrib = 1.0 / (k + rank)
            if m.skill_id not in fused:
                fused[m.skill_id] = {
                    "match": m,
                    "rrf_score": 0.0,
                    "tfidf_rank": rank,
                    "vector_rank": None,
                    "tfidf_score": None,
                    "vector_score": None,
                }
            fused[m.skill_id]["rrf_score"] += contrib
            fused[m.skill_id]["tfidf_rank"] = rank
            fused[m.skill_id]["tfidf_score"] = round(m.score, 6)

        # 向量路贡献
        for rank, m in enumerate(vector_matches, start=1):
            contrib = 1.0 / (k + rank)
            if m.skill_id not in fused:
                fused[m.skill_id] = {
                    "match": m,
                    "rrf_score": 0.0,
                    "tfidf_rank": None,
                    "vector_rank": rank,
                    "tfidf_score": None,
                    "vector_score": None,
                }
            fused[m.skill_id]["rrf_score"] += contrib
            fused[m.skill_id]["vector_rank"] = rank
            fused[m.skill_id]["vector_score"] = round(m.score, 6)

        # 【可观测性】两路都命中文档的贡献详情（排查并列排序问题的关键）
        # both_paths=true 的文档 rrf_score 累加两次, 应严格高于单路命中文档
        # 若两者相等, 说明 max_possible 上界计算有误（参见 _rrf_fuse_weighted 修复）
        both_paths_docs = [
            {
                "skill_id": sid,
                "tfidf_rank": info["tfidf_rank"],
                "vector_rank": info["vector_rank"],
                "rrf_score": round(info["rrf_score"], 6),
            }
            for sid, info in fused.items()
            if info["tfidf_rank"] is not None and info["vector_rank"] is not None
        ]
        logger.debug(log_dict({'module_name': 'loader', 'action': '_rrf_fuse.both_paths_contrib', 'both_paths_count': len(both_paths_docs), 'both_paths_docs_top5': both_paths_docs[:5], 'max_possible': round(2.0 / (k + 1), 6)}))

        # 构造融合后的 SkillMatch（保留首个出现的 SkillMatch 元数据字段）
        # RRF 分数归一化到 [0, 1]：最大可能分数 = 2/(k+1)（两路均为 rank 1）
        max_possible = 2.0 / (k + 1)
        result: List[SkillMatch] = []
        for skill_id, info in fused.items():
            m: SkillMatch = info["match"]
            normalized_score = min(1.0, info["rrf_score"] / max_possible)
            # 复制原 SkillMatch 字段，替换 score 与 score_breakdown
            # 【简易】直接构造新对象而非原地修改，避免影响两路原始结果
            result.append(SkillMatch(
                skill_id=m.skill_id,
                name=m.name,
                description=m.description,
                score=normalized_score,
                estimated_tokens=m.estimated_tokens,
                category=m.category,
                tags=m.tags,
                version=m.version,
                enabled=m.enabled,
                score_breakdown={
                    "tfidf_rank": info["tfidf_rank"],
                    "vector_rank": info["vector_rank"],
                    # 【变易】透出各路原始分数，供负样本质量门禁与排查使用
                    "tfidf_score": info["tfidf_score"],
                    "vector_score": info["vector_score"],
                    "rrf_score": round(info["rrf_score"], 6),
                    "rrf_normalized": round(normalized_score, 4),
                },
                is_sensitive=m.is_sensitive,
                isolation_strategy=m.isolation_strategy,
            ))

        # 按 RRF 归一化分数降序
        result.sort(key=lambda x: x.score, reverse=True)
        return result

    # 默认三路融合权重（与 config.yaml skills_mgmt.retrieval.fusion.weights 同源）
    # 【变易】可通过 match(retrieval_weights=...) 运行时覆盖；
    #         分层配置优先级: .env > config.yaml > 硬编码默认值，见 _get_default_weights()
    _DEFAULT_RETRIEVAL_WEIGHTS: Dict[str, float] = {
        "tfidf": 0.2,
        "vector": 0.6,
        "bm25": 0.2,
    }

    # ════════════════════════════════════════════════════════════
    #  分层配置缓存（类变量实现，所有实例共享，等效模块级缓存）
    # ════════════════════════════════════════════════════════════
    # config.yaml mtime 缓存: (mtime_timestamp, weights_dict)
    # mtime 变化时自动失效，避免每次 match() 都读 YAML
    _CONFIG_YAML_CACHE: Optional[Tuple[float, Dict[str, float]]] = None
    _CONFIG_YAML_PATH: Optional[Any] = None  # Path 对象，延迟初始化
    # .env 进程级缓存: weights_dict（进程内环境变量不变，无需 mtime 检测）
    _ENV_CACHE: Optional[Dict[str, float]] = None

    # ════════════════════════════════════════════════════════════
    #  缓存指标计数器（供 Prometheus exporter 读取，运维监控用）
    # ════════════════════════════════════════════════════════════
    _CONFIG_CACHE_HITS: int = 0          # config.yaml 缓存命中次数
    _CONFIG_CACHE_MISSES: int = 0        # config.yaml 缓存未命中次数（首次读取/失效后重建）
    _CONFIG_CACHE_INVALIDATIONS: int = 0 # config.yaml 缓存失效次数（mtime 变化/文件删除）
    _ENV_CACHE_HITS: int = 0             # .env 缓存命中次数
    _CONFIG_READ_FAILURES: int = 0       # config.yaml 读取失败次数（解析错误/IO异常）

    @classmethod
    def _parse_config_yaml_weights(cls, config_path: Any) -> Dict[str, float]:
        """解析 config.yaml 中的 fusion weights（纯解析，不含缓存逻辑）

        【不易】任何异常都静默降级，返回空 dict（不影响硬编码默认值）
        【简易】与 verify_config_yaml_degradation.py 同源，覆盖 6 种失败场景
        """
        weights: Dict[str, float] = {}
        try:
            import yaml
            with open(config_path, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f) or {}
            fusion_weights = (
                config.get("skills_mgmt", {})
                .get("retrieval", {})
                .get("fusion", {})
                .get("weights", {})
            )
            for key in ("tfidf", "vector", "bm25"):
                if key in fusion_weights:
                    val = fusion_weights[key]
                    if val is not None:
                        weights[key] = float(val)
        except Exception as e:
            cls._CONFIG_READ_FAILURES += 1
            logger.warning(log_dict({'module_name': 'loader', 'action': '_parse_config_yaml_weights.failed', 'error': str(e)[:200], 'fallback': 'empty dict (降级到硬编码默认值)'}))
        return weights

    @classmethod
    def _load_weights_from_config_yaml_cached(cls) -> Dict[str, float]:
        """从 config.yaml 读取 fusion weights（带 mtime 缓存）

        缓存策略:
        - 首次调用: 读 config.yaml，记录 mtime + weights
        - 后续调用: 比对 mtime，未变则返回缓存，变了则重新读取
        - 文件删除: 清除缓存，返回空 dict（降级到硬编码默认值）

        【不易】mtime 变化是缓存失效的唯一触发条件
        【变易】模块级缓存避免每次 match() 都解析 YAML（性能提升 ~15x）
        【简易】stat().st_mtime 比对是 O(1) 操作，无需 TTL 定时器
        """
        from pathlib import Path

        # 延迟初始化路径（只算一次）
        if cls._CONFIG_YAML_PATH is None:
            cls._CONFIG_YAML_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"
        config_path = cls._CONFIG_YAML_PATH

        # 文件不存在 → 清除缓存，返回空
        if not config_path.exists():
            if cls._CONFIG_YAML_CACHE is not None:
                cls._CONFIG_CACHE_INVALIDATIONS += 1
                logger.debug(log_dict({'module_name': 'loader', 'action': '_load_weights_from_config_yaml_cached.file_deleted', 'fallback': 'empty dict'}))
            cls._CONFIG_YAML_CACHE = None
            return {}

        # 获取当前 mtime
        try:
            current_mtime = config_path.stat().st_mtime
        except OSError:
            current_mtime = 0.0

        # 缓存命中检查（mtime 未变 → 返回副本）
        if cls._CONFIG_YAML_CACHE is not None:
            cached_mtime, cached_weights = cls._CONFIG_YAML_CACHE
            if cached_mtime == current_mtime:
                cls._CONFIG_CACHE_HITS += 1
                return dict(cached_weights)
            else:
                cls._CONFIG_CACHE_INVALIDATIONS += 1

        # 缓存未命中或失效 → 重新解析
        cls._CONFIG_CACHE_MISSES += 1
        weights = cls._parse_config_yaml_weights(config_path)
        cls._CONFIG_YAML_CACHE = (current_mtime, weights)
        return dict(weights)

    @classmethod
    def _load_weights_from_env_cached(cls) -> Dict[str, float]:
        """从 .env 读取 fusion weights（带进程级缓存）

        缓存策略:
        - 进程级缓存，首次读取后不再重复读取
        - 环境变量在进程内不变（除非 os.environ 显式修改）
        - 测试中需调用 _clear_env_cache() 清除缓存

        【不易】进程内环境变量不变，缓存无需 mtime 检测
        【变易】与 config.yaml 缓存保持一致的 API 风格
        【简易】os.environ.get 开销极低，缓存主要为一致性

        ⚠️ 风险: 运维在进程运行期间通过 os.environ 修改环境变量时，
           缓存不会感知（需重启进程或手动调用 _clear_env_cache()）
        """
        if cls._ENV_CACHE is not None:
            cls._ENV_CACHE_HITS += 1
            return dict(cls._ENV_CACHE)

        weights: Dict[str, float] = {}
        for key, env_name in [
            ("tfidf", "SKILLS_FUSION_WEIGHT_TFIDF"),
            ("vector", "SKILLS_FUSION_WEIGHT_VECTOR"),
            ("bm25", "SKILLS_FUSION_WEIGHT_BM25"),
        ]:
            raw = os.environ.get(env_name)
            if raw is None or not raw.strip():
                continue
            try:
                weights[key] = float(raw)
            except (ValueError, TypeError):
                logger.warning(log_dict({'module_name': 'loader', 'action': '_load_weights_from_env_cached.invalid', 'env_name': env_name, 'raw_value': raw[:50], 'fallback': 'skip (降级到下层)', 'reason': 'non-float value'}))

        cls._ENV_CACHE = weights
        return dict(weights)

    @classmethod
    def _clear_config_cache(cls) -> None:
        """手动清除 config.yaml 缓存（测试用 / config.yaml 修改后强制刷新）"""
        cls._CONFIG_YAML_CACHE = None

    @classmethod
    def _clear_env_cache(cls) -> None:
        """手动清除 .env 缓存（测试用 / 运维 hotfix 后强制刷新）"""
        cls._ENV_CACHE = None

    @classmethod
    def _clear_all_caches(cls) -> None:
        """清除所有缓存（测试用：config.yaml + .env）"""
        cls._clear_config_cache()
        cls._clear_env_cache()

    @classmethod
    def _get_default_weights(cls) -> Dict[str, float]:
        """获取默认三路融合权重 — 优先级: .env > config.yaml > 硬编码默认值

        分层配置架构:
            层0: 硬编码默认值（_DEFAULT_RETRIEVAL_WEIGHTS，最终兜底）
            层1: config.yaml（业务配置主源，可版本控制，带 mtime 缓存）
            层2: .env（运维覆盖，优先级最高，带进程级缓存）

        config.yaml 路径: skills_mgmt.retrieval.fusion.weights
        环境变量: SKILLS_FUSION_WEIGHT_TFIDF / _VECTOR / _BM25

        权重不必和为 1，_rrf_fuse_weighted 内部自动归一化（缺失路不参与，剩余路重分配）。
        例：config.yaml bm25=0.5, 其他默认 →
            total=0.2+0.6+0.5=1.3 → 归一化后 tfidf=0.154, vector=0.462, bm25=0.385

        【不易】_DEFAULT_RETRIEVAL_WEIGHTS 作为 fallback 不可删除（守旧版默认行为）
        【变易】config.yaml 让权重可版本控制；.env 允许运维临时覆盖（优先级更高）
        【简易】逐层覆盖，每层失败静默降级到下层；每次调用返回新 dict（线程安全）
        """
        # 层0: 硬编码默认值（最终兜底）
        weights = dict(cls._DEFAULT_RETRIEVAL_WEIGHTS)

        # 层1: config.yaml（带 mtime 缓存，失败返回空 dict 不影响硬编码）
        yaml_weights = cls._load_weights_from_config_yaml_cached()
        weights.update(yaml_weights)

        # 层2: .env（带进程级缓存，优先级最高）
        env_weights = cls._load_weights_from_env_cached()
        weights.update(env_weights)

        return weights

    def _rrf_fuse_weighted(
        self,
        paths: List[Tuple[str, List["SkillMatch"], float]],
        *,
        k: int = _RRF_K,
    ) -> List[SkillMatch]:
        """加权 RRF 融合 — 支持任意路数（tfidf/vector/bm25 三路或任意子集）

        公式: score(d) = Σ w_i / (k + rank_i(d))，rank 从 1 开始

        与 _rrf_fuse 的区别:
            - _rrf_fuse: 两路无权重（隐式 0.5/0.5），守【不易】旧版双路行为不变
            - _rrf_fuse_weighted: N 路加权，权重自动归一化（缺失路不参与，剩余路重分配）

        特性:
            - 某路结果为空时自动跳过（不阻塞融合，守防御性要求）
            - 权重不必和为 1，内部自动归一化
            - score_breakdown 透出各路排名与加权 RRF 分数

        Args:
            paths: [(name, matches, weight), ...]
                   - name: 路径名 "tfidf" / "vector" / "bm25"
                   - matches: 该路按 score 降序的 SkillMatch 列表
                   - weight: 该路权重（>0）
            k: RRF 平滑参数，默认 60

        Returns:
            融合后的 SkillMatch 列表（按加权 RRF 分数降序），
            score 字段归一化到 [0, 1]
        """
        # 过滤空结果路径，仅保留有候选的路参与融合
        active_paths = [
            (name, matches, weight)
            for name, matches, weight in paths
            if matches and weight > 0
        ]
        if not active_paths:
            return []

        # 权重归一化（缺失路不参与，剩余路按比例重分配）
        total_weight = sum(w for _, _, w in active_paths)

        # 【可观测性】_rrf_fuse_weighted 入口日志：记录 active_paths 与归一化权重
        # 排查排序异常的关键：确认失败路被正确过滤、权重正确归一化重分配
        # 例：vector 路不可用时, active_paths 应只剩 tfidf+bm25, 权重重分配为 0.5/0.5
        active_paths_info = [
            {
                "name": name,
                "matches_count": len(matches),
                "raw_weight": round(weight, 4),
                "normalized_weight": round(weight / total_weight, 4) if total_weight > 0 else 0.0,
            }
            for name, matches, weight in active_paths
        ]
        logger.debug(log_dict({'module_name': 'loader', 'action': '_rrf_fuse_weighted.input', 'active_paths': active_paths_info, 'total_weight': round(total_weight, 4), 'skipped_paths_count': len(paths) - len(active_paths), 'k': k}))

        # skill_id -> {融合信息}
        fused: Dict[str, Dict[str, Any]] = {}

        for name, matches, weight in active_paths:
            normalized_weight = weight / total_weight if total_weight > 0 else 0.0
            for rank, m in enumerate(matches, start=1):
                contrib = normalized_weight / (k + rank)
                if m.skill_id not in fused:
                    fused[m.skill_id] = {
                        "match": m,
                        "rrf_score": 0.0,
                        "ranks": {},  # {path_name: rank}
                        "scores": {},  # {path_name: original_score} 负样本门禁用
                    }
                fused[m.skill_id]["rrf_score"] += contrib
                fused[m.skill_id]["ranks"][name] = rank
                fused[m.skill_id]["scores"][name] = round(m.score, 6)

        # 【可观测性】多路命中文档的贡献详情（排查加权排序问题的关键）
        # 多路命中文档 rrf_score 累加多次, 应严格高于单路命中文档
        # 若 max_possible 计算错误（如旧版用单路最大权重/(k+1)）, 多路命中文档会被
        # 错误 cap 到 1.0, 与单路命中文档 score 相等, 丢失排序区分度
        multi_path_docs = [
            {
                "skill_id": sid,
                "ranks": dict(info["ranks"]),
                "path_count": len(info["ranks"]),
                "rrf_score": round(info["rrf_score"], 6),
            }
            for sid, info in fused.items()
            if len(info["ranks"]) >= 2
        ]
        logger.debug(log_dict({'module_name': 'loader', 'action': '_rrf_fuse_weighted.multi_path_contrib', 'multi_path_count': len(multi_path_docs), 'multi_path_docs_top5': multi_path_docs[:5], 'max_possible': round(1.0 / (k + 1), 6), 'note': 'max_possible=1.0/(k+1) is the upper bound (doc ranked #1 in all active paths)'}))

        # 归一化到 [0, 1]：最大可能分数 = Σ w_i_normalized / (k+1) = 1.0/(k+1)
        # 【不易修复】上界应是"所有 active 路归一化权重之和 / (k+1)"（某文档在所有路都 rank=1），
        # 而非单路最大权重/(k+1)。修复前多路命中文档的 rrf_score 会超过上界被错误 cap 到 1.0，
        # 与单路命中文档 score 相等，丢失排序区分度。
        # 归一化后 Σ normalized_weight = 1.0，故 max_possible 恒为 1.0/(k+1)
        max_possible = 1.0 / (k + 1)

        result: List[SkillMatch] = []
        for skill_id, info in fused.items():
            m: SkillMatch = info["match"]
            normalized_score = min(1.0, info["rrf_score"] / max_possible) if max_possible > 0 else 0.0
            # 各路排名透出到 score_breakdown（缺失路为 None）
            ranks = info["ranks"]
            scores = info["scores"]
            breakdown = {f"{name}_rank": ranks.get(name) for name, _, _ in paths}
            # 【变易】透出各路原始分数，供负样本质量门禁与排查使用
            breakdown.update({f"{name}_score": scores.get(name) for name, _, _ in paths})
            breakdown["rrf_score"] = round(info["rrf_score"], 6)
            breakdown["rrf_normalized"] = round(normalized_score, 4)
            result.append(SkillMatch(
                skill_id=m.skill_id,
                name=m.name,
                description=m.description,
                score=normalized_score,
                estimated_tokens=m.estimated_tokens,
                category=m.category,
                tags=m.tags,
                version=m.version,
                enabled=m.enabled,
                score_breakdown=breakdown,
                is_sensitive=m.is_sensitive,
                isolation_strategy=m.isolation_strategy,
            ))

        result.sort(key=lambda x: x.score, reverse=True)
        return result

    def _try_rrf_match(
        self,
        *,
        intent: str,
        top_k: int,
        enabled_only: bool,
        min_score: float,
        tid: str,
        t0: float,
        # 【2026-10-02 · §10 D-1】None = 未指定 ⇒ 落到 SKILLS_* env（match() 通常显式透传）
        use_reranker: Optional[bool] = None,
        use_bm25: Optional[bool] = None,
        retrieval_weights: Optional[Dict[str, float]] = None,
        # 【变易】TF-IDF 倒排索引开关 — 透传 match() 的 use_inverted_index
        use_inverted_index: Optional[bool] = None,
        # 【变易】候选集上限 — 透传 match() 的 candidate_limit（降级方案）
        candidate_limit: Optional[int] = None,
    ) -> Optional[MatchResult]:
        """RRF 融合检索：TF-IDF + 向量（+ BM25）多路并行 + 排名融合

        策略:
            1. TF-IDF 单路检索（取前 2*top_k，扩大候选池）
            2. 向量路检索（取前 2*top_k，扩大候选池）
            3. （可选）use_bm25=True 时 BM25 路检索（匹配专有名词/确定性锚点）
            4. RRF 融合：use_bm25 走加权三路 _rrf_fuse_weighted，否则走双路 _rrf_fuse
            5. 按 RRF 分数降序取前候选池
            6. min_score 过滤 RRF 归一化分数
            7. （可选）use_reranker=True 时 Cross-Encoder 精排
            8. 取 top_k

        失败降级:
            - 向量路不可用 + 无 BM25 兜底 → 返回 None，外层降级 TF-IDF 单路
            - 向量路不可用 + 有 BM25 兜底 → 走 tfidf+bm25 两路加权融合
            - 三路均空 → 返回 None
            - TF-IDF 路异常 → 仅用其余路（保持单路降级语义）
            - Reranker 不可用 → 跳过精排，保留 RRF 顺序

        【不易】use_bm25=False 时行为与旧版双路 RRF 完全一致（_rrf_fuse 不变）
        【变易】use_bm25=True 时三路加权融合，权重由 retrieval_weights 或 config 配置
        【简易】融合逻辑集中在 _rrf_fuse / _rrf_fuse_weighted，本方法仅编排

        Args:
            intent: 用户意图
            top_k: 最终返回数量
            enabled_only: 是否只匹配启用技能
            min_score: RRF 归一化分数阈值
            tid: trace_id
            t0: 起始时间戳
            use_reranker: True 则在 RRF 召回后调用 Cross-Encoder 精排
            use_bm25: True 则追加 BM25 第三路（专有名词/确定性锚点匹配）
            retrieval_weights: 三路融合权重 {"tfidf","vector","bm25"}；
                None 则用 _DEFAULT_RETRIEVAL_WEIGHTS（与 config.yaml 同源）

        Returns:
            MatchResult（retrieval_method="rrf"/"rrf_rerank"）或 None（降级）
        """
        # 【2026-10-02 · §10 D-1】未显式传参时读 env（与 match()/_tfidf_scan 同一套判据）
        use_reranker = _resolve_use_reranker(use_reranker)
        use_bm25 = _resolve_use_bm25(use_bm25)
        use_inverted_index = _resolve_use_inverted_index(use_inverted_index)
        candidate_limit = _resolve_candidate_limit(candidate_limit)

        # 候选池扩大倍率：RRF 受 rank 影响大，多取候选避免漏召
        # 【变易】2 倍是经验值，平衡召回率与计算成本
        candidate_k = max(top_k * 2, 10)

        # 加载元数据索引（两路共用，避免重复 I/O）
        index = self.fs.load_metadata_index()
        query_tokens = _tokenize(intent)

        # ── TF-IDF 路 ──
        # 【P0-1 · 2026-09-28 改】本条腿原先用**调用方的验收阈值** `min_score` 过滤候选。
        #   那是**量纲/职责混用**：`min_score` 的语义是"低于此值视为未命中"，而这里的量是
        #   H/N_q（query token 命中率，不是相似度，且与 query 长度反比）⇒ 长 query 的正解
        #   在**进闸之前**就被删掉，连带把闸的 BM25 补偿判据（要求 bounded_score 非 None）
        #   打成永久失效。现改用**腿级地板** `_RRF_LEG_MIN_SCORE`（只管"有没有命中"，
        #   不做质量判断，标定见该常量），验收仍由下游闸门负责 —— 这是"收候选"与
        #   "定验收"的职责分离。原注释里"不过滤会误召回"的顾虑由闸门（+域内证据）承担，
        #   实测负样本非空由 5/31 降到 3/31。
        # 【变易】倒排索引加速：use_inverted_index=True 时 O(k) k=命中数，语义不变
        tfidf_matches: List[SkillMatch] = []
        try:
            tfidf_matches = self._tfidf_scan(
                index=index,
                query_tokens=query_tokens,
                enabled_only=enabled_only,
                min_score=self._RRF_LEG_MIN_SCORE,
                use_inverted_index=use_inverted_index,
                candidate_limit=candidate_limit,
            )
            tfidf_matches.sort(key=lambda m: m.score, reverse=True)
            tfidf_matches = tfidf_matches[:candidate_k]
        except Exception as e:  # noqa: BLE001
            logger.warning(log_dict({'module_name': 'loader', 'action': 'rrf.tfidf_path.exception', 'intent': intent[:100], 'error': str(e)}))
            tfidf_matches = []

        # ── 向量路 ──
        # 【P0-1 · 2026-09-28 改】同 TF-IDF 路：腿级过滤改用 `_RRF_LEG_MIN_SCORE`。
        #   注意向量路**本来给的就是真相似度**（bounded，与 query 长度无关）⇒ 对它是
        #   "把候选交全给闸门"的纯召回改动，不改变任何判据的量纲。
        vector_matches: List[SkillMatch] = []
        adapter = self._get_vector_adapter()
        # 【不易】与 _try_vector_match 同步：检测 BM25-fallback 模式（非真向量后端）
        # fresh SkillVectorAdapter 的 _st_backend/_native_chroma 均为 None，
        # search() 会触发 ensure_indexed → 真模型下载；此处 fast-exit 避免
        # CI/测试环境拉起 BGE-m3（守 project_memory：Embedding 无隔离会崩溃）
        # 注入的 mock adapter 设置 _st_backend 非 None 即可绕过此检测
        if adapter is not None and \
           getattr(adapter, '_st_backend', None) is None and \
           getattr(adapter, '_native_chroma', None) is None:
            logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.vector.skipped_bm25_fallback', 'intent': intent[:100], 'reason': 'BM25 fallback is not real vector search'}))
            # [埋点] 向量腿因"非真向量后端"被跳过（RRF 退化为 tfidf+bm25 或 tfidf 单路）
            emit_metric("yunshu_skill_match_fallback_total", value=1, kind="counter",
                        labels={"reason": "rrf_vector_skipped_bm25_fallback", "success": "false"})
            adapter = None
        if adapter is not None:
            try:
                results = adapter.search(
                    intent, top_k=candidate_k,
                    enabled_only=enabled_only,
                    min_score=self._RRF_LEG_MIN_SCORE,
                )
                for r in results:
                    skill_id = r["skill_id"]
                    score = r["score"]
                    meta = index.get(skill_id, {})
                    meta_str = json.dumps(meta, ensure_ascii=False)
                    est_tokens = estimate_tokens(meta_str)
                    vector_matches.append(SkillMatch(
                        skill_id=skill_id,
                        name=meta.get("name", skill_id),
                        description=meta.get("description", ""),
                        score=score,
                        estimated_tokens=est_tokens,
                        category=meta.get("category", ""),
                        tags=meta.get("tags", []),
                        version=meta.get("version", ""),
                        enabled=meta.get("enabled", True),
                        is_sensitive=bool(meta.get("is_sensitive", False)),
                        isolation_strategy=meta.get("isolation_strategy", "separate_turn"),
                    ))
            except Exception as e:  # noqa: BLE001
                logger.warning(log_dict({'module_name': 'loader', 'action': 'rrf.vector_path.exception', 'intent': intent[:100], 'error': str(e)}))
                vector_matches = []
        else:
            # 向量适配器不可用
            if not use_bm25:
                # 无 BM25 兜底，RRF 无意义，返回 None 触发外层降级（守【不易】旧版语义）
                logger.warning(log_dict({'module_name': 'loader', 'action': 'rrf.vector_adapter_unavailable', 'intent': intent[:100]}))
                return None
            # 【变易】有 BM25 兜底：向量路置空，继续走 tfidf+bm25 两路加权融合
            logger.warning(log_dict({'module_name': 'loader', 'action': 'rrf.vector_unavailable_bm25_fallback', 'intent': intent[:100], 'fallback': 'tfidf+bm25'}))
            # [埋点] 向量适配器不可用但有 BM25 兜底（RRF 两路融合降级）
            emit_metric("yunshu_skill_match_fallback_total", value=1, kind="counter",
                        labels={"reason": "rrf_vector_unavailable_bm25_fallback", "success": "false"})

        # ── 【C1 裁决1】向量腿降级标记（**唯一计算点，纯观测**）──
        # 只读 adapter 的既有状态字段，不参与任何打分/排序/过滤/RRF 公式。
        # 目的：把"向量腿为空/已降级"透到 MatchResult，让上层（编排器、ContextInjector、
        # 运维）无需读日志就能区分"向量腿故障空召回"与"真的没有语义匹配"（审计 P11）。
        _vector_leg_reason: Optional[str] = None
        if adapter is None:
            _vector_leg_reason = "vector_adapter_unavailable_or_skipped"
        else:
            try:
                _vstate = adapter.last_search_state()
            except Exception:  # noqa: BLE001  状态读取失败不影响检索主流程
                _vstate = {}
            _vector_leg_reason = (
                getattr(adapter, "_active_degrade_reason", None)
                or _vstate.get("reason")
            )
        vector_leg_degraded = _vector_leg_reason is not None
        vector_leg_empty = not vector_matches

        # ── BM25 路（use_bm25=True 时启用）──
        # 【变易】BM25 擅长精确字面匹配，补充向量对专有名词/确定性锚点的召回不足
        # 失败返回空列表（_try_bm25_match 内部已 try/except），不阻塞融合
        bm25_matches: List[SkillMatch] = []
        if use_bm25:
            try:
                bm25_matches = self._try_bm25_match(
                    intent=intent,
                    top_k=candidate_k,
                    enabled_only=enabled_only,
                    tid=tid,
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(log_dict({'module_name': 'loader', 'action': 'rrf.bm25_path.exception', 'intent': intent[:100], 'error': str(e)[:200]}))
                bm25_matches = []

        # 三路均空，无法融合 → 返回 None 触发外层 TF-IDF 兜底
        # 【不易】负样本 query 场景：所有路都过滤为空 → 返回 None（而非随机召回）
        if not tfidf_matches and not vector_matches and not bm25_matches:
            return None

        # ── 单路兜底阈值检查 ──
        # 【不易】防御 embedding 模型对中文负样本的误召回
        # 场景：TF-IDF 路过滤为空（字面无匹配），但向量路召回了相似度较低的技能
        # 策略：单路召回时要求向量路 top1 分数 >= 单路阈值，否则认为误召回
        # 【GATE-1】阈值与数据支撑已上提为类常量 `_SINGLE_PATH_MIN_TOP1`（唯一真相源），
        #          数值与语义**一字未改**；单向量路 _try_vector_match 共用同一个常量。
        # 【不易】use_bm25=False 时 bm25_matches 恒为空，条件等价旧版 "not tfidf and vector"
        # 【变易】use_bm25=True 且 bm25 有结果时跳过此阈值（BM25 提供独立专有名词信号，
        #         不属于"向量单路误召回"场景）
        if not tfidf_matches and vector_matches and not bm25_matches:
            vec_top1_score = vector_matches[0].score
            if vec_top1_score < self._SINGLE_PATH_MIN_TOP1:
                logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.single_path_low_score_rejected', 'intent': intent[:100], 'vector_top1_score': round(vec_top1_score, 4), 'threshold': self._SINGLE_PATH_MIN_TOP1, 'reason': 'tfidf empty + vector top1 below single-path threshold'}))
                return None

        # ── RRF 融合 ──
        # 记录各路原始排名（排查 RRF 排序异常的关键日志）
        # 重点标注冲突场景：TF-IDF top1 ≠ 向量 top1（字面匹配与语义匹配分歧）
        tfidf_top3 = [
            {"rank": i + 1, "skill_id": m.skill_id, "score": round(m.score, 4)}
            for i, m in enumerate(tfidf_matches[:3])
        ]
        vector_top3 = [
            {"rank": i + 1, "skill_id": m.skill_id, "score": round(m.score, 4)}
            for i, m in enumerate(vector_matches[:3])
        ]
        # 【变易】BM25 路 top3（use_bm25=True 时记录，便于排查专有名词匹配）
        bm25_top3 = [
            {"rank": i + 1, "skill_id": m.skill_id, "score": round(m.score, 4)}
            for i, m in enumerate(bm25_matches[:3])
        ]
        tfidf_top1_id = tfidf_matches[0].skill_id if tfidf_matches else None
        vector_top1_id = vector_matches[0].skill_id if vector_matches else None
        bm25_top1_id = bm25_matches[0].skill_id if bm25_matches else None
        conflict = (
            tfidf_top1_id is not None
            and vector_top1_id is not None
            and tfidf_top1_id != vector_top1_id
        )
        logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.paths_before_fuse', 'intent': intent[:100], 'tfidf_top1': tfidf_top1_id, 'vector_top1': vector_top1_id, 'bm25_top1': bm25_top1_id, 'top1_conflict': conflict, 'tfidf_top3': tfidf_top3, 'vector_top3': vector_top3, 'bm25_top3': bm25_top3, 'tfidf_candidate_count': len(tfidf_matches), 'vector_candidate_count': len(vector_matches), 'bm25_candidate_count': len(bm25_matches), 'use_bm25': use_bm25, 'rrf_k': self._RRF_K}))

        # 【不易】use_bm25=False 时走 _rrf_fuse 双路无权重（行为与旧版完全一致）
        # 【变易】use_bm25=True 时走 _rrf_fuse_weighted 加权多路
        #         权重优先级: retrieval_weights 参数 > .env (SKILLS_FUSION_WEIGHT_*) > 硬编码默认值
        #         _get_default_weights() 读取 .env，符合"配置走 .env"硬约束
        if use_bm25:
            weights = retrieval_weights or self._get_default_weights()
            fused = self._rrf_fuse_weighted(
                [
                    ("tfidf", tfidf_matches, weights.get("tfidf", 0.2)),
                    ("vector", vector_matches, weights.get("vector", 0.6)),
                    ("bm25", bm25_matches, weights.get("bm25", 0.2)),
                ],
                k=self._RRF_K,
            )
        else:
            fused = self._rrf_fuse(tfidf_matches, vector_matches, k=self._RRF_K)

        # 记录 RRF 融合结果详情（排查排序异常的关键日志）
        # 每个候选的 tfidf_rank/vector_rank/bm25_rank/rrf_score/rrf_normalized 都在 score_breakdown 中
        fused_detail = []
        for i, m in enumerate(fused[:5], start=1):  # top5 足够排查
            bd = m.score_breakdown or {}
            # 【变易】use_bm25 时 breakdown 用 {name}_rank 形式；旧版双路用 tfidf_rank/vector_rank
            tfidf_rank = bd.get("tfidf_rank")
            vector_rank = bd.get("vector_rank")
            bm25_rank = bd.get("bm25_rank")
            fused_detail.append({
                "final_rank": i,
                "skill_id": m.skill_id,
                "tfidf_rank": tfidf_rank,
                "vector_rank": vector_rank,
                "bm25_rank": bm25_rank,
                "rrf_score": bd.get("rrf_score"),
                "rrf_normalized": bd.get("rrf_normalized"),
                "both_paths": tfidf_rank is not None and vector_rank is not None,
            })
        logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.fused_detail', 'intent': intent[:100], 'fused_count': len(fused), 'top5_detail': fused_detail, 'use_bm25': use_bm25, 'note': 'both_paths=true 表示 tfidf+vector 两路都命中（RRF 分数累加，排名更靠前）'}))

        # 融合后不再二次过滤 min_score：各路已应用阈值，避免归一化分数压缩导致阈值失效

        # ── 【RET-1R · R-1】BM25 腿的"判决裕度"（无量纲）—— 门禁的第二条判据 ──
        # 只在 use_bm25=True 时计算；它进的是"闸的判据集合"，不是打分/排序：
        # 融合顺序、RRF 公式、各路权重、返回条数全部不受影响。
        bm25_decision_ratio = (
            self._bm25_decision_ratio(bm25_matches) if use_bm25 else None
        )

        # ── 负样本质量门禁（阈值只与**有界相似度**比较；【RET-1R】新增 BM25 裕度判据）──
        # 【不易】RRF 只看排名，归一化分数（top1 恒为 1.0）无法反映绝对匹配质量。
        #         负样本两路都低分召回时（如 TF-IDF 0.14 + 向量 0.14），RRF 归一化后
        #         score=0.5 误判为高质量，需用各路**有界**相似度兜底拦截。
        # 【变易·TASK-S10-03】过滤口径由「max(各路 *_score)」收敛为
        #         「max(有界相似度)」——BM25 无界原始分与 rrf 归一化排名分**不参与**。
        #         修复前（现象B 根因）把 bm25_score=3.5184 一起 max()，与有界阈值 0.3
        #         比大小 ⇒ 量纲混用，tfidf=0.1 的噪声候选过闸。
        # 【简易】仅检查 top1：负样本的典型特征是所有候选有界相似度都低，top1 即可代表；
        #         因此本次是「挡低质」，不重排高分（保守优先）。
        # 【P0-1】本变量把"整单是靠哪条判据过闸的"透给调用方；闸门整块不执行时保持空串
        #   ⇒ 调用方据此走它自己的兼容判据（见 orchestrator 的同名处理）。
        gate_passed_via = ""
        if fused and self._RRF_QUALITY_MIN > 0:
            top1 = fused[0]
            bd = top1.score_breakdown or {}
            bounded_key_declared = [k for k in _BOUNDED_QUALITY_KEYS if k in bd]
            bounded_score = self._bounded_quality_score(bd)
            if bounded_key_declared:
                # 有界路已声明：阈值只与有界相似度比较
                effective_score = bounded_score if bounded_score is not None else 0.0
                reject_reason = (
                    "bounded_similarity_below_threshold" if bounded_score is not None
                    else "bounded_paths_declared_but_all_missed"
                )
            else:
                # 【不易】向后兼容：breakdown 未声明任何有界路（自定义 loader / mock），
                #         沿用旧口径（各路 *_score 的 max），不新增拒召回。
                _legacy = [
                    float(v) for k, v in bd.items()
                    if k.endswith("_score") and k != "rrf_score"
                    and isinstance(v, (int, float)) and not isinstance(v, bool)
                ]
                effective_score = max(_legacy) if _legacy else 0.0
                reject_reason = "legacy_breakdown_no_bounded_key"
            # 【RET-1R · R-1】第二条（并列）判据：BM25 腿判得"果断" ⇒ 不因有界相似度低而整单拒绝。
            # 触发条件四条同时成立，缺一不可：
            #   ① use_bm25=True（这条路本来就不在双路 RRF 里）；
            #   ② **至少有一条有界腿真的给出了相似度**（bounded_score is not None）；
            #   ③ 融合后的 top1 **就是** BM25 腿的 rank1（不是别的候选）；
            #   ④ 裕度 >= _RRF_QUALITY_BM25_DECISION_RATIO（该腿自身判决果断）。
            #
            # 【为什么必须有 ②】BM25 原始分无界，"果断"只能作为**佐证**，不能单独成立：
            #   若所有有界腿都没命中（bounded_score is None），剩下的证据就只有无界 BM25 分
            #   ⇒ 退化成 TASK-S10-03 修掉的量纲混用陷阱。真机反例（现成的护栏测试
            #   tests/unit/test_s10_03_retrieval_quality_gate.py::Test真库同输入对照::
            #   test_噪声查询_不得有候选）：噪声查询 "2 加 3 等于多少？只回答数字"
            #   在真库上 tfidf/vector 全空、BM25 只有 self_reflection(4.6614) 与
            #   pd-dispatching(3.0204)，裕度 1.543 >= 1.2 —— 没有条件 ② 就会把它放行。
            # 【P0-1 · 2026-09-28】⑤ **域内证据**：命中 token 在语料里必须有邻域
            #   （reach ≥ _RRF_EVIDENCE_MIN_NEIGHBORHOOD）。
            #   Why 必须有它：腿级地板解耦后，S10-03 那条噪声 query 会拿到 bounded=0.1
            #   （≠None）⇒ 仅凭现有四条它就能走 ②③④ 的补偿通道过闸（实测 decision=pass）。
            #   而它与真阳性 zh01 在其余**每一个**坐标上都是"噪声不劣"（Pareto 支配）⇒
            #   只能靠这个**新坐标**分开：噪声的命中 token「回答」只覆盖 1 条技能（孤立
            #   碰撞），zh01 的「测试」覆盖 4 条。语义 = "查询词汇在不在语料域内"。
            #   它不是为一条样本调的阈值，而是"非孤立"这个最小结构条件；16 条正样本
            #   的 reach 最小值为 2，负样本里被它拦下的正是解耦后新增的那两条假阳。
            #   注意它**只作用于补偿通道**：有界相似度达标（主判据 ①）完全不看 reach，
            #   短而准的 query 不受影响。
            evidence_reach, evidence_tokens = self._evidence_neighborhood(
                index, query_tokens, top1)
            # 「证据不是**单点偶然**」：命中 ≥2 处，或那一处命中在语料里不孤立。
            # 【为什么是"或"而不是只看邻域】只有邻域那一条是**语料规模相关**的：小语料
            #   （合成夹具只含 2~6 条技能）里，一条真 query 的主题词完全可能只出现在 1 条
            #   技能里 —— 那时 reach=1 却并非"偶然碰撞"。实测（test_ret1r_bm25_quality_gate
            #   的合成语料）：POSITIVE_QUERY 命中 2 个 bigram、reach=1，只看邻域会把这条
            #   既有正样本打红。而"命中 2 处"本身就是**同一条技能上的两处独立重合**，
            #   概率上远非偶然 ⇒ 两条并列取或，语义统一为"证据不是单点偶然"。
            in_domain = (len(evidence_tokens) >= self._RRF_EVIDENCE_MIN_NEIGHBORHOOD
                         or evidence_reach >= self._RRF_EVIDENCE_MIN_NEIGHBORHOOD)
            bm25_rank1_evidence = bool(
                use_bm25
                and bounded_score is not None
                and bd.get("bm25_rank") == 1
                and bm25_decision_ratio is not None
                and bm25_decision_ratio >= self._RRF_QUALITY_BM25_DECISION_RATIO
                and in_domain
            )
            # 【P0-1 补 · 2026-09-29】**按来源分档**判定有界证据（不再拿 0.3 比一个按 0.45
            #   标定过的量）：vector_score 用 _SINGLE_PATH_MIN_TOP1(0.45)，tfidf/rerank 用
            #   _RRF_QUALITY_MIN(0.3)。逐条依据与实测见 `_bounded_keys_passing`。
            bounded_passing_keys = self._bounded_keys_passing(bd)
            bounded_evidence = bool(bounded_passing_keys)
            gate_passed = bounded_evidence or bm25_rank1_evidence
            # 观测：把"靠哪条判据过的"透到上层（编排层据此不再用 H/N 复判，见 P0-1）
            gate_passed_via = ("bounded_similarity" if bounded_evidence
                               else ("bm25_rank1_in_domain" if bm25_rank1_evidence else ""))
            # 记录详细日志：有界相似度 + 无界原始分 + 归一化排名分 + BM25 裕度（分开，便于复核）
            logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.quality_gate.check', 'intent': intent[:100], 'top1_skill_id': top1.skill_id, 'top1_rrf_normalized': bd.get('rrf_normalized'), 'bounded_similarity': bounded_score, 'bounded_keys_declared': bounded_key_declared, 'bm25_raw_unbounded': bd.get('bm25_score'), 'effective_score': round(effective_score, 6), 'threshold': self._RRF_QUALITY_MIN, 'use_bm25': use_bm25, 'bm25_decision_ratio': round(bm25_decision_ratio, 4) if bm25_decision_ratio is not None else None, 'bm25_decision_ratio_min': self._RRF_QUALITY_BM25_DECISION_RATIO, 'bm25_rank1_evidence': bm25_rank1_evidence, 'bounded_passing_keys': bounded_passing_keys, 'evidence_reach': evidence_reach, 'evidence_tokens': evidence_tokens[:8], 'in_domain': in_domain, 'gate_passed_via': gate_passed_via, 'decision': 'pass' if gate_passed else 'reject', 'note': 'judged by bounded similarity >= threshold OR (bm25 rank1 with top1/top2 ratio >= bm25_decision_ratio_min); bm25 raw score is unbounded and is never compared with the threshold'}))
            if not gate_passed:
                # 【变易】返回空 MatchResult（retrieval_method="rrf"），不触发 TF-IDF fallback
                # 原因：负样本 query 在 TF-IDF 路本身就是低分召回，fallback 会引入新误召回
                elapsed = (time.time() - t0) * 1000
                logger.warning(log_dict({'module_name': 'loader', 'action': 'rrf.quality_gate.rejected', 'intent': intent[:100], 'top1_skill_id': top1.skill_id, 'effective_score': round(effective_score, 6), 'bounded_similarity': bounded_score, 'bm25_raw_unbounded': bd.get('bm25_score'), 'bm25_decision_ratio': round(bm25_decision_ratio, 4) if bm25_decision_ratio is not None else None, 'threshold': self._RRF_QUALITY_MIN, 'fused_count': len(fused), 'reason': reject_reason}))
                emit_metric("yunshu_skill_rrf_quality_gate_rejected",
                            value=1, kind="counter",
                            labels={"layer": "1", "method": "rrf"})
                return MatchResult(
                    matches=[],
                    total_scanned=len(index),
                    elapsed_ms=elapsed,
                    estimated_total_tokens=0,
                    retrieval_method="rrf",
                    fallback_used=False,
                    # 【C1 裁决1】空结果短路返回同样透出向量腿标记（新增字段）
                    vector_leg_empty=vector_leg_empty,
                    vector_leg_degraded=vector_leg_degraded,
                    vector_degrade_reason=_vector_leg_reason,
                )

        # ── 可选：Cross-Encoder 精排 ──
        # 【变易】use_reranker=True 时，先取较大候选池（2*top_k）做精排，再取 top_k
        # 失败降级：reranker 不可用 → 跳过精排，保留 RRF 顺序
        retrieval_method = "rrf"
        if use_reranker:
            # 取候选池（至少 2*top_k 用于 reranker 排序）
            rerank_pool_size = max(top_k * 2, 10)
            rerank_pool = fused[:rerank_pool_size]

            # 转 dict 列表给 reranker（reranker 输出 dict 列表）
            pool_dicts = []
            for m in rerank_pool:
                pool_dicts.append({
                    "skill_id": m.skill_id,
                    "name": m.name,
                    "description": m.description,
                    "score": m.score,
                    "estimated_tokens": m.estimated_tokens,
                    "category": m.category,
                    "tags": m.tags,
                    "version": m.version,
                    "enabled": m.enabled,
                    "score_breakdown": m.score_breakdown,
                    "metadata": {
                        "skill_id": m.skill_id,
                        "name": m.name,
                        "description": m.description,
                        "category": m.category,
                        "tags": ",".join(m.tags) if m.tags else "",
                        "enabled": m.enabled,
                        "version": m.version,
                    },
                })

            reranker = self._get_reranker()
            if reranker is not None:
                reranked_dicts = reranker.rerank(intent, pool_dicts, top_k=None)
                # 取 top_k
                reranked_dicts = reranked_dicts[:top_k]
                # 重建 SkillMatch（含 rerank_score 透出到 score_breakdown）
                top = []
                for item in reranked_dicts:
                    # 找到原 SkillMatch 以保留 estimated_tokens
                    orig_match = next(
                        (m for m in rerank_pool if m.skill_id == item["skill_id"]),
                        None,
                    )
                    if orig_match is None:
                        continue
                    # 合并 rerank_score 到 score_breakdown
                    new_breakdown = dict(orig_match.score_breakdown or {})
                    new_breakdown["rerank_score"] = item.get("rerank_score", 0.0)
                    new_breakdown["original_rrf_rank"] = item.get("original_rank", 0)
                    top.append(SkillMatch(
                        skill_id=orig_match.skill_id,
                        name=orig_match.name,
                        description=orig_match.description,
                        score=item.get("rerank_score", orig_match.score),
                        estimated_tokens=orig_match.estimated_tokens,
                        category=orig_match.category,
                        tags=orig_match.tags,
                        version=orig_match.version,
                        enabled=orig_match.enabled,
                        score_breakdown=new_breakdown,
                        is_sensitive=orig_match.is_sensitive,
                        isolation_strategy=orig_match.isolation_strategy,
                    ))
                retrieval_method = "rrf_rerank"
                logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.rerank.applied', 'intent': intent[:100], 'pool_size': len(rerank_pool), 'final_count': len(top)}))
            else:
                # reranker 不可用，降级用 RRF 顺序
                top = fused[:top_k]
                logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.rerank.skipped', 'intent': intent[:100], 'reason': 'reranker_unavailable'}))
        else:
            top = fused[:top_k]

        # 【变易】阈值过滤语义：reranker 主动过滤后为空，说明无高置信度匹配
        # 不应触发 TF-IDF fallback（会引入新误召回），而是返回空 MatchResult
        # 仅在 use_reranker=True 时启用此语义；RRF 召回本身为空时仍 return None 触发 fallback
        if not top:
            if use_reranker and fused:
                # reranker 阈值过滤导致空结果，返回空 MatchResult（不 fallback）
                logger.info(log_dict({'module_name': 'loader', 'action': 'rrf.rerank.filtered_empty', 'intent': intent[:100], 'fused_count': len(fused), 'reason': 'all_candidates_below_threshold'}))
                elapsed = (time.time() - t0) * 1000
                return MatchResult(
                    matches=[],
                    total_scanned=len(index),
                    elapsed_ms=elapsed,
                    estimated_total_tokens=0,
                    retrieval_method="rrf_rerank",
                    fallback_used=False,
                    # 【C1 裁决1】空结果短路返回同样透出向量腿标记（新增字段）
                    vector_leg_empty=vector_leg_empty,
                    vector_leg_degraded=vector_leg_degraded,
                    vector_degrade_reason=_vector_leg_reason,
                )
            # RRF 召回本身为空，触发外层 fallback
            return None

        elapsed = (time.time() - t0) * 1000
        total_tokens = sum(m.estimated_tokens for m in top)

        logger.info(log_dict({'module_name': 'loader', 'action': 'match.layer1.rrf.ok', 'layer': 1, 'intent': intent[:100], 'total_scanned': len(index), 'tfidf_candidates': len(tfidf_matches), 'vector_candidates': len(vector_matches), 'bm25_candidates': len(bm25_matches), 'fused_count': len(fused), 'match_count': len(top), 'estimated_tokens': total_tokens, 'retrieval_method': retrieval_method, 'fallback_used': False, 'retrieved_chunks_count': len(top), 'rrf_k': self._RRF_K, 'use_reranker': use_reranker, 'use_bm25': use_bm25, 'vector_leg_empty': vector_leg_empty, 'vector_leg_degraded': vector_leg_degraded, 'vector_degrade_reason': _vector_leg_reason, 'final_top_skill_ids': [{'rank': i + 1, 'skill_id': m.skill_id, 'score': round(m.score, 4)} for i, m in enumerate(top)]}))

        emit_metric("yunshu_skill_match_latency_ms",
                    value=elapsed, kind="histogram",
                    labels={"layer": "1", "method": retrieval_method, "success": "true"})
        emit_metric("yunshu_skill_match_count",
                    value=len(top), kind="gauge",
                    labels={"layer": "1", "method": retrieval_method})
        # [变易] prometheus_client 原生指标（供 HPA histogram_quantile / rate()）
        _record_skill_match_prometheus("1", retrieval_method, True, elapsed)

        result = MatchResult(
            matches=top,
            total_scanned=len(index),
            elapsed_ms=elapsed,
            estimated_total_tokens=total_tokens,
            retrieval_method=retrieval_method,
            # 【不易修复】use_reranker=True 且 reranker 实际被调用时（retrieval_method
            # 已升级为 "rrf_rerank"），必须设置 reranked=True，否则评估脚本读取
            # getattr(result, "reranked", False) 会得到 False，误判 reranker 未生效。
            # 原因：retrieval_method="rrf_rerank" 已表明 reranker 被调用并产出结果，
            # reranked 字段应与之同步（守评估契约一致性）。
            reranked=(retrieval_method == "rrf_rerank"),
            fallback_used=False,
            # 【C1 裁决1】向量腿降级标记（新增字段；唯一计算点在向量路解析之后）
            vector_leg_empty=vector_leg_empty,
            vector_leg_degraded=vector_leg_degraded,
            vector_degrade_reason=_vector_leg_reason,
            # 【P0-1】把过闸方式透给编排层（空串 = 本层没跑闸）
            quality_gate=gate_passed_via,
        )

        from .observability import report_retrieval_observability
        report_retrieval_observability(
            result.retrieved_chunks, trace_id=tid,
        )

        return result

    def _get_reranker(self):
        """延迟创建 Cross-Encoder 精排器（首次 use_reranker=True 时实例化）

        【变易】避免 SkillLoader.__init__ 拉起 BGE-reranker；
                测试可通过 monkeypatch 替换；
                模型名/ONNX 开关由 SkillReranker 自行从 .env 读取（SKILL_RERANKER_*）
        【不易】不在此处硬编码模型路径或环境变量名，配置权下沉到 SkillReranker
        """
        if not hasattr(self, "_reranker_instance"):
            try:
                from .reranker import SkillReranker
                # 【简易】不传 model_name，让 SkillReranker 从 .env 读取所有配置
                # 避免配置重复（loader.py 和 reranker.py 各读一遍容易不一致）
                self._reranker_instance = SkillReranker()
                logger.info(log_dict({'module_name': 'loader', 'action': 'reranker.init', 'model': self._reranker_instance._model_name, 'use_onnx': self._reranker_instance._use_onnx_env, 'onnx_variant': self._reranker_instance._onnx_variant, 'min_score': self._reranker_instance._min_score}))
            except Exception as e:  # noqa: BLE001
                logger.warning(log_dict({'module_name': 'loader', 'action': 'reranker_init_failed', 'error': str(e)[:300]}))
                self._reranker_instance = None
        return self._reranker_instance

    def list_all_metadata(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        """列出所有技能的元数据（第一层，不加载 body）

        用于 UI 展示技能列表，只读 front matter。
        """
        index = self.fs.load_metadata_index(refresh=True)
        result = []
        for skill_id, meta in index.items():
            if enabled_only and not meta.get("enabled", True):
                continue
            meta["skill_id"] = skill_id
            meta["scripts"] = self.fs.list_scripts(skill_id)
            result.append(meta)
        return result

    # ──────────────────────────────────────────────
    #  第二层：按需加载使用说明
    # ──────────────────────────────────────────────

    def load_instruction(self, skill_id: str, source: str = "loader") -> Dict[str, Any]:
        """第二层 — 按需加载技能的完整使用说明

        只在第一层匹配到技能后才调用。
        Args:
            skill_id: 技能 id
            source: 谁读的（写进使用台账 stage=load 的 source）。取值约定：
                semantic = 语义层命中后注入、inject = 上下文注入器、
                ui = 技能详情/接口读一眼、loader = 未分源的旧调用。
                口径见 `usage_log.LOAD_INJECT_SOURCES`：**只有注入类算模型取用**。
        Returns: {skill_id, instruction, estimated_tokens, layer}
        """
        t0 = time.time()
        tid = _trace_id()

        body = self.fs.load_instruction(skill_id)
        # 【2026-12-22】外部技能正文里的 {baseDir}/references/…、scripts/*.mjs 等，按云枢文件轨
        # 实际布局（scripts/*.py 可执行、其余资产在 assets/）在**注入时**做确定性适配。
        try:
            _asset_rels = self.fs.list_assets(skill_id)
        except Exception:  # noqa: BLE001 资产列表读不到就只替换 {baseDir}
            _asset_rels = []
        body = adapt_instruction_paths(body, skill_id, _asset_rels)
        est_tokens = estimate_tokens(body)

        elapsed = (time.time() - t0) * 1000
        logger.info(log_dict({'module_name': 'loader', 'action': 'load_instruction.layer2.ok', 'layer': 2, 'skill_id': skill_id, 'instruction_chars': len(body), 'estimated_tokens': est_tokens}))

        emit_metric("yunshu_skill_instruction_tokens",
                    value=est_tokens, kind="histogram",
                    labels={"skill_id": skill_id, "layer": "2"})
        # 使用台账（L2）：与指标同一口径；写失败不影响返回
        try:
            from .usage_log import record
            record("load", skill_id, latency_ms=elapsed, source=source or "loader")
        except Exception:  # noqa: BLE001
            pass

        return {
            "skill_id": skill_id,
            "instruction": body,
            "estimated_tokens": est_tokens,
            "instruction_chars": len(body),
            "layer": 2,
        }

    # ──────────────────────────────────────────────
    #  第三层：按需获取脚本路径
    # ──────────────────────────────────────────────

    def list_scripts(self, skill_id: str) -> List[Dict[str, Any]]:
        """第三层 — 列出技能的所有脚本（不加载代码内容）

        Returns: [{name, path, size_bytes}]
        """
        t0 = time.time()
        tid = _trace_id()

        script_names = self.fs.list_scripts(skill_id)
        result = []
        for name in script_names:
            try:
                path = self.fs.get_script_path(skill_id, name)
                result.append({
                    "name": name,
                    "path": str(path),
                    "size_bytes": path.stat().st_size,
                })
            except Exception as e:
                logger.warning(log_dict({'module_name': 'loader', 'action': 'list_scripts.skip', 'skill_id': skill_id, 'script': name, 'error': str(e)}))

        elapsed = (time.time() - t0) * 1000
        logger.info(log_dict({'module_name': 'loader', 'action': 'list_scripts.layer3.ok', 'layer': 3, 'skill_id': skill_id, 'script_count': len(result)}))

        return result

    def list_temp_files(self, skill_id: str) -> List[Dict[str, Any]]:
        """第三层 — 列出技能的业务模板文件"""
        temp_names = self.fs.list_temp_files(skill_id)
        result = []
        for name in temp_names:
            try:
                path = self.fs.get_temp_path(skill_id, name)
                result.append({
                    "name": name,
                    "path": str(path),
                    "size_bytes": path.stat().st_size,
                })
            except Exception:
                pass
        return result

    # ──────────────────────────────────────────────
    #  三层统计
    # ──────────────────────────────────────────────

    def get_layer_summary(self) -> Dict[str, Any]:
        """获取三层架构统计信息"""
        index = self.fs.load_metadata_index()

        # 第一层统计
        layer1_tokens = sum(
            estimate_tokens(json.dumps(m, ensure_ascii=False))
            for m in index.values()
        )

        # 第三层统计
        total_scripts = 0
        total_temp_files = 0
        for skill_id in index:
            total_scripts += len(self.fs.list_scripts(skill_id))
            total_temp_files += len(self.fs.list_temp_files(skill_id))

        return {
            "layer1_metadata": {
                "skill_count": len(index),
                "estimated_tokens_per_skill": (
                    layer1_tokens / len(index) if index else 0
                ),
                "estimated_total_tokens": layer1_tokens,
                "description": "元数据层（front matter），约 100 token/技能",
            },
            "layer2_instruction": {
                "description": "使用说明层（skill.md body），按需加载",
                "on_demand": True,
            },
            "layer3_tools": {
                "total_scripts": total_scripts,
                "total_temp_files": total_temp_files,
                "description": "工具资源层（scripts/ + temp/），后台执行",
                "on_demand": True,
            },
            "total_skills": len(index),
        }

    # ──────────────────────────────────────────────
    #  全量加载（调试用，不推荐生产环境）
    # ──────────────────────────────────────────────

    def load_full(self, skill_id: str) -> Dict[str, Any]:
        """加载技能完整信息（三层全部加载，仅调试用）

        生产环境应分层加载以节省上下文。
        """
        meta, body, scripts, temp_files = self.fs.read(skill_id)
        return {
            "skill_id": skill_id,
            "metadata": meta,
            "instruction": body,
            "instruction_tokens": estimate_tokens(body),
            "scripts": scripts,
            "temp_files": temp_files,
            "layer": "all",
        }
