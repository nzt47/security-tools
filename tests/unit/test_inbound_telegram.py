"""Telegram 只读入站（2026-12-12 inbound-message-channel）单元测试。

钉六件：
  ① 白名单为空/不在名单 ⇒ 一条都不处理（fail-closed）；
  ② 同一 chat 每秒最多 1 条（限流）；
  ③ 只读上下文：编排侧只下发 read 工具 + 执行侧拒绝写工具（双保险）；
  ④ token 形状不对 ⇒ 整条通道关闭，且 token **不出现在**日志/状态读数里；
  ⑤ 每个 chat_id 固定映射 sess_tg_<id>（不新建、不串会话）；
  ⑥ 每条消息进审计 inbound.telegram.message（含被拒/被限流原因）。
"""
from __future__ import annotations

import logging

import pytest

from agent.inbound import readonly
from agent.inbound import telegram as tg


def _cfg(**kw):
    base = dict(enabled=True, token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
                allow_users=frozenset({7}), allow_chats=frozenset({-100}),
                min_interval_sec=1.0, long_poll_sec=1)
    base.update(kw)
    return tg.TelegramConfig(**base)


class _Clock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


def _update(chat_id=-100, user_id=7, text="你好", update_id=1):
    return {"update_id": update_id,
            "message": {"chat": {"id": chat_id}, "from": {"id": user_id}, "text": text}}


class TestConfig:
    def test_非法_token_回落关闭且不回显(self):
        cfg = tg.load_config({
            "CP_INBOUND_TELEGRAM_ENABLED": "1",
            "CP_INBOUND_TELEGRAM_BOT_TOKEN": "not-a-token",
            "CP_INBOUND_TELEGRAM_ALLOW": "7",
        })
        assert cfg.enabled is False
        assert cfg.reason == "token_invalid"
        assert cfg.token == ""
        assert "not-a-token" not in str(cfg.public())

    def test_缺白名单时关闭(self):
        cfg = tg.load_config({
            "CP_INBOUND_TELEGRAM_ENABLED": "1",
            "CP_INBOUND_TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
            "CP_INBOUND_TELEGRAM_ALLOW": "",
        })
        assert cfg.enabled is False and cfg.reason == "whitelist_empty"

    def test_默认关闭(self):
        cfg = tg.load_config({})
        assert cfg.enabled is False and cfg.reason == "disabled"

    def test_白名单解析_三种写法(self):
        users, chats = tg.parse_allow("user:1, chat:-100, 42, u:3, c:-200, 乱写")
        assert users == frozenset({1, 42, 3})
        assert chats == frozenset({-100, 42, -200})

    def test_会话映射固定且不串(self):
        assert tg.session_id_for_chat(-100123) == "sess_tg_m100123"
        assert tg.session_id_for_chat(555) == "sess_tg_555"


class TestWhitelistAndRate:
    def test_白名单外一律拒绝且不调回合(self):
        calls = []
        audited = []
        bot = tg.TelegramInbound(_cfg(allow_users=frozenset({7}), allow_chats=frozenset({-100})),
                                 lambda sid, text: calls.append(sid) or "ok",
                                 transport=lambda *a, **k: {"ok": True},
                                 audit_fn=lambda status, payload: audited.append((status, payload)))
        assert bot.handle_update(_update(user_id=999, chat_id=555)) == "blocked"
        assert calls == [], "被拒消息不许进编排链路"
        assert audited and audited[-1][0] == "blocked"
        assert audited[-1][1]["reason"] == "not_in_whitelist"

    def test_同名_白名单命中可处理(self):
        calls = []
        bot = tg.TelegramInbound(_cfg(), lambda sid, text: calls.append((sid, text)) or "收到",
                                 transport=lambda *a, **k: {"ok": True},
                                 audit_fn=lambda *a, **k: None)
        assert bot.handle_update(_update()) == "ok"
        assert calls == [("sess_tg_m100", "你好")]

    def test_每秒一条限流(self):
        clock = _Clock()
        sent = []
        bot = tg.TelegramInbound(
            _cfg(), lambda sid, text: "回复",
            transport=lambda method, params, timeout=None: sent.append(params) or {"ok": True},
            clock=clock, audit_fn=lambda *a, **k: None)
        assert bot.handle_update(_update(update_id=1)) == "ok"
        assert bot.handle_update(_update(update_id=2)) == "rate_limited"
        clock.now += 1.05
        assert bot.handle_update(_update(update_id=3)) == "ok"
        assert bot.counters["rate_limited"] == 1

    def test_审计每条都写(self):
        audited = []
        bot = tg.TelegramInbound(_cfg(), lambda sid, text: "ok",
                                 transport=lambda *a, **k: {"ok": True},
                                 audit_fn=lambda status, payload: audited.append((status, payload)))
        bot.handle_update(_update())
        actions = [p.get("source") for _, p in audited]
        assert actions and all(a == "telegram" for a in actions)
        assert audited[-1][1]["session_id"] == "sess_tg_m100"


