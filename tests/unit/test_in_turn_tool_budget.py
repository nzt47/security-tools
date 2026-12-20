# -*- coding: utf-8 -*-
"""轮内工具结果累计预算（agent/context/in_turn_budget.py + 工作台工具循环接线）。

对应 data/handoff_next.json::context-in-turn-tool-budget（P3）：
  单轮最多 40 个工具循环，旧实现没有轮内累计预算；本模块超 L1 时折叠较早工具结果。
"""
from __future__ import annotations

import json

import pytest

from agent.context import in_turn_budget as itb
from agent.context.window_policy import derive_policy, validate_tool_pairs


def _tool_round(call_id: str, content: str) -> list[dict]:
    return [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": call_id, "type": "function",
             "function": {"name": "read_file", "arguments": "{}"}}],
         "reasoning_content": ""},
        {"role": "tool", "tool_call_id": call_id, "content": content},
    ]


def _messages(rounds: int, size: int = 3000) -> list[dict]:
    out: list[dict] = [{"role": "user", "content": "开始"}]
    for i in range(rounds):
        out.extend(_tool_round("call_%d" % i, ("数据%d-" % i) + "x" * size))
    return out


class TestModeAndSetting:
    def test_默认_off_且非法值回落_off(self, monkeypatch):
        monkeypatch.delenv(itb.MODE_ENV, raising=False)
        assert itb.mode() == "off"
        monkeypatch.setenv(itb.MODE_ENV, "garbage")
        assert itb.mode() == "off"

    def test_shadow_与_on_解析(self, monkeypatch):
        monkeypatch.setenv(itb.MODE_ENV, "shadow")
        assert itb.mode() == "shadow"
        for raw in ("on", "1", "true"):
            monkeypatch.setenv(itb.MODE_ENV, raw)
            assert itb.mode() == "on"

    def test_keep_recent_默认4_并夹在_0到20(self, monkeypatch):
        monkeypatch.delenv(itb.KEEP_RECENT_ENV, raising=False)
        assert itb.keep_recent() == 4
        monkeypatch.setenv(itb.KEEP_RECENT_ENV, "-3")
        assert itb.keep_recent() == 0
        monkeypatch.setenv(itb.KEEP_RECENT_ENV, "99")
        assert itb.keep_recent() == 20
        monkeypatch.setenv(itb.KEEP_RECENT_ENV, "not-int")
        assert itb.keep_recent() == 4

    def test_阈值复用_window_policy_的_l1(self):
        policy = derive_policy(65536, 16384)
        assert itb.threshold_for(65536, 16384) == policy["l1"]
        assert itb.threshold_for(0, 16384) == 0

    def test_触发线复用_window_policy_的_l2(self):
        """2026-12-21 cache-friendly：折叠触发线抬到 L2（压力触发），目标仍是 L1。"""
        policy = derive_policy(65536, 16384)
        assert itb.trigger_threshold_for(65536, 16384) == policy["l2"]
        assert itb.trigger_threshold_for(0, 16384) == 0
        assert itb.trigger_threshold_for(16384, 4096) > itb.threshold_for(16384, 4096)


