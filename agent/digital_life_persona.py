"""
DigitalLife Persona 与辅助方法 Mixin

从 digital_life.py 提取的懒加载、人格、离线响应、状态文本等方法。

期望宿主类提供以下属性:
- _v2_lifetrace, _v2_persona, _v2_distillation: bool
- _lifetrace_initialized, _persona_initialized, _distillation_initialized: bool
- _config, _current_mode, _interaction_count
- _trace_recorder, _memory_retriever
- _persona_model, _persona_injector, _persona_extractor
- _behavior: BehaviorController
- body: BodySensor
- _llm: LLMService
- _injector: PromptInjector
"""

import os
import json
import uuid
import time
import logging
from typing import Optional
from agent.logging_utils import log_dict

logger = logging.getLogger(__name__)

def _trace_id():
    """生成 trace_id"""
    return uuid.uuid4().hex[:16]


def _skill_pack_cache_key(pack) -> tuple:
    """技能段的缓存键：`(line_id, mode, allowed)`

    【为什么"不限制"统一收敛成一个键】不限制时注入集完全由**全局** enabled_ids
    决定，与是哪条线无关（未装线 / 本线没声明技能 / 主线停用，产物必然相同），
    故合并成同一键，避免无意义地多存几份。
    【为什么 pack 为 None 也走同一键】None = 技能包不可用 = 不限制（fail-soft），
    与"未装线"是可互换的口径。
    """
    if pack is None or getattr(pack, "unrestricted", True):
        return ("*", "unrestricted")
    return (pack.line_id, pack.mode, tuple(pack.allowed))



