# -*- coding: utf-8 -*-
"""E5-2 会话级工作目录/依赖工具（working_directory / load_workspace_dependencies）—— 只读契约与 YAML。"""
from __future__ import annotations

from pathlib import Path

import yaml

from agent.tools import workspace_env_tools as W

_ROOT = Path(__file__).resolve().parents[2]


class _FakeMgr:
    def __init__(self, root, *, meta=None, project_root="", session_exists=True):
        self.root = Path(root)
        self.meta = dict(meta or {})
        self.project_root = project_root
        self.session_exists = session_exists

    def get_session(self, sid):
        return object() if self.session_exists else None

    def get_session_metadata(self, sid):
        return dict(self.meta)

    def get_session_workspace_dir(self, sid):
        return self.root

    def _project_workspace_root(self, project_id):
        return self.project_root or None

    def workspace_id_for(self, sid):
        return "ws_test"


def test_no_session_is_fail_closed(monkeypatch):
    monkeypatch.setattr(W, "_resolve_session", lambda: "")
    out = W.collect_working_directory()
    assert out["ok"] is False and out["code"] == "no_session"


def test_unknown_session_is_fail_closed(tmp_path):
    mgr = _FakeMgr(tmp_path / "ws", session_exists=False)
    out = W.collect_working_directory("missing", mgr)
    assert out["ok"] is False and out["code"] == "not_found"


def test_bound_workspace_source(tmp_path):
    root = tmp_path / "bound"; root.mkdir()
    mgr = _FakeMgr(root, meta={"workspace_root": str(root)})
    out = W.collect_working_directory("s1", mgr)
    assert out["ok"] is True and out["source"] == "bound"
    assert out["cwd"] == str(root) and out["exists"] is True
    assert out["workspace_id"] == "ws_test"


def test_project_workspace_source(tmp_path):
    root = tmp_path / "proj"; root.mkdir()
    mgr = _FakeMgr(root, meta={"project_id": "p1"}, project_root=str(root))
    out = W.collect_working_directory("s1", mgr)
    assert out["source"] == "project" and out["project_id"] == "p1"


def test_default_workspace_source(tmp_path):
    root = tmp_path / "default"
    mgr = _FakeMgr(root)
    out = W.collect_working_directory("s1", mgr)
    assert out["source"] == "default"
    assert out["exists"] is False and out["writable"] is False
    assert "尚未创建" in out["note"] and not root.exists(), "只读工具不得创建目录"


def test_dependencies_reports_python_and_missing_node(monkeypatch, tmp_path):
    root = tmp_path / "ws"; root.mkdir()
    mgr = _FakeMgr(root)
    from agent.skills_mgmt import node_sandbox
    monkeypatch.setattr(node_sandbox, "_node_exe", lambda: (_ for _ in ()).throw(RuntimeError("no node")))
    monkeypatch.setattr(W.shutil, "which", lambda name: "")
    out = W.collect_dependencies("s1", mgr)
    assert out["ok"] is True and out["cwd"] == str(root)
    assert out["python"]["path"] == W.sys.executable
    assert out["node"] == {"path": "", "available": False}


def test_dependencies_node_available(monkeypatch, tmp_path):
    root = tmp_path / "ws"; root.mkdir()
    mgr = _FakeMgr(root)
    from agent.skills_mgmt import node_sandbox
    monkeypatch.setattr(node_sandbox, "_node_exe", lambda: "/usr/bin/node")
    out = W.collect_dependencies("s1", mgr)
    assert out["node"] == {"path": "/usr/bin/node", "available": True}


def test_yaml_contracts():
    for name in ("working_directory", "load_workspace_dependencies"):
        meta = yaml.safe_load((_ROOT / "data" / "tool_definitions" / (name + ".yaml"))
                              .read_text(encoding="utf-8"))
        assert meta["name"] == name
        assert meta["enabled"] is False, "新工具默认停用"
        assert meta["category"] == "system"
        assert meta["location"] == "local"
        assert meta["effect"] == "read" and meta["risk"] == "low"
        assert meta["schema"]["type"] == "object"
        assert meta["result_schema"]["required"] == ["ok"]
        assert name in W._tools._registry
