"""分身 LLM 解析 —— 让 ``SubagentConfig.model_id`` **真的生效**

【为什么需要这个模块】
    `SubagentConfig` 从第一天就有 ``model_id`` 字段，创建/热更新端点也一直收它，
    但**全仓没有任何消费者**：它只进容器状态 dict、`execute()` 的占位文案与热更新
    变更日志；真跑委派时一律用母体的 ``Yunshu._llm``（`routes_subagent.py`、
    `agent/tools/subagent_tools.py`、`agent/tools/fan_out_tools.py` 三处都这么写）。
    于是"给这个分身配一个便宜/更快/更强的模型"在界面上是个**能填但不生效**的承诺 ——
    这正是本仓最忌讳的那类"字段在、消费者不在"。

    本模块把那条线接上，并且**只接一处**：

        resolution = resolve_subagent_llm(model_id, parent_llm=母体 LLM)

【构造入口（两条，各自边界）】
    1) 同一 provider：模型实例**从母体现有 LLM 派生**（``LLMService.with_model(model)``，
       复用同一 provider/api_key/base_url，只改模型名）；``temperature`` / ``reasoning_effort``
       只在调用面钉住。本模块不读 ``.env``、不碰密钥。
    2) 按次选宿主已配置实例（P2-5）：``resolve_provider_llm`` 接收宿主 ``llm_instances``
       快照（运维配置、api_key 由宿主注入），可跨 provider；**不接受**调用方自带
       base_url/api_key，不读任意密钥。分身声明的 ``llm_override`` 仍走 opt-in + host
       白名单（``CP_SUBAGENT_LLM_ALLOW``）+ 到达端密钥解析（``resolve_cross_provider_llm``）。

【失败语义：不抛，但**绝不静默换模型**】
    ``source`` 三档如实回给调用方（并随委派响应上屏）：
      · ``inherit``              未指定模型（空串 / inherit / parent / 跟随母体），
                                 或**指定的模型正是母体当前模型** ⇒ 直接用母体实例；
      · ``explicit``             指定且成功派生独立实例（影子实例）；
      · ``fallback-after-error`` 指定但派生失败（无母体 LLM / 母体 LLM 不支持换模型 /
                                 派生抛异常）⇒ **回退母体实例并带回 error 原文**。
    "回退仍然跑"是刻意的：一个坏模型名不该让整次委派失败；但**换了模型必须看得见**
    （响应里的 ``llm`` 段、列表页的来源徽章、委派历史），所以 error 一定非空。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

#: 跨 provider 出站 host 白名单（逗号分隔；空 = 关闭）。与回调通道同款 SSRF 口径：
#: base_url 决定"提示词与上下文往哪发"，不设白名单等于允许把内容发到任意主机。
ENV_LLM_ALLOW = "CP_SUBAGENT_LLM_ALLOW"

#: 视为"未指定模型"的取值（大小写不敏感；含中文同义写法，界面直接写"跟随母体"也能被识别）
_INHERIT_SENTINELS: Tuple[str, ...] = ("", "inherit", "parent", "follow", "跟随母体", "-")


#: 分身模块里"模型名取不到"时的**展示占位**（`agent/tools/subagent_tools.py::_model_id`
#: 的兜底返回值，用于状态文案）。它是标签、不是模型名 —— 本模块**不**把它当成生效模型，
#: 否则界面会声称跑着一个并不存在的模型。
_DISPLAY_PLACEHOLDER = "subagent-delegate"


def model_name(llm: Any) -> str:
    """取 LLM 实例的模型名；**取不到返回空串（不猜、不用展示占位）**

    【与 `subagent_tools._model_id` 的关系】候选属性顺序（``model`` → ``model_id`` →
    ``model_name``）与之**一致**（同一个事实只该有一种读法）；区别只有一处，且是刻意的：
    `_model_id` 取不到时返回展示占位 ``subagent-delegate``（给状态文案用），
    而本函数返回空串 —— 本函数的返回值会进"实际生效的模型"这一栏，
    填占位就等于**声称跑着一个并不存在的模型**（实测该占位就是那串字）。
    回归用例：`tests/unit/test_subagent_llm_factory.py::test_model_name_取不到时不猜`。
    """
    if llm is None:
        return ""
    for attr in ("model", "model_id", "model_name"):
        value = getattr(llm, attr, None)
        if isinstance(value, str) and value.strip() and value.strip() != _DISPLAY_PLACEHOLDER:
            return value.strip()
    return ""


def _is_inherit(model_id: Any) -> bool:
    return str(model_id or "").strip().lower() in _INHERIT_SENTINELS


def provider_name(llm: Any) -> str:
    """取 LLM 实例的 provider 名；取不到返回空串（与 ``model_name`` 同口径，不猜）。"""
    if llm is None:
        return ""
    value = getattr(llm, "provider", "")
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class LlmResolution:
    """一次"分身 → LLM"的解析结果（只读；**不含任何密钥**）"""

    llm: Any = None
    """实际要用的 LLM 实例（``inherit`` / ``fallback-after-error`` 时就是母体实例）。"""

    requested: str = ""
    """分身配置里点的模型名（原样回显，便于界面显示"你点的是哪个"）。"""

    model: str = ""
    """**实际生效**的模型名（取自实例本身，不取配置 —— 配置可能没生效）。"""

    source: str = "inherit"
    """``inherit`` | ``explicit`` | ``fallback-after-error`` | ``provider``（见模块 docstring）。"""

    error: str = ""
    """``fallback-after-error`` 时的原因原文；其余档为空串。"""

    temperature: Optional[float] = None
    """实际生效的生成温度；``None`` = **未干预**（执行器默认），不是 0.0。"""

    #: 【2026-12-25 P2-5】推理等级（off/low/high/max）；None = 未干预
    reasoning_effort: Optional[str] = None
    #: 【2026-12-25 P2-5】按次选 provider/实例的来源标注（仅 provider 路径有值）
    provider: str = ""
    #: 【2026-12-25 P2-5】实际生效的宿主实例 id（仅 provider 路径有值）
    instance_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """投影给 HTTP/UI 的字段（**绝不含 llm 对象与任何密钥**）"""
        out: Dict[str, Any] = {
            "requested": self.requested,
            "model": self.model,
            "source": self.source,
            "error": self.error,
            "temperature": self.temperature,
        }
        # additive：未表态时不出现新键（既有契约/测试逐字不变）
        if self.reasoning_effort:
            out["reasoning_effort"] = self.reasoning_effort
        if self.provider:
            out["provider"] = self.provider
        if self.instance_id:
            out["instance_id"] = self.instance_id
        return out


class TemperaturePinnedLLM:
    """把生成温度钉在某个值的 LLM 包装（**只包 chat / chat_stream 一层**）

    【为什么用包装而不是改 LLMService】温度在本仓是 ``chat(..., temperature=...)`` 的
    **逐次调用参数**（`memory/llm_service.py`），执行器调用时用的是缺省值。要让"某个分身
    固定用 0.2"生效，只能在**调用面**注入 —— 不能去改 ``LLMService`` 的默认值：那是
    provider 级全局项，改它等于把母体与所有其它分身的温度一起改了。

    【只碰 temperature】provider / api_key / base_url 仍来自被包装的实例（部署级权威）；
    本类不读配置、不建客户端、不碰密钥。
    【__getattr__ 透传】调用方（执行器、日志、`model_name()`）会读 ``model`` / ``provider``
    等属性；不透明转发会把"实际模型名"读丢（那正是本轮要如实显示的东西）。
    """

    def __init__(self, inner: Any, temperature: float):
        self._inner = inner
        self._temperature = float(temperature)

    @property
    def temperature(self) -> float:
        return self._temperature

    def chat(self, messages: Any, system_prompt: str = "",
             max_tokens: int = 1024, temperature: float = 0.7,
             extra_body: Optional[dict] = None,
             reasoning_effort: Optional[str] = None) -> Any:
        # 【2026-12-25 P2-5】只在调用方真的传了 extra_body/reasoning_effort 时才转给
        # 内层（老替身/老 LLM.chat 没有这两个形参时退回旧调用，不静默换模型）。
        if extra_body is not None or reasoning_effort is not None:
            extra: Dict[str, Any] = {
                "messages": messages, "system_prompt": system_prompt,
                "max_tokens": max_tokens, "temperature": self._temperature,
            }
            if extra_body is not None:
                extra["extra_body"] = extra_body
            if reasoning_effort is not None:
                extra["reasoning_effort"] = reasoning_effort
            try:
                return self._inner.chat(**extra)
            except TypeError as exc:
                if "unexpected keyword" not in str(exc):
                    raise
        return self._inner.chat(messages, system_prompt=system_prompt,
                                max_tokens=max_tokens, temperature=self._temperature)

    def chat_stream(self, messages: Any, system_prompt: str = "",
                    max_tokens: int = 1024, temperature: float = 0.7,
                    on_tool_call: Any = None, tools: Any = None,
                    on_reasoning: Any = None, reasoning_effort: Optional[str] = None,
                    extra_body: Optional[dict] = None) -> Any:
        """流式对话：同样只把温度钉住

        【为什么**不**收 `**kw` 转发】本仓的关键字参数冲突扫描（`scripts/scan_kwarg_conflicts.py`，
        pre-commit HIGH 阻断）把"显式 kwargs + `**dict` 转发"判为 HIGH：一旦上游字典里出现
        同名键，就会 `TypeError: got multiple values for keyword argument`。
        本包装只需要钉温度一个参数，故**只声明已知形参、不转发未知 kwargs** —— 少一个转发点，
        就少一处"上游加参数时这里悄悄炸"的地方（实测该模式被扫描器拦下）。
        """
        # 【2026-12-15】补齐工具/推理透传：工作台流式调用始终带 tools/on_tool_call，
        # 会话级「推理等级」还要带 reasoning_effort/extra_body。原来只声明 temperature，
        # 一旦分身配了 llm_temperature 包装器，chat_stream(tools=...) 会直接 TypeError。
        return self._inner.chat_stream(
            messages, system_prompt=system_prompt, max_tokens=max_tokens,
            temperature=self._temperature, on_tool_call=on_tool_call, tools=tools,
            on_reasoning=on_reasoning, reasoning_effort=reasoning_effort,
            extra_body=extra_body)

    def __getattr__(self, name: str) -> Any:
        # 只在实例属性找不到时走到这里（_inner / _temperature 是实例属性，不会递归）
        return getattr(self._inner, name)


#: 【2026-12-25 P2-5】推理等级枚举（与工作台会话级「推理等级」同口径）
REASONING_EFFORTS: Tuple[str, ...] = ("off", "low", "high", "max")


def normalize_reasoning_effort(value: Any) -> str:
    """把 reasoning_effort 归一到受控枚举；非法/空返回空串（调用方负责报错）。"""
    raw = str(value or "").strip().lower()
    return raw if raw in REASONING_EFFORTS else ""


class ReasoningPinnedLLM:
    """把推理等级钉在调用面的 LLM 包装（【2026-12-25 P2-5】）

    与 TemperaturePinnedLLM 同款：只包 chat / chat_stream 一层，不读配置、不碰密钥、
    provider/base_url 仍来自被包装实例；只把 reasoning_effort 与 thinking 开关注入
    逐次调用。off = 只发 ``extra_body.thinking.type=disabled``；low/high/max = 发
    ``reasoning_effort`` + ``thinking.type=enabled``（与工作台会话级口径一致）。
    """

    def __init__(self, inner: Any, reasoning_effort: str):
        self._inner = inner
        self._reasoning_effort = normalize_reasoning_effort(reasoning_effort)

    @property
    def reasoning_effort(self) -> str:
        return self._reasoning_effort

    def _body(self, extra_body: Optional[dict]) -> dict:
        body = dict(extra_body or {})
        body.setdefault("thinking", {"type": "disabled" if self._reasoning_effort == "off" else "enabled"})
        return body

    def chat(self, messages: Any, system_prompt: str = "",
             max_tokens: int = 1024, temperature: float = 0.7,
             extra_body: Optional[dict] = None) -> Any:
        body = self._body(extra_body)
        effort = None if self._reasoning_effort == "off" else self._reasoning_effort
        try:
            if effort:
                return self._inner.chat(
                    messages, system_prompt=system_prompt, max_tokens=max_tokens,
                    temperature=temperature, reasoning_effort=effort, extra_body=body)
            return self._inner.chat(
                messages, system_prompt=system_prompt, max_tokens=max_tokens,
                temperature=temperature, extra_body=body)
        except TypeError as exc:
            if "unexpected keyword" not in str(exc):
                raise
            # 不支持新形参的老实现：退回旧调用（结果 llm.error 之外的边界，不换模型）
            return self._inner.chat(messages, system_prompt=system_prompt,
                                    max_tokens=max_tokens, temperature=temperature)

    def chat_stream(self, messages: Any, system_prompt: str = "",
                    max_tokens: int = 1024, temperature: float = 0.7,
                    on_tool_call: Any = None, tools: Any = None,
                    on_reasoning: Any = None, reasoning_effort: Optional[str] = None,
                    extra_body: Optional[dict] = None) -> Any:
        body = self._body(extra_body)
        effort = None if self._reasoning_effort == "off" else self._reasoning_effort
        return self._inner.chat_stream(
            messages, system_prompt=system_prompt, max_tokens=max_tokens,
            temperature=temperature, on_tool_call=on_tool_call, tools=tools,
            on_reasoning=on_reasoning, reasoning_effort=effort, extra_body=body)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _pin_temperature(llm: Any, temperature: Optional[float]) -> Any:
    """温度未表态（None）⇒ 原样返回（**身份不变**，便于"没表态"与"表态了"区分）；否则包一层"""
    if temperature is None:
        return llm
    return TemperaturePinnedLLM(llm, temperature)


def _pin_reasoning(llm: Any, reasoning_effort: Any) -> Any:
    """推理等级未表态/非法 ⇒ 原样返回；否则包一层 ReasoningPinnedLLM。"""
    effort = normalize_reasoning_effort(reasoning_effort)
    if not effort:
        return llm
    return ReasoningPinnedLLM(llm, effort)


def resolve_subagent_llm(model_id: Any = "", parent_llm: Any = None,
                        temperature: Optional[float] = None,
                        reasoning_effort: Optional[str] = None) -> LlmResolution:
    """按分身的 ``model_id`` / ``llm_temperature`` 解析出它该用的 LLM（不抛；三档来源见模块 docstring）

    Args:
        model_id: 分身配置里的模型名；空/``inherit``/``跟随母体`` ⇒ 跟随母体。
        parent_llm: 母体当前 LLM（缺省 None ⇒ 无法派生，回 ``fallback-after-error``）。
        temperature: 分身的生成温度；``None`` = 不干预（执行器默认）。
            给了值 ⇒ 返回的实例是 `TemperaturePinnedLLM` 包装（**继承档也包**：
            温度是逐次调用参数，与"用哪个模型实例"是两件事）。

    Returns:
        `LlmResolution`（``temperature`` 为实际生效值；``None`` 表示未干预）。
    """
    requested = str(model_id or "").strip()
    parent_model = model_name(parent_llm)
    effort = normalize_reasoning_effort(reasoning_effort) or None

    if _is_inherit(requested):
        return LlmResolution(llm=_pin_reasoning(_pin_temperature(parent_llm, temperature), effort),
                             requested=requested, model=parent_model, source="inherit",
                             temperature=temperature, reasoning_effort=effort)

    if parent_llm is None:
        return LlmResolution(
            llm=None, requested=requested, model="", source="fallback-after-error",
            error="无母体 LLM 可派生（配置未就绪）：已回退，本次委派不会用指定模型",
            temperature=None, reasoning_effort=effort)

    # 指定的就是母体当前模型 ⇒ 复用母体实例（不为"相同模型"造一个影子，免得来源显示成 explicit）
    if requested == parent_model:
        return LlmResolution(llm=_pin_reasoning(_pin_temperature(parent_llm, temperature), effort),
                             requested=requested, model=parent_model, source="inherit",
                             temperature=temperature, reasoning_effort=effort)

    with_model = getattr(parent_llm, "with_model", None)
    if not callable(with_model):
        return LlmResolution(
            llm=_pin_reasoning(_pin_temperature(parent_llm, temperature), effort),
            requested=requested, model=parent_model,
            source="fallback-after-error", temperature=temperature, reasoning_effort=effort,
            error=("母体 LLM 不支持按模型派生（缺 with_model，见 memory/llm_service.py）："
                   f"已回退到母体模型 {parent_model or '<未知>'}"))

    try:
        child = with_model(requested)
    except Exception as e:  # noqa: BLE001 派生失败不得让委派挂掉（但必须被看见）
        return LlmResolution(
            llm=_pin_reasoning(_pin_temperature(parent_llm, temperature), effort),
            requested=requested, model=parent_model,
            source="fallback-after-error", temperature=temperature, reasoning_effort=effort,
            error=(f"派生模型 {requested} 失败（{type(e).__name__}: {e}）："
                   f"已回退到母体模型 {parent_model or '<未知>'}"))

    return LlmResolution(llm=_pin_reasoning(_pin_temperature(child, temperature), effort),
                         requested=requested, model=model_name(child) or requested,
                         source="explicit", temperature=temperature,
                         reasoning_effort=effort)


def resolve_cross_provider_llm(override: Any, *, parent_llm: Any = None,
                               temperature: Optional[float] = None,
                               reasoning_effort: Optional[str] = None,
                               environ: Optional[Mapping[str, str]] = None,
                               ) -> Optional[LlmResolution]:
    """分身声明了**跨 provider** 覆盖时构造独立 LLM（opt-in + host 白名单；不抛）

    override（Mapping）字段：provider / base_url / model / api_key_ref
    （{"source","name","env_var"}，值由**到达端环境**解析，复用 credentials 桥）。

    【安全边界】base_url 的 host **必须**落在 CP_SUBAGENT_LLM_ALLOW 白名单里
    （空 = 关闭，一律拒绝）：这是"提示词/上下文往哪发"的边界，与回调通道同款 SSRF 口径。
    【失败语义】任何一步不成（未开 / host 不在白名单 / API key 解析不到 / 构造异常）
    ⇒ 返回 fallback-after-error 的母体实例 + 非空 error（**绝不静默换 provider**）。
    override 为空 ⇒ 返回 None（调用方走既有同 provider 路径，行为逐字不变）。
    """
    if not isinstance(override, Mapping) or not override:
        return None
    env = os.environ if environ is None else environ
    requested = str(override.get("model") or "").strip()
    provider = str(override.get("provider") or "").strip()
    base_url = str(override.get("base_url") or "").strip()

    effort = normalize_reasoning_effort(reasoning_effort) or None

    def _fallback(msg: str) -> LlmResolution:
        return LlmResolution(llm=_pin_reasoning(_pin_temperature(parent_llm, temperature), effort),
                             requested=requested or provider,
                             model=model_name(parent_llm) or "",
                             source="fallback-after-error", temperature=temperature,
                             reasoning_effort=effort, provider=provider_name(parent_llm),
                             error=msg)

    if not provider or not base_url or not requested:
        return _fallback("跨 provider 覆盖缺 provider/base_url/model：已回退母体实例（未换 provider）")
    # 显式 os.environ.get(ENV_…) 形式：开关零缺口守卫（AST 提取）据此认定"该变量有消费者"
    if environ is None:
        allowed_raw = str(os.environ.get(ENV_LLM_ALLOW, "") or "").strip()
    else:
        allowed_raw = str(environ.get(ENV_LLM_ALLOW, "") or "").strip()
    if not allowed_raw:
        return _fallback(ENV_LLM_ALLOW + " 未配置 host 白名单 ⇒ 跨 provider 一律拒绝（已回退母体实例）")
    from urllib.parse import urlsplit

    from agent.subagent.callback_channel import host_allowed

    allowed = [h.strip() for h in allowed_raw.split(",") if h.strip()]
    host = urlsplit(base_url).hostname or ""
    if not host or not host_allowed(host, allowed):
        return _fallback("base_url 的 host 不在白名单（%s）：跨 provider 被拒（已回退母体实例）"
                         % (host or "<空>"))
    ref = override.get("api_key_ref")
    from agent.subagent.credentials import refs_to_specs

    specs = refs_to_specs([ref] if isinstance(ref, Mapping) else [], environ=env)
    if not specs:
        return _fallback("API key 引用在到达端无值（api_key_ref）：跨 provider 被拒（已回退母体实例）")
    api_key = str(specs[0].get("value") or "")
    try:
        from memory.llm_service import LLMService

        child = LLMService(provider=provider, api_key=api_key, model=requested,
                           base_url=base_url)
    except Exception as e:  # noqa: BLE001 构造失败不得让委派挂掉（但必须被看见）
        return _fallback("构造跨 provider LLM 失败（%s）：已回退母体实例" % type(e).__name__)
    return LlmResolution(llm=_pin_reasoning(_pin_temperature(child, temperature), effort),
                         requested=requested, model=model_name(child) or requested,
                         source="cross-provider", temperature=temperature,
                         reasoning_effort=effort, provider=provider)

def resolve_provider_llm(provider: Any, config: Optional[Mapping[str, Any]] = None, *,
                         parent_llm: Any = None, model_id: Any = "",
                         temperature: Optional[float] = None,
                         reasoning_effort: Optional[str] = None) -> LlmResolution:
    """按次选 provider / 已配置 LLM 实例（【2026-12-25 P2-5】）

    key 可填实例的 ``id`` / ``name``（精确，大小写不敏感），或 provider 名
    （仅当该 provider 下**只有一个**已启用实例时才可省略到 provider 一级；多个匹配
    ⇒ 如实报歧义，绝不猜）。实例来自宿主 ``llm_instances``（运维配置，api_key 由
    宿主注入），模型名可再用 ``model_id`` 在同一实例 provider 下覆盖；始终只在
    被包装实例的调用面钉 temperature / reasoning_effort，不读/不落任何密钥。

    失败（找不到/歧义/配置无 key）回退母体并带非空 ``error``（与既有工厂的
    「不静默换 provider、但也不击穿委派」语义一致）。
    """
    effort = normalize_reasoning_effort(reasoning_effort) or None
    key = str(provider or "").strip().lower()
    requested_model = str(model_id or "").strip()

    def _fallback(msg: str) -> LlmResolution:
        return LlmResolution(
            llm=_pin_reasoning(_pin_temperature(parent_llm, temperature), effort),
            requested=requested_model or str(provider or ""),
            model=model_name(parent_llm) or "", source="fallback-after-error",
            temperature=temperature, reasoning_effort=effort,
            provider=provider_name(parent_llm), error=msg)

    if not key:
        return _fallback("provider 为空：已回退母体实例（未换 provider）")
    cfg = dict(config or {})
    instances = [i for i in (cfg.get("llm_instances") or [])
                 if isinstance(i, Mapping) and bool(i.get("enabled", True))]
    matches = [i for i in instances
               if str(i.get("id") or "").strip().lower() == key
               or str(i.get("name") or "").strip().lower() == key]
    if not matches:
        matches = [i for i in instances
                   if str(i.get("provider") or "").strip().lower() == key]
    if not matches:
        return _fallback("未找到已启用的 provider/实例 %r：已回退母体实例（未换 provider）" % key)
    if len(matches) > 1:
        return _fallback("provider %r 匹配到 %d 个实例（请用实例 id/name 指定）：已回退母体实例"
                         % (key, len(matches)))
    inst = matches[0]
    try:
        from agent.llm_default import resolve_instance_llm
        resolved = resolve_instance_llm(str(inst.get("id") or ""), config=cfg)
    except Exception as exc:  # noqa: BLE001
        return _fallback("实例解析异常（%s）：已回退母体实例" % type(exc).__name__)
    if resolved is None:
        return _fallback("实例不可用（不存在/已停用）：已回退母体实例")
    model = resolved.model
    if requested_model and not _is_inherit(requested_model):
        model = requested_model
    try:
        from memory.llm_service import LLMService
        child = LLMService(provider=resolved.provider, api_key=resolved.api_key,
                           model=model, base_url=resolved.base_url)
    except Exception as exc:  # noqa: BLE001
        return _fallback("构造实例 LLM 失败（%s）：已回退母体实例" % type(exc).__name__)
    return LlmResolution(
        llm=_pin_reasoning(_pin_temperature(child, temperature), effort),
        requested=requested_model or key,
        model=model_name(child) or model, source="provider",
        temperature=temperature, reasoning_effort=effort,
        provider=resolved.provider or str(inst.get("provider") or ""),
        instance_id=str(inst.get("id") or ""))


def host_llm_config() -> Dict[str, Any]:
    """读宿主 LLM 实例配置快照（``llm_instances``；含密钥，**只许传给本模块的
    ``resolve_provider_llm`` / 发现投影，禁止直接回显/落盘**）。

    工具层/路由层调用它拿到宿主已配实例这一事实；本模块仍不直接读 ``.env``。"""
    try:
        from agent.network_config import NetworkConfigManager
        raw = NetworkConfigManager().get_raw_config()
        return raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001 配置不可得 ⇒ 按没有实例处理，调用方如实回退
        return {}


def llm_options(deployment_model: str,
                declared_models: Optional[Any] = None) -> Dict[str, Any]:
    """可选模型清单（**不编造模型目录**：只列"有出处"的名字）

    【为什么不做一份模型目录】模型名是**提供商的事实**，写死在仓里就是"硬编码模型名"
    （本仓 P0 自检明令禁止），而且必然过时。这里只列两类**有出处**的候选：
      · ``deployment`` —— 部署配置里母体在用的模型（``.env`` / ``config.yaml``）；
      · ``declared``   —— 现存分身已经声明过的模型名（去重保序）。
    其余由使用者按自己 provider 实际支持的模型名手填（界面是 datalist，不挡手填）。

    Returns:
        ``{"model": 部署模型, "options": [{"model": 名字, "source": "deployment"|"declared"}]}``
    """
    model = str(deployment_model or "").strip()
    options: list = []
    seen: set = set()
    if model:
        options.append({"model": model, "source": "deployment"})
        seen.add(model)
    for name in (declared_models or ()):
        candidate = str(name or "").strip()
        if not candidate or candidate.lower() in _INHERIT_SENTINELS or candidate in seen:
            continue
        options.append({"model": candidate, "source": "declared"})
        seen.add(candidate)
    return {"model": model, "options": options}


def llm_routes(config: Optional[Mapping[str, Any]] = None, *,
               declared_models: Optional[Any] = None,
               parent_llm: Any = None) -> Dict[str, Any]:
    """发现可用的宿主 LLM 路由（不含密钥/base_url）——给 ``subagent_control(action=models)``
    与调用方展示用。与 ``resolve_provider_llm`` 同一份 ``llm_instances`` 口径。"""
    cfg = dict(config or {})
    default_id = str(cfg.get("default_llm_instance") or "").strip()
    instances: list = []
    for inst in cfg.get("llm_instances") or []:
        if not isinstance(inst, Mapping):
            continue
        iid = str(inst.get("id") or "").strip()
        if not iid:
            continue
        instances.append({
            "id": iid,
            "name": str(inst.get("name") or iid),
            "provider": str(inst.get("provider") or "").strip().lower(),
            "model": str(inst.get("model") or ""),
            "enabled": bool(inst.get("enabled", True)),
            "is_default": iid == default_id,
        })
    parent_model = model_name(parent_llm)
    return {
        "instances": instances,
        "default_instance_id": default_id,
        "provider": provider_name(parent_llm),
        "model": parent_model,
        "model_options": llm_options(parent_model, declared_models)["options"],
        "reasoning_efforts": list(REASONING_EFFORTS),
        "selection": ("provider 填已启用实例的 id/name（或该 provider 下唯一实例的 provider 名）；"
                      "model_id 可在同一 provider 内覆盖模型名；"
                      "reasoning_effort 取 off/low/high/max"),
    }


__all__ = ["LlmResolution", "TemperaturePinnedLLM", "llm_options", "model_name",
           "provider_name", "llm_routes", "host_llm_config",
           "resolve_subagent_llm", "resolve_cross_provider_llm", "resolve_provider_llm",
           "REASONING_EFFORTS", "ENV_LLM_ALLOW"]
