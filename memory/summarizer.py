"""摘要生成与压缩 — 判断压缩时机、执行压缩、管理摘要链"""

import logging
import os

logger = logging.getLogger(__name__)

#: 首次压缩的 token 预算。推理型模型会把预算大量花在 reasoning 上（实测
#: completion=500 / reasoning=500、content 为空），故失败时用 RETRY_TOKENS 重试一次。
FIRST_TRY_TOKENS = 500
RETRY_TOKENS = 2000
#: 第二次重试仍空时的兜底预算（推理型模型可能把 2000 也全花在 reasoning 上；
#: 2026-12-14 真机实测：首试 2000 给出 829 字符、另一次两次都空）。只在失败路径多花一次调用。
FINAL_RETRY_TOKENS = 4000
#: 合并旧摘要的输出预算（原 600 对推理型模型太紧；空则再试 FINAL_RETRY_TOKENS）
MERGE_TOKENS = 2000

#: 摘要规格开关（2026-12-14 会话上下文重构）：默认开 = 交接级摘要（F 硬清单 + 状态卡）；
#: 置 0/false/no/off ⇒ 回退旧的一句式策略（可回滚）。
SUMMARY_SPEC_ENV = "CP_SUMMARY_SPEC"
_FALSY_VALUES = ("0", "false", "no", "off", "disable", "disabled")

#: 交接级摘要规格：六项硬清单 + 末尾「## 任务状态卡」JSON（F 节要求，不允许模型自由发挥）。
SUMMARY_SPEC_V2 = (
    "请把以下对话压缩成交接级摘要。必须包含以下六项（没有的写「无」），不得省略：\n"
    "1) 原始目标、验收标准与禁止事项；\n"
    "2) 已确认事实与来源；\n"
    "3) 当前进度、已修改范围与测试结果；\n"
    "4) 未完成事项与真正阻塞原因；\n"
    "5) 必须精确保留的 ID、接口、路径与参数；\n"
    "6) 下一步可执行动作。\n"
    "最后单独输出「## 任务状态卡」并紧跟一个 JSON 对象，键：goal, acceptance[], forbidden[], "
    "facts[{claim,source}], progress{done[],modified[],tests[]}, open_items[{item,blocker}], "
    "decisions[{decision,why,rejected[]}], hard_constraints[{type,value,source}], must_keep[], "
    "entities{paths[],ids[],interfaces[],params[],error_codes[]}。\n"
    "硬性要求：用户明确说「记住/记下/不要忘/remember」的内容必须原样保留；关键路径/错误码/ID 必须逐字保留，"
    "不得改写或省略；不要编造未出现的事实，不确定的写「未知」。"
)

#: 合并摘要规格：旧摘要里仍有效的约束/决策/实体/必须保留内容不可丢。
MERGE_SPEC_V2 = (
    "以下是两份会话摘要（旧 / 新）。请合并为一份完整的交接级摘要：\n"
    "- 保留旧摘要中仍然有效的原始目标、验收/禁止、硬约束、已定决策、关键实体与用户必须保留内容，不可丢弃；\n"
    "- 用新摘要更新进度/事实；\n"
    "- 末尾保留「## 任务状态卡」JSON，同名字段取并集或新值覆盖旧值。\n\n旧摘要：\n%s\n\n新摘要：\n%s"
)


def summary_spec_enabled() -> bool:
    raw = os.environ.get(SUMMARY_SPEC_ENV)
    if raw is None:
        return True
    return raw.strip().lower() not in _FALSY_VALUES


SUMMARY_MAX_RATIO_ENV = "CP_SUMMARY_MAX_RATIO"
DEFAULT_SUMMARY_MAX_RATIO = 0.5


