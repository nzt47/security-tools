"""分身 LLM 解析守卫（agent/subagent/llm_factory.py）

背景：`SubagentConfig.model_id` 此前**没有任何消费者** —— 界面能填、端点能收，
真委派时一律用母体的 ``Yunshu._llm``。本模块把它接上，本文件锁死接线的四条不变量：

  1. **跟随母体**：空串 / ``inherit`` / ``parent`` / ``跟随母体`` / ``-`` ⇒ 直接用母体实例；
     **指定的模型恰好等于母体当前模型也走这一档**（不为"相同模型"造影子实例）。
  2. **唯一构造入口**：指定别的模型时，实例**只能**由 ``LLMService.with_model(model)`` 派生
     —— 用替身计数钉死；真件那条也单独验（同 provider / 同 api_key / 只换模型名、不改父实例）。
  3. **不抛、但不静默换模型**：无母体、母体不支持派生、派生抛异常 ⇒ 回退母体实例，
     ``source='fallback-after-error'`` 且 ``error`` 非空（调用方据此上屏）。
  4. **投影里没有密钥**：`LlmResolution.to_dict()` 的键集固定，且序列化结果不含任何密钥形态。

【不易】不 mock 被测逻辑：`LLMService.with_model` 用**真件**（构造只需一个假 api_key，
不建客户端、不发网络）；只有"母体 LLM"本身在需要时用替身。
"""

from __future__ import annotations

import json

import pytest

from agent.subagent.llm_factory import (
    LlmResolution,
    llm_options,
    model_name,
    resolve_subagent_llm,
)

#: 一个足够长、格式合法的假 api_key（真 LLMService 构造只做长度/空白校验，不发网络）
FAKE_KEY = "sk-test-0123456789abcdef"


def _real_llm(model: str):
    from memory.llm_service import LLMService

    return LLMService(provider="openai", api_key=FAKE_KEY, model=model,
                      base_url="https://example.invalid/v1")


class SpyLLM:
    """母体 LLM 替身：记录 with_model 调用，返回一个新的替身（模型名为入参）"""

    def __init__(self, model: str = "deepseek-flash"):
        self.model = model
        self.calls: list = []

    def with_model(self, model: str):
        self.calls.append(model)
        return SpyLLM(model)


class BoomLLM(SpyLLM):
    def with_model(self, model: str):
        self.calls.append(model)
        raise RuntimeError("模型目录不可用")


class NoWithModel:
    """只有 model 属性、没有 with_model 的母体（模拟旧/异构 LLM 适配器）"""

    def __init__(self, model: str = "legacy-model"):
        self.model = model


# ════════════════════════════════════════════════════════════
#  1. 跟随母体（含"指定的正是母体模型"）
# ════════════════════════════════════════════════════════════


class TestInherit:
    @pytest.mark.parametrize("value", ["", "   ", "inherit", "PARENT", "follow", "跟随母体", "-"])
    def test_未指定或哨兵值_跟随母体且不派生(self, value):
        parent = SpyLLM("deepseek-flash")
        res = resolve_subagent_llm(value, parent_llm=parent)
        assert res.llm is parent, "跟随母体必须返回同一个实例（不是等价副本）"
        assert res.source == "inherit"
        assert res.model == "deepseek-flash"
        assert res.error == ""
        assert parent.calls == [], "跟随母体不该触发 with_model"

    def test_指定的就是母体当前模型_也走跟随母体(self):
        """不为'相同模型'造影子实例：否则来源会显示成 explicit，误导成本/上下文判断"""
        parent = SpyLLM("deepseek-flash")
        res = resolve_subagent_llm("deepseek-flash", parent_llm=parent)
        assert res.llm is parent
        assert res.source == "inherit"
        assert res.requested == "deepseek-flash", "原样回显用户点的名字"
        assert parent.calls == []

    def test_无母体且未指定_返回空实例且来源仍是inherit(self):
        res = resolve_subagent_llm("", parent_llm=None)
        assert res.llm is None
        assert res.source == "inherit"
        assert res.model == ""


# ════════════════════════════════════════════════════════════
#  2. 指定模型 ⇒ 唯一构造入口 with_model
# ════════════════════════════════════════════════════════════