class TestFold:
    def test_未超阈值不改任何消息(self):
        msgs = _messages(3, size=200)
        out, info = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=10 ** 9, keep_recent_n=1)
        assert out == msgs
        assert info["folded"] == 0 and info["would_fold"] == 0

    def test_超阈值折叠较早工具结果_保留最近_k_条(self):
        msgs = _messages(6, size=3000)
        out, info = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=1, keep_recent_n=2)
        tool_msgs = [m for m in out if m.get("role") == "tool"]
        # 6 条工具结果：前 4 条折叠，最近 2 条原样
        assert info["folded"] == 4
        assert all(m["content"].startswith(itb.PLACEHOLDER_PREFIX) for m in tool_msgs[:4])
        assert all(m["content"].startswith("数据") for m in tool_msgs[-2:])
        # 工具配对仍合法；折叠不丢 id
        assert validate_tool_pairs(out) == []
        assert [m["tool_call_id"] for m in tool_msgs] == [
            "call_0", "call_1", "call_2", "call_3", "call_4", "call_5"]

    def test_shadow_不改消息但给出投影(self):
        msgs = _messages(5, size=3000)
        out, info = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=1, keep_recent_n=1, mode="shadow")
        assert out == msgs, "shadow 不允许改 loop_messages"
        assert info["would_fold"] == 4
        assert info["folded"] == 0
        assert info["estimated_after"] < info["estimated_before"]

    def test_重复折叠幂等(self):
        msgs = _messages(5, size=3000)
        once, info1 = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=1, keep_recent_n=1)
        twice, info2 = itb.fold_tool_results(
            once, base_tokens=0, threshold_tokens=1, keep_recent_n=1)
        assert info1["folded"] >= 1
        assert info2["folded"] == 0, "占位消息不应被反复计数/改写"
        assert twice == once

    def test_只折叠到回到阈值内_不多折(self):
        msgs = _messages(6, size=3000)
        before = itb.estimate_request_tokens(msgs, 0)
        folded_once = itb.placeholder_for(3000)
        saved = itb.estimate_tokens("数据0-" + "x" * 3000) - itb.estimate_tokens(folded_once)
        threshold = before - saved  # 折 1 条即可回到阈值内
        out, info = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=threshold, keep_recent_n=0)
        assert info["folded"] == 1
        assert info["estimated_after"] <= threshold

    def test_未到触发线_即使高于目标线也不折(self):
        """触发线（L2）与目标线（L1）分离：介于两者之间不改前缀（缓存不失效）。"""
        msgs = _messages(6, size=3000)
        before = itb.estimate_request_tokens(msgs, 0)
        out, info = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=1, trigger_tokens=before + 1,
            keep_recent_n=1)
        assert out == msgs and info["folded"] == 0
        assert info["trigger_tokens"] == before + 1

    def test_超触发线才折到目标线(self):
        msgs = _messages(6, size=3000)
        before = itb.estimate_request_tokens(msgs, 0)
        folded_once = itb.placeholder_for(3000)
        saved = itb.estimate_tokens("数据0-" + "x" * 3000) - itb.estimate_tokens(folded_once)
        threshold = before - saved
        out, info = itb.fold_tool_results(
            msgs, base_tokens=0, threshold_tokens=threshold, trigger_tokens=before - 1,
            keep_recent_n=0)
        assert info["folded"] == 1
        assert info["estimated_after"] <= threshold


class _CounterStub:
    def count(self, text: str) -> int:
        return len(text or "")


class _SessionMgrStub:
    def __init__(self, count: int = 0, size: int = 0):
        self._msgs = [{"role": "user" if i % 2 == 0 else "assistant",
                       "content": "x" * size} for i in range(count)]

    def get_messages(self, session_id, limit=50):
        return list(self._msgs) if limit <= 0 else list(self._msgs)[-limit:]


class _CfgStub:
    def __init__(self, **kw):
        self.values = dict(kw)

    def get(self, section, key, default=None):
        return self.values.get(key, default)


class _YunshuStub:
    def __init__(self, window: int, recv_limit: int = 0):
        self._memory_token_limit = window
        self._recv_limit = recv_limit

    def context_limit_info(self):
        if self._memory_token_limit <= 0:
            return {"limit_tokens": None, "limit_source": "unavailable"}
        return {"limit_tokens": self._memory_token_limit, "limit_source": "test"}

    def _resolve_max_output_tokens(self, model):
        from agent.chat_limits import resolve_max_output_tokens
        return resolve_max_output_tokens(self._recv_limit, model)


def _install_app_server(monkeypatch, *, window=16384, **cfg):
    import sys
    import types
    fake = types.ModuleType("app_server")
    fake._session_mgr = _SessionMgrStub()
    fake._get_token_counter = lambda: _CounterStub()
    fake._cfg = _CfgStub(**cfg)
    fake._Yunshu = _YunshuStub(window, cfg.get("per_message_recv_limit", 0))
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "app_server", fake)
    return fake


TOOL_ROUNDS = 6
TOOL_RESULT = "结果" + "y" * 3900


class _MultiToolLLM:
    """前 TOOL_ROUNDS 轮各调一次工具，第 TOOL_ROUNDS+1 轮自然收尾。"""
    instances: list = []

    def __init__(self, **kwargs):
        self.seen_calls: list = []
        _MultiToolLLM.instances.append(self)

    def chat_stream(self, messages, system_prompt="", max_tokens=1024, temperature=0.7,
                    on_tool_call=None, tools=None, on_reasoning=None):
        self.seen_calls.append([dict(m) for m in messages])
        n = len(self.seen_calls)
        if n <= TOOL_ROUNDS:
            yield "第%d轮" % n
            if on_tool_call is not None:
                on_tool_call("read_file", '{"path": "x"}')
        else:
            yield "收束完成"


