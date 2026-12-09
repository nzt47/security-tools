"""一键到底：start/status/cancel 契约（不真起构建）"""
from __future__ import annotations

import json
import os

import pytest

from agent.subagent import takeaway_build as tb
from agent.subagent import takeaway_catalog as cat


class _Spawn:
    def __init__(self):
        self.argv = None
        self.pid = 4321

    def __call__(self, argv, **kwargs):
        self.argv = (argv, kwargs)
        return self


def _root(tmp_path):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    return root


def test_没有状态时是_idle(tmp_path):
    doc = tb.read_autopilot(_root(tmp_path), alive=lambda pid: False)
    assert doc["status"] == "idle"


def test_start_有_ask_owner_直接拒绝(tmp_path, monkeypatch):
    root = _root(tmp_path)
    monkeypatch.setattr(cat, "new_top_level_report", lambda r: {
        "rows": [{"name": "code_x", "suggestion": "ask_owner", "files": 1,
                  "bytes": 1, "has_code": True}],
    })
    with pytest.raises(cat.SelectionError) as ei:
        tb.start_autopilot(root, spawn=_Spawn())
    assert ei.value.code == "E_TAKEAWAY_NEEDS_OWNER"


def test_start_起进程并写状态_可取消(tmp_path, monkeypatch):
    root = _root(tmp_path)
    monkeypatch.setattr(cat, "new_top_level_report", lambda r: {"rows": []})
    monkeypatch.setattr(tb, "read_status", lambda prof: {"status": "idle"})
    spawn = _Spawn()
    doc = tb.start_autopilot(root, spawn=spawn)
    assert doc["status"] == "running" and doc["pid"] == 4321
    assert "--state-file" in spawn.argv[0]
    state = tb.read_autopilot(root, alive=lambda pid: True)
    assert state["status"] == "running"
    killed = []
    tb.cancel_autopilot(root, killer=killed.append, alive=lambda pid: True)
    assert killed == [4321]
    assert tb.read_autopilot(root, alive=lambda pid: True)["status"] == "cancelled"


def test_running_时不允许重复提交(tmp_path, monkeypatch):
    root = _root(tmp_path)
    paths = tb.autopilot_paths(root)
    os.makedirs(paths["root"], exist_ok=True)
    with open(paths["state"], "w", encoding="utf-8") as fh:
        json.dump({"status": "running", "pid": 999, "stage": "classify"}, fh)
    with pytest.raises(tb.TakeawayBuildError) as ei:
        tb.start_autopilot(root, spawn=_Spawn(), alive=lambda pid: True)
    assert ei.value.code == "E_TAKEAWAY_RUNNING"


def test_pid_没了_running_按_failed_报(tmp_path):
    root = _root(tmp_path)
    paths = tb.autopilot_paths(root)
    os.makedirs(paths["root"], exist_ok=True)
    with open(paths["state"], "w", encoding="utf-8") as fh:
        json.dump({"status": "running", "pid": 999, "stage": "build_full"}, fh)
    doc = tb.read_autopilot(root, alive=lambda pid: False)
    assert doc["status"] == "failed"
    assert "进程已退出" in doc["detail"]

def test_cli_有_ask_owner_写_blocked_状态并停(tmp_path):
    from scripts import takeaway_autopilot as auto
    root = _root(tmp_path)
    os.makedirs(os.path.join(root, "data", "code_x"))
    with open(os.path.join(root, "data", "code_x", "a.py"), "w", encoding="utf-8") as fh:
        fh.write("print(1)\n")
    os.makedirs(os.path.join(root, "config"))
    with open(os.path.join(root, "config", "takeaway_data_top_level.json"),
              "w", encoding="utf-8") as fh:
        json.dump({"format": cat.DATA_TOP_LEVEL_FORMAT, "fold": "digits", "names": []}, fh)
    state = os.path.join(root, "state.json")
    code = auto.main(["--repo", root, "--state-file", state, "--yes"])
    assert code == 2
    doc = json.load(open(state, encoding="utf-8"))
    assert doc["status"] == "blocked"
    assert doc["needs_owner"] == ["code_x"]