class TestExplicit:
    def test_指定模型_经with_model派生且只派生一次(self):
        parent = SpyLLM("deepseek-flash")
        res = resolve_subagent_llm("deepseek-v4-pro", parent_llm=parent)
        assert parent.calls == ["deepseek-v4-pro"], "必须且只能经 with_model 派生一次"
        assert res.llm is not parent
        assert res.llm.model == "deepseek-v4-pro"
        assert res.source == "explicit"
        assert res.model == "deepseek-v4-pro"
        assert res.error == ""

    def test_指定模型_首尾空格被规范化(self):
        parent = SpyLLM("m-a")
        res = resolve_subagent_llm("  m-b  ", parent_llm=parent)
        assert parent.calls == ["m-b"]
        assert res.requested == "m-b"

    def test_真件_LLMService_with_model_只换模型名(self):
        """真件取证：同 provider / 同 api_key / 同 base_url，模型名换成入参；父实例不被改"""
        parent = _real_llm("m-a")
        child = parent.with_model("m-b")
        assert child is not parent
        assert child.model == "m-b"
        assert parent.model == "m-a", "派生不得改写父实例（并发安全）"
        assert child.provider == parent.provider
        assert child.api_key == parent.api_key
        assert child._base_url == parent._base_url

    def test_真件_经过解析器端到端可用(self):
        parent = _real_llm("m-a")
        res = resolve_subagent_llm("m-b", parent_llm=parent)
        assert res.source == "explicit"
        assert res.model == "m-b"
        assert res.llm is not parent
        assert res.llm.api_key == parent.api_key, "密钥沿用部署配置，不由分身配置提供"

    def test_真件_空模型名被拒(self):
        from memory.llm_service import LLMService

        with pytest.raises(ValueError):
            _real_llm("m-a").with_model("   ")
        assert LLMService is not None  # 保持导入被使用（真件而非替身）


# ════════════════════════════════════════════════════════════
#  3. 派生失败 ⇒ 回退母体 + 如实记账（不抛）
# ════════════════════════════════════════════════════════════


class TestFallback:
    def test_无母体LLM_回退且说明原因(self):
        res = resolve_subagent_llm("m-b", parent_llm=None)
        assert res.llm is None
        assert res.source == "fallback-after-error"
        assert res.requested == "m-b"
        assert "母体" in res.error

    def test_母体不支持换模型_回退并点名with_model(self):
        parent = NoWithModel("legacy-model")
        res = resolve_subagent_llm("m-b", parent_llm=parent)
        assert res.llm is parent
        assert res.source == "fallback-after-error"
        assert res.model == "legacy-model", "生效模型如实回母体模型"
        assert "with_model" in res.error

    def test_派生抛异常_不冒泡且带回原文(self):
        parent = BoomLLM("m-a")
        res = resolve_subagent_llm("m-b", parent_llm=parent)
        assert parent.calls == ["m-b"], "失败路径也确实尝试过派生"
        assert res.llm is parent, "回退到母体实例（本次委派照常进行）"
        assert res.source == "fallback-after-error"
        assert "RuntimeError" in res.error and "模型目录不可用" in res.error
        assert res.model == "m-a"


# ════════════════════════════════════════════════════════════
#  4. 投影与可选清单
# ════════════════════════════════════════════════════════════


class TestProjection:
    def test_to_dict_键集固定且不含密钥(self):
        parent = SpyLLM("m-a")
        payload = resolve_subagent_llm("m-b", parent_llm=parent).to_dict()
        assert set(payload) == {"requested", "model", "source", "error", "temperature"}
        blob = json.dumps(payload, ensure_ascii=False)
        for forbidden in ("api_key", "sk-", "sk_test", "bearer", FAKE_KEY):
            assert forbidden not in blob

    def test_model_name_取不到时不猜(self):
        assert model_name(None) == ""
        assert model_name(object()) == ""
        assert model_name(SpyLLM("m-z")) == "m-z"

    def test_可选清单_只列有出处的名字_去重且排除哨兵(self):
        view = llm_options("deepseek-flash",
                           ["deepseek-v4-pro", "deepseek-flash", "", " inherit ", "deepseek-v4-pro"])
        assert view["model"] == "deepseek-flash"
        assert view["options"] == [
            {"model": "deepseek-flash", "source": "deployment"},
            {"model": "deepseek-v4-pro", "source": "declared"},
        ], "部署模型在前、已声明去重在后、哨兵值不得进清单"

    def test_可选清单_部署模型未知时不塞空项(self):
        view = llm_options("", ["m-b"])
        assert view["model"] == ""
        assert view["options"] == [{"model": "m-b", "source": "declared"}]

    def test_解析结果是不可变值对象(self):
        res = resolve_subagent_llm("", parent_llm=None)
        assert isinstance(res, LlmResolution)
        with pytest.raises(Exception):
            res.model = "改写"  # type: ignore[misc]