def _events(monkeypatch, mode: str, *, keep_recent: int = 4, window: int = 16384):
    import memory.llm_service as llm_module
    import plugins.chat as chat_module
    _MultiToolLLM.instances = []
    monkeypatch.setattr(llm_module, "LLMService", _MultiToolLLM, raising=True)
    import agent.tools as _tools_mod
    monkeypatch.setattr(_tools_mod, "call", lambda name, **kw: TOOL_RESULT, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_API_KEY", "sk-" + "x" * 40)
    monkeypatch.setenv("LLM_MODEL", "deepseek-v4-flash")
    monkeypatch.setenv(itb.MODE_ENV, mode)
    monkeypatch.setenv(itb.KEEP_RECENT_ENV, str(keep_recent))
    _install_app_server(monkeypatch, window=window)
    out = []
    for block in chat_module._workbench_real_stream("帮我查一下", "sess-itb"):
        payload = block[len("data:"):].strip()
        if payload:
            out.append(json.loads(payload))
    return _MultiToolLLM.instances[0], out


def _pin_budget_lines(monkeypatch, *, target: int, trigger: int):
    """把触发/目标线钉成确定值，避免用例依赖系统提示词/工具集大小（单进程全量跑时会漂）。"""
    monkeypatch.setattr(itb, "threshold_for", lambda *a, **k: target)
    monkeypatch.setattr(itb, "trigger_threshold_for", lambda *a, **k: trigger)


class TestWorkbenchLoopWiring:
    def test_on_超触发线_旧工具结果在下一轮前被折叠(self, monkeypatch):
        _pin_budget_lines(monkeypatch, target=1000, trigger=1)
        llm, events = _events(monkeypatch, "on", keep_recent=4)
        assert len(llm.seen_calls) == TOOL_ROUNDS + 1
        last = llm.seen_calls[-1]
        tool_contents = [m.get("content", "") for m in last if m.get("role") == "tool"]
        assert len(tool_contents) == TOOL_ROUNDS
        folded = [c for c in tool_contents if c.startswith(itb.PLACEHOLDER_PREFIX)]
        raw = [c for c in tool_contents if c.startswith("结果")]
        assert len(folded) >= 1, "超过 L2 后旧工具结果必须被折叠"
        assert len(raw) == 4, "最近 4 条工具结果必须保持原样"
        assert validate_tool_pairs(last) == []
        evt = [e for e in events if e.get("id") == "in-turn-budget"]
        assert evt and "折叠" in evt[0]["title"]

    def test_未到触发线保持原样_不为轻压力改写前缀(self, monkeypatch):
        """cache-friendly：估算高于目标线但未到触发线 ⇒ 不折叠、不改写入参。"""
        _pin_budget_lines(monkeypatch, target=1000, trigger=10 ** 9)
        llm, events = _events(monkeypatch, "on", keep_recent=4)
        last = llm.seen_calls[-1]
        tool_contents = [m.get("content", "") for m in last if m.get("role") == "tool"]
        assert all(c.startswith("结果") for c in tool_contents)
        assert not [e for e in events if e.get("id") == "in-turn-budget"]

    def test_shadow_不折叠但外发判定事件(self, monkeypatch):
        _pin_budget_lines(monkeypatch, target=1000, trigger=1)
        llm, events = _events(monkeypatch, "shadow", keep_recent=4)
        last = llm.seen_calls[-1]
        tool_contents = [m.get("content", "") for m in last if m.get("role") == "tool"]
        assert all(c.startswith("结果") for c in tool_contents), "shadow 不应改消息"
        evt = [e for e in events if e.get("id") == "in-turn-budget"]
        assert evt and "shadow" in evt[0]["title"]

    def test_off_默认不改消息也不发事件(self, monkeypatch):
        llm, events = _events(monkeypatch, "off", keep_recent=4)
        last = llm.seen_calls[-1]
        tool_contents = [m.get("content", "") for m in last if m.get("role") == "tool"]
        assert all(c.startswith("结果") for c in tool_contents)
        assert not [e for e in events if e.get("id") == "in-turn-budget"]
