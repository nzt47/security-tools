"""外部入站通道（2026-12-12 inbound-message-channel）。

当前只有一条通道：Telegram 长轮询（`agent/inbound/telegram.py`）+ 只读闸门
（`agent/inbound/readonly.py`）。包本身不在导入期起线程 —— 轮询线程由
`plugins/inbound_telegram.py` 在 app_server 装配完成后显式启动。
"""
from . import readonly  # noqa: F401
