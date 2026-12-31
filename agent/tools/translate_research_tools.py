"""翻译与深度研究编排模板工具（P2 2027-01-01）。

- `translate`：封装现有 LLM 配置（`agent.context.session_title.build_llm`）做通用翻译，只输出译文；
  目标语言 zh/en/ja/ko/fr/de/es/ru；不落盘、不改文件。
- `deep_research`：纯函数生成「深度研究编排模板」（子问题拆解 / 检索 / 取证 / 交叉验证 / 报告结构 /
  引用规则），由模型随后按模板调用 web_search / web_extract / fan_out / write_file 执行；
  本身不联网、不调 LLM、不写文件。
"""
from __future__ import annotations

import re
from typing import Any

from agent import tools as _tools

_LANGS = {"zh": "中文", "en": "English", "ja": "日本語", "ko": "한국어",
          "fr": "français", "de": "Deutsch", "es": "español", "ru": "русский"}
_MAX_TRANSLATE_CHARS = 6000
_MAX_TOPIC_CHARS = 500
_TRANSLATE_SYSTEM = (
    "你是专业翻译引擎。只输出译文：不要解释、不要加引号/前缀/‘译文：’标签；"
    "保留原有换行、Markdown、代码块、URL、数字与专有名词。目标语言：{lang}。"
)


def _err(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "error": message}


def _build_llm():
    from agent.context import session_title as _title
    return _title.build_llm(timeout=30)


_DEPTHS = {"quick": {"sub": "1-2", "sources": "2-3"},
           "standard": {"sub": "3-5", "sources": "4-6"},
           "deep": {"sub": "5-8", "sources": "6-10"}}