def summary_max_ratio() -> float:
    """摘要 token / 被压缩正文 token 的上限比例（0 = 关闭）。

    2026-12-19 Owner 授权代裁（context-summary-verbosity 重开）：短历史下
    spec v2 摘要可能比原文还长（saved_ratio 为负）。上限超了就不落盘
    （memory_manager 记 summary_too_long），免得把好摘要冲掉。
    """
    raw = os.environ.get(SUMMARY_MAX_RATIO_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_SUMMARY_MAX_RATIO
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_SUMMARY_MAX_RATIO
    if value <= 0:
        return 0.0
    return min(value, 1.0)


def _must_keep_block(must_keep) -> str:
    """把「用户明确说记住」的句子拼成 MUST_KEEP 块（空则不加）。"""
    items = [str(x).strip() for x in (must_keep or ()) if str(x or "").strip()]
    if not items:
        return ""
    return ("\n\n【必须原样保留的用户要求 MUST_KEEP（不得删改）】\n"
            + "\n".join("- " + x for x in items))


class Summarizer:
    """对话摘要器

    职责：
    1. 判断是否达到压缩阈值
    2. 调用 LLM 压缩对话为摘要
    3. 管理摘要链的合并
    """

    STRATEGIES = {
        "default": "将以下对话总结为核心要点，保留关键决策、问题和结论。要求简洁准确。",
        "brief": "用一句话概括以下对话的核心内容。",
        "detail": "详细总结以下对话，保留技术细节、代码片段和上下文信息。",
    }

    def __init__(self, llm_service):
        self._llm = llm_service

    def should_compress(self, total_tokens: int, token_limit: int,
                        threshold: float = 0.8) -> bool:
        """判断是否达到压缩阈值

        Args:
            total_tokens: 当前总 Token 数
            token_limit: 上下文窗口上限
            threshold: 触发比例，默认 80%

        Returns:
            True 表示需要压缩
        """
        return total_tokens >= int(token_limit * threshold)

    def compress(self, messages: list[dict], strategy: str = "default", *,
                 prefix: dict = None, must_keep=None) -> str:
        """压缩对话为摘要

        Args:
            messages: 待压缩的消息列表
            strategy: 摘要策略（default/brief/detail）
            prefix: 可选的「本轮对话前缀」（见 agent/chat_prefix.py）。给了就**复用**它：
                system 用对话的 system、messages 用对话真正发出去的那一份、tools 原样带上，
                摘要指令改放**最后一条 user 消息**（前缀逐字相同 ⇒ 前缀缓存可命中）。
                不给（缺省）= 逐字旧行为。

        Returns:
            摘要文本
        """
        if not messages or self._llm is None:
            return ""

        if summary_spec_enabled():
            instruction = self._instruction_v2(strategy)
        else:
            instruction = self.STRATEGIES.get(strategy, self.STRATEGIES["default"])
        instruction += _must_keep_block(must_keep)
        # 【2026-11-08 · 复用对话前缀】实测（docs/handoff §11.71）：
        #   旧路径命中 0/57,385（system 与 tools 都不同，且消息切片起点不同）；
        #   同前缀 + 指令后置命中 87,552/87,701 = 99.8%。
        #   【边界】只有「system+tools+消息切片」三者**全同**才可能命中；只换 system+tools
        #   而切片不动 = 只剩 6,144 token 的 system+tools 块，净成本 +1%（白干）。
        if prefix and prefix.get("messages"):
            augmented = [dict(m) for m in prefix["messages"]]
            augmented.append({"role": "user", "content": instruction})
            text = self._llm.summarize(
                augmented, max_tokens=FIRST_TRY_TOKENS,
                system_prompt=str(prefix.get("system_prompt") or ""),
                tools=prefix.get("tools"))
            if (text or "").strip():
                return text
            logger.warning("[Summarizer] 首次压缩返回空摘要，放大 max_tokens 到 %d 重试一次",
                           RETRY_TOKENS)
            text = self._llm.summarize(
                augmented, max_tokens=RETRY_TOKENS,
                system_prompt=str(prefix.get("system_prompt") or ""),
                tools=prefix.get("tools"))
            if (text or "").strip():
                return text
            logger.warning("[Summarizer] 第二次仍空摘要，再放大 max_tokens 到 %d",
                           FINAL_RETRY_TOKENS)
            return self._llm.summarize(
                augmented, max_tokens=FINAL_RETRY_TOKENS,
                system_prompt=str(prefix.get("system_prompt") or ""),
                tools=prefix.get("tools")) or ""

        # 将策略指令作为首条消息注入
        augmented = [{"role": "system", "content": instruction}, *messages]
        text = self._llm.summarize(augmented, max_tokens=FIRST_TRY_TOKENS)
        if (text or "").strip():
            return text
        # 【2026-10-28】空摘要不能当成功：生产实测 30 次压缩里 22 次（73%）返回 0 字符，
        # 且全部是 completion_tokens == reasoning_tokens（500/500）—— 预算被推理吃满。
        # 这里放大预算重试一次；仍为空则由调用方拒绝落盘（见 memory_manager 的空值守卫）。
        logger.warning("[Summarizer] 首次压缩返回空摘要，放大 max_tokens 到 %d 重试一次",
                       RETRY_TOKENS)
        text = self._llm.summarize(augmented, max_tokens=RETRY_TOKENS)
        if (text or "").strip():
            return text
        logger.warning("[Summarizer] 第二次仍空摘要，再放大 max_tokens 到 %d",
                       FINAL_RETRY_TOKENS)
        return self._llm.summarize(augmented, max_tokens=FINAL_RETRY_TOKENS) or ""

    def _instruction_v2(self, strategy: str = "default") -> str:
        base = SUMMARY_SPEC_V2
        if str(strategy or "default") != "default":
            extra = self.STRATEGIES.get(strategy)
            if extra:
                base = base + "\n补充要求：" + extra
        return base

    def merge_summaries(self, old_summary: str, new_summary: str, must_keep=None) -> str:
        """合并新旧摘要

        Args:
            old_summary: 已有的旧摘要（可能为空）
            new_summary: 新生成的摘要

        Returns:
            合并后的摘要
        """
        if not old_summary:
            return new_summary
        if not new_summary:
            return old_summary
        if self._llm is None:
            return new_summary

        if summary_spec_enabled():
            content = MERGE_SPEC_V2 % (old_summary, new_summary)
        else:
            content = ("已有的摘要：\n" + old_summary + "\n\n新的信息摘要：\n" + new_summary
                       + "\n\n请将两者合并为一份连贯的完整摘要，保留所有重要信息。")
        content += _must_keep_block(must_keep)
        merge_messages = [{"role": "user", "content": content}]
        text = self._llm.summarize(merge_messages, max_tokens=MERGE_TOKENS)
        if (text or "").strip():
            return text
        logger.warning("[Summarizer] 合并摘要返回空，放大 max_tokens 到 %d 重试一次",
                       FINAL_RETRY_TOKENS)
        return self._llm.summarize(merge_messages, max_tokens=FINAL_RETRY_TOKENS) or ""
