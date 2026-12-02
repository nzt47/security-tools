"""POST /api/replay/cleanup 的 dry_run 语义（2026-12-02 修）

旧实现**忽略** dry_run、直接调 cleanup_old_records ⇒ 界面点「预览（dry_run）」时
已经把排障现场物理删掉了，还回一句"预览完成（未删除）"。本文件把语义钉死：

  · dry_run=true  ⇒ 只调 preview_old_records（只读），回 count/bytes/records，**不删**；
  · dry_run=false ⇒ 才调 cleanup_old_records，回 cleaned；
  · days 非法/越界 ⇒ 钳制到 1~365（不 500）。

用假 storage 注入（register_routes 时捕获），不碰真实回放库。
"""
from __future__ import annotations

import importlib

import pytest
from flask import Flask


class _FakeStorage:
    def __init__(self) -> None:
        self.previewed: list[int] = []
        self.cleaned: list[int] = []

    def preview_old_records(self, days: int = 30):
        self.previewed.append(days)
        return [{
            "replay_id": "r-old", "timestamp": "2026-01-01T00:00:00+08:00",
            "size_bytes": 2048, "event_count": 3, "url": "/chat",
        }]

    def cleanup_old_records(self, days: int = 30) -> int:
        self.cleaned.append(days)
        return 1


@pytest.fixture
def replay_client(monkeypatch):
    """最小 Flask app + 假 storage（令牌未配置 ⇒ require_token 放行，本文件只测语义）"""
    monkeypatch.delenv("FLASK_API_TOKEN", raising=False)
    monkeypatch.delenv("CP_UI_TOKENS", raising=False)
    monkeypatch.delenv("CP_API_AUTH_ALLOW", raising=False)
    import agent.server_auth as server_auth
    importlib.reload(server_auth)
    import agent.server_routes.routes_replay as routes_replay
    importlib.reload(routes_replay)

    fake = _FakeStorage()
    monkeypatch.setattr(routes_replay, "get_replay_storage", lambda: fake)
    app = Flask(__name__)
    routes_replay.register_routes(app, None)
    app.config.update(TESTING=True)
    yield app.test_client(), fake

    monkeypatch.undo()
    importlib.reload(server_auth)
    importlib.reload(routes_replay)


def test_预览只读_不删任何记录(replay_client):
    client, fake = replay_client
    resp = client.post("/api/replay/cleanup", json={"days": 30, "dry_run": True})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True and body["dry_run"] is True
    assert body["count"] == 1 and body["bytes"] == 2048
    assert body["records"][0]["replay_id"] == "r-old"
    assert fake.previewed == [30], "预览必须走 preview_old_records"
    assert fake.cleaned == [], "预览绝不能调 cleanup_old_records（会物理删除）"


def test_执行才真删(replay_client):
    client, fake = replay_client
    resp = client.post("/api/replay/cleanup", json={"days": 7, "dry_run": False})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True and body["dry_run"] is False and body["cleaned"] == 1
    assert fake.cleaned == [7]
    assert fake.previewed == []


def test_days_非法或越界被钳制(replay_client):
    client, fake = replay_client
    assert client.post("/api/replay/cleanup", json={"days": "abc", "dry_run": True}).status_code == 200
    assert fake.previewed[-1] == 30
    assert client.post("/api/replay/cleanup", json={"days": 9999, "dry_run": True}).status_code == 200
    assert fake.previewed[-1] == 365
    assert client.post("/api/replay/cleanup", json={"days": 0, "dry_run": True}).status_code == 200
    assert fake.previewed[-1] == 1
