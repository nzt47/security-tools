"""git worktree 模型工具（2027-01-01 P2）：两把钥匙与参数转发合同测试。"""
from __future__ import annotations

import pytest

from agent import git_worktree as wt
from agent import tools as T
from agent.tools import worktree_tools


@pytest.fixture(autouse=True)
def _registered():
    worktree_tools.register_all()


def test_panel_disabled_blocks_all_actions(monkeypatch):
    monkeypatch.setattr(wt, "enabled", lambda: False)
    called = []
    monkeypatch.setattr(wt, "collect", lambda *a, **k: called.append(1) or {"ok": True})
    r = T.get_handler("worktree")(action="list")
    assert r["ok"] is False and r["code"] == "disabled" and called == []


def test_list_calls_collect(monkeypatch):
    monkeypatch.setattr(wt, "enabled", lambda: True)
    monkeypatch.setattr(wt, "collect", lambda: {"ok": True, "worktrees": []})
    assert T.get_handler("worktree")(action="list") == {"ok": True, "worktrees": []}


def test_write_actions_need_write_switch(monkeypatch):
    monkeypatch.setattr(wt, "enabled", lambda: True)
    monkeypatch.setattr(wt, "write_enabled", lambda: False)
    called = []
    monkeypatch.setattr(wt, "create", lambda *a, **k: called.append(1) or {"ok": True})
    monkeypatch.setattr(wt, "commit", lambda *a, **k: called.append(2) or {"ok": True})
    r = T.get_handler("worktree")(action="create", name="x")
    assert r["ok"] is False and r["code"] == "write_disabled" and called == []
    r2 = T.get_handler("worktree")(action="commit", name="x", message="m")
    assert r2["ok"] is False and r2["code"] == "write_disabled" and called == []


def test_create_and_commit_forward_args(monkeypatch):
    monkeypatch.setattr(wt, "enabled", lambda: True)
    monkeypatch.setattr(wt, "write_enabled", lambda: True)
    seen = []
    monkeypatch.setattr(wt, "create", lambda name: seen.append(("create", name)) or {"ok": True, "name": name})
    monkeypatch.setattr(wt, "commit", lambda name, message: seen.append(("commit", name, message)) or {"ok": True, "name": name, "message": message})
    assert T.get_handler("worktree")(action="create", name="foo")["ok"] is True
    r = T.get_handler("worktree")(action="commit", name="foo", message="msg")
    assert r["ok"] is True and r["message"] == "msg"
    assert seen == [("create", "foo"), ("commit", "foo", "msg")]


def test_bad_action_rejected(monkeypatch):
    monkeypatch.setattr(wt, "enabled", lambda: True)
    r = T.get_handler("worktree")(action="delete")
    assert r["ok"] is False and r["code"] == "bad_action"


def test_registered_with_schema():
    names = {t["name"] for t in T.list_tools()}
    assert "worktree" in names
    sch = T.get_tool_schema("worktree")
    assert "action" in sch["properties"] and sch["required"] == ["action"]