def register_all(dl: Any = None) -> None:  # noqa: ARG001
    @_tools.register(
        "translate",
        "把一段文本翻译成目标语言（zh/en/ja/ko/fr/de/es/ru）。只输出译文（保留格式、代码与专有名词）；需要可用的 LLM 配置。Translate text between languages",
        schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要翻译的文本（最多 6000 字符）"},
                "target": {
                    "type": "string",
                    "enum": ["zh", "en", "ja", "ko", "fr", "de", "es", "ru"],
                    "description": "目标语言，默认 en",
                },
            },
            "required": ["text"],
        },
    )
    def _translate(**kwargs):
        text = str(kwargs.get("text") or "").strip()
        target = str(kwargs.get("target") or "en").strip().lower()
        if not text:
            return _err("bad_text", "没有可翻译的文本")
        if target not in _LANGS:
            return _err("bad_target", "target 只支持 zh/en/ja/ko/fr/de/es/ru")
        if len(text) > _MAX_TRANSLATE_CHARS:
            return _err("text_too_long", "文本过长（最多 %d 字符）" % _MAX_TRANSLATE_CHARS)
        try:
            engine = _build_llm()
        except Exception:  # noqa: BLE001
            engine = None
        if engine is None:
            return _err("llm_unavailable", "翻译不可用（没有可用的 LLM 配置）")
        max_tokens = min(4000, max(512, len(text) * 2))
        try:
            try:
                reply = engine.chat(
                    [{"role": "user", "content": text}],
                    system_prompt=_TRANSLATE_SYSTEM.format(lang=_LANGS[target]),
                    max_tokens=max_tokens, temperature=0.1,
                    extra_body={"thinking": {"type": "disabled"}},
                )
            except TypeError:
                reply = engine.chat(
                    [{"role": "user", "content": text}],
                    system_prompt=_TRANSLATE_SYSTEM.format(lang=_LANGS[target]),
                    max_tokens=max_tokens, temperature=0.1,
                )
        except Exception:  # noqa: BLE001
            return _err("translate_failed", "翻译服务返回错误")
        out = str(reply or "").strip()
        for prefix in ("译文：", "译文:", "翻译：", "翻译:", "Translation:", "translation:"):
            if out.startswith(prefix):
                out = out[len(prefix):].strip()
                break
        if not out:
            return _err("translate_failed", "翻译没有返回文本")
        return {"ok": True, "text": out[:8000], "target": target}

    @_tools.register(
        "deep_research",
        "生成深度研究编排模板：给定主题/depth/language，返回子问题拆解、检索与取证步骤、交叉验证要求、报告结构与引用规则；随后按模板用 web_search/web_extract/fan_out/write_file 执行。Build a deep-research orchestration template",
        schema={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "研究主题（最多 500 字符）"},
                "depth": {
                    "type": "string",
                    "enum": ["quick", "standard", "deep"],
                    "description": "研究深度：quick / standard / deep，默认 standard",
                },
                "language": {
                    "type": "string",
                    "enum": ["zh", "en"],
                    "description": "模板语言：zh / en，默认 zh",
                },
            },
            "required": ["topic"],
        },
    )
    def _deep_research(**kwargs):
        topic = str(kwargs.get("topic") or "").strip()
        if not topic:
            return _err("bad_topic", "请提供研究主题（topic）")
        if len(topic) > _MAX_TOPIC_CHARS:
            return _err("topic_too_long", "研究主题过长（最多 %d 字符）" % _MAX_TOPIC_CHARS)
        depth = str(kwargs.get("depth") or "standard").strip().lower()
        if depth not in _DEPTHS:
            return _err("bad_depth", "depth 只支持 quick / standard / deep")
        lang = str(kwargs.get("language") or "zh").strip().lower()
        if lang not in ("zh", "en"):
            return _err("bad_language", "language 只支持 zh / en")
        slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", topic).strip("-")[:40] or "topic"
        plan = _DEPTHS[depth]
        if lang == "zh":
            steps = [
                "1. 明确范围与假设：写下要回答的子问题、时间范围与已知未知（不编造事实）。",
                "2. 子问题拆解：拆成 %s 个子问题；需要并行时用 fan_out 派子代理，每个子任务同样遵守证据规则。" % plan["sub"],
                "3. 检索：用 web_search 多查询（中英文关键词/站点限定/时间限定）；记录实际 query。",
                "4. 取证：对候选来源用 web_extract 读取正文，记录 title/url/发布日期/作者/关键原文。",
                "5. 交叉验证：关键结论至少 %s 个独立来源互相印证；冲突时并列分歧与各自证据。" % plan["sources"],
                "6. 落盘：用 write_file 写入 %s；每条事实性断言就近标注来源 URL。" % ("reports/research-%s.md" % slug),
                "7. 自检：检查引用可达、日期/数字无误、未验证处显式标注「未验证」。",
            ]
            sections = ["摘要", "关键发现（带引用）", "证据表（claim / evidence / source / date）", "分歧与不确定性", "结论与建议", "来源清单", "附录：检索 queries"]
            constraints = ["不编造 URL、数字或引文；无法验证的结论标注「未验证」",
                           "优先一手来源（官方文档/论文/公告），二手报道需回溯原文",
                           "每个子代理必须返回证据与来源链接，否则不得写入报告",
                           "deep 深度使用 fan_out 并行，quick 只做最少检索",
                           "报告落盘后向用户汇报路径与摘要"]
        else:
            steps = [
                "1. State scope and assumptions, sub-questions, time range, known/unknown (no invented facts).",
                "2. Decompose into %s sub-questions; use fan_out for parallel subagents with the same evidence rules." % plan["sub"],
                "3. Search with web_search using multiple queries (EN/ZH keywords, site/time filters); record actual queries.",
                "4. Extract with web_extract; record title/url/published date/author/key passages.",
                "5. Cross-check: corroborate key claims with at least %s independent sources; surface conflicts." % plan["sources"],
                "6. Write reports/research-%s.md with write_file; cite a source URL next to each factual claim." % slug,
                "7. Self-check citations, dates, numbers; mark anything unverified as 'unverified'.",
            ]
            sections = ["Summary", "Key findings (with citations)", "Evidence table (claim / evidence / source / date)", "Conflicts and uncertainty", "Conclusions and recommendations", "Source list", "Appendix: search queries"]
            constraints = ["Never fabricate URLs, numbers, or quotations; mark unverified claims",
                           "Prefer primary sources (official docs/papers/announcements); trace secondary reports to originals",
                           "Each subagent must return evidence and links or it is excluded from the report",
                           "Use fan_out for deep depth; quick depth uses minimal searches",
                           "Report the file path and a short summary after writing"]
        return {"ok": True, "topic": topic, "depth": depth, "language": lang,
                "output_path": "reports/research-%s.md" % slug,
                "steps": steps, "report_sections": sections, "constraints": constraints,
                "execution_note": "模板本身不联网/不调 LLM；请按 steps 调用 web_search / web_extract / fan_out / write_file 执行。"}


__all__ = ["register_all"]
