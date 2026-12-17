# -*- coding: utf-8 -*-
"""提示词影响因素 · 试跑参数透传回归（2026-12-17 重构）。

旧实现只读 maxTokens：temperature / top_p 滑块在默认后端路径里被静默丢弃；
前端还会把写死的 model=gpt-4o-mini 传给后端，盖掉 .env 模型（实测 502）。
本文件锁定：不传 model 时用服务端配置；三项参数校验后实际交到 LLMService.chat；
top_p 走 extra_body；响应回报本次实际参数与耗时。
"""
from __future__ import annotations

import importlib
import logging
import sys
import types


def _make_client(monkeypatch):
    fake = types.ModuleType("app_server")
    fake.require_token = lambda f: f
    fake.log_request = lambda *a, **k: (lambda f: f)
    fake.logger = logging.getLogger("fake_app_server")
    monkeypatch.setitem(sys.modules, "app_server", fake)

    from flask import Flask

    mod = importlib.import_module("plugins.chat")
    app = Flask(__name__)
    app.register_blueprint(mod.bp)
    app.config["TESTING"] = True
    return app.test_client(), mod


def _fake_service(monkeypatch, mod, *, text="模型回答"):
    calls = {}

    class _Svc:
        def __init__(self, **kwargs):
            calls["init"] = kwargs

        def chat(self, *args, **kwargs):
            calls["args"] = args
            calls["kwargs"] = kwargs
            return text

    import memory.llm_service as lls
    monkeypatch.setattr(lls, "LLMService", _Svc)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_API_KEY", "test-key-not-a-secret")
    monkeypatch.setenv("LLM_MODEL", "env-model-under-test")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    return calls


def test_preview_passes_temperature_top_p_and_max_tokens(monkeypatch):
    client, mod = _make_client(monkeypatch)
    calls = _fake_service(monkeypatch, mod)
    resp = client.post("/api/prompt-lab/llm-preview", json={
        "prompt": "测试用户消息", "systemPrompt": "测试系统消息", "model": "",
        "maxTokens": 777, "temperature": 0.4, "topP": 0.85,
    })
    assert resp.status_code == 200
    data = (resp.get_json() or {}).get("data") or {}
    assert data["text"] == "模型回答"
    assert data["model"] == "env-model-under-test"
    assert data["provider"] == "deepseek"
    assert data["temperature"] == 0.4 and data["topP"] == 0.85 and data["maxTokens"] == 777
    assert isinstance(data["elapsedMs"], int) and data["elapsedMs"] >= 0

    assert calls["init"]["model"] == "env-model-under-test", "model 省略时必须用服务端配置"
    kw = calls["kwargs"]
    assert kw["temperature"] == 0.4
    assert kw["max_tokens"] == 777
    assert kw["extra_body"] == {"top_p": 0.85}
    assert kw["system_prompt"] == "测试系统消息"
    assert calls["args"] == ([{"role": "user", "content": "测试用户消息"}],)


def test_preview_omitted_top_p_is_not_forced(monkeypatch):
    client, mod = _make_client(monkeypatch)
    calls = _fake_service(monkeypatch, mod)
    monkeypatch.setattr(mod, "_resolve_stream_max_tokens", lambda model: 4321)
    resp = client.post("/api/prompt-lab/llm-preview", json={"prompt": "hi"})
    assert resp.status_code == 200
    data = (resp.get_json() or {}).get("data") or {}
    assert data["temperature"] == 0.7
    assert data["topP"] is None
    assert data["maxTokens"] == 4321, "maxTokens 缺省必须复用工作台统一上限口径"
    assert calls["kwargs"]["temperature"] == 0.7
    assert calls["kwargs"]["max_tokens"] == 4321
    assert calls["kwargs"]["extra_body"] is None


def test_preview_rejects_out_of_range_params(monkeypatch):
    client, mod = _make_client(monkeypatch)
    calls = _fake_service(monkeypatch, mod)
    bad_cases = [
        ({"temperature": 2.1}, "temperature"),
        ({"temperature": "abc"}, "temperature"),
        ({"topP": 1.2}, "topP"),
        ({"maxTokens": 0}, "maxTokens"),
    ]
    for patch, name in bad_cases:
        resp = client.post("/api/prompt-lab/llm-preview", json={"prompt": "hi", **patch})
        assert resp.status_code == 400, patch
        body = resp.get_json() or {}
        assert name in (body.get("message") or ""), patch
    assert "kwargs" not in calls, "参数校验失败时不得调用上游模型"
