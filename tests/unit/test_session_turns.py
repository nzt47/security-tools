# -*- coding: utf-8 -*-
"""P3 会话重启恢复 P0：回合台账（agent/session_turns.py）+ 只读候选端点。"""
from __future__ import annotations

import inspect
import json
import sys
import types
from pathlib import Path

import pytest
from flask import Flask

from agent import session_turns as ST
from agent.server_routes.routes_session_insight import register_routes


def _write(path: Path, rows) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def _start(tid, sid, started_at, prompt="p", mode="auto", line_id="engineering"):
    return {"kind": "session_turn", "event": "start", "turn_id": tid,
            "session_id": sid, "started_at": started_at, "status": "started",
            "prompt_preview": prompt, "mode": mode, "line_id": line_id}


def _end(tid, sid, ended_at, status="finished"):
    return {"kind": "session_turn", "event": "end", "turn_id": tid,
            "session_id": sid, "ended_at": ended_at, "status": status, "error": ""}


@pytest.fixture
def journal(tmp_path, monkeypatch):
    path = tmp_path / "session_turns.jsonl"
    monkeypatch.setattr(ST, "TURNS_PATH", path)
    monkeypatch.delenv(ST.TURNS_ENV, raising=False)
    ST.reset_for_tests()
    yield path
    ST.reset_for_tests()


class Test开关与台账:
    def test_默认关不写文件也不出候选(self, journal):
        assert ST.enabled() is False
        assert ST.begin_turn("s1", "t1", "你好") == ""
        assert not journal.exists()
        assert ST.interrupted_candidates() == []
        assert ST.startup_scan()["interrupted"] == 0

    def test_关时即使台账有未结束回合也不出候选(self, journal, monkeypatch):
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        monkeypatch.delenv(ST.TURNS_ENV, raising=False)
        assert ST.interrupted_candidates() == []

    def test_开启后开始写_started(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        tid = ST.begin_turn("s1", "t1", "帮我看部署" * 100,
                            mode="retrieval", line_id="engineering")
        assert tid == "t1"
        rec = json.loads(journal.read_text(encoding="utf-8").splitlines()[0])
        assert rec["event"] == "start" and rec["status"] == "started"
        assert rec["session_id"] == "s1" and rec["mode"] == "retrieval"
        assert rec["line_id"] == "engineering"
        assert len(rec["prompt_preview"]) <= ST.MAX_PROMPT_PREVIEW
        # 本进程进行中：不是中断候选
        assert ST.interrupted_candidates() == []

    def test_正常结束写finished且不成为候选(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        ST.begin_turn("s1", "t1", "hi")
        assert ST.end_turn("s1", "t1", status="finished") is True
        assert ST.interrupted_candidates() == []
        rows = [json.loads(line) for line in
                journal.read_text(encoding="utf-8").splitlines()]
        assert [r["event"] for r in rows] == ["start", "end"]
        assert rows[-1]["status"] == "finished"

    def test_失败也写终态(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        ST.begin_turn("s1", "t1", "hi")
        assert ST.end_turn("s1", "t1", status="failed", error="boom") is True
        rows = [json.loads(line) for line in
                journal.read_text(encoding="utf-8").splitlines()]
        assert rows[-1]["status"] == "failed" and rows[-1]["error"] == "boom"
        assert ST.interrupted_candidates() == []

    def test_begin与end幂等(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        assert ST.begin_turn("s1", "t1", "hi") == "t1"
        assert ST.begin_turn("s1", "t1", "重复") == ""
        assert len(journal.read_text(encoding="utf-8").splitlines()) == 1
        assert ST.end_turn("s1", "t1") is True
        assert ST.end_turn("s1", "t1") is False
        assert len(journal.read_text(encoding="utf-8").splitlines()) == 2

    def test_空会话或空turn_id不写(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        assert ST.begin_turn("", "t1", "hi") == ""
        assert ST.end_turn("s1", "") is False
        assert not journal.exists()


class Test中断候选:
    def test_重启后遗留started成为候选(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        ST.begin_turn("s1", "t1", "部署", mode="auto")
        # 模拟进程重启：清空本进程 active（不写 end）
        ST.reset_for_tests()
        rows = ST.interrupted_candidates()
        assert len(rows) == 1
        row = rows[0]
        assert row["session_id"] == "s1" and row["turn_id"] == "t1"
        assert row["status"] == "interrupted" and row["prompt_preview"] == "部署"

    def test_同会话只取最近一条(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00", "旧"),
            _start("t2", "s1", "2026-12-25T10:05:00+00:00", "新"),
            _start("t3", "s2", "2026-12-25T10:03:00+00:00", "别会话"),
        ])
        rows = ST.interrupted_candidates()
        assert [r["turn_id"] for r in rows] == ["t2", "t3"]

    def test_已结束的回合不是候选(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00"),
            _end("t1", "s1", "2026-12-25T10:00:05+00:00"),
            _start("t2", "s2", "2026-12-25T10:01:00+00:00"),
            _end("t2", "s2", "2026-12-25T10:01:05+00:00", status="failed"),
        ])
        assert ST.interrupted_candidates() == []

    def test_同会话更新回合已结束则旧中断不再出现(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00", "旧中断"),
            _start("t2", "s1", "2026-12-25T10:05:00+00:00", "后来的一轮"),
            _end("t2", "s1", "2026-12-25T10:06:00+00:00"),
        ])
        assert ST.interrupted_candidates() == []

    def test_新回合结束后旧中断不复活_进程内(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        ST.begin_turn("s1", "t1", "旧")
        ST.reset_for_tests()  # 模拟重启：t1 成为候选
        assert [r["turn_id"] for r in ST.interrupted_candidates()] == ["t1"]
        ST.begin_turn("s1", "t2", "新")
        assert ST.interrupted_candidates() == []  # t2 进行中
        ST.end_turn("s1", "t2", "finished")
        assert ST.interrupted_candidates() == []  # t2 正常结束后，旧 t1 不再冒出来

    def test_损坏行跳过且不影响其余(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        journal.write_text(
            json.dumps(_start("t1", "s1", "2026-12-25T10:00:00+00:00")) + "\n"
            + "{broken\n"
            + json.dumps(_start("t2", "s2", "2026-12-25T10:01:00+00:00")) + "\n",
            encoding="utf-8")
        assert {r["turn_id"] for r in ST.interrupted_candidates()} == {"t1", "t2"}

    def test_limit收敛(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00"),
            _start("t2", "s2", "2026-12-25T10:01:00+00:00"),
            _start("t3", "s3", "2026-12-25T10:02:00+00:00"),
        ])
        assert len(ST.interrupted_candidates(limit=1)) == 1
        assert len(ST.interrupted_candidates(limit=0)) == 1
        assert len(ST.interrupted_candidates(limit="oops")) == 3
        assert len(ST.interrupted_candidates(limit=999)) == 3


class Test启动扫描与审计:
    def test_发现候选写审计且同进程只写一次(self, journal, monkeypatch):
        import agent.audit.facade as F

        calls = []

        class FakeAudit:
            def record(self, action, **kw):
                calls.append((action, kw))

        monkeypatch.setattr(F, "audit", FakeAudit())
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        first = ST.startup_scan()
        assert first["interrupted"] == 1 and first["sessions"] == ["s1"]
        ST.startup_scan()
        assert [c[0] for c in calls] == ["session.turns.interrupted"]
        assert calls[0][1]["payload"]["count"] == 1


class _FakeMgr:
    def __init__(self, titles=None, boom=False):
        self.titles = titles or {}
        self.boom = boom
        self.calls = 0

    def get_session_metadata(self, session_id):
        self.calls += 1
        if self.boom:
            raise RuntimeError("SECRET-BOOM")
        title = self.titles.get(session_id)
        return {"title": title} if title else None


@pytest.fixture
def make_client(monkeypatch):
    def _make(mgr, token=None):
        import agent.server_auth as SA

        monkeypatch.setenv("CP_UI_TOKENS", "")
        monkeypatch.setenv("CP_UI_TOKENS_FILE", "")
        if token:
            monkeypatch.setenv("FLASK_API_TOKEN", token)
            monkeypatch.setattr(SA, "_AUTH_DISABLED_FOR_TEST", False)
        else:
            monkeypatch.delenv("FLASK_API_TOKEN", raising=False)
            monkeypatch.setattr(SA, "_AUTH_DISABLED_FOR_TEST", True)
        monkeypatch.setitem(sys.modules, "app_server",
                            types.SimpleNamespace(_session_mgr=mgr))
        app = Flask(__name__)
        app.config.update(TESTING=True)
        register_routes(app)
        return app.test_client()

    return _make


class Test只读候选端点:
    def test_默认关_404_且不读会话元数据(self, journal, make_client):
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        mgr = _FakeMgr({"s1": "T"})
        client = make_client(mgr)
        r = client.get("/api/sessions/interrupted")
        assert r.status_code == 404
        assert r.get_json()["code"] == "disabled"
        assert mgr.calls == 0

    def test_列出候选并回会话标题(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00", "提问一"),
            _end("t1", "s1", "2026-12-25T10:00:05+00:00"),
            _start("t2", "s2", "2026-12-25T10:01:00+00:00", "提问二"),
            _start("t3", "s3", "2026-12-25T10:02:00+00:00", "提问三"),
        ])
        client = make_client(_FakeMgr({"s2": "部署会话"}))
        body = client.get("/api/sessions/interrupted").get_json()
        assert body["ok"] is True and body["enabled"] is True
        assert body["count"] == 2
        rows = {row["turn_id"]: row for row in body["sessions"]}
        assert set(rows) == {"t2", "t3"}
        assert rows["t2"]["session_title"] == "部署会话"
        assert rows["t2"]["session_exists"] is True
        assert rows["t3"]["session_exists"] is False
        assert rows["t3"]["session_title"] == ""
        assert rows["t2"]["status"] == "interrupted"

    def test_limit透传(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00"),
            _start("t2", "s2", "2026-12-25T10:01:00+00:00"),
            _start("t3", "s3", "2026-12-25T10:02:00+00:00"),
        ])
        client = make_client(_FakeMgr())
        body = client.get("/api/sessions/interrupted?limit=1").get_json()
        assert body["count"] == 1 and body["sessions"][0]["turn_id"] == "t3"

    def test_会话元数据异常仍回候选(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        client = make_client(_FakeMgr(boom=True))
        body = client.get("/api/sessions/interrupted").get_json()
        assert body["ok"] is True and body["count"] == 1
        assert body["sessions"][0]["session_exists"] is None
        assert "SECRET-BOOM" not in json.dumps(body, ensure_ascii=False)

    def test_每次读取写审计(self, journal, make_client, monkeypatch):
        import agent.audit.facade as F

        calls = []

        class FakeAudit:
            def record(self, action, **kw):
                calls.append((action, kw))

        monkeypatch.setattr(F, "audit", FakeAudit())
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        client = make_client(_FakeMgr({"s1": "T"}))
        assert client.get("/api/sessions/interrupted").status_code == 200
        assert [c[0] for c in calls] == ["session.turns.interrupted.list"]
        assert calls[0][1]["payload"]["count"] == 1
        assert calls[0][1]["payload"]["sessions"] == ["s1"]

    def test_配置令牌时无令牌401_带令牌200(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        client = make_client(_FakeMgr({"s1": "T"}), token="unit-token-abc")
        assert client.get("/api/sessions/interrupted").status_code == 401
        r = client.get("/api/sessions/interrupted",
                       headers={"Authorization": "Bearer unit-token-abc"})
        assert r.status_code == 200


class Test接线守卫:
    def test_工作台回合入口接线了台账(self):
        from plugins import chat as C

        src = inspect.getsource(C.workbench_turn_stream)
        assert "session_turns" in src
        assert "begin_turn" in src and "end_turn" in src
        assert "finally:" in src

    def test_启动入口有扫描调用(self):
        root = Path(__file__).resolve().parents[2]
        src = (root / "app_server.py").read_text(encoding="utf-8")
        assert "session_turns" in src and "startup_scan" in src
