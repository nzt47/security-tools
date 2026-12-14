# -*- coding: utf-8 -*-
"""部署 spawn 的 breakaway 语义（口径 §48 / §11.175）。

只有 CREATE_NO_WINDOW 时，后端留在**部署会话**的作业对象里，会话结束整棵树被回收
（12-13 两次无 traceback 消失）。这里锁三件事：
① flags 里确实带 BREAKAWAY；② 被拒（ACCESS_DENIED=OSError）时**必须退回**而不是启动失败；
③ 成功/回退两条路都能被日志看见（否则只能从失败日志反推）。
"""
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import deploy_workbench as D  # noqa: E402


class _FakeProc:
    def __init__(self, pid):
        self.pid = pid


def test_breakaway_flag_位在(monkeypatch):
    monkeypatch.setattr(D.os, "name", "nt")
    on, off = D.spawn_flags(breakaway=True), D.spawn_flags(breakaway=False)
    assert on & D.CREATE_BREAKAWAY_FROM_JOB, "breakaway=True 必须带脱离位"
    assert not (off & D.CREATE_BREAKAWAY_FROM_JOB), "回退路径不许带脱离位"
    assert on & D.CREATE_NO_WINDOW and off & D.CREATE_NO_WINDOW, "两条都要保留不弹窗"


def test_成功路径记_breakaway_on(monkeypatch):
    seen = []

    def fake_popen(argv, creationflags=0, **kwargs):
        seen.append(creationflags)
        return _FakeProc(4242)

    monkeypatch.setattr(D.subprocess, "Popen", fake_popen)
    logs = []
    monkeypatch.setattr(D, "log", lambda m: logs.append(m))
    proc, broke = D._spawn_prefer_breakaway(["py", "app_server.py"], {})
    assert proc.pid == 4242 and broke is True
    assert seen[0] & D.CREATE_BREAKAWAY_FROM_JOB


def test_被拒时退回且不抛(monkeypatch):
    calls = []

    def fake_popen(argv, creationflags=0, **kwargs):
        calls.append(creationflags)
        if len(calls) == 1:
            raise OSError(5, "Access is denied")
        return _FakeProc(777)

    monkeypatch.setattr(D.subprocess, "Popen", fake_popen)
    logs = []
    monkeypatch.setattr(D, "log", lambda m: logs.append(m))
    proc, broke = D._spawn_prefer_breakaway(["py", "app_server.py"], {})
    assert proc.pid == 777 and broke is False, "访问被拒必须退回旧 flags 并起得来"
    assert len(calls) == 2 and not (calls[1] & D.CREATE_BREAKAWAY_FROM_JOB)
    assert any("breakaway 被拒" in m for m in logs), "回退必须留日志"


def test_其它_OSError_也退回(monkeypatch):
    def fake_popen(argv, creationflags=0, **kwargs):
        if creationflags & D.CREATE_BREAKAWAY_FROM_JOB:
            raise OSError(87, "The parameter is incorrect")
        return _FakeProc(1)

    monkeypatch.setattr(D.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(D, "log", lambda m: None)
    assert D._spawn_prefer_breakaway(["py"], {})[1] is False
