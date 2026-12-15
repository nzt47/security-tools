# -*- coding: utf-8 -*-
"""会话级模型 / 推理等级在工作台流式链路真正生效（2026-12-15）。

钉住 _workbench_real_stream：
  1. meta.llm_instance_id 选中实例 → LLMService 构造参数用该实例的 provider/model/base_url；
  2. meta.reasoning_effort=low/high/max → chat_stream 带 reasoning_effort + thinking enabled；
  3. off → 只带 extra_body.thinking.type=disabled（不带 reasoning_effort）；
  4. 未设置 → 旧行为（不传 reasoning_effort / extra_body）。
"""
from __future__ import annotations

import sys
import types

import pytest

import memory.llm_service as llm_module


class RecordingLLM:
    instances: list = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.seen = {}
        RecordingLLM.instances.append(self)

    def chat_stream(self, messages, system_prompt="", max_tokens=1024, temperature=0.7,
                    on_tool_call=None, tools=None, on_reasoning=None,
                    reasoning_effort=None, extra_body=None):
        self.seen = {"reasoning_effort": reasoning_effort, "extra_body": extra_body}
        yield "ok"


class _Counter:
    def count(self, text):
        return len(text or "")


class _Memory:
    def add_message(self, role, content, session_id=""):
        return "ts"


class _Yunshu:
    def __init__(self):
        self._memory = _Memory()

    def _context_assembler_extra(self, question, mode="default"):
        return ""

    def _semantic_layer_match(self, question, trace_id=None):
        return None

    def chat(self, question, *, session_id=None, session_mgr=None):
        return "ok"

    def last_response_metadata(self, session_id=None):
        return {}

    def _set_turn_state(self, session_id=None, **kw):
        pass


class _SessionMgr:
    def __init__(self):
        self.meta = {}
        self.messages = {}

    def get_session(self, sid):
        return {"id": sid}

    def create_session(self, session_id=None, title=""):
        return {"id": session_id}

    def get_session_metadata(self, sid):
        return dict(self.meta.get(sid, {}))

    def get_messages(self, sid, limit=50):
        return list(self.messages.get(sid, []))

    def add_message(self, sid, role, content, **kw):
        self.messages.setdefault(sid, []).append({"role": role, "content": content})
        return {"role": role, "content": content}

    def set_current(self, sid):
        pass


class _Ncm:
    def get_raw_config(self):
        return {
            "default_llm_instance": "i1",
            "llm_instances": [
                {"id": "i1", "name": "flash", "provider": "deepseek",
                 "model": "deepseek-flash", "api_endpoint": "https://api.deepseek.com/v1",
                 "enabled": True, "api_key": "sk-flashkey-1234567890"},
                {"id": "i2", "name": "pro", "provider": "deepseek",
                 "model": "deepseek-v4-pro", "api_endpoint": "https://api.deepseek.com/v1",
                 "enabled": True, "api_key": "sk-prokey-1234567890"},
            ],
        }


@pytest.fixture()
def env(monkeypatch):
    from flask import Flask

    from plugins.chat import bp

    RecordingLLM.instances = []
    monkeypatch.setattr(llm_module, "LLMService", lambda **kw: RecordingLLM(**kw), raising=True)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_API_KEY", "sk-" + "x" * 40)
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    fake = types.ModuleType("app_server")
    fake._Yunshu = _Yunshu()
    fake._session_mgr = _SessionMgr()
    fake._network_config_mgr = _Ncm()
    fake._get_current_session_id = lambda: "s1"
    fake._get_token_counter = lambda: _Counter()
    fake._cfg = types.SimpleNamespace(get=lambda s, k, default=None: default)
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "app_server", fake)
    app = Flask("session_llm_stream")
    app.config.update(TESTING=True)
    app.register_blueprint(bp)
    return app.test_client(), fake


def _call(client, sid="s1"):
    resp = client.post("/api/chat/stream", json={"message": "帮我看一下今天的日志", "session_id": sid})
    b"".join(resp.response)
    return resp


def test_会话选实例与推理等级_流式请求真正带上(env):
    client, fake = env
    fake._session_mgr.meta["s1"] = {"llm_instance_id": "i2", "reasoning_effort": "max"}
    resp = _call(client)
    assert resp.status_code == 200
    llm = RecordingLLM.instances[-1]
    assert llm.kwargs["model"] == "deepseek-v4-pro"
    assert llm.kwargs["provider"] == "deepseek"
    assert llm.kwargs["base_url"] == "https://api.deepseek.com/v1"
    assert llm.seen["reasoning_effort"] == "max"
    assert llm.seen["extra_body"] == {"thinking": {"type": "enabled"}}


def test_推理关闭_只带_thinking_disabled(env):
    client, fake = env
    fake._session_mgr.meta["s1"] = {"reasoning_effort": "off"}
    _call(client)
    llm = RecordingLLM.instances[-1]
    assert llm.kwargs["model"] == "deepseek-flash"  # 未选实例 → 默认实例
    assert llm.seen["reasoning_effort"] is None
    assert llm.seen["extra_body"] == {"thinking": {"type": "disabled"}}


def test_未选择_保持旧行为不传推理参数(env):
    client, _fake = env
    _call(client)
    llm = RecordingLLM.instances[-1]
    assert llm.seen["reasoning_effort"] is None
    assert llm.seen["extra_body"] is None
    assert llm.kwargs["model"] == "deepseek-flash"


def test_所选实例不可用_回退默认模型不崩(env):
    client, fake = env
    fake._session_mgr.meta["s1"] = {"llm_instance_id": "gone", "reasoning_effort": "low"}
    resp = _call(client)
    assert resp.status_code == 200
    llm = RecordingLLM.instances[-1]
    assert llm.kwargs["model"] == "deepseek-flash"
    assert llm.seen["reasoning_effort"] == "low"
