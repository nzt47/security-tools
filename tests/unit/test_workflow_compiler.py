# -*- coding: utf-8 -*-
"""Phase 2 编译器测试（注入 stub caller，不真调 LLM）。"""
from __future__ import annotations

import json

from agent.workflow_learning import compiler


def _ir(**over):
    base = {"id": "c-1", "name": "编译测试", "task_signature": "读取|文件",
            "workflow_type": "toolchain",
            "steps": [{"step_id": "s1", "tool_name": "read_file",
                       "params_template": {"path": "x"}}]}
    base.update(over)
    return base


def _caller(payload):
    return lambda system_prompt, user_prompt: json.dumps(payload, ensure_ascii=False)


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv(compiler.SWITCH_ENV, raising=False)
    called = []
    r = compiler.compile_intent("读文件", llm_caller=lambda s, u: called.append(1) or "{}")
    assert r["code"] == "COMPILER_DISABLED" and called == []


def test_backend_unavailable(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_intent("读文件")
    assert r["code"] == "COMPILER_BACKEND_UNAVAILABLE"


def test_valid_compile(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_intent("读取 x 文件", llm_caller=_caller({"status": "ok", "bundle": _ir()}),
                                known_tools={"read_file"}, tool_effects={"read_file": "read"})
    assert r["ok"] is True and r["ir"]["id"] == "c-1" and r["attempts"] == 1, r


def test_uncompilable(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_intent("发外部邮件", llm_caller=_caller(
        {"status": "uncompilable", "missing_capabilities": ["mail"]}))
    assert r["code"] == "UNCOMPILABLE" and r["missing_capabilities"] == ["mail"]


def test_non_json_then_validation_failed(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_intent("x", llm_caller=lambda s, u: "not json",
                                known_tools={"read_file"}, tool_effects={"read_file": "read"},
                                max_attempts=2)
    assert r["ok"] is False and r["attempts"] == 2
    assert any(e.get("code") == "OUTPUT_NOT_JSON" for e in r["errors"])


def test_invalid_then_valid_retry(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    bad = _ir(steps=[{"step_id": "s1", "tool_name": "nope",
                      "params_template": {}}])
    outputs = [_caller({"status": "ok", "bundle": bad}), _caller({"status": "ok", "bundle": _ir()})]
    seq = iter(outputs)
    r = compiler.compile_intent("读取 x", llm_caller=lambda s, u: next(seq)(s, u),
                                known_tools={"read_file"}, tool_effects={"read_file": "read"})
    assert r["ok"] is True and r["attempts"] == 2, r


def test_write_without_expect_rejected(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    bad = _ir(steps=[{"step_id": "s1", "tool_name": "write_file",
                      "params_template": {"path": "a", "content": "b"}}])
    r = compiler.compile_intent("写文件", llm_caller=_caller({"status": "ok", "bundle": bad}),
                                known_tools={"write_file"}, tool_effects={"write_file": "write"})
    assert r["ok"] is False and any(e.get("code") == "MISSING_EXPECT" for e in r["errors"])

def test_default_backend_disabled(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_intent("读文件", use_default_backend=False)
    assert r["code"] == "COMPILER_BACKEND_UNAVAILABLE"


def test_minimal_replan_requires_human_review(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_minimal_replan(
        "读取 x 文件", _ir(), "s1", "timeout: 30s",
        llm_caller=_caller({"status": "ok", "bundle": _ir()}),
        known_tools={"read_file"}, tool_effects={"read_file": "read"})
    assert r["ok"] is True and r["requires_human_review"] is True, r


def test_minimal_replan_uncompilable(monkeypatch):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    r = compiler.compile_minimal_replan(
        "发邮件", _ir(), "s1", "no tool",
        llm_caller=_caller({"status": "uncompilable", "missing_capabilities": ["mail"]}),
        known_tools={"read_file"}, tool_effects={"read_file": "read"})
    assert r["code"] == "UNCOMPILABLE"

def test_default_backend_budget_exceeded(monkeypatch, tmp_path):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    monkeypatch.setenv("CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT", "1")
    monkeypatch.setattr(compiler, "BUDGET_FILE", tmp_path / "budget.json")
    monkeypatch.setattr(compiler, "_default_caller",
                        lambda: _caller({"status": "ok", "bundle": _ir()}))
    kw = dict(known_tools={"read_file"}, tool_effects={"read_file": "read"})
    r1 = compiler.compile_intent("读取 x", **kw)
    assert r1["ok"] is True
    assert r1["schema_version"] == "workflow-ir-v0"
    assert r1["compiler_model"]
    assert r1["budget"]["used"] == 1
    r2 = compiler.compile_intent("读取 x", **kw)
    assert r2["ok"] is False and r2["code"] == "COMPILER_BUDGET_EXCEEDED"
    data = json.loads((tmp_path / "budget.json").read_text(encoding="utf-8"))
    assert data["used"] == 1


def test_injected_caller_bypasses_budget(monkeypatch, tmp_path):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    monkeypatch.setenv("CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT", "0")
    monkeypatch.setattr(compiler, "BUDGET_FILE", tmp_path / "budget.json")
    r = compiler.compile_intent("读取 x", llm_caller=_caller({"status": "ok", "bundle": _ir()}),
                                known_tools={"read_file"}, tool_effects={"read_file": "read"})
    assert r["ok"] is True
    assert not (tmp_path / "budget.json").exists()

def test_token_budget_accumulates_and_blocks(monkeypatch, tmp_path):
    monkeypatch.setenv(compiler.SWITCH_ENV, "1")
    monkeypatch.setenv("CP_WORKFLOW_COMPILER_DAILY_CALL_LIMIT", "10")
    monkeypatch.setenv("CP_WORKFLOW_COMPILER_DAILY_TOKEN_LIMIT", "20")
    monkeypatch.setattr(compiler, "BUDGET_FILE", tmp_path / "budget.json")

    def fake():
        def _call(system_prompt, user_prompt):
            _call.last_usage = {"prompt_tokens": 10, "completion_tokens": 5,
                                "total_tokens": 15}
            return json.dumps({"status": "ok", "bundle": _ir()})
        _call.last_usage = None
        return _call

    monkeypatch.setattr(compiler, "_default_caller", fake)
    kw = dict(known_tools={"read_file"}, tool_effects={"read_file": "read"})
    r1 = compiler.compile_intent("读取 x", **kw)
    assert r1["ok"] is True
    assert r1["usage"]["total_tokens"] == 15
    assert r1["budget"]["total_tokens"] == 15
    assert r1["budget"]["limit_tokens"] == 20
    r2 = compiler.compile_intent("读取 x", **kw)
    assert r2["ok"] is True and r2["budget"]["total_tokens"] == 30
    r3 = compiler.compile_intent("读取 x", **kw)
    assert r3["ok"] is False and r3["code"] == "COMPILER_BUDGET_EXCEEDED"
    assert r3["budget"]["total_tokens"] == 30


def test_default_caller_captures_llm_usage(monkeypatch):
    from types import SimpleNamespace
    import agent.context.session_title as st

    class _Resp:
        usage = SimpleNamespace(prompt_tokens=12, completion_tokens=8, total_tokens=20)

    class _FakeLLM:
        def __init__(self):
            self._last_chat_response = None

        def chat(self, rows, **kw):
            self._last_chat_response = _Resp()
            return json.dumps({"status": "ok", "bundle": _ir()})

    monkeypatch.setattr(st, "build_llm", lambda timeout=0: _FakeLLM())
    caller = compiler._default_caller()
    assert caller is not None
    caller("sys", "user")
    assert caller.last_usage == {"prompt_tokens": 12, "completion_tokens": 8,
                                "total_tokens": 20}