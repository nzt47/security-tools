# -*- coding: utf-8 -*-
"""P2-4 P1：子代理冷恢复 resume（默认关）+ transcript 脱敏落盘"""
from __future__ import annotations

import json

import pytest

from agent.subagent import runs as runs_mod
from agent.subagent import resume as resume_mod
from agent.subagent.executor import ExecutionOutcome


def _setup(tmp_path, monkeypatch, *, resume_on=True, persist=False):
    monkeypatch.setenv(runs_mod.ENABLED_ENV, "1")
    monkeypatch.setenv(runs_mod.PERSIST_ENV, "1" if persist else "0")
    monkeypatch.delenv(runs_mod.MAX_DEPTH_ENV, raising=False)
    monkeypatch.delenv(runs_mod.MAX_ACTIVE_PER_TREE_ENV, raising=False)
    if resume_on:
        monkeypatch.setenv(resume_mod.RESUME_ENV, "1")
    else:
        monkeypatch.delenv(resume_mod.RESUME_ENV, raising=False)
    reg = runs_mod.RunRegistry(root=str(tmp_path / "runs"),
                               snapshot_path=str(tmp_path / "runs.json"))
    monkeypatch.setattr(runs_mod, "run_registry", reg)
    return reg


def _resume_input(**over):
    data = {
        "goal": "把 docs/zh 下 12 篇设计稿抽取为可复现步骤序列",
        "constraints": ["只读仓库，不得修改任何文件"],
        "prior_artifacts": ["docs/a.md"],
        "prohibitions": ["不得访问网络"],
        "artifact_format": "JSON Lines",
        "budget_tokens": 20000,
        "timeout_seconds": 60.0,
        "callback_url": "internal://pipeline/stage2",
        "line_id": "engineering",
        "role_template": "research",
        "model_id": "",
    }
    data.update(over)
    return data


class _Mgr:
    def __init__(self, reg, *, ok=True):
        self.reg = reg
        self.calls = []
        self.ok = ok

    def delegate(self, config, ctx, **kwargs):
        self.calls.append({"config": config, "ctx": ctx, "kwargs": kwargs})
        new = self.reg.register(
            subagent="resume", delegation_id=ctx.delegation_id, name=config.name,
            resumed_from=str(ctx.metadata.get("resumed_from") or ""),
            resume_input={"goal": ctx.goal, "artifact_format": ctx.artifact_format})
        self.reg.finish(new, "done" if self.ok else "failed")
        return ExecutionOutcome(delegation_id=ctx.delegation_id, ok=self.ok,
                                tier="jsonl", output_text="resumed output",
                                payload={"summary": "恢复后的结果"})


def _seed(reg, *, persist=False, **over):
    h = reg.register(subagent="alpha", delegation_id="d-old", name="researcher",
                     resume_input=_resume_input(**over))
    h.set_output("上次的结论摘要")
    reg.finish(h, "done")
    return h


def test_resume_disabled_by_default(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch, resume_on=False)
    old = _seed(reg)
    mgr = _Mgr(reg)
    out = resume_mod.resume_run(old.run_id, mgr=mgr, llm=object())
    assert out["ok"] is False and out["code"] == "resume_disabled"
    assert mgr.calls == []


