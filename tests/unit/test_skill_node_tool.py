# -*- coding: utf-8 -*-
"""技能 Node 资产试用工具（skill_node_run）—— 白名单/状态门/固定文案 + YAML 契约。"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from agent.tools import skill_node_tools

_ROOT = Path(__file__).resolve().parents[2]
_YAML_PATH = _ROOT / "data" / "tool_definitions" / "skill_node_run.yaml"


class _FakeStore:
    def list_assets(self, sid):
        return []


def _svc(*, enabled=True, status="approved", raises=None):
    def _get(sid):
        if raises is not None:
            raise raises
        return SimpleNamespace(id=sid, enabled=enabled, status=status)

    return SimpleNamespace(get=_get, file_store=_FakeStore())


@pytest.fixture
def patch_svc(monkeypatch):
    import agent.state_manager as sm
    def _apply(svc):
        monkeypatch.setattr(sm, "get_skills_mgmt_service", lambda: svc, raising=True)
        return svc
    return _apply


@pytest.fixture
def sandbox(monkeypatch):
    from agent.skills_mgmt import node_sandbox
    state = {"assets": [{"path": "scripts/hello.mjs", "name": "hello.mjs", "bytes": 10}],
             "calls": [], "result": {"ok": True, "exit_code": 0, "timed_out": False,
                                      "stdout": "hello", "stderr": "",
                                      "duration_ms": 3.2, "sandbox": "node --permission"}}
    monkeypatch.setattr(node_sandbox, "list_node_assets",
                        lambda sid: list(state["assets"]))
    def _run(sid, rel, *, args=None, timeout_sec=20, file_store=None):
        state["calls"].append({"sid": sid, "rel": rel, "args": args, "timeout": timeout_sec})
        return dict(state["result"])
    monkeypatch.setattr(node_sandbox, "run_node_asset", _run)
    return state


def test_missing_skill_id_is_rejected():
    out = skill_node_tools.skill_node_run(skill_id="", path="scripts/a.mjs")
    assert out["ok"] is False and "skill_id" in out["error"]


def test_unknown_skill_hides_exception_text(patch_svc):
    patch_svc(_svc(raises=KeyError("SECRET")))
    out = skill_node_tools.skill_node_run(skill_id="nope", path="scripts/a.mjs")
    assert out["ok"] is False and out["skill_id"] == "nope"
    assert "SECRET" not in json.dumps(out, ensure_ascii=False)
    assert "KeyError" not in json.dumps(out, ensure_ascii=False)


def test_disabled_or_unapproved_skill_is_rejected(patch_svc):
    patch_svc(_svc(enabled=False))
    out = skill_node_tools.skill_node_run(skill_id="s", path="scripts/a.mjs")
    assert out["ok"] is False and "停用" in out["error"]

    patch_svc(_svc(status="draft"))
    out = skill_node_tools.skill_node_run(skill_id="s", path="scripts/a.mjs")
    assert out["ok"] is False and "draft" in out["error"]


def test_no_node_assets_is_not_applicable(patch_svc, sandbox):
    sandbox["assets"] = []
    patch_svc(_svc())
    out = skill_node_tools.skill_node_run(skill_id="s", path="scripts/a.mjs")
    assert out["ok"] is False and out["applicable"] is False
    assert sandbox["calls"] == []


def test_non_whitelist_path_rejected_with_available_list(patch_svc, sandbox):
    patch_svc(_svc())
    out = skill_node_tools.skill_node_run(skill_id="s", path="../evil.mjs")
    assert out["ok"] is False and "白名单" in out["error"]
    assert out["available_assets"] == ["scripts/hello.mjs"]
    assert sandbox["calls"] == []


def test_success_returns_output_and_passes_args_timeout(patch_svc, sandbox):
    patch_svc(_svc())
    out = skill_node_tools.skill_node_run(
        skill_id="s", path="scripts/hello.mjs", args=["--x", "1"], timeout=15)
    assert out["ok"] is True and out["exit_code"] == 0
    assert out["stdout_tail"] == "hello" and out["path"] == "scripts/hello.mjs"
    assert sandbox["calls"] == [{"sid": "s", "rel": "scripts/hello.mjs",
                                 "args": ["--x", "1"], "timeout": 15}]


def test_node_sandbox_error_is_mapped_without_leak(patch_svc, sandbox, monkeypatch):
    from agent.skills_mgmt import node_sandbox
    def _deny(*a, **k):
        raise node_sandbox.NodeSandboxError("SECRET_INTERNAL 不在该技能的 assets 白名单里")
    monkeypatch.setattr(node_sandbox, "run_node_asset", _deny)
    patch_svc(_svc())
    out = skill_node_tools.skill_node_run(skill_id="s", path="scripts/hello.mjs")
    assert out["ok"] is False
    assert "SECRET_INTERNAL" not in json.dumps(out, ensure_ascii=False)
    assert "NodeSandboxError" not in json.dumps(out, ensure_ascii=False)


def _registered_literal() -> dict:
    src = Path(skill_node_tools.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            fn = dec.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name != "register":
                continue
            args = [ast.literal_eval(a) for a in dec.args]
            schema = None
            for kw in dec.keywords:
                if kw.arg == "schema":
                    schema = ast.literal_eval(kw.value)
            return {"name": args[0], "description": args[1], "schema": schema}
    raise AssertionError("没找到 register 装饰器（description/schema 必须是静态字面量）")


def test_yaml_matches_registered_description_and_schema():
    doc = yaml.safe_load(_YAML_PATH.read_text(encoding="utf-8"))
    reg = _registered_literal()
    assert doc["name"] == reg["name"] == skill_node_tools.TOOL_NAME
    assert doc["description"] == reg["description"]
    assert doc["schema"] == reg["schema"]
    assert doc["enabled"] is False, "新增可执行能力必须默认停用（先观察）"
    assert doc["category"] == "code"
    assert doc["effect"] == "execute" and doc["risk"] == "high"
    assert doc["llm_callable"] is True and doc["permission_level"] == "restricted"
    assert doc["sandbox_allowed"] is False