class TestReadOnlyGate:
    def test_非只读上下文完全不改变白名单(self):
        assert readonly.is_read_only() is False
        assert readonly.filter_whitelist(None) is None
        assert readonly.filter_whitelist(["read_file", "shell"]) == ["read_file", "shell"]
        assert readonly.guard_call("shell") is None

    def test_只读上下文_白名单只剩只读工具(self):
        from agent.lines.models import load_tool_meta
        meta = load_tool_meta()
        write_tools = [n for n, m in meta.items() if getattr(m, "effect", "") == "write"]
        assert write_tools, "台账里应有 write 工具（否则这条用例失去意义）"
        token = readonly.set_read_only(True)
        try:
            assert readonly.is_read_only() is True
            # 生产路径：_get_enabled_tools_whitelist() 给的是**具体名单** ⇒ 按 effect 逐个判。
            # （None 表示"无禁用⇒全部"，只在工具注册表已装配的进程里才展开得出名单，
            #   裸进程里是空表 —— fail-closed 的空集，不是"没限制"。）
            filtered = readonly.filter_whitelist(["read_file", write_tools[0], "present"])
            assert filtered == ["read_file"]
            assert not (set(filtered) & set(write_tools)), "写工具不许下发给模型"
            assert readonly.filter_whitelist([]) == []
            assert isinstance(readonly.filter_whitelist(None), list), "None 也要收敛成具体名单"

            denied = readonly.guard_call(write_tools[0])
            assert denied and denied["error_code"] == "INBOUND_READ_ONLY"
            assert readonly.guard_call("read_file") is None
        finally:
            readonly.reset_read_only(token)
        assert readonly.is_read_only() is False

    def test_显式禁止的读类工具(self):
        token = readonly.set_read_only(True)
        try:
            assert readonly.is_allowed_tool("ask_user_question") is False
            assert readonly.is_allowed_tool("present") is False
        finally:
            readonly.reset_read_only(token)

    def test_回合期间上下文生效且复位(self):
        seen = {}

        def chat_fn(sid, text):
            seen["read_only"] = readonly.is_read_only()
            return "ok"

        bot = tg.TelegramInbound(_cfg(), chat_fn, transport=lambda *a, **k: {"ok": True},
                                 audit_fn=lambda *a, **k: None)
        bot.handle_update(_update())
        assert seen["read_only"] is True
        assert readonly.is_read_only() is False, "回合结束必须复位（线程复用会串线）"


class TestTransport:
    def test_拉取失败不抛出且计数(self, caplog):
        def boom(*a, **k):
            raise OSError("network down")

        bot = tg.TelegramInbound(_cfg(), lambda sid, text: "ok", transport=boom)
        assert bot.run_once() == 0
        assert bot.counters["poll_err"] == 1

    def test_token_不出现在日志(self, caplog):
        token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"

        def boom(*a, **k):
            raise OSError("HTTPError: https://api.telegram.org/bot%s/getUpdates" % token)

        cfg = _cfg(token=token)
        bot = tg.TelegramInbound(cfg, lambda sid, text: "ok", transport=boom)
        with caplog.at_level(logging.DEBUG):
            bot.run_once()
            bot._send(-100, "hi")
        assert token not in caplog.text

    def test_连续失败退避台阶(self):
        """网络不可达时按 5→60 秒退避，不是每秒重试（真机实测出站被阻断）"""
        assert tg.backoff_delay(0) == 5.0
        assert tg.backoff_delay(1) == 5.0
        assert tg.backoff_delay(2) == 10.0
        assert tg.backoff_delay(3) == 20.0
        assert tg.backoff_delay(4) == 30.0
        assert tg.backoff_delay(9) == 60.0, "封顶 60s，不许无限增长"

    def test_正常拉取并处理一条(self):
        bot_calls = []
        bot = tg.TelegramInbound(
            _cfg(), lambda sid, text: bot_calls.append(text) or "ok",
            transport=lambda method, params, timeout=None: (
                {"ok": True, "result": [_update(update_id=9)]} if method == "getUpdates"
                else {"ok": True}),
            audit_fn=lambda *a, **k: None)
        assert bot.run_once() == 1
        assert bot_calls == ["你好"]
        assert bot._offset == 10