# ════════════════════════════════════════════════════════════
#  5. 生成温度（llm_temperature）：只在调用面钉温，不碰 provider / 密钥
# ════════════════════════════════════════════════════════════


class RecordingLLM:
    """记录每次 chat / chat_stream 的实参（含 temperature）"""

    def __init__(self, model: str = "m-a", provider: str = "deepseek",
                 api_key: str = "sk-inner"):
        self.model = model
        self.provider = provider
        self.api_key = api_key
        self.calls: list = []

    def chat(self, messages, system_prompt="", max_tokens=1024, temperature=0.7):
        self.calls.append(("chat", temperature))
        return f"reply@{temperature}"

    def chat_stream(self, messages, system_prompt="", max_tokens=1024, temperature=0.7, **kw):
        self.calls.append(("stream", temperature))
        return iter([f"chunk@{temperature}"])

    def with_model(self, model):
        return RecordingLLM(model, self.provider, self.api_key)


class TestTemperature:
    def test_未表态_不包装且身份不变(self):
        """None = 不干预执行器默认 —— 必须**原样返回实例**，否则"没表态"与"表态了"分不清"""
        parent = RecordingLLM("m-a")
        res = resolve_subagent_llm("", parent_llm=parent)
        assert res.llm is parent
        assert res.temperature is None
        assert res.to_dict()["temperature"] is None

    def test_表态_包装后_chat_按钉住的温度调用(self):
        parent = RecordingLLM("m-a")
        res = resolve_subagent_llm("", parent_llm=parent, temperature=0.2)
        assert res.temperature == 0.2
        # 只改温度：调用方再传 0.9 也必须被钉成 0.2
        assert res.llm.chat([{"role": "user", "content": "x"}], temperature=0.9) == "reply@0.2"
        assert parent.calls == [("chat", 0.2)]

    def test_表态_包装后_chat_stream_同样被钉住(self):
        res = resolve_subagent_llm("", parent_llm=RecordingLLM("m-a"), temperature=1.5)
        assert list(res.llm.chat_stream([])) == ["chunk@1.5"]

    def test_包装透明转发其它属性(self):
        """model / provider / api_key 必须读得到（否则界面会把"实际模型名"读丢）"""
        res = resolve_subagent_llm("", parent_llm=RecordingLLM("m-a"), temperature=0.2)
        assert model_name(res.llm) == "m-a"
        assert res.llm.provider == "deepseek"
        assert res.llm.api_key == "sk-inner", "密钥取自部署实例，不由分身配置提供"

    def test_指定模型_温度同时生效(self):
        parent = RecordingLLM("m-a")
        res = resolve_subagent_llm("m-b", parent_llm=parent, temperature=0.0)
        assert res.source == "explicit"
        assert res.model == "m-b"
        assert res.temperature == 0.0
        assert res.llm.chat([]) == "reply@0.0", "0.0 是「要最确定性」，必须真钉住"
        assert res.to_dict()["temperature"] == 0.0

    def test_回退档_温度仍然生效(self):
        """模型没派生成，温度不该跟着丢：回退的是模型，不是整份配置"""

        class Boom(RecordingLLM):
            def with_model(self, model):
                raise RuntimeError("no")

        res = resolve_subagent_llm("m-b", parent_llm=Boom("m-a"), temperature=0.3)
        assert res.source == "fallback-after-error"
        assert res.model == "m-a"
        assert res.temperature == 0.3
        assert res.llm.chat([]) == "reply@0.3"

    def test_投影含温度且仍不含密钥(self):
        res = resolve_subagent_llm("", parent_llm=RecordingLLM("m-a"), temperature=0.7)
        payload = res.to_dict()
        assert payload["temperature"] == 0.7
        assert "sk-inner" not in json.dumps(payload)


