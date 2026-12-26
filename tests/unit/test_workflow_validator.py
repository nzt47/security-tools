# -*- coding: utf-8 -*-
"""Phase 2 IR 校验器测试（无 LLM）。"""
from __future__ import annotations

from agent.workflow_learning.validator import validate_workflow_spec


def _wf(steps, **kw):
    base = dict(id="v-1", name="校验测试", task_signature="校验|测试",
                workflow_type="toolchain", steps=steps)
    base.update(kw)
    return base


def _step(sid="s1", tool="read_file", **kw):
    d = {"step_id": sid, "tool_name": tool, "params_template": {"path": "x"}}
    d.update(kw)
    return d


def _codes(r):
    return [e["code"] for e in r["errors"]]


def test_valid_read_only():
    r = validate_workflow_spec(_wf([_step()]), known_tools={"read_file"},
                                tool_effects={"read_file": "read"})
    assert r["ok"] is True, r


def test_tool_not_allowed():
    r = validate_workflow_spec(_wf([_step(tool="rm_rf")]), known_tools={"read_file"},
                                tool_effects={"rm_rf": "execute"})
    assert r["ok"] is False and "TOOL_NOT_ALLOWED" in _codes(r)


def test_side_effect_mismatch():
    step = _step(tool="write_file", side_effect="read", expect={"non_empty": True})
    r = validate_workflow_spec(_wf([step]), known_tools={"write_file"},
                                tool_effects={"write_file": "write"})
    assert "SIDE_EFFECT_MISMATCH" in _codes(r)


def test_write_requires_expect():
    r1 = validate_workflow_spec(_wf([_step(tool="write_file")]), known_tools={"write_file"},
                                 tool_effects={"write_file": "write"})
    assert "MISSING_EXPECT" in _codes(r1)
    r2 = validate_workflow_spec(_wf([_step(tool="write_file", expect={"non_empty": True})]),
                                 known_tools={"write_file"}, tool_effects={"write_file": "write"})
    assert r2["ok"] is True, r2


def test_unresolved_ref():
    step = _step(params_template={"x": "$step.1.output"})
    r = validate_workflow_spec(_wf([step]), known_tools={"read_file"},
                                tool_effects={"read_file": "read"})
    assert "UNRESOLVED_REF" in _codes(r)


def test_valid_refs():
    s1 = _step("s1", params_template={"x": "$input", "y": "$param.a"})
    s2 = _step("s2", params_template={"a": "$step.s1.output", "b": "$bb.s1.root",
                                     "c": "$step.0.output", "d": "$prev_output"})
    r = validate_workflow_spec(_wf([s1, s2]), known_tools={"read_file"},
                                tool_effects={"read_file": "read"})
    assert r["ok"] is True, r


def test_duplicate_step_id():
    r = validate_workflow_spec(_wf([_step("s1"), _step("s1")]), known_tools={"read_file"},
                                tool_effects={"read_file": "read"})
    assert "DUPLICATE_STEP_ID" in _codes(r)


def test_schema_invalid():
    bad = _wf([_step(tool="", need_llm=True, prompt_template="做点什么")], workflow_type="toolchain")
    r = validate_workflow_spec(bad)
    assert r["ok"] is False and "SCHEMA_INVALID" in _codes(r)


def test_llm_step_requires_prompt():
    bad = _wf([_step(tool="", need_llm=True)], workflow_type="hybrid")
    r = validate_workflow_spec(bad, known_tools=set(), tool_effects={})
    assert "LLM_STEP_NO_PROMPT" in _codes(r)
    good = _wf([_step(tool="", need_llm=True, prompt_template="总结 $input")], workflow_type="hybrid")
    r2 = validate_workflow_spec(good, known_tools=set(), tool_effects={})
    assert r2["ok"] is True, r2