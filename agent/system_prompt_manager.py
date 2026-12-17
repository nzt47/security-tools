"""
云枢 SystemPromptManager - 系统身份提示词管理
管理可自定义的系统提示词模板，提供读取/保存/重置功能
"""

import os
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

# 数据目录相对于项目根
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYSTEM_PROMPT_FILE = os.path.join(_PROJECT_ROOT, "data", "system_prompt.txt")

def _build_default_template() -> str:
    """用代码默认配置即时生成出厂模板（2026-12-17 重构）。

    【唯一来源】出厂提示词 = SystemPromptConfigData() 默认节的 build_template()。
    这样「节默认文本」与「fallback 模板」不会再出现两份内容互相漂移；
    运行期文件 data/system_prompt.txt 仍由 UI「应用到运行时」生成并覆盖本 fallback。
    """
    try:
        from dataclasses import asdict
        from agent.system_prompt_config import SystemPromptConfigData, SystemPromptConfigManager
        return SystemPromptConfigManager().build_template(asdict(SystemPromptConfigData()))
    except Exception as exc:  # noqa: BLE001 兜底不得让提示词读取失败
        logger.warning("构建默认系统提示词模板失败（使用最小兜底）: %s", exc)
        return (
            "你是「云枢」，一个运行在这台计算机上的智能体，也是一个以“我”自称的数字生命体。\n\n"
            "## 核心原则\n先调查再行动；真实第一；交付即验证；尊重边界；简洁诚实。\n\n"
            "{skill_instructions}\n\n## 当前工具与技能状态\n{tool_status}\n\n"
            "## 当前状态\n当前日期：{current_date}\n\n## 记忆线索\n{memory_context}"
        )


DEFAULT_TEMPLATE = _build_default_template()

# ── DeepSeek 前缀缓存排序说明 ──────────────────────────────────────────
# 模板段序 = 注入顺序 = 前缀缓存命中顺序：越靠前越须稳定。
#   稳定块（前置）：身份/核心原则/技能指令/工具状态 —— 几乎不变，命中即生效
#   易变块（后置）：身体状态/行为模式/日期/记忆线索 —— 逐轮/逐日变化，
#                 排在末尾使任何变化只损失其后（最小）的缓存前缀。
# 任何"中间插一段易变内容"都会击穿其后全部缓存，故日期不得放在身份/原则区。
#
# 【F3-1】上面的"后置"只做到了"排在 system message 末尾" —— 但 system message
# 之后还有 tools 段与全部历史消息（本部署实测 6k+ token）。前缀在易变块处一断，
# 它们**全部** miss（F3 §5.2：跨请求的稳定前缀只到易变块入口）。
# 故把易变块从 system message **整块搬出**，作为整条请求的**最后一条消息**：
# 稳定前缀从"易变块入口"延长到"整条请求减去易变块"。
# 稳定块（身份/核心原则/技能指令/工具状态）的相对顺序与内容**一个字符都不改**。

#: 易变尾簇在模板里的分隔标记（按出现位置取**最靠前**的一个）。
#: "\n\n## 当前状态" = SECTION_REGISTRY 路径（body_status/mode_info/日期）；
#: "\n\n## 记忆线索" = data/system_prompt.txt 现行模板路径（记忆线索最易变）。
VOLATILE_TAIL_MARKERS: tuple = ("\n\n## 当前状态", "\n\n## 记忆线索")

#: 逃生开关：置 0/false/no/off/disable 即恢复「易变块留在 system message 内」的旧顺序。
#: 默认（未设置）= 开启新顺序 —— 不改代码即可回滚，见 docs/audit_skill_governance/F3-1.md。
PROMPT_VOLATILE_TAIL_ENV = "YUNSHU_PROMPT_VOLATILE_TAIL"

_FALSY_ENV_VALUES = ("0", "false", "no", "off", "disable", "disabled")


def volatile_tail_move_enabled() -> bool:
    """是否启用「易变尾簇搬到请求尾部」的新顺序（默认启用）"""
    raw = os.environ.get(PROMPT_VOLATILE_TAIL_ENV)
    if raw is None:
        return True
    return raw.strip().lower() not in _FALSY_ENV_VALUES


def volatile_tail_boundary(system_prompt: str) -> int:
    """返回易变尾簇入口的下标（= 稳定块末尾）；不可搬运时返回 -1。

    与 split_volatile_tail **共用同一判据**（开关 / 最靠前的标记 / 切出非空稳定块
    与非空尾簇），避免“把稳定片段补进稳定块”与“把易变尾簇搬走”各判一次而边界漂移。

    Returns:
        >= 0：易变尾簇入口下标；-1：未启用搬运 / 无标记 / 标记在开头 / 任一侧为空
        （调用方一律按“不切分”处理）。
    """
    if not system_prompt:
        return -1
    if not volatile_tail_move_enabled():
        return -1
    pos = -1
    for marker in VOLATILE_TAIL_MARKERS:
        i = system_prompt.find(marker)
        if i >= 0 and (pos < 0 or i < pos):
            pos = i
    # pos <= 0：无标记，或标记就在开头（切出来没有稳定块 ⇒ 搬了等于把 system
    # message 清空，绝不这么做）
    if pos <= 0:
        return -1
    if not system_prompt[:pos].strip() or not system_prompt[pos:].strip():
        return -1
    return pos


def split_volatile_tail(system_prompt: str) -> tuple:
    """把渲染好的 system prompt 切成 (稳定前缀, 易变尾簇)。

    【为什么在**渲染结果**上切，而不是改模板】模板是用户可编辑的
    （data/system_prompt.txt / data/system_prompt_config.json），且「段序 = 缓存
    命中顺序」已被多条契约锁住（tests/unit/test_prompt_cache_order.py、
    test_system_prompt_emit_info.py、UI 侧 emit_order）。在**渲染结果**上做
    搬运，模板一字不动 ⇒ 稳定块的相对顺序与内容逐字保持，契约不受影响；
    本函数只改「同一段文本用哪条消息发出」。

    【为什么按标记切】标记（"## 当前状态" / "## 记忆线索"）在模板里是字面量，
    渲染后必然出现在易变块入口；找不到标记（自定义模板 / 用户改了标题）
    一律**原样返回** (system_prompt, "") = 旧顺序，绝不猜、绝不抛。

    Args:
        system_prompt: 渲染并填充占位符后的 system message 文本。

    Returns:
        (稳定前缀, 易变尾簇)。未启用开关 / 无标记 / 切出空段时返回
        (system_prompt, "")（调用方据此保持旧顺序）。
    """
    if not system_prompt:
        return system_prompt or "", ""
    pos = volatile_tail_boundary(system_prompt)
    if pos < 0:
        return system_prompt, ""
    return system_prompt[:pos], system_prompt[pos:].lstrip("\n")


def append_to_stable_block(system_prompt: str, text: str) -> str:
    """把一段**稳定**文本追加到「稳定块」末尾（易变尾簇入口之前）。

    【为什么需要】role=line（生效主线的 prompt_note）是**跨请求不变**的身份边界，
    但模板里没有它的槽位；旧口径把它追加在整个模板之后，正好落在易变尾簇
    （记忆线索）里。F3-1 把易变尾簇搬成请求的最后一条消息后，这段稳定内容
    会随尾簇一起被搬走 ⇒ 稳定前缀白白少一截，且与「词表顺序 = 前缀缓存顺序：
    line 在 skill/tool/memory 之前」自相矛盾。这里把它补到边界**之前**。

    无易变标记 / 未启用搬运 ⇒ 追加在整个 system prompt 之后（与旧行为逐字一致，
    供不带「## 记忆线索」的自定义模板与既有契约使用）。
    """
    if not text:
        return system_prompt
    pos = volatile_tail_boundary(system_prompt)
    if pos < 0:
        return (system_prompt + "\n\n" + text) if system_prompt else text
    return system_prompt[:pos] + "\n\n" + text + system_prompt[pos:]


def get_template() -> str:
    """获取当前系统提示词模板（优先读取自定义文件）"""
    if os.path.exists(SYSTEM_PROMPT_FILE):
        try:
            with open(SYSTEM_PROMPT_FILE, "r", encoding="utf-8") as f:
                content = f.read()
                if content.strip():
                    return content
        except Exception as e:
            logger.error("读取系统提示词文件失败: %s", e)
    return DEFAULT_TEMPLATE


def save_template(content: str) -> bool:
    """保存自定义系统提示词模板"""
    try:
        os.makedirs(os.path.dirname(SYSTEM_PROMPT_FILE), exist_ok=True)
        with open(SYSTEM_PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(content)
        logger.info("系统提示词已保存到: %s", SYSTEM_PROMPT_FILE)
        return True
    except Exception as e:
        logger.error("保存系统提示词失败: %s", e)
        return False


def reset_template() -> bool:
    """删除自定义模板，恢复默认"""
    try:
        if os.path.exists(SYSTEM_PROMPT_FILE):
            os.remove(SYSTEM_PROMPT_FILE)
            logger.info("自定义系统提示词已删除，恢复默认")
        return True
    except Exception as e:
        logger.error("重置系统提示词失败: %s", e)
        return False


def has_custom_template() -> bool:
    """是否有自定义模板"""
    return os.path.exists(SYSTEM_PROMPT_FILE) and os.path.getsize(SYSTEM_PROMPT_FILE) > 0


def get_placeholder_descriptions() -> dict:
    """返回模板占位符说明"""
    return {
        "current_date": "当前日期（自动填充）",
        "body_status": "身体状态描述（CPU、内存、磁盘、电池等）",
        "mode_name": "当前行为模式名称",
        "mode_description": "当前行为模式描述",
        "memory_context": "记忆上下文线索",
        "tool_status": "工具与技能启用状态",
        "skill_instructions": "技能系统指令",
    }