# ════════════════════════════════════════════════════════════
#  6. 推理等级（P2-5）：只在调用面钉 reasoning_effort + thinking 开关
# ════════════════════════════════════════════════════════════


class EffortRecordingLLM:
    """记录 chat / chat_stream 的实参（含 reasoning_effort / extra_body / temperature）"""

    def __init__(self, model: str = "m-a", provider: str = "deepseek"):
        self.model = model
        self.provider = provider
        self.calls: list = []

    def chat(self, messages, system_prompt="", max_tokens=1024, temperature=0.7,
             extra_body=None, reasoning_effort=None):
        self.calls.append({"kind": "chat", "temperature": temperature,
                           "extra_body": extra_body, "reasoning_effort": reasoning_effort})
        return "ok"

    def chat_stream(self, messages, system_prompt="", max_tokens=1024, temperature=0.7,
                    on_tool_call=None, tools=None, on_reasoning=None,
                    reasoning_effort=None, extra_body=None):
        self.calls.append({"kind": "stream", "temperature": temperature,
                           "extra_body": extra_body, "reasoning_effort": reasoning_effort})
        return iter(["ok"])

    def with_model(self, model):
        return EffortRecordingLLM(model, self.provider)


class TestReasoningEffort:
    def test_未表态_不包装且不加键(self):
        parent = EffortRecordingLLM()
        res = resolve_subagent_llm("", parent_llm=parent)
        assert res.llm is parent
        assert res.reasoning_effort is None
        assert "reasoning_effort" not in res.to_dict()

    def test_high_钉在chat上并带thinking开关(self):
        parent = EffortRecordingLLM()
        res = resolve_subagent_llm("", parent_llm=parent, reasoning_effort="HIGH")
        assert res.reasoning_effort == "high"
        assert res.to_dict()["reasoning_effort"] == "high"
        assert res.llm.chat([], temperature=0.9) == "ok"
        call = parent.calls[0]
        assert call["reasoning_effort"] == "high"
        assert call["extra_body"] == {"thinking": {"type": "enabled"}}
        assert call["temperature"] == 0.9

    def test_off_关闭思考且不发reasoning_effort(self):
        parent = EffortRecordingLLM()
        res = resolve_subagent_llm("", parent_llm=parent, reasoning_effort="off")
        res.llm.chat([])
        call = parent.calls[0]
        assert call["reasoning_effort"] is None
        assert call["extra_body"] == {"thinking": {"type": "disabled"}}

    def test_非法等级_不包装不改行为(self):
        parent = EffortRecordingLLM()
        res = resolve_subagent_llm("", parent_llm=parent, reasoning_effort="ultra")
        assert res.llm is parent and res.reasoning_effort is None

    def test_温度与推理同时钉住(self):
        parent = EffortRecordingLLM()
        res = resolve_subagent_llm("", parent_llm=parent, temperature=0.2,
                                   reasoning_effort="low")
        res.llm.chat([], temperature=0.9)
        call = parent.calls[0]
        assert call["temperature"] == 0.2 and call["reasoning_effort"] == "low"

    def test_chat_stream_同样钉住(self):
        parent = EffortRecordingLLM()
        res = resolve_subagent_llm("", parent_llm=parent, reasoning_effort="max")
        assert list(res.llm.chat_stream([])) == ["ok"]
        call = parent.calls[0]
        assert call["kind"] == "stream" and call["reasoning_effort"] == "max"


# ════════════════════════════════════════════════════════════
#  7. 按次选宿主 provider/实例（P2-5）：不静默换、投影不含密钥
# ════════════════════════════════════════════════════════════