def test_running_run_cannot_be_cold_resumed(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1", name="r", resume_input=_resume_input())
    out = resume_mod.resume_run(h.run_id, mgr=_Mgr(reg), llm=object())
    assert out["code"] == "run_not_finished"


def test_missing_resume_input_is_rejected(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1", name="r")  # 旧记录无 resume_input
    reg.finish(h, "interrupted")
    out = resume_mod.resume_run(h.run_id, mgr=_Mgr(reg), llm=object())
    assert out["code"] == "resume_data_missing"


def test_resume_creates_new_run_with_resumed_from_and_recomputed_inputs(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch)
    old = _seed(reg)
    mgr = _Mgr(reg)
    out = resume_mod.resume_run(old.run_id, mgr=mgr, llm=object())
    assert out["ok"] is True, out
    assert out["action"] == "resume" and out["resumed_from"] == old.run_id
    assert out["replay"] == "summary"
    new = reg.get(out["new_run_id"])
    assert new is not None and new.resumed_from == old.run_id
    assert new.delegation_id != old.delegation_id
    # 旧 run 不被改写
    assert reg.get(old.run_id).status == "done"
    # 恢复输入：原 goal/constraints/artifact_format + 旧结果摘要追加进 constraints
    call = mgr.calls[0]
    ctx = call["ctx"]
    assert ctx.goal == _resume_input()["goal"]
    assert ctx.constraints[0] == "只读仓库，不得修改任何文件"
    assert any("上次的结论摘要" in c for c in ctx.constraints)
    assert ctx.artifact_format == "JSON Lines"
    assert ctx.metadata["resumed_from"] == old.run_id
    # 名字/声明标识重建（按当前词表），工具集按当前默认白名单重新授予
    cfg = call["config"]
    assert cfg.name == "researcher" and cfg.line_id == "engineering"
    assert cfg.role_template == "research"
    kwargs = call["kwargs"]
    assert kwargs["tools"] == kwargs["authorized_capabilities"]
    assert "credentials" not in kwargs  # 不继承旧凭据
    assert kwargs["destroy_after"] is True


def test_resume_quota_is_two_per_run(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch)
    old = _seed(reg)
    mgr = _Mgr(reg)
    r1 = resume_mod.resume_run(old.run_id, mgr=mgr, llm=object())
    r2 = resume_mod.resume_run(old.run_id, mgr=mgr, llm=object())
    assert r1["ok"] and r2["ok"]
    assert reg.count_resumed_from(old.run_id) == 2
    r3 = resume_mod.resume_run(old.run_id, mgr=mgr, llm=object())
    assert r3["ok"] is False and r3["code"] == "resume_limit_reached"
    assert len(mgr.calls) == 2


def test_resume_invalid_replay_and_timeout(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch)
    old = _seed(reg)
    mgr = _Mgr(reg)
    assert resume_mod.resume_run(old.run_id, replay="bogus", mgr=mgr) ["code"] == "resume_invalid_replay"
    assert resume_mod.resume_run(old.run_id, timeout_seconds=-1, mgr=mgr)["code"] == "resume_invalid_timeout"
    assert mgr.calls == []


def test_transcript_sanitizer_redacts_secrets_and_truncates():
    row = {
        "role": "tool_call",
        "api_key": "sk-live-123456",
        "Authorization": "Bearer abc",
        "params": {"password": "pw", "query": "x" * 900},
        "output": ["item"] * 50,
    }
    out = runs_mod.sanitize_transcript(row)
    assert out["api_key"] == "[REDACTED]"
    assert out["Authorization"] == "[REDACTED]"
    assert out["params"]["password"] == "[REDACTED]"
    assert "truncated" in out["params"]["query"] and len(out["params"]["query"]) < 600
    assert len(out["output"]) == runs_mod.TRANSCRIPT_LIST_MAX


def test_transcript_is_written_only_when_persist_is_on(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch, persist=False)
    h = reg.register(subagent="alpha", delegation_id="d-1", name="r")
    assert reg.write_transcript(h, [{"role": "result", "token": "t"}]) == ""
    assert reg.read_transcript(h.run_id) == []

    reg2 = _setup(tmp_path / "p", monkeypatch, persist=True)
    h2 = reg2.register(subagent="alpha", delegation_id="d-2", name="r")
    path = reg2.write_transcript(h2, [
        {"role": "tool_call", "tool": "read_file", "params": {"api_key": "sk-xx"}},
        {"role": "result", "summary": "ok"},
    ])
    assert path and path.endswith("transcript.jsonl")
    rows = reg2.read_transcript(h2.run_id, limit=10)
    assert rows[0]["params"]["api_key"] == "[REDACTED]"
    assert rows[1]["summary"] == "ok"
    # meta 读回：resume_input / transcript / resumed_from 都可跨重启保留
    h3 = reg2.register(subagent="beta", delegation_id="d-3", name="child",
                       resumed_from=h2.run_id, resume_input=_resume_input())
    reg2.finish(h3, "interrupted")
    reg_again = runs_mod.RunRegistry(root=str(tmp_path / "p" / "runs"),
                                     snapshot_path=str(tmp_path / "p" / "runs.json"))
    restored = reg_again.get(h3.run_id)
    assert restored.resumed_from == h2.run_id
    assert restored.resume_input["goal"] == _resume_input()["goal"]
    assert restored.has_resume_input if hasattr(restored, "has_resume_input") else True


def test_transcript_replay_includes_sanitized_transcript(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch, persist=True)
    old = _seed(reg)
    reg.write_transcript(old, [
        {"role": "tool_call", "tool": "read_file", "params": {"api_key": "sk-secret"}},
        {"role": "result", "summary": "摘要来了"},
    ])
    mgr = _Mgr(reg)
    out = resume_mod.resume_run(old.run_id, replay="transcript", mgr=mgr, llm=object())
    assert out["ok"] is True
    note = mgr.calls[0]["ctx"].constraints[-1]
    assert "read_file" in note and "摘要来了" in note
    assert "sk-secret" not in note and "[REDACTED]" in note
    # summary 档不带 transcript
    mgr2 = _Mgr(reg)
    out2 = resume_mod.resume_run(old.run_id, replay="summary", mgr=mgr2, llm=object())
    assert out2["ok"] is True
    assert "read_file" not in mgr2.calls[0]["ctx"].constraints[-1]


def test_transcript_replay_missing_transcript_rejected(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch, persist=True)
    old = _seed(reg)
    out = resume_mod.resume_run(old.run_id, replay="transcript", mgr=_Mgr(reg), llm=object())
    assert out["code"] == "resume_transcript_missing"


def test_control_action_resume_routes_to_resume_run(tmp_path, monkeypatch):
    from agent.tools import subagent_control as sc

    reg = _setup(tmp_path, monkeypatch)
    old = _seed(reg)
    mgr = _Mgr(reg)

    class _Dl:
        _subagent_mgr = mgr
        _llm = object()

    out = sc.run_action("resume", run_id=old.run_id, replay="summary", dl=_Dl())
    assert out["ok"] is True and out["action"] == "resume"
    assert len(mgr.calls) == 1


def test_resume_restores_provider_reasoning_temperature(tmp_path, monkeypatch):
    """P2-5：原 run 按次选了宿主 provider/推理等级/温度，恢复时按当前配置重建同一路由。"""
    reg = _setup(tmp_path, monkeypatch)
    old = _seed(reg, provider="inst-1", llm_instance_id="inst-1",
                reasoning_effort="high", llm_temperature=0.2, model_id="gpt-x")
    from agent.subagent import llm_factory

    monkeypatch.setattr(llm_factory, "host_llm_config", lambda: {
        "default_llm_instance": "inst-1",
        "llm_instances": [{"id": "inst-1", "name": "OpenAI", "provider": "openai",
                            "model": "gpt-x", "api_key": "sk-test-0123456789abcdef",
                            "base_url": "https://example.invalid/v1", "enabled": True}],
    })

    class _Parent:
        model = "deepseek-flash"
        provider = "deepseek"

    mgr = _Mgr(reg)
    out = resume_mod.resume_run(old.run_id, mgr=mgr, llm=_Parent())
    assert out["ok"] is True, out
    cfg = mgr.calls[0]["config"]
    assert cfg.llm_temperature == 0.2
    used = mgr.calls[0]["kwargs"]["llm"]
    assert getattr(used, "model", "") == "gpt-x"
    assert getattr(used, "reasoning_effort", "") == "high"
    assert out["llm"]["source"] == "provider"
    assert out["llm"]["instance_id"] == "inst-1"
    assert out["llm"]["reasoning_effort"] == "high"


def test_resume_provider_gone_falls_back_with_visible_error(tmp_path, monkeypatch):
    reg = _setup(tmp_path, monkeypatch)
    old = _seed(reg, provider="inst-gone", llm_instance_id="inst-gone", model_id="gpt-x")
    from agent.subagent import llm_factory

    monkeypatch.setattr(llm_factory, "host_llm_config", lambda: {"llm_instances": []})

    class _Parent:
        model = "deepseek-flash"
        provider = "deepseek"

    mgr = _Mgr(reg)
    out = resume_mod.resume_run(old.run_id, mgr=mgr, llm=_Parent())
    assert out["ok"] is True, out
    assert out["llm"]["source"] == "fallback-after-error"
    assert out["llm"]["error"]
    assert mgr.calls[0]["kwargs"]["llm"] is not None