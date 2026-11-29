# -*- coding: utf-8 -*-
"""GET /api/context/summary-versions 的契约（2026-11-29 建）。

Owner 问「摘要有没有版本历史」⇒ 端点把留存的摘要快照列出来。这里钉四件事：
  1. 会话归属与 /api/context/status **同一套解析**（显式且存在 ⇒ 用它；否则 current）；
  2. 载荷回显 session_id / summary_token / current_version，界面不用猜；
  3. ?version=N 才回正文（列表只给 preview），没留存就是 null —— 不拿当前摘要冒充历史；
  4. 没有历史时回空表，不伪造条目。
"""
from __future__ import annotations

import hashlib
import importlib
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


class _SessionMgr:
    _SESSIONS = {"sess-A": "aaaa", "sess-B": "bbbbbbbbbb", "sess-G": "gg"}

    @classmethod
    def get_session(cls, sid):
        return {"id": sid} if sid in cls._SESSIONS else None


class _Memory:
    _ROWS = {
        "sess-A": [
            {"version": 3, "chars": 30, "delta_chars": 10, "messages": 7,
             "trigger": "manual", "source": "compression", "preview": "A 的第三版"},
            {"version": 2, "chars": 20, "delta_chars": None, "messages": 3,
             "trigger": "auto", "source": "compression", "preview": "A 的第二版"},
        ],
        "sess-B": [
            {"version": 9, "chars": 99, "delta_chars": None, "messages": 2,
             "trigger": "auto", "source": "compression", "preview": "B 的唯一版本"},
        ],
        "sess-G": [],
    }
    _DETAIL = {
        ("sess-A", 3): {"version": 3, "text": "A 的第三版全文", "chars": 8, "truncated": False},
    }
    calls = {"rows": [], "detail": [], "rounds": []}

    @classmethod
    def _token(cls, sid):
        return "global" if sid == "sess-G" else hashlib.sha256(
            str(sid).encode("utf-8")).hexdigest()[:16]

    @classmethod
    def summary_history_key(cls, sid):
        return cls._token(sid)

    @classmethod
    def summary_versions(cls, sid=None, limit=10):
        cls.calls["rows"].append((sid, limit))
        return list(cls._ROWS.get(str(sid or ""), []))[:limit]

    @classmethod
    def summary_versions_count(cls, sid=None):
        return len(cls._ROWS.get(str(sid or ""), []))

    @classmethod
    def summary_version_text(cls, sid, version):
        cls.calls["detail"].append((sid, version))
        return cls._DETAIL.get((str(sid or ""), int(version)))

    @classmethod
    def compress_rounds_for(cls, sid=None):
        cls.calls["rounds"].append(sid)
        return 3 if sid == "sess-A" else (9 if sid == "sess-B" else 0)


class _Yunshu:
    _memory = _Memory()


def _reset_view_cache(module) -> None:
    """清掉 _view 包装缓存（口径 §4 陷阱 14：假 app_server 的包装会串到同进程后续用例）。"""
    for fn in getattr(module.bp, "view_functions", {}).values():
        for cell in getattr(fn, "__closure__", None) or ():
            try:
                value = cell.cell_contents
            except ValueError:
                continue
            if isinstance(value, dict) and "wrapped" in value:
                value["wrapped"] = None


@pytest.fixture
def ctx_client(monkeypatch):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    fake = types.ModuleType("app_server")
    fake._Yunshu = _Yunshu()
    fake._session_mgr = _SessionMgr()
    fake._get_current_session_id = lambda: "sess-A"
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    fake.require_token = lambda f: f
    fake.log_request = lambda *a, **k: (lambda f: f)
    monkeypatch.setitem(sys.modules, "app_server", fake)

    from flask import Flask
    from agent.api_envelope import install_error_handlers

    mem = importlib.import_module("plugins.memory")
    _reset_view_cache(mem)
    _Memory.calls = {"rows": [], "detail": [], "rounds": []}
    app = Flask(__name__)
    app.register_blueprint(mem.bp)
    install_error_handlers(app, enabled=True)
    app.config["TESTING"] = True
    client = app.test_client()
    yield client
    _reset_view_cache(mem)


def _data(client, url):
    resp = client.get(url)
    body = resp.get_json()
    assert body.get("code") == 200, repr(body)[:300]
    return body


def test_缺省用后端当前会话并回显(ctx_client):
    body = _data(ctx_client, "/api/context/summary-versions")
    data = body["data"]
    assert data["session_id"] == "sess-A"
    assert data["summary_scope"] == "session"
    assert data["summary_token"] == hashlib.sha256(b"sess-A").hexdigest()[:16]
    assert data["current_version"] == 3
    assert data["stored"] == 2
    assert [r["version"] for r in data["versions"]] == [3, 2]
    assert body.get("code") == 200
    assert body["data"]["max_versions"] >= 1


def test_显式会话优先且列表属于该会话(ctx_client):
    data = _data(ctx_client, "/api/context/summary-versions?session_id=sess-B")["data"]
    assert data["session_id"] == "sess-B"
    assert [r["version"] for r in data["versions"]] == [9]
    assert data["versions"][0]["preview"].startswith("B ")
    assert ("sess-B", 10) in _Memory.calls["rows"], "limit 缺省应传 10"


def test_不存在的会话回落当前而不报错(ctx_client):
    data = _data(ctx_client, "/api/context/summary-versions?session_id=sess-gone")["data"]
    assert data["session_id"] == "sess-A", "切换竞态不该把历史打成错误"


def test_指定版本才回正文_未留存是_null(ctx_client):
    data = _data(ctx_client, "/api/context/summary-versions?session_id=sess-A&version=3")["data"]
    assert data["version_detail"]["text"] == "A 的第三版全文"
    assert ("sess-A", 3) in _Memory.calls["detail"]

    missing = _data(ctx_client, "/api/context/summary-versions?session_id=sess-A&version=99")["data"]
    assert missing["version_detail"] is None, "没留存 ≠ 拿当前摘要冒充历史"

    bad = _data(ctx_client, "/api/context/summary-versions?session_id=sess-A&version=abc")["data"]
    assert bad["version_detail"] is None, "非法版本号按未留存处理，不 400"


def test_列表不带正文(ctx_client):
    data = _data(ctx_client, "/api/context/summary-versions?session_id=sess-A")["data"]
    assert all("text" not in row for row in data["versions"]), "列表只给 preview，正文按需读"


def test_没有历史时是空表(ctx_client):
    data = _data(ctx_client, "/api/context/summary-versions?session_id=sess-G")["data"]
    assert data["versions"] == []
    assert data["stored"] == 0
    assert data["summary_scope"] == "global", "未分家时如实标 global，不假装是按会话的"


def test_limit_透传为整数(ctx_client):
    _data(ctx_client, "/api/context/summary-versions?session_id=sess-A&limit=1")
    assert _Memory.calls["rows"][-1] == ("sess-A", 1)


def test_是_v2_信封(ctx_client):
    resp = ctx_client.get("/api/context/summary-versions")
    assert resp.headers.get("X-Envelope") == "v2"