def _provider_cfg():
    return {
        "default_llm_instance": "inst-1",
        "llm_instances": [
            {"id": "inst-1", "name": "Fast DeepSeek", "provider": "deepseek",
             "model": "deepseek-fast", "api_key": FAKE_KEY,
             "base_url": "https://example.invalid/v1", "enabled": True},
            {"id": "inst-2", "name": "OpenAI Main", "provider": "openai",
             "model": "gpt-x", "api_key": FAKE_KEY,
             "base_url": "https://example.invalid/v2", "enabled": True},
            {"id": "inst-off", "name": "Disabled", "provider": "anthropic",
             "model": "claude", "enabled": False},
        ],
    }


class TestProviderSelection:
    def test_按实例id选择_生效来源如实(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        parent = EffortRecordingLLM()
        res = resolve_provider_llm("inst-2", _provider_cfg(), parent_llm=parent)
        assert res.source == "provider" and res.error == ""
        assert res.provider == "openai" and res.instance_id == "inst-2"
        assert res.model == "gpt-x"
        assert model_name(res.llm) == "gpt-x"
        assert res.llm.provider == "openai" and res.llm.api_key == FAKE_KEY
        payload = res.to_dict()
        assert payload["provider"] == "openai" and payload["instance_id"] == "inst-2"
        assert FAKE_KEY not in json.dumps(payload, ensure_ascii=False)

    def test_按实例name选择_大小写不敏感(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        res = resolve_provider_llm("openai main", _provider_cfg(),
                                   parent_llm=EffortRecordingLLM())
        assert res.source == "provider" and res.instance_id == "inst-2"

    def test_按唯一provider名选择(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        cfg = _provider_cfg()
        cfg["llm_instances"] = [cfg["llm_instances"][0]]
        res = resolve_provider_llm("deepseek", cfg, parent_llm=EffortRecordingLLM())
        assert res.source == "provider" and res.instance_id == "inst-1"

    def test_provider名匹配多个实例_如实报歧义并回退(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        cfg = _provider_cfg()
        cfg["llm_instances"].append(
            {"id": "inst-3", "name": "Second DeepSeek", "provider": "deepseek",
             "model": "deepseek-2", "api_key": FAKE_KEY,
             "base_url": "https://example.invalid/v3", "enabled": True})
        parent = EffortRecordingLLM("parent-m")
        res = resolve_provider_llm("deepseek", cfg, parent_llm=parent)
        assert res.source == "fallback-after-error"
        assert "匹配到 2" in res.error
        assert res.llm is parent and res.model == "parent-m"

    def test_未找到或已停用_回退母体并带error(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        parent = EffortRecordingLLM("parent-m")
        for key in ("nope", "inst-off"):
            res = resolve_provider_llm(key, _provider_cfg(), parent_llm=parent)
            assert res.source == "fallback-after-error" and res.error
            assert res.llm is parent and res.model == "parent-m"

    def test_model_id_在同一实例内覆盖模型名(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        res = resolve_provider_llm("inst-1", _provider_cfg(),
                                   parent_llm=EffortRecordingLLM(),
                                   model_id="deepseek-pro")
        assert res.source == "provider" and res.model == "deepseek-pro"
        assert res.requested == "deepseek-pro"

    def test_provider与温度推理一起钉住(self):
        from agent.subagent.llm_factory import resolve_provider_llm

        res = resolve_provider_llm("inst-1", _provider_cfg(),
                                   parent_llm=EffortRecordingLLM(),
                                   temperature=0.3, reasoning_effort="high")
        assert res.temperature == 0.3 and res.reasoning_effort == "high"
        assert res.llm.temperature == 0.3 and res.llm.reasoning_effort == "high"

    def test_发现投影不含密钥且与解析同源(self):
        from agent.subagent.llm_factory import llm_routes

        view = llm_routes(_provider_cfg(), declared_models=["declared-m"],
                          parent_llm=EffortRecordingLLM("parent-m"))
        assert view["default_instance_id"] == "inst-1"
        assert view["reasoning_efforts"] == ["off", "low", "high", "max"]
        assert {i["id"] for i in view["instances"]} == {"inst-1", "inst-2", "inst-off"}
        blob = json.dumps(view, ensure_ascii=False)
        for forbidden in ("api_key", "base_url", FAKE_KEY):
            assert forbidden not in blob
        assert {"model": "parent-m", "source": "deployment"} in view["model_options"]
        assert {"model": "declared-m", "source": "declared"} in view["model_options"]