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
    monkeypatch.setattr(ST, "_runner", None)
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


class Test恢复与丢弃:
    def test_简单中断可直接恢复并关闭旧回合(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        cand = ST.interrupted_candidates()[0]
        assert cand["crash_loop"] is False and cand["consecutive_interrupted"] == 1
        res = ST.resume_turn("s1", "t1")
        assert res["ok"] is True and res["already"] is False
        assert res["resumed_from"] == "t1" and res["new_turn_id"]
        assert ST.interrupted_candidates() == []
        rows = [json.loads(line) for line in
                journal.read_text(encoding="utf-8").splitlines()]
        assert rows[-1]["status"] == "resumed"
        assert rows[-1]["resumed_to"] == res["new_turn_id"]
        # 幂等重放：返回同一 new_turn_id，不重复写
        again = ST.resume_turn("s1", "t1")
        assert again["ok"] is True and again["already"] is True
        assert again["new_turn_id"] == res["new_turn_id"]
        assert len(journal.read_text(encoding="utf-8").splitlines()) == len(rows)

    def test_恢复后的新回合再次中断触发崩溃循环(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        res = ST.resume_turn("s1", "t1")
        new_id = res["new_turn_id"]
        assert ST.begin_turn("s1", new_id, "重新一轮") == new_id
        ST.reset_for_tests()  # 新回合未结束 = 再次中断
        cand = ST.interrupted_candidates()[0]
        assert cand["turn_id"] == new_id
        assert cand["crash_loop"] is True and cand["consecutive_interrupted"] == 2
        denied = ST.resume_turn("s1", new_id)
        assert denied["ok"] is False
        assert denied["code"] == "crash_loop_confirm_required"
        ok = ST.resume_turn("s1", new_id, confirm_crash_loop="true")
        assert ok["ok"] is True and ok["already"] is False

    def test_丢弃候选并幂等(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        res = ST.dismiss_turn("s1", "t1")
        assert res["ok"] is True and res["already"] is False
        assert res["status"] == "dismissed"
        assert ST.interrupted_candidates() == []
        again = ST.dismiss_turn("s1", "t1")
        assert again["ok"] is True and again["already"] is True
        denied = ST.resume_turn("s1", "t1", True)
        assert denied["ok"] is False and denied["code"] == "turn_dismissed"

    def test_已正常结束或未知会话的恢复拒绝(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00"),
            _end("t1", "s1", "2026-12-25T10:01:00+00:00"),
        ])
        res = ST.resume_turn("s1", "t1")
        assert res["ok"] is False and res["code"] == "turn_not_interrupted"
        res2 = ST.resume_turn("s1")
        assert res2["ok"] is False and res2["code"] == "turn_not_found"
        res3 = ST.dismiss_turn("no-such-session")
        assert res3["ok"] is False

    def test_lookup_candidate不修改状态(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        cand = ST.lookup_candidate("s1")
        assert cand is not None and cand["turn_id"] == "t1"
        assert ST.lookup_candidate("s1", "other") is None
        # 仍可恢复：lookup 未写任何 end
        assert ST.resume_turn("s1", "t1")["ok"] is True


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

    def test_resume_runner启动并写完成审计(self, journal, monkeypatch):
        import time
        import agent.audit.facade as F

        calls = []

        class FakeAudit:
            def record(self, action, **kw):
                calls.append((action, kw))

        monkeypatch.setattr(F, "audit", FakeAudit())
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        res = ST.resume_turn("s1", "t1")
        got = {}

        def runner(session_id, prompt, turn_id):
            got.update({"session_id": session_id, "prompt": prompt, "turn_id": turn_id})
            return {"ok": True}

        assert ST.register_resume_runner(runner) is True
        assert ST.resume_runner_available() is True
        out = ST.launch_resume("s1", "重新一轮", res["new_turn_id"])
        assert out["started"] is True
        deadline = time.time() + 3
        while time.time() < deadline and not got:
            time.sleep(0.01)
        assert got == {"session_id": "s1", "prompt": "重新一轮",
                       "turn_id": res["new_turn_id"]}
        deadline = time.time() + 3
        while time.time() < deadline and not any(
                c[0] == "session.turns.resume.completed" for c in calls):
            time.sleep(0.01)
        actions = [c[0] for c in calls]
        assert "session.turns.resume" in actions
        assert "session.turns.resume.completed" in actions

    def test_未注入runner时launch拒绝(self, journal, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        assert ST.resume_runner_available() is False
        out = ST.launch_resume("s1", "重新一轮", "tid")
        assert out["started"] is False and out["code"] == "runner_unavailable"


class _FakeMgr:
    def __init__(self, titles=None, boom=False, messages=None):
        self.titles = titles or {}
        self.boom = boom
        self.messages = list(messages or [])
        self.calls = 0

    def get_session_metadata(self, session_id):
        self.calls += 1
        if self.boom:
            raise RuntimeError("SECRET-BOOM")
        title = self.titles.get(session_id)
        return {"title": title} if title else None

    def get_messages(self, session_id, limit=None):
        if self.boom:
            raise RuntimeError("SECRET-BOOM")
        msgs = list(self.messages)
        if limit and limit > 0:
            msgs = msgs[-limit:]
        return msgs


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
        assert rows["t2"]["crash_loop"] is False
        assert rows["t2"]["consecutive_interrupted"] == 1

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


class Test恢复丢弃端点:
    def test_默认关恢复与丢弃都404(self, journal, make_client):
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        client = make_client(_FakeMgr({"s1": "T"}))
        for path in ("resume", "dismiss"):
            r = client.post("/api/sessions/s1/" + path, json={})
            assert r.status_code == 404
            assert r.get_json()["code"] == "disabled"

    def test_恢复成功启动runner(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00", "请继续刚才的工作")])
        calls = []

        def fake_launch(sid, prompt, turn_id):
            calls.append((sid, prompt, turn_id))
            return {"started": True, "turn_id": turn_id}

        monkeypatch.setattr(ST, "resume_runner_available", lambda: True)
        monkeypatch.setattr(ST, "launch_resume", fake_launch)
        mgr = _FakeMgr({"s1": "T"},
                       messages=[{"role": "user", "content": "请继续刚才的工作"}])
        client = make_client(mgr)
        r = client.post("/api/sessions/s1/resume", json={"turn_id": "t1"})
        assert r.status_code == 202, r.get_data(as_text=True)
        body = r.get_json()
        assert body["ok"] is True and body["started"] is True
        assert body["already"] is False and body["status"] == "resuming"
        assert body["new_turn_id"]
        assert calls == [("s1", "请继续刚才的工作", body["new_turn_id"])]
        # 候选已关闭
        body2 = client.get("/api/sessions/interrupted").get_json()
        assert body2["count"] == 0

    def test_恢复幂等重放只启动一次(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00", "继续")])
        calls = []

        def fake_launch(sid, prompt, turn_id):
            calls.append((sid, prompt, turn_id))
            return {"started": True, "turn_id": turn_id}

        monkeypatch.setattr(ST, "resume_runner_available", lambda: True)
        monkeypatch.setattr(ST, "launch_resume", fake_launch)
        mgr = _FakeMgr({"s1": "T"}, messages=[{"role": "user", "content": "继续"}])
        client = make_client(mgr)
        first = client.post("/api/sessions/s1/resume", json={"turn_id": "t1"})
        assert first.status_code == 202
        new_id = first.get_json()["new_turn_id"]
        second = client.post("/api/sessions/s1/resume", json={"turn_id": "t1"})
        assert second.status_code == 200
        assert second.get_json()["already"] is True
        assert second.get_json()["new_turn_id"] == new_id
        assert len(calls) == 1

    def test_崩溃循环未确认拒绝_确认后恢复(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [
            _start("t1", "s1", "2026-12-25T10:00:00+00:00"),
            _end("t1", "s1", "2026-12-25T10:01:00+00:00", status="resumed"),
            _start("t2", "s1", "2026-12-25T10:02:00+00:00", "又中断了"),
        ])
        calls = []

        def fake_launch(sid, prompt, turn_id):
            calls.append((sid, prompt, turn_id))
            return {"started": True, "turn_id": turn_id}

        monkeypatch.setattr(ST, "resume_runner_available", lambda: True)
        monkeypatch.setattr(ST, "launch_resume", fake_launch)
        mgr = _FakeMgr({"s1": "T"}, messages=[{"role": "user", "content": "又中断了"}])
        client = make_client(mgr)
        r = client.post("/api/sessions/s1/resume", json={"turn_id": "t2"})
        assert r.status_code == 409
        assert r.get_json()["code"] == "crash_loop_confirm_required"
        assert calls == []
        still = client.get("/api/sessions/interrupted").get_json()
        assert still["count"] == 1 and still["sessions"][0]["crash_loop"] is True
        r2 = client.post("/api/sessions/s1/resume",
                         json={"turn_id": "t2", "confirm_crash_loop": True})
        assert r2.status_code == 202
        assert len(calls) == 1

    def test_会话不存在拒绝恢复(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        monkeypatch.setattr(ST, "resume_runner_available", lambda: True)
        client = make_client(_FakeMgr())
        r = client.post("/api/sessions/s1/resume", json={"turn_id": "t1"})
        assert r.status_code == 404
        assert r.get_json()["code"] == "session_not_found"
        # 候选仍在，可丢弃/稍后重试
        assert ST.interrupted_candidates()[0]["turn_id"] == "t1"

    def test_没有用户提问拒绝且不丢候选(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        monkeypatch.setattr(ST, "resume_runner_available", lambda: True)
        client = make_client(_FakeMgr({"s1": "T"}, messages=[]))
        r = client.post("/api/sessions/s1/resume", json={"turn_id": "t1"})
        assert r.status_code == 409
        assert r.get_json()["code"] == "no_user_prompt"
        assert ST.interrupted_candidates()[0]["turn_id"] == "t1"

    def test_执行器不可用拒绝且不丢候选(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        client = make_client(_FakeMgr({"s1": "T"},
                                      messages=[{"role": "user", "content": "继续"}]))
        r = client.post("/api/sessions/s1/resume", json={"turn_id": "t1"})
        assert r.status_code == 409
        assert r.get_json()["code"] == "resume_unavailable"
        assert ST.interrupted_candidates()[0]["turn_id"] == "t1"

    def test_丢弃成功并幂等(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        client = make_client(_FakeMgr({"s1": "T"}))
        r = client.post("/api/sessions/s1/dismiss", json={"turn_id": "t1"})
        assert r.status_code == 200
        body = r.get_json()
        assert body["ok"] is True and body["status"] == "dismissed"
        assert body["already"] is False
        assert ST.interrupted_candidates() == []
        r2 = client.post("/api/sessions/s1/dismiss", json={"turn_id": "t1"})
        assert r2.status_code == 200
        assert r2.get_json()["already"] is True

    def test_丢弃未知会话_404(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        client = make_client(_FakeMgr())
        r = client.post("/api/sessions/nope/dismiss", json={})
        assert r.status_code == 404

    def test_写路由配置令牌时无令牌401(self, journal, make_client, monkeypatch):
        monkeypatch.setenv(ST.TURNS_ENV, "1")
        _write(journal, [_start("t1", "s1", "2026-12-25T10:00:00+00:00")])
        monkeypatch.setattr(ST, "resume_runner_available", lambda: True)
        monkeypatch.setattr(ST, "launch_resume", lambda *a, **k: {"started": True})
        client = make_client(_FakeMgr({"s1": "T"},
                                      messages=[{"role": "user", "content": "继续"}]),
                             token="unit-token-abc")
        assert client.post("/api/sessions/s1/resume", json={}).status_code == 401
        assert client.post("/api/sessions/s1/dismiss", json={}).status_code == 401

class Test接线守卫:
    def test_工作台回合入口接线了台账(self):
        from plugins import chat as C

        src = inspect.getsource(C.workbench_turn_stream)
        assert "session_turns" in src
        assert "begin_turn" in src and "end_turn" in src
        assert "finally:" in src

    def test_恢复轮不重复追加用户消息(self):
        from plugins import chat as C

        hist = [{"role": "user", "content": "继续"}]
        msgs, echo = C._build_workbench_messages("继续", hist, resume_user_message=True)
        assert echo is True
        assert msgs == [{"role": "user", "content": "继续"}]
        msgs2, echo2 = C._build_workbench_messages("继续", hist, resume_user_message=False)
        assert echo2 is False
        assert [m["content"] for m in msgs2] == ["继续", "继续"]
        msgs3, echo3 = C._build_workbench_messages("新问题", hist, resume_user_message=True)
        assert echo3 is False
        assert [m["content"] for m in msgs3] == ["继续", "新问题"]
        msgs4, echo4 = C._build_workbench_messages("空", [], resume_user_message=True)
        assert echo4 is False and msgs4 == [{"role": "user", "content": "空"}]

    def test_resume_runner带新turn_id与resume标记(self, monkeypatch):
        from plugins import chat as C

        seen = {}

        def fake_turn(question, session_id="", mode="auto", raw_perm="",
                      max_seconds=None, title="", turn_id="", resume_user_message=False):
            seen.update({"question": question, "session_id": session_id, "mode": mode,
                         "raw_perm": raw_perm, "turn_id": turn_id,
                         "resume_user_message": resume_user_message})
            return {"ok": True}

        monkeypatch.setattr(C, "run_workbench_turn", fake_turn)
        assert C._run_session_turn_resume("s1", "继续", "tid-9") == {"ok": True}
        assert seen == {"question": "继续", "session_id": "s1", "mode": "auto",
                        "raw_perm": "", "turn_id": "tid-9",
                        "resume_user_message": True}

    def test_启动注册了resume_runner(self):
        from plugins import chat as C

        src = inspect.getsource(C.register_agent_prompt_scheduler)
        assert "register_resume_runner" in src or "_run_session_turn_resume" in src

    def test_启动入口有扫描调用(self):
        root = Path(__file__).resolve().parents[2]
        src = (root / "app_server.py").read_text(encoding="utf-8")
        assert "session_turns" in src and "startup_scan" in src
