# -*- coding: utf-8 -*-
"""P5 / E5-1 Phase D 放行演练：副本重建 + 回滚可执行性（scripts/audit/session_events_rebuild_drill.py）

钉住四条判据：
  · 逐行相等才算 clean（行数/内容/顺序三类差异分开报，不混成一句「有差异」）；
  · 同秒消息对的顺序差异归 order_same_ts（历史投影按 (ts,id) 排序的已知形态），不算内容损坏；
  · 只有事件或只有副本都不算差异（前者只能从事件读、后者走 fallback），但都要点名；
  · 演练写盘只在沙盒内，生产副本一个字节都不改；回滚检查跑完 env 必须还原。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import session_events as se  # noqa: E402
from scripts.audit import session_events_rebuild_drill as D  # noqa: E402

TS = "2026-11-30T01:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(se, "EVENTS_DIR", tmp_path / "session_events")
    monkeypatch.delenv(se.READ_ENV, raising=False)
    monkeypatch.delenv(se.READ_SESSIONS_ENV, raising=False)
    monkeypatch.delenv(se.WRITE_ENV, raising=False)
    monkeypatch.delenv("CP_SESSION_EVENTS_COMPAT", raising=False)
    se.reset_for_tests()
    yield
    se.reset_for_tests()


def _event(sid: str, seq: int, role: str, content: str, ts: str = TS) -> dict:
    return {
        "v": 1,
        "type": se.event_type(role),
        "sid": sid,
        "seq": seq,
        "id": se.event_id(sid, ts, role, content),
        "ts": ts,
        "payload": {"role": role, "content": content, "timestamp": ts},
        "src": "legacy",
    }


def _write_events(events_dir: Path, sid: str, events: list) -> None:
    events_dir.mkdir(parents=True, exist_ok=True)
    (events_dir / (sid + ".jsonl")).write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")


def _write_messages(sessions_dir: Path, sid: str, rows: list) -> Path:
    d = sessions_dir / sid
    d.mkdir(parents=True, exist_ok=True)
    path = d / "messages.jsonl"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def _msg(role: str, content: str, ts: str = TS) -> dict:
    return {"role": role, "content": content, "timestamp": ts}


def _run(tmp_path, capsys, extra=None) -> tuple[int, dict]:
    events = tmp_path / "session_events"
    sessions = tmp_path / "sessions"
    out = tmp_path / "drill_out"
    argv = ["--events-dir", str(events), "--sessions-dir", str(sessions),
            "--out", str(out), "--json"] + list(extra or [])
    code = D.main(argv)
    captured = capsys.readouterr().out
    return code, json.loads(captured)


class TestCompareRows:
    def test_全等(self):
        rows = [_msg("user", "hi"), _msg("assistant", "yo")]
        result = D.compare_rows(rows, list(rows))
        assert result["kind"] is None and result["mismatched"] == 0

    def test_行数不同(self):
        result = D.compare_rows([_msg("user", "a"), _msg("assistant", "b")], [_msg("user", "a")])
        assert result["kind"] == D.KIND_COUNT and result["mismatched"] == 1

    def test_同秒对顺序(self):
        original = [_msg("user", "在吗"), _msg("assistant", "在")]
        derived = [_msg("assistant", "在"), _msg("user", "在吗")]
        result = D.compare_rows(original, derived)
        assert result["kind"] == D.KIND_ORDER and result["mismatched"] == 2

    def test_内容差异(self):
        original = [_msg("user", "在吗")]
        derived = [_msg("user", "在吗？")]
        result = D.compare_rows(original, derived)
        assert result["kind"] == D.KIND_CONTENT
        assert result["samples"][0]["expected"]["content"] == "在吗"


class TestDrill:
    def test_逐行相等则通过且副本逐字节重建(self, tmp_path, capsys):
        rows = [_msg("user", "今天几号"), _msg("assistant", "11-30", TS.replace("01:00:00", "01:00:05"))]
        source = _write_messages(tmp_path / "sessions", "s1", rows)
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        _write_events(tmp_path / "session_events", "s1", [
            _event("s1", 1, "user", "今天几号"),
            _event("s1", 2, "assistant", "11-30", TS.replace("01:00:00", "01:00:05")),
        ])
        code, report = _run(tmp_path, capsys)
        assert code == 0
        assert report["verdict"]["passed"] is True
        assert report["totals"]["clean"] == 1 and report["totals"]["diff_sessions"] == 0
        rebuilt = Path(report["sessions"][0]["rebuilt"])
        assert rebuilt.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
        # 生产副本一个字节都不改
        assert hashlib.sha256(source.read_bytes()).hexdigest() == before

    def test_同秒对顺序未过且点名(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "s2", [_msg("user", "在吗"), _msg("assistant", "在")])
        _write_events(tmp_path / "session_events", "s2", [
            _event("s2", 1, "assistant", "在"),
            _event("s2", 2, "user", "在吗"),
        ])
        code, report = _run(tmp_path, capsys)
        assert code == 1
        assert report["verdict"]["passed"] is False
        assert report["diff"][0]["status"] == D.KIND_ORDER
        assert report["diff"][0]["mismatched"] == 2
        assert "s2" in report["ineligible_sessions"]
        assert "s2" not in report["eligible_sessions"]

    def test_内容差异未过(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "s3", [_msg("user", "原文")])
        _write_events(tmp_path / "session_events", "s3", [_event("s3", 1, "user", "被改过")])
        code, report = _run(tmp_path, capsys)
        assert code == 1
        assert report["diff"][0]["status"] == D.KIND_CONTENT

    def test_只有事件的会话不算差异但要点名(self, tmp_path, capsys):
        # 配一个正常会话，否则"可比 0"本身就该判不过（见 TestGuards）
        _write_messages(tmp_path / "sessions", "ok1", [_msg("user", "hi")])
        _write_events(tmp_path / "session_events", "ok1", [_event("ok1", 1, "user", "hi")])
        _write_events(tmp_path / "session_events", "s4", [_event("s4", 1, "user", "hi")])
        code, report = _run(tmp_path, capsys)
        assert code == 0
        assert report["totals"]["events_only"] == 1
        assert [r["status"] for r in report["sessions"] if r["sid"] == "s4"] == ["events_only"]

    def test_只有副本的会话不算差异但点名(self, tmp_path, capsys):
        (tmp_path / "session_events").mkdir()  # 事件目录必须存在（指错根目录要报环境错误，不静默通过）
        _write_messages(tmp_path / "sessions", "ok2", [_msg("user", "hi")])
        _write_events(tmp_path / "session_events", "ok2", [_event("ok2", 1, "user", "hi")])
        _write_messages(tmp_path / "sessions", "s5", [_msg("user", "hi")])
        code, report = _run(tmp_path, capsys)
        assert code == 0
        assert report["totals"]["messages_only"] == 1
        assert [r["status"] for r in report["sessions"] if r["sid"] == "s5"] == ["messages_only"]

    def test_soft_永远退出0(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "s6", [_msg("user", "原文")])
        _write_events(tmp_path / "session_events", "s6", [_event("s6", 1, "user", "被改过")])
        code, report = _run(tmp_path, capsys, extra=["--soft"])
        assert code == 0 and report["verdict"]["passed"] is False

    def test_sid_过滤只跑指定会话(self, tmp_path, capsys):
        for sid in ("keep", "skip"):
            _write_messages(tmp_path / "sessions", sid, [_msg("user", "x")])
            _write_events(tmp_path / "session_events", sid, [_event(sid, 1, "user", "x")])
        code, report = _run(tmp_path, capsys, extra=["--sid", "keep"])
        assert code == 0
        assert [row["sid"] for row in report["sessions"]] == ["keep"]

    def test_报告落沙盒且写入不外溢(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "s7", [_msg("user", "x")])
        _write_events(tmp_path / "session_events", "s7", [_event("s7", 1, "user", "x")])
        code, report = _run(tmp_path, capsys)
        assert code == 0
        assert report["isolation"]["ok"] is True
        assert report["isolation"]["outside"] == []
        assert Path(report["report_path"]).is_file()


class TestRollback:
    def test_回滚矩阵全过且env还原(self):
        result = D.rollback_checks()
        assert result["ok"] is True, result["failed"]
        # COMPAT 是 D2 开关，现在必须如实标「待 D2」，不能算通过
        assert result["pending"] and "COMPAT" in result["pending"][0]
        # 跑完 env 还原：默认档仍是 off / 双写关
        assert se.read_mode() == "off"
        assert se.write_enabled() is False

class TestGuards:
    """演练自身的"别自证通过"闸：沙盒重叠、--sid 打错、没有可比会话。"""

    def test_沙盒不能落在会话目录里(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "s1", [_msg("user", "x")])
        _write_events(tmp_path / "session_events", "s1", [_event("s1", 1, "user", "x")])
        out = tmp_path / "sessions" / "drill"
        code = D.main(["--events-dir", str(tmp_path / "session_events"),
                       "--sessions-dir", str(tmp_path / "sessions"),
                       "--out", str(out), "--json"])
        assert code == D.EXIT_ENV
        # 拒绝之后，生产副本必须一个字节都没动
        assert (tmp_path / "sessions" / "s1" / "messages.jsonl").read_text(encoding="utf-8")

    def test_sid_一个没命中不判过(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "s1", [_msg("user", "x")])
        _write_events(tmp_path / "session_events", "s1", [_event("s1", 1, "user", "x")])
        code = D.main(["--events-dir", str(tmp_path / "session_events"),
                       "--sessions-dir", str(tmp_path / "sessions"),
                       "--out", str(tmp_path / "out"), "--sid", "typo", "--json"])
        assert code == D.EXIT_ENV

    def test_没有可比会话不判过(self, tmp_path, capsys):
        # 只有事件、没有副本 ⇒ 可比 0，演练证明不了任何东西
        (tmp_path / "sessions").mkdir()
        _write_events(tmp_path / "session_events", "s1", [_event("s1", 1, "user", "x")])
        code, report = _run(tmp_path, capsys)
        assert code == 1
        assert report["totals"]["comparable"] == 0
        assert report["verdict"]["passed"] is False

    def test_可比数只数两边都有的会话(self, tmp_path, capsys):
        _write_messages(tmp_path / "sessions", "clean", [_msg("user", "x")])
        _write_events(tmp_path / "session_events", "clean", [_event("clean", 1, "user", "x")])
        _write_messages(tmp_path / "sessions", "diff", [_msg("user", "原文")])
        _write_events(tmp_path / "session_events", "diff", [_event("diff", 1, "user", "被改")])
        _write_events(tmp_path / "session_events", "events_only", [_event("events_only", 1, "user", "y")])
        _write_messages(tmp_path / "sessions", "messages_only", [_msg("user", "z")])
        code, report = _run(tmp_path, capsys)
        assert code == 1
        totals = report["totals"]
        assert totals["comparable"] == 2, totals
        assert totals["clean"] == 1 and totals["diff_sessions"] == 1
        assert totals["events_only"] == 1 and totals["messages_only"] == 1

    def test_字段被丢也算差异(self, tmp_path, capsys):
        source_rows = [{"role": "assistant", "content": "x", "timestamp": TS,
                        "steps": [{"tool": "shell_execute"}]}]
        _write_messages(tmp_path / "sessions", "f1", source_rows)
        _write_events(tmp_path / "session_events", "f1", [_event("f1", 1, "assistant", "x")])
        code, report = _run(tmp_path, capsys)
        assert code == 1
        assert report["diff"][0]["status"] == D.KIND_FIELDS
        assert "steps" in (report["diff"][0]["first"] or {}).get("reason", "")