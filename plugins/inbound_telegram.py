# -*- coding: utf-8 -*-
"""Telegram 只读入站插件（2026-12-12 inbound-message-channel）。

插件**只做两件事**：① 在插件清单里可见（谁在跑）；② 提供 `maybe_start()`，
由 app_server 在装配完成后调用 —— 用宿主的 `_Yunshu` / `_session_mgr` 起轮询线程。

【为什么线程不在这里起】plugins/loader.py 的红线：插件模块顶层**不得有线程/网络**
（`importlib.reload` 要安全）。所以模块级只有 `register_plugin`。

【只读是怎么保证的】不是靠提示词，而是 `agent/inbound/readonly.py` 的 ContextVar：
回合期间置真 ⇒ 编排器只把只读工具下发给模型，`agent.tools.call()` 也会拒绝写工具。
"""
from __future__ import annotations

import logging

from .plugin_api import Plugin, register_plugin

logger = logging.getLogger(__name__)

PLUGIN_NAME = "inbound_telegram"
PLUGIN_VERSION = "0.1.0"

register_plugin(Plugin(
    name=PLUGIN_NAME,
    version=PLUGIN_VERSION,
    description=(
        "外部入站（Telegram 长轮询）：只读问答；白名单 + 每 chat 限流 + 审计 "
        "inbound.telegram.message；会话固定映射 sess_tg_<chat_id>"
    ),
))


def _chat_turn(session_id: str, text: str) -> str:
    """一个入站回合：确保会话 → 只读上下文 → Orchestrator.chat → 落消息。

    【为什么自己落消息】`DigitalLife.chat()` 只生成回复，不写会话（/api/chat 也是
    在路由里 add_message）；入站不落消息的话，下一轮就"不记得"上一轮。
    """
    import app_server as _app
    from agent.inbound.readonly import reset_read_only, set_read_only

    mgr = getattr(_app, "_session_mgr", None)
    yunshu = getattr(_app, "_Yunshu", None)
    if mgr is None or yunshu is None:
        return "（云枢还在启动中，稍后再试）"

    try:
        if not mgr.get_session(session_id):
            mgr.create_session(session_id=session_id, title="Telegram 入站")
            # meta 里留来源，便于「会话列表」与审计对上（不改任何既有字段语义）
            mgr.update_session_metadata(session_id, source="telegram", channel="telegram")
    except Exception as exc:  # noqa: BLE001 会话准备失败 ⇒ 交回固定文案
        logger.warning("[inbound] 准备会话失败: %s", exc)
        return "（会话准备失败，详见服务日志）"

    prev_current = None
    try:
        prev_current = mgr.get_current_id()
    except Exception:  # noqa: BLE001
        prev_current = None

    token = set_read_only(True)
    try:
        # 摘要读侧取「当前会话」⇒ 必须临时指向本会话，否则会读到用户正在看的会话摘要。
        # 回合结束后复原（入站不能把用户的当前会话指针改走）。
        try:
            mgr.set_current(session_id)
        except Exception:  # noqa: BLE001 指针失败不影响本轮
            pass
        response = yunshu.chat(text, session_id=session_id, session_mgr=mgr)
        state = yunshu.last_turn_state(session_id) or {}
        mgr.add_message(session_id, "user", text)
        mgr.add_message(
            session_id, "assistant", response,
            tool_steps=state.get("tool_steps"), reasoning=state.get("reasoning"),
        )
        return response
    finally:
        reset_read_only(token)
        if prev_current:
            try:
                mgr.set_current(prev_current)
            except Exception:  # noqa: BLE001 复原失败只影响"当前会话"显示
                pass


def maybe_start():
    """按 env 启动（默认关）。返回状态读数；任何失败都不抛（后端启动优先）。"""
    try:
        from agent.inbound import telegram as tg
        cfg = tg.load_config()
        if not cfg.enabled:
            logger.info("[inbound] Telegram 入站未启用（%s）", cfg.reason or "disabled")
            return tg.status()
        poller = tg.start(cfg, _chat_turn)
        return (poller.status() if poller is not None else tg.status())
    except Exception as exc:  # noqa: BLE001 入站失败绝不阻断后端启动
        logger.warning("[inbound] 启动异常（已跳过）: %s", exc)
        return {"running": False, "error": type(exc).__name__}


def stop(timeout: float = 5.0) -> None:
    try:
        from agent.inbound import telegram as tg
        tg.stop(timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[inbound] 停止失败: %s", exc)


def status():
    try:
        from agent.inbound import telegram as tg
        return tg.status()
    except Exception as exc:  # noqa: BLE001
        return {"running": False, "error": type(exc).__name__}
