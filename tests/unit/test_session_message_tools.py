# -*- coding: utf-8 -*-
"""P2 跨会话消息（agent/tools/session_message_tools.py）测试（2026-12-25）"""
from __future__ import annotations

import json
import types

import pytest

from agent.tools import session_message_tools as T


@pytest.fixture
def env(tmp_path, monkeypatch):
    from agent import session_inbox as si
    from agent.context import session_bind

    monkeypatch.setattr(si, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.setattr(si, "_active", {})
    monkeypatch.setattr(si, "_draining", set())
    monkeypatch.setattr(si, "_results", {})
    monkeypatch.setattr(si, "_events", {})
    monkeypatch.setattr(si, "_runner", None)
    monkeypatch.setattr(si, "_worker", None)
    monkeypatch.setattr(si, "ensure_worker", lambda: False)
    monkeypatch.setattr(T, "_send_times", {})
    token = session_bind.bind("sess-A")
    fake = types.ModuleType("app_server")
    fake._session_mgr = types.SimpleNamespace(
        get_session=lambda sid: {"id": sid} if sid in ("sess-B", "sess-C") else None)
    monkeypatch.setitem(__import__("sys").modules, "app_server", fake)
    audit_calls = []
    try:
        from agent.audit import facade as audit_facade
        monkeypatch.setattr(audit_facade, "audit", lambda *a, **k: (
            audit_calls.append((a, k)) or types.SimpleNamespace(id="a1")))
    except Exception:  # noqa: BLE001
        pass
    try:
        yield si, audit_calls
    finally:
        session_bind.reset(token)


def test_send_enqueues_with_hop_and_sender(env):
    si, calls = env
    r = T.session_send_message(target_session_id="sess-B", message="请汇总今天的异常")
    assert r["ok"] is True and r["queued"] is True, r
    assert r["target_session_id"] == "sess-B" and r["from_session_id"] == "sess-A"
    assert r["hop"] == 1 and r["pending"] == 1
    items = si.pending("sess-B")
    assert items and items[0]["prompt"] == "请汇总今天的异常"
    assert items[0]["hop"] == 1 and items[0]["sender_session_id"] == "sess-A"
    assert items[0]["id"] == r["inbox_id"]
    # 审计只记元信息（不含正文）
    if calls:
        payload = calls[-1][1].get("payload", {})
        assert "message" not in payload and payload.get("message_len") == len("请汇总今天的异常")


def test_send_no_session(env, monkeypatch):
    from agent.context import session_bind
    monkeypatch.setattr(session_bind, "current", lambda: "")
    assert T.session_send_message(target_session_id="sess-B", message="x")["code"] == "no_session"


def test_send_rejections(env):
    assert T.session_send_message(target_session_id="sess-A", message="x")["code"] == "self_target"
    assert T.session_send_message(target_session_id="sess-NOPE", message="x")["code"] == "session_not_found"
    assert T.session_send_message(target_session_id="../evil", message="x")["code"] == "invalid_target"
    assert T.session_send_message(target_session_id="sess-B", message="  ")["code"] == "invalid_message"
    assert T.session_send_message(target_session_id="sess-B", message="x" * 4001)["code"] == "message_too_long"


def test_hop_limit(env):
    si, _ = env
    tok = si._HOP.set(4)
    try:
        r = T.session_send_message(target_session_id="sess-B", message="x")
        assert r["ok"] is False and r["code"] == "hop_limit", r
    finally:
        si._HOP.reset(tok)
    assert T.session_send_message(target_session_id="sess-B", message="x")["ok"] is True


def test_rate_limit(env):
    si, _ = env
    for i in range(T.RATE_LIMIT):
        r = T.session_send_message(target_session_id="sess-B", message="m%d" % i)
        assert r["ok"], (i, r)
    r = T.session_send_message(target_session_id="sess-B", message="too many")
    assert r["ok"] is False and r["code"] == "rate_limited"
    assert si.count("sess-B") == T.RATE_LIMIT


def test_hop_context_set_by_drainer(env):
    si, _ = env
    seen = []
    si.register_runner(lambda item: (seen.append(si.current_hop()) or {"ok": True, "session_id": "sess-B"}))
    si.enqueue("sess-B", {"prompt": "x", "hop": 2, "sender_session_id": "sess-A"})
    si._drain_session("sess-B")
    assert seen == [2]
    assert si.current_hop() == 0
