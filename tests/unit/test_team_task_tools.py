# -*- coding: utf-8 -*-
"""A1 共享任务板模型工具：创建/依赖门/写范围/乐观锁/会话门 + YAML 契约。"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent.subagent.task_board import TaskBoard
from agent.tools import team_task_tools as T

_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def board(tmp_path, monkeypatch):
    b = TaskBoard(path=str(tmp_path / "board.jsonl"))
    monkeypatch.setattr(T, "_board", lambda: b)
    monkeypatch.setattr(T, "_resolve_actor", lambda: "s-test")
    return b


def test_create_get_list(board):
    out = T.team_task_create(title="收口 E5-2", detail="写测试并部署")
    assert out["ok"] is True
    task = out["task"]
    assert task["task_id"].startswith("manual-")
    assert task["status"] == "pending" and task["source"] == "agent_tool"
    got = T.team_task_get(task_id=task["task_id"])
    assert got["ok"] is True and got["task"]["goal"] == "收口 E5-2"
    listed = T.team_task_list(limit=10)
    assert listed["ok"] is True and listed["count"] >= 1
    assert any(r["task_id"] == task["task_id"] for r in listed["tasks"])


def test_create_validation(board):
    assert T.team_task_create(title="")["ok"] is False
    out = T.team_task_create(title="x" * 121)
    assert out["ok"] is False and out["code"] == "invalid_title"
    out = T.team_task_create(title="ok", depends_on=["nope"])
    assert out["ok"] is False and out["code"] == "dependency_not_found"


def test_write_scopes_validation(board):
    for bad in (["/etc/passwd"], ["../secret"], ["C:\\Windows"]):
        out = T.team_task_create(title="scope", write_scopes=bad)
        assert out["ok"] is False and out["code"] == "invalid_write_scope", bad
    good = T.team_task_create(title="scope", write_scopes=["src/app", "docs/work"])
    assert good["ok"] is True
    assert good["task"]["write_scopes"] == ["src/app", "docs/work"]


def test_claim_requires_dependencies_done(board):
    dep = T.team_task_create(title="依赖任务")["task"]
    child = T.team_task_create(title="后续任务", depends_on=[dep["task_id"]])["task"]
    claim = T.team_task_update(task_id=child["task_id"], action="claim", owner="alice")
    assert claim["ok"] is False and claim["code"] == "dependency_not_done"
    done = T.team_task_update(task_id=dep["task_id"], action="complete", owner="bob")
    assert done["ok"] is True and done["task"]["status"] == "done"
    claim = T.team_task_update(task_id=child["task_id"], action="claim", owner="alice")
    assert claim["ok"] is True and claim["task"]["owner"] == "alice"


def test_expected_version_conflict(board):
    task = T.team_task_create(title="cas")["task"]
    out = T.team_task_update(task_id=task["task_id"], action="claim", owner="alice",
                             expected_version=99)
    assert out["ok"] is False and out["code"] == "stale_revision"
    ok = T.team_task_update(task_id=task["task_id"], action="claim", owner="alice",
                            expected_version=0)
    assert ok["ok"] is True and ok["task"]["version"] == 1


def test_handoff_complete_reopen(board):
    task = T.team_task_create(title="lifecycle")["task"]
    tid = task["task_id"]
    assert T.team_task_update(task_id=tid, action="claim", owner="alice")["ok"] is True
    ho = T.team_task_update(task_id=tid, action="handoff", owner="alice", to="bob")
    assert ho["ok"] is True and ho["task"]["owner"] == "bob"
    done = T.team_task_update(task_id=tid, action="complete", owner="bob")
    assert done["ok"] is True and done["task"]["status"] == "done"
    re = T.team_task_update(task_id=tid, action="reopen", owner="bob")
    assert re["ok"] is True and re["task"]["status"] == "pending"
    assert re["task"]["owner"] == ""


def test_no_session_is_fail_closed(board, monkeypatch):
    monkeypatch.setattr(T, "_resolve_actor", lambda: "")
    assert T.team_task_create(title="x")["code"] == "no_session"
    tid = T.team_task_create(title="x")["task"]["task_id"] if False else ""
    monkeypatch.setattr(T, "_resolve_actor", lambda: "s-test")
    tid = T.team_task_create(title="x")["task"]["task_id"]
    monkeypatch.setattr(T, "_resolve_actor", lambda: "")
    out = T.team_task_update(task_id=tid, action="claim")
    assert out["ok"] is False and out["code"] == "no_session"


def test_yaml_contracts():
    for name in ("team_task_create", "team_task_list", "team_task_get", "team_task_update"):
        meta = yaml.safe_load((_ROOT / "data" / "tool_definitions" / (name + ".yaml"))
                              .read_text(encoding="utf-8"))
        assert meta["name"] == name
        assert meta["enabled"] is False
        assert meta["category"] == "async" and meta["location"] == "local"
        assert meta["effect"] == ("write" if name.endswith(("create", "update")) else "read")
        assert meta["risk"] == "low"
        assert meta["schema"]["type"] == "object"
        assert meta["result_schema"]["required"] == ["ok"]
