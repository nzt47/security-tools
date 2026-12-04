"""`scripts/service_run.py` —— 幂等探活（2026-11-30，2026-12-04 补进程判据）

【为什么钉】计划任务每 5 分钟跑一次；探活判据写错会在已有实例上再拉一个（双主、抢端口）。
两种确定态：有监听 / 没监听；2026-12-04 再加一条**进程**判据 —— 后端从 spawn 到 bind 要
~60s，这段窗口端口是"没在跑"的假象，只看端口会被再拉起一个（实测双开）。
"""
from __future__ import annotations

import socket

from scripts import service_run
from scripts.service_run import is_listening


class _FakeProc:
    def __init__(self, pid, cmdline):
        self.info = {"pid": pid, "cmdline": cmdline}


class _BoomProc:
    """命令行读不到（进程恰好退出 / 无权限）——必须被跳过而不是让探活整体失败。"""

    @property
    def info(self):
        raise RuntimeError("进程已退出")


def test_没有监听时返回False():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # 端口刚释放，此时应无监听
    assert is_listening(port) is False


def test_有监听时返回True():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert is_listening(port) is True
    finally:
        server.close()


def test_进程扫描_识别app_server并跳过自身(monkeypatch):
    monkeypatch.setattr(service_run.os, "getpid", lambda: 100)
    pids = service_run._scan_backend_pids([
        _FakeProc(100, ["python.exe", "app_server.py"]),                 # 自己（service_run 若被误判）
        _FakeProc(101, ["python.exe", "app_server.py", "--port", "5678"]),
        _FakeProc(102, ["python.exe", "C:\\repo\\app_server.py"]),
        _FakeProc(103, ["python.exe", "scripts/service_run.py"]),
        _BoomProc(),
    ])
    assert pids == [101, 102]


def test_已有后端进程时跳过_即使端口还没监听(monkeypatch, capsys):
    """启动窗口内（进程在、端口未 listen）必须跳过 —— 这是双开的真实成因。"""
    spawned = []
    monkeypatch.setattr(service_run, "find_backend_pids", lambda: [4242])
    monkeypatch.setattr(service_run, "is_listening", lambda port: False)
    monkeypatch.setattr(service_run, "spawn", lambda port, py: spawned.append(port))

    assert service_run.main(["--port", "5678"]) == 0
    assert spawned == []
    assert "已有 app_server 进程 pid=4242" in capsys.readouterr().out


def test_没有进程但端口在听也跳过(monkeypatch):
    spawned = []
    monkeypatch.setattr(service_run, "find_backend_pids", lambda: [])
    monkeypatch.setattr(service_run, "is_listening", lambda port: True)
    monkeypatch.setattr(service_run, "spawn", lambda port, py: spawned.append(port))

    assert service_run.main(["--port", "5678"]) == 0
    assert spawned == []
