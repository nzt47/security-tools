# -*- coding: utf-8 -*-
"""GET /api/context/status 的**会话归属**（2026-11-29 修读数张冠李戴）。

Owner 报的现象：工作台选中会话 A，上下文状态条显示的却是别的会话的 token / 轮数 / 压缩次数。
根因：端点原先只读后端"全局当前会话"(_get_current_session_id)，而工作台切换会话只发生在
前端导航层 ⇒ 面板不知道自己在看谁，后端也不知道前端在看谁。

本用例锁三条契约：
  1. 不传 ?session_id= ⇒ 用后端 current（保持旧行为，外部调用方不受影响）；
  2. 传了且会话存在 ⇒ 用它，并在载荷里**回显** session_id；
  3. 传了但不存在 ⇒ 回落 current（不 400 —— 切换中的竞态不该把整块读数打成错误）。
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


class _Counter:
    @staticmethod
    def count(text: str) -> int:
        return len(text or "")


class _SessionMgr:
    """两个会话、正文长度不同 ⇒ 用读数差异证明拿的是对的那份。"""

    _SESSIONS = {"sess-A": "aaaa", "sess-B": "bbbbbbbbbb"}

    @classmethod
    def get_session(cls, sid):
        return {"id": sid} if sid in cls._SESSIONS else None

    @classmethod
    def get_messages(cls, sid, limit=0):
        text = cls._SESSIONS.get(sid)
        return [] if text is None else [{"role": "user", "content": text}]


class _Memory:
    compress_rounds = 0
    #: 记录 compress_now 被传了什么会话（面板"手动压缩"必须压选中会话）
    compress_calls: list = []

    @staticmethod
    def session_summary_scoped() -> bool:
        return True

    @classmethod
    def compress_now(cls, session_id=None):
        cls.compress_calls.append(session_id)
        return {"ok": True, "summary_version": 1, "version_before": 0,
                "messages_compressed": 2, "used_prefix": False, "prefix_messages": 0}


class _Yunshu:
    _memory = _Memory()


class _Cfg:
    @staticmethod
    def get(section, key, default=None):
        return default


@pytest.fixture
def ctx_client(monkeypatch):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    fake = types.ModuleType("app_server")
    fake._Yunshu = _Yunshu()
    fake._session_mgr = _SessionMgr()
    fake._get_current_session_id = lambda: "sess-A"
    fake._get_token_counter = lambda: _Counter()
    fake._cfg = _Cfg()
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    fake.require_token = lambda f: f
    fake.log_request = lambda *a, **k: (lambda f: f)
    monkeypatch.setitem(sys.modules, "app_server", fake)

    from flask import Flask
    from agent.api_envelope import install_error_handlers

    mem = importlib.import_module("plugins.memory")
    monkeypatch.setattr(
        mem, "_context_limit_info",
        lambda _y: {"limit_tokens": 1000, "limit_source": "stub", "available": True})
    app = Flask(__name__)
    app.register_blueprint(mem.bp)
    install_error_handlers(app, enabled=True)
    app.config["TESTING"] = True
    return app.test_client()


def _data(client, url):
    resp = client.get(url)
    body = resp.get_json()
    assert body.get("code") == 200, repr(body)[:200]
    return body["data"]


def test_缺省用后端当前会话(ctx_client):
    data = _data(ctx_client, "/api/context/status")
    assert data["session_id"] == "sess-A", "缺省必须与旧行为一致（后端 current）"
    assert data["current_tokens"] == 4, "应读 sess-A 的正文（4 字符）"


def test_显式_session_id_优先且回显(ctx_client):
    data = _data(ctx_client, "/api/context/status?session_id=sess-B")
    assert data["session_id"] == "sess-B", "面板按选中会话取数，载荷必须回显同一个 id"
    assert data["current_tokens"] == 10, "应读 sess-B 的正文（10 字符），不是 current 的"


def test_不存在的会话回落当前而不报错(ctx_client):
    resp = ctx_client.get("/api/context/status?session_id=sess-gone")
    body = resp.get_json()
    assert body.get("code") == 200, "切换中的竞态不该把整块读数打成错误：" + repr(body)[:200]
    assert body["data"]["session_id"] == "sess-A"

class TestCompactionsRecent:
    """最近压缩必须跟着**被查询的会话**走（同一份事件环，按会话分桶）。"""

    def test_压缩事件按会话返回(self, ctx_client):
        from agent.context import compaction_log as clog

        clog.reset()
        try:
            clog.record("sess-A", ok=True, reason="ok", version_before=1, version_after=2, messages=7)
            clog.record("sess-B", ok=False, reason="empty_summary", version_before=5, messages=3)

            a = _data(ctx_client, "/api/context/status")
            assert a["session_id"] == "sess-A"
            assert [r["reason"] for r in a["compactions_recent"]] == ["ok"]

            b = _data(ctx_client, "/api/context/status?session_id=sess-B")
            assert b["session_id"] == "sess-B"
            assert [r["reason"] for r in b["compactions_recent"]] == ["empty_summary"]
        finally:
            clog.reset()

    def test_没有记录时是空表(self, ctx_client):
        from agent.context import compaction_log as clog

        clog.reset()
        data = _data(ctx_client, "/api/context/status")
        assert data["compactions_recent"] == []

class TestCompressTarget:
    """手动压缩必须压**当前选中的会话**（2026-11-29）：否则面板看得是 A、压的是 B。"""

    def test_按_body_里的会话压缩并回显(self, ctx_client):
        _Memory.compress_calls.clear()
        resp = ctx_client.post("/api/context/compress", json={"session_id": "sess-B"})
        body = resp.get_json()
        assert body.get("code") == 200, repr(body)[:200]
        assert _Memory.compress_calls == ["sess-B"], "应把会话透传给 compress_now"
        assert body["data"]["session_id"] == "sess-B"

    def test_不存在的会话按缺省处理(self, ctx_client):
        _Memory.compress_calls.clear()
        body = ctx_client.post("/api/context/compress", json={"session_id": "sess-gone"}).get_json()
        assert body.get("code") == 200
        assert _Memory.compress_calls == [None], "非法会话回落到旧行为，不 400"
        assert body["data"]["session_id"] == ""