class DigitalLifePersonaMixin:
    """DigitalLife 人格/辅助方法 (Mix-in)"""

    # ── 工具/技能状态文本缓存 ──
    _cached_tool_status = None
    #: 技能段缓存：`{(line_id, mode, allowed): (文本, 实际注入的 id)}`。
    #: 【变易·2026 技能包】它不再是"一个字符串"——技能段是身份相关的，必须按本线
    #: 技能包分键，否则切线的第一次调用会拿到上一条线的缓存（见 `_build_skill_instructions`）。
    #: **置 None 依旧表示"清空"**（`_invalidate_status_cache` 与既有测试的用法不变）。
    _cached_skill_instructions = None

    # ── persona 技能：**只有有序 id，没有提示词文本** ──
    # 【2026-10-19 · 单源化收尾】正文的唯一事实源 = `data/skills_repo/<id>/skill.md`
    # 的 front matter `persona:`（`SkillRegistry.get_persona()`）。此处只保留
    # **id 与顺序**：顺序必须稳定，注入文本才可复现（`skillpack.filter()` 的保序
    # 语义依赖它，见 agent/lines/skillpack.py）。
    # 读不到正文时的处置：**跳过该段并在日志里告警**（不静默、也不伪造兜底文本）。
    _PERSONA_SKILL_IDS = (
        "self_reflection",
        "memory_summary",
        "emotion_expression",
        "proactive_suggestion",
        "context_aware",
        "safety_guard",
        "voice_interaction",
    )

    # ════════════════════════════════════════════════════════
    # P5 懒加载：LifeTrace / Persona / Distillation
    # ════════════════════════════════════════════════════════

    def _ensure_lifetrace(self):
        """P5 懒加载：确保 LifeTrace 系统已初始化"""
        if not getattr(self, '_v2_lifetrace', False):
            return False
        if getattr(self, '_lifetrace_initialized', False):
            return True

        logger.info(log_dict({'module_name': 'digital_life_persona', 'action': 'lifetrace', 'msg': '[P5] 首次访问 LifeTrace，执行懒加载初始化...'}))
        start = time.time()
        try:
            from lifetrace import TraceRecorder, MemoryRetriever
            lifetrace_cfg = self._config.get("lifetrace", {})
            self._trace_recorder = TraceRecorder(
                data_dir=lifetrace_cfg.get("data_dir", "./data/lifetrace")
            )
            self._memory_retriever = MemoryRetriever(
                self._trace_recorder.source_tree,
                self._trace_recorder.topic_tree,
                self._trace_recorder.global_tree,
            )
            self._lifetrace_initialized = True
            elapsed = (time.time() - start) * 1000
            logger.info("[P5] LifeTrace 系统初始化完成，耗时: %.2fms", elapsed)
            self._record_perf("lifetrace", elapsed)
            return True
        except Exception as e:
            logger.error("[P5] LifeTrace 懒加载初始化失败: %s", e)
            self._v2_lifetrace = False
            self._trace_recorder = None
            self._memory_retriever = None
            return False

    def _ensure_persona(self):
        """P5 懒加载：确保 Persona 系统已初始化"""
        if not getattr(self, '_v2_persona', False):
            return False
        if getattr(self, '_persona_initialized', False):
            return True

        logger.info(log_dict({'module_name': 'digital_life_persona', 'action': 'persona', 'msg': '[P5] 首次访问 Persona，执行懒加载初始化...'}))
        start = time.time()
        try:
            from persona import PersonaModel, PersonaInjector
            persona_cfg = self._config.get("persona", {})
            self._persona_model = PersonaModel(
                persona_path=persona_cfg.get("persona_path")
            )
            self._persona_injector = PersonaInjector(self._persona_model)
            self._persona_initialized = True
            elapsed = (time.time() - start) * 1000
            logger.info("[P5] Persona 系统初始化完成，耗时: %.2fms", elapsed)
            self._record_perf("persona", elapsed)
            return True
        except Exception as e:
            logger.error("[P5] Persona 懒加载初始化失败: %s", e)
            self._v2_persona = False
            self._persona_model = None
            self._persona_injector = None
            return False

    def _ensure_distillation(self):
        """P5 懒加载：确保 Distillation 系统已初始化"""
        if not getattr(self, '_v2_distillation', False):
            return False
        if getattr(self, '_distillation_initialized', False):
            return True

        logger.info(log_dict({'module_name': 'digital_life_persona', 'action': 'distillation', 'msg': '[P5] 首次访问 Distillation，执行懒加载初始化...'}))
        start = time.time()
        try:
            from persona import PersonalityPreferenceExtractor
            distillation_cfg = self._config.get("distillation", {})
            self._persona_extractor = PersonalityPreferenceExtractor(
                data_dir=distillation_cfg.get("data_dir", "./data/persona")
            )
            self._distillation_initialized = True
            elapsed = (time.time() - start) * 1000
            logger.info("[P5] Distillation 系统初始化完成，耗时: %.2fms", elapsed)
            self._record_perf("distillation", elapsed)
            return True
        except Exception as e:
            logger.error("[P5] Distillation 懒加载初始化失败: %s", e)
            self._v2_distillation = False
            self._persona_extractor = None
            return False

    # ── LifeTrace 上下文 ──

    def _get_lifetrace_context(self, user_input: str) -> str:
        """从 LifeTrace 获取相关记忆上下文"""
        if not getattr(self, '_v2_lifetrace', False) or not getattr(self, '_trace_recorder', None):
            return ""
        mr = getattr(self, '_memory_retriever', None)
        if not mr:
            return ""

        context_parts = []
        try:
            tr = self._trace_recorder
            summary = tr.global_tree.load_summary()
            if summary:
                context_parts.append("## 长期记忆摘要\n%s" % summary)

            related = mr.retrieve(query=user_input, limit=5)
            if related:
                context_parts.append("## 相关记忆")
                for mem in related:
                    context_parts.append("- %s" % getattr(mem, 'content', '')[:100])

            recent = tr.get_recent_chat(limit=3)
            if recent:
                context_parts.append("## 最近对话")
                for node in recent:
                    metadata = getattr(node, 'metadata', {})
                    role = metadata.get('role', 'unknown')
                    content = getattr(node, 'content', '')
                    context_parts.append("%s: %s" % (role, content[:100]))
        except Exception as e:
            logger.warning("LifeTrace 检索失败: %s", e)

        return "\n\n".join(context_parts) if context_parts else ""

    # ── 人格蒸馏 ──

    def _run_persona_distillation(self):
        """执行人格蒸馏：从历史对话中学习用户偏好"""
        if not getattr(self, '_v2_distillation', False):
            return
        extractor = getattr(self, '_persona_extractor', None)
        tr = getattr(self, '_trace_recorder', None)
        if not extractor or not tr:
            return

        logger.info("开始人格蒸馏（交互 #%d）", getattr(self, '_interaction_count', 0))
        try:
            recent_chat = tr.get_recent_chat(limit=50)
            if len(recent_chat) < 5:
                logger.debug(log_dict({'module_name': 'digital_life_persona', 'action': 'log', 'msg': '对话数据不足，暂不执行批量蒸馏'}))
                return
            conversation = []
            for node in recent_chat:
                metadata = getattr(node, 'metadata', {})
                conversation.append({
                    "role": metadata.get('role', 'unknown'),
                    "content": getattr(node, 'content', ''),
                    "timestamp": metadata.get('timestamp', '')
                })
            extractor.extract_from_conversation(conversation)
            logger.info(log_dict({'module_name': 'digital_life_persona', 'action': 'log', 'msg': '人格蒸馏完成！偏好已更新'}))
        except Exception as e:
            logger.error("人格蒸馏失败: %s", e, exc_info=True)

    def get_preferences_report(self) -> dict:
        """获取当前学习到的用户偏好报告"""
        ext = getattr(self, '_persona_extractor', None)
        if getattr(self, '_v2_distillation', False) and ext:
            return ext.export_preferences()
        return {"enabled": False}

    def get_preferences_prompt(self) -> str:
        """获取基于用户偏好的人格提示词"""
        ext = getattr(self, '_persona_extractor', None)
        if getattr(self, '_v2_distillation', False) and ext:
            return ext.generate_personality_prompt()
        return ""

    # ════════════════════════════════════════════════════════
    # 响应构建
    # ════════════════════════════════════════════════════════

    def _build_offline_response(self, user_input: str) -> str:
        """离线/无 LLM 时的本地响应"""
        mode = getattr(self, '_current_mode', None)
        behavior = getattr(self, '_behavior', None)
        profile = behavior.profile if behavior else None

        if mode and profile:
            from agent.behavior_controller import BehaviorMode
            if mode != BehaviorMode.NORMAL:
                prefix = "（轻量模式）" if getattr(profile, 'use_lightweight_logic', False) else ""
                return f"{prefix}{profile.description}\n\n{profile.suggestion}"

        identity = ""
        pm = getattr(self, '_persona_model', None)
        if getattr(self, '_v2_persona', False) and pm:
            identity = pm.get_identity()

        ul = user_input.lower()
        if any(kw in ul for kw in ["你好", "嗨", "hi", "hello", "在吗"]):
            name = identity.get('identity', '云枢') if identity else '云枢'
            return f"你好！我是{name}。有什么我可以帮你的吗？"
        if any(kw in user_input for kw in ["你怎么样", "你好吗", "感觉如何", "状态", "身体"]):
            body = getattr(self, 'body', None)
            health = body.get_health_report() if body else "当前未连接传感器"
            return f"让我感受一下我的身体…\n\n{health}"
        if "帮助" in ul or "help" in ul:
            v2_info = "（V2增强版）" if getattr(self, '_v2_lifetrace', False) else ""
            return (
                f"我是来自网天的云枢 {v2_info}，你的数字生命伙伴。我可以：\n"
                "  * 和你聊天、讨论问题\n"
                "  * 感知我的身体状态（CPU、内存、电池等）\n"
                "  * 根据身体状况调整行为模式\n"
                "  * 记住我们的对话\n\n"
                "试试问 '你怎么样？' 或 '检查身体' 来了解我的状态。"
            )

        label = getattr(profile, 'label', '正常') if profile else '正常'
        return (
            "你好。我现在处于%s状态。\n"
            "（提示：当前未配置 LLM API，我的对话能力受限。"
            "请设置 LLM_API_KEY 环境变量让我变得更强。）" % label
        )

    def _build_reject_response(self, reason: str, readings: list) -> str:
        """当我不适合执行任务时，坦诚地拒绝"""
        behavior = getattr(self, '_behavior', None)
        profile = behavior.profile if behavior else None
        lines = [
            "抱歉，我现在的状态不太适合执行这个任务。",
            "",
            "原因：%s" % reason,
            "",
            "目前的身体状况：",
        ]
        for r in readings:
            d = r.to_dict() if hasattr(r, 'to_dict') else r
            lines.append("- %s" % d.get('description', str(d)))
        lines.extend(["", profile.suggestion if profile else "请稍后再试。"])
        return "\n".join(lines)

    # ════════════════════════════════════════════════════════
    # 身体/工具状态
    # ════════════════════════════════════════════════════════

    def _build_body_status(self, readings: list) -> str:
        """构建身体状态描述"""
        if not readings:
            return "我感觉很好，一切正常。"
        inj = getattr(self, '_injector', None)
        reading_dicts = [r.to_dict() for r in readings]
        result = inj.inject(reading_dicts) if inj else str(reading_dicts)

        behavior = getattr(self, '_behavior', None)
        if behavior:
            profile = behavior.profile
            result += "\n当前行为模式：%s — %s" % (profile.label, profile.description)
            if getattr(behavior, '_reasons', None):
                result += "\n触发原因：%s" % '；'.join(behavior._reasons)
        if len(result) > 800:
            result = result[:800] + "...（身体状态较长，已截断）"
        return result

    def _invalidate_status_cache(self):
        """工具/技能状态变化时调用此方法清除缓存

        技能段缓存是"按线分键"的字典（见 `_build_skill_instructions`），这里整体置
        None 即等价于清空全部键 —— 语义与旧的单槽位缓存一致，调用方无需改。
        """
        self._cached_tool_status = None
        self._cached_skill_instructions = None

    def _build_tool_status_text(self, expose_tools: bool = True,
                                tool_defs: list | None = None) -> str:
        """构建工具/技能状态文本，供系统提示词使用（带缓存）。

        【口径】工具侧渲染的是**本轮要下发的工具集**（名字 + 个数，见 B1）；技能侧仍是
            启用/禁用清单（技能不参与 `tools=` 下发，两者口径本来就不同，不合并计数）。

        Args:
            expose_tools: 本回合是否会向模型**下发** `tools` 定义。
                `False` 时不能宣传工具（详见 `agent/tools_prompt_guard.py` 的实测根因）：
                提示词宣告"你有工具"而请求不带 `tools`，上游 DeepSeek 只能退回
                DSML 文本协议表达调用意图，标记被当正文返回 ⇒ 用户可见泄漏
                （对照实验：清空本段 ⇒ 上游改为纯文本推辞，不再吐标记）。

            tool_defs: 本回合**真正要下发**的那一份 tool_defs（`get_tool_defs()` 的
                返回值）。给了就按它渲染宣告行（宣告值 = 下发值，同源）；不给
                （`orchestrator._call_llm` / `_call_llm_v2` 的现状）则自行按
                `resolve_dispatch_tool_defs()` 走与出网口同一套白名单步骤解析。

        【不易】`False` 分支返回的文案刻意**不含** `【工具】` 子串：
            `tools_prompt_guard.prompt_advertises_tools()` 以该子串为判定标记，
            含了就会被误判成"仍在宣传"，导致重复中和 + 噪声告警。
        【不易·B1】工具数**只**由当轮下发集渲染（`tools_prompt_guard.render_tool_advert_line`）：
            修复前这里写的是注册表全量（`list_tools()` 的条数，生产上 86），而模型
            真正拿到的是主线白名单（生产上 26）—— 宣告 86、下发 26 正是审计 E6 的口径分裂。
            任何"另外数一遍工具"的写法（注册表条数 / yaml 文件数 / 路由日志计数）都不再使用。
        【变易】缓存仍是单槽位：两个分支的产物不同，但本方法的调用点每回合只取一种口径，
            且 `expose_tools` 只在本回合内固定，故不会串台。
            显式传入 `tool_defs` 时**既不读也不写缓存**：那是调用方专属口径，
            塞进单槽位会污染默认分支的下一次渲染。
        """
        if not expose_tools:
            return ("本轮未向模型暴露任何工具（本轮不提供工具调用能力），"
                    "请直接用自然语言回答用户。")
        _explicit_defs = tool_defs is not None
        if not _explicit_defs and self._cached_tool_status is not None:
            return self._cached_tool_status

        parts = []
        try:
            from agent.tools_prompt_guard import (
                render_tool_advert_line as _render_advert,
                resolve_dispatch_tool_defs as _resolve_defs,
            )
            if tool_defs is None:
                tool_defs = _resolve_defs(self._get_enabled_tools_whitelist())
            parts.append(_render_advert(tool_defs))
        except Exception:
            parts.append("【工具】状态未知")

        try:
            all_skills = {}
            # 【2026-12-24 双轨启停对齐】技能启停清单改走 SkillRegistry.as_legacy_rows()
            #   （主轨优先、文件轨补位）。原先直读 legacy data/skills.json：该快照不再随
            #   技能中心启停更新 ⇒ 模型看到的「【技能】已启用/已禁用」与真实状态相反。
            try:
                from agent.skills_mgmt.registry import SkillRegistry
                try:
                    from agent.state_manager import get_skills_mgmt_service
                    _reg = SkillRegistry(service=get_skills_mgmt_service())
                except Exception:  # noqa: BLE001
                    _reg = SkillRegistry()
                for s in (_reg.as_legacy_rows() or []):
                    sid = str(s.get("id") or "")
                    if sid:
                        all_skills[sid] = {"name": s.get("name", sid),
                                           "enabled": bool(s.get("enabled", True))}
            except Exception:  # noqa: BLE001 注册表读不到就退回空表（不阻断提示词）
                pass
            try:
                from agent.extensions.store import ExtensionStore
                from agent.extensions.base import ExtensionType
                ext_store = ExtensionStore()
                for ext_type in (ExtensionType.SKILL,):
                    for ext in ext_store.list_all(ext_type):
                        eid = ext.get("ext_id", "")
                        if eid and eid not in all_skills:
                            all_skills[eid] = {
                                "name": ext.get("name", eid),
                                "enabled": ext.get("status") in ("enabled", "installed"),
                            }
            except Exception:
                pass
            if all_skills:
                enabled = [s["name"] for s in all_skills.values() if s["enabled"]]
                disabled = [s["name"] for s in all_skills.values() if not s["enabled"]]
                if enabled:
                    parts.append("【技能】已启用(%d): %s" % (len(enabled), ", ".join(enabled)))
                if disabled:
                    parts.append("【技能】已禁用(%d): %s" % (len(disabled), ", ".join(disabled)))
        except Exception:
            pass

        # expand_context 已并入 search_memory(scope="vector")（第 0 档合并，2026-09-17）
        parts.append("💡 当你觉得当前上下文信息不足时，可以用 search_memory(scope=\"vector\") 从记忆库检索更多相关内容。")
        result = "\n".join(parts) if parts else "（暂无工具/技能配置）"
        if not _explicit_defs:
            self._cached_tool_status = result
        return result

    def _skill_persona(self, skill_id: str) -> str:
        """取一条技能的 persona 注入文本（唯一来源：skill.md front matter）

        【为什么不再有回退表】回退表曾是"人格不会突然消失"的保险，但它同时是
        **第二份事实源**：改了 skill.md 却忘了改表，注入内容就会随部署路径悄悄变化
        （单测能钉住，但钉住的是"两份必须一致"，而不是"只有一份"）。
        现在改成"缺失 ⇒ 跳过该段并告警"：宁可少一段、且**在日志里看得见**，
        也不静默拿一份可能已过期的文本顶上。
        """
        try:
            from agent.skills_mgmt.registry import SkillRegistry
            text = SkillRegistry().get_persona(skill_id)
            if text and text.strip():
                return text
            self._warn_missing_persona(skill_id, "persona 为空")
        except Exception as e:  # noqa: BLE001 文件轨读不到不得阻断提示词构建
            self._warn_missing_persona(skill_id, f"{type(e).__name__}: {e}")
        return ""

    def _warn_missing_persona(self, skill_id: str, why: str) -> None:
        """同一 (进程, 技能) 只告警一次 —— 缺正文是数据问题，别在每轮提示词构建里刷屏"""
        seen = getattr(self, "_warned_missing_persona", None)
        if not isinstance(seen, set):
            seen = set()
            self._warned_missing_persona = seen
        if skill_id in seen:
            return
        seen.add(skill_id)
        logger.warning("[persona] 技能 %s 缺少 persona 正文（该段已跳过）: %s",
                       skill_id, why)

    def _is_skill_enabled(self, skill_id: str) -> bool:
        """检查指定技能是否已启用（统一读主轨/文件轨，不再直接读 data/skills.json）"""
        try:
            from agent.skills_mgmt.registry import SkillRegistry
            return SkillRegistry().is_enabled(skill_id)
        except Exception:
            return True

    def _current_skill_pack(self):
        """本线技能包（未装线 / 任何异常 ⇒ None = 不限制）

        【为什么这里还要兜一层】`agent.lines.integration.line_skill_pack()` 自身
        永不抛；这一层兜的是"连 import 都失败"的极端情况 —— 技能段进的是系统
        提示词，绝不能让"装线"这件事打断对话（与装配侧同纪律）。
        """
        try:
            from agent.lines.integration import line_skill_pack
            return line_skill_pack()
        except Exception as e:  # noqa: BLE001 技能包不可用不得阻断对话
            logger.warning("[persona] 技能包不可用（按不限制处理）: %s", e)
            return None

    def _build_skill_instructions(self) -> str:
        """根据已启用的技能 + **本线技能包**构建系统提示词的技能段（按线分键缓存）。

        启用源统一走 SkillRegistry（主轨 + 文件轨 front matter），不再直接
        读 legacy data/skills.json；**本线允许的范围**走 `line_skill_pack()`
        （L2 档案的 `skills:` 声明，判定见 `agent/lines/skillpack.py`）。
        未装线 / 本线未声明技能 ⇒ 不限制，行为与接上本判定之前**逐字一致**。

        【不易·缓存必须按技能包签名分键】技能段是**身份相关**的：同一条线上
        "本线允许哪些技能"不同，产出的文本就不同。单槽位缓存会让"切换主线后的
        第一次调用"直接命中上一条线的缓存并原样返回（命中即 return，连 enabled
        都不再查）—— 那正是本任务最容易漏的幽灵缺陷。故缓存是
        `{((line_id, mode, allowed), 启用的身份技能元组): (文本, 实际注入的 id)}` 的字典；
        启用集进键（2026-12-24 QuickNote 128）：技能中心关闭身份技能后下一次调用立刻不再注入，
        不再等进程重启。
        置 None 仍是"清空"（`_invalidate_status_cache` 与既有测试的用法不变）。

        【不易·`_loaded_skill_ids` 必须等于**实际注入**的 id】`orchestrator` 拿它
        做幻觉校验（宣称用了某技能、但它没进提示词 ⇒ 判幻觉）。故：只报告真正
        拼进去的 id（被本线过滤掉的不算），且缓存命中路径也要回填 —— 否则会
        留下上一次调用写入的列表，与本次返回的文本不一致。
        """
        pack = self._current_skill_pack()
        cache = self._cached_skill_instructions
        if not isinstance(cache, dict):
            # 兼容旧语义：类默认值 None（以及测试里的 self._cached_skill_instructions
            # = None）都表示"无缓存"，就地重建一份。
            cache = {}
            self._cached_skill_instructions = cache

        # 【2026-12-24 QuickNote 128】启用集必须进缓存键：技能中心启停要在**不重启进程**
        #   的情况下立即生效。此前缓存只按技能包分键，命中路径连 enabled 都不再查 ⇒
        #   关了身份技能仍被拼进系统提示词（直到重启/切线）。这里用共享 SkillsMgmtService
        #   的逐 id 查询（7 个 id ≈ 0.5ms；全量 list_enabled_ids 约 50–80ms/次）。
        enabled_ids: set = set()
        try:
            from agent.skills_mgmt.registry import SkillRegistry

            try:
                from agent.state_manager import get_skills_mgmt_service

                _reg = SkillRegistry(service=get_skills_mgmt_service())
            except Exception:  # noqa: BLE001 取不到共享服务就退回新建
                _reg = SkillRegistry()
            _is_enabled = getattr(_reg, "is_enabled", None)
            if callable(_is_enabled):
                for _sid in self._PERSONA_SKILL_IDS:
                    try:
                        if _is_enabled(_sid):
                            enabled_ids.add(_sid)
                    except Exception:  # noqa: BLE001 单个技能读失败按停用处理（不注入）
                        continue
            else:
                # 兼容只有 list_enabled_ids 的轻量替身（单元测试）
                enabled_ids = set(_reg.list_enabled_ids())
        except Exception:  # noqa: BLE001
            try:
                from agent.skills_mgmt.registry import SkillRegistry

                enabled_ids = set(SkillRegistry().list_enabled_ids())
            except Exception:
                enabled_ids = set()

        key = (_skill_pack_cache_key(pack), tuple(sorted(enabled_ids)))
        hit = cache.get(key)
        if hit is not None:
            text, ids = hit
            self._loaded_skill_ids = list(ids)   # 命中也要回填，否则与文本不一致
            self._record_identity_skill_injection(ids)
            return text

        parts = []
        loaded_ids: list = []
        for sid in self._PERSONA_SKILL_IDS:
            if sid not in enabled_ids:
                continue
            if pack is not None and not pack.allows(sid):
                # 本线没声明它 ⇒ 不注入（技能侧的身份减法落在注入这一步）
                continue
            text = self._skill_persona(sid)
            if not text:
                continue      # 缺正文 ⇒ 不塞空段、也不进 _loaded_skill_ids（幻觉校验基准）
            parts.append(text)
            loaded_ids.append(sid)
        self._loaded_skill_ids = loaded_ids  # [护栏集成] 供 orchestrator 校验幻觉
        result = "\n\n".join(parts)
        cache[key] = (result, tuple(loaded_ids))
        self._record_identity_skill_injection(loaded_ids)
        return result

    def _record_identity_skill_injection(self, skill_ids) -> None:
        """把「身份技能随系统提示词注入」记进技能使用台账（stage=load, source=inject）。

        【为什么必须记】`_PERSONA_SKILL_IDS` 里的 7 个身份技能（情感表达、语音交互、
        自省反思、记忆摘要、主动建议、上下文感知、安全守护）不经过
        `SkillLoader.match` / `load_instruction`，而是由本方法直接拼进系统提示词。
        不记的话技能中心「近 7 日」对它们恒为「未调用」，Owner 会以为能力没在用
        （QuickNote 125，2026-12-24：情感表达/语音交互看不到调用记录）。
        【口径】记的是**真正注入**的 id（`_loaded_skill_ids` 只含正文非空且本线允许的）；
        每次构建（即每次 LLM 调用前）记一次，缓存命中同样记 —— 它们确实每次都被发出。
        extra.channel="identity_prompt" 供 usage_log.stats 区分「身份常驻注入」与
        「语义命中后注入」；best-effort，写失败绝不拖垮提示词构建。
        """
        try:
            from agent.skills_mgmt import usage_log

            for sid in skill_ids or ():
                usage_log.record("load", str(sid), source="inject",
                                 extra={"channel": "identity_prompt"})
        except Exception:  # noqa: BLE001 观测失败不影响提示词
            logger.debug("[persona] 身份技能注入台账写入失败", exc_info=True)

    def _get_enabled_tools_whitelist(self) -> list | None:
        """读取已启用的工具名称列表"""
        config_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'tools_config.json')
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            states = data.get("tool_states", {})
            if not states:
                return None
            disabled = {name for name, e in states.items() if not e}
            if not disabled:
                return None
            from agent.tools import list_tools
            all_tools = [t["name"] for t in list_tools()]
            return [t for t in all_tools if t not in disabled]
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def _set_thinking_mode(self, mode_override: str = None):
        """设置当前思考状态"""
        if mode_override:
            labels = {"idle": "待命", "instinct": "不假思索", "light": "稍加思考",
                      "thinking": "正在思考", "deep": "深度思考"}
            self._thinking_mode = {"mode": mode_override, "label": labels.get(mode_override, "")}
            return

        llm = getattr(self, '_llm', None)
        if not llm:
            self._thinking_mode = {"mode": "instinct", "label": "不假思索"}
            return

        # LLM 对象存在但未配置有效连接（空 provider/key/placeholder），等同无 LLM
        if not llm.provider or not llm.api_key or llm.api_key.startswith('***'):
            self._thinking_mode = {"mode": "instinct", "label": "不假思索"}
            return

        provider = (llm.provider or "").lower()
        model = (llm.model or "").lower()

        if any(k in provider for k in ("ollama", "local", "lm-studio", "llama.cpp", "kobold")):
            self._thinking_mode = {"mode": "light", "label": "稍加思考"}
            return

        deep_kw = ("pro", "ultra", "reasoner", "max", "large",
                   "deepseek-reasoner", "claude-3-5-opus", "claude-4", "gemini-2-ultra",
                   "gpt-4-turbo", "gpt-5", "o1", "o3", "v4-pro")
        if any(k in model for k in deep_kw):
            self._thinking_mode = {"mode": "deep", "label": "深度思考"}
            return

        self._thinking_mode = {"mode": "thinking", "label": "正在思考"}

    # ── 辅助：记录性能 ──

    def _record_perf(self, module: str, elapsed_ms: float):
        """记录模块初始化性能（供 _ensure_* 方法使用）"""
        try:
            from agent.performance_monitor import get_performance_recorder
            get_performance_recorder().record("v2_lazy", module, elapsed_ms)
        except Exception:
            pass
