"""`scripts/service_run.py` —— 幂等探活（2026-11-30）

【为什么钉】计划任务每 5 分钟跑一次；探活判据写错会在已有实例上再拉一个（双主、抢端口）。
这里只测探活本身的两种确定态：有监听 / 没监听。
"""
from __future__ import annotations

import socket

from scripts.service_run import is_listening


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
