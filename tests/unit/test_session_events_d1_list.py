# -*- coding: utf-8 -*-
"""P5 D1 灰度名单生成器（scripts/audit/session_events_d1_list.py）

钉住 Owner 2026-12-01 的选项 B 口径：
  · 名单 = 演练 eligible_sessions（reason=clean）+ 通过复核的 order_same_ts（reason=order_same_ts_explained）；
  · 「可解释」不是一句注释：必须逐 timestamp 比 (role, content) 多重集，任意一组不等就拒绝；
  · 有未解释的会话、没有可比会话、名单为空、超过读取白名单上限 ⇒ **拒绝出名单**（不出半份、不出空名单）；
  · 只有名单可出时才给 env 行；拒绝时 env 必须为空。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import session_events as se  # noqa: E402
from scripts.audit import session_events_d1_list as L  # noqa: E402

TS = "2026-12-01T01:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(se, "EVENTS_DIR", tmp_path / "session_events")
    monkeypatch.delenv(se.READ_ENV, raising=False)
    monkeypatch.delenv(se.READ_SESSIONS_ENV, raising=False)
    monkeypatch.delenv(se.WRITE_ENV, raising=False)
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


def _write_messages(sessions_dir: Path, sid: str, rows: list) -> None:
    d = sessions_dir / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "messages.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def _msg(role: str, content: str, ts: str = TS) -> dict:
    return {"role": role, "content": content, "timestamp": ts}


def _prepare(tmp_path: Path, pairs: dict):
    """pairs: {sid: (messages_rows, events)}"""
    events = tmp_path / "session_events"
    sessions = tmp_path / "sessions"
    events.mkdir(parents=True, exist_ok=True)
    sessions.mkdir(parents=True, exist_ok=True)
    for sid, (rows, evs) in pairs.items():
        _write_messages(sessions, sid, rows)
        _write_events(events, sid, evs)
    return events, sessions


def _report(eligible: list, diff: list, *, comparable: int = None) -> dict:
    clean = len(eligible)
    n = comparable if comparable is not None else clean + len(diff)
    return {
        "version": 1,
        "generated_at": "2026-12-01T01:00:00+0800",
        "totals": {"comparable": n, "clean": clean, "diff_sessions": len(diff),
                   "diff_rows": sum(int(d.get("mismatched") or 0) for d in diff)},
        "eligible_sessions": list(eligible),
        "diff": list(diff),
    }


def _run(tmp_path: Path, pairs: dict, report: dict, capsys):
    events, sessions = _prepare(tmp_path, pairs)
    report_path = tmp_path / "drill_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    code = L.main(["--report", str(report_path), "--events-dir", str(events),
                   "--sessions-dir", str(sessions), "--json"])
    return code, json.loads(capsys.readouterr().out)


class TestSameTsVerify:
    def test_同秒对顺序不同判可解释(self, tmp_path):
        events, sessions = _prepare(tmp_path, {
            "s1": ([_msg("user", "在吗"), _msg("assistant", "在")],
                   [_event("s1", 1, "assistant", "在"), _event("s1", 2, "user", "在吗")]),
        })
        proof = L.verify_same_ts("s1", events, sessions)
        assert proof["ok"] is True and proof["ts_groups"] == 1 and proof["bad_count"] == 0

    def test_同一秒多一行判不可解释(self, tmp_path):
        events, sessions = _prepare(tmp_path, {
            "s2": ([_msg("user", "在吗")],
                   [_event("s2", 1, "user", "在吗"), _event("s2", 2, "assistant", "在")]),
        })
        proof = L.verify_same_ts("s2", events, sessions)
        assert proof["ok"] is False and proof["bad_count"] == 1

    def test_跨时间戳缺行也判不可解释(self, tmp_path):
        events, sessions = _prepare(tmp_path, {
            "s3": ([_msg("user", "甲", TS), _msg("user", "乙", TS.replace("01:00", "01:05"))],
                   [_event("s3", 1, "user", "甲", TS)]),
        })
        assert L.verify_same_ts("s3", events, sessions)["ok"] is False


class TestBuildList:
    def test_全部逐行相等(self, tmp_path, capsys):
        pairs = {
            "a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")]),
            "b": ([_msg("user", "yo")], [_event("b", 1, "user", "yo")]),
        }
        code, plan = _run(tmp_path, pairs, _report(["a", "b"], []), capsys)
        assert code == 0 and plan["verdict"]["ready"] is True
        assert plan["counts"] == {"clean": 2, "explained": 0, "total": 2,
                                  "comparable": 2, "limit": se.MAX_READ_WHITELIST}
        assert [s["reason"] for s in plan["sessions"]] == [L.REASON_CLEAN] * 2
        assert plan["env"]["CP_SESSION_EVENTS_READ_SESSIONS"] == "a,b"

    def test_同秒对进名单且标注(self, tmp_path, capsys):
        pairs = {
            "a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")]),
            "b": ([_msg("user", "在吗"), _msg("assistant", "在")],
                  [_event("b", 1, "assistant", "在"), _event("b", 2, "user", "在吗")]),
        }
        diff = [{"sid": "b", "status": L.KIND_ORDER, "mismatched": 2}]
        code, plan = _run(tmp_path, pairs, _report(["a"], diff), capsys)
        assert code == 0 and plan["verdict"]["ready"] is True
        assert plan["counts"]["total"] == 2 and plan["counts"]["explained"] == 1
        explained = [s for s in plan["sessions"] if s["reason"] == L.REASON_EXPLAINED]
        assert explained and explained[0]["sid"] == "b" and explained[0]["mismatched"] == 2
        assert plan["env"]["CP_SESSION_EVENTS_READ_SESSIONS"] == "a,b"

    def test_复核不过拒绝出名单(self, tmp_path, capsys):
        # 报告说「同秒对」，但现场内容真的不同 ⇒ 不能拿报告当证据
        pairs = {"b": ([_msg("user", "在吗")], [_event("b", 1, "user", "被改过")])}
        diff = [{"sid": "b", "status": L.KIND_ORDER, "mismatched": 1}]
        code, plan = _run(tmp_path, pairs, _report([], diff), capsys)
        assert code == 1 and plan["verdict"]["ready"] is False
        assert plan["env"] == {}
        assert plan["rejected"][0]["sid"] == "b"

    def test_内容差异拒绝出名单(self, tmp_path, capsys):
        pairs = {
            "a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")]),
            "c": ([_msg("user", "原文")], [_event("c", 1, "user", "改过")]),
        }
        diff = [{"sid": "c", "status": "content", "mismatched": 1}]
        code, plan = _run(tmp_path, pairs, _report(["a"], diff), capsys)
        assert code == 1 and plan["verdict"]["ready"] is False
        assert plan["env"] == {}
        assert plan["rejected"][0]["why"].startswith("不是同秒对顺序差异")

    def test_没有可比会话拒绝出名单(self, tmp_path, capsys):
        pairs = {"a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")])}
        code, plan = _run(tmp_path, pairs, _report([], [], comparable=0), capsys)
        assert code == 1 and plan["verdict"]["ready"] is False
        assert plan["env"] == {}

    def test_超过上限拒绝出名单(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(se, "MAX_READ_WHITELIST", 2)
        pairs = {
            "a": ([_msg("user", "x")], [_event("a", 1, "user", "x")]),
            "b": ([_msg("user", "y")], [_event("b", 1, "user", "y")]),
            "c": ([_msg("user", "z")], [_event("c", 1, "user", "z")]),
        }
        code, plan = _run(tmp_path, pairs, _report(["a", "b", "c"], []), capsys)
        assert code == 1 and plan["verdict"]["ready"] is False
        assert any("上限" in r for r in plan["verdict"]["reasons"])

    def test_报告不自洽时拒绝出名单(self, tmp_path, capsys):
        # ineligible 点名了 b，但 diff 明细里没有它 ⇒ 报告不完整，不能出名单（避免静默漏会话）
        pairs = {"a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")])}
        report = _report(["a"], [])
        report["ineligible_sessions"] = ["b"]
        code, plan = _run(tmp_path, pairs, report, capsys)
        assert code == 1 and plan["verdict"]["ready"] is False
        assert plan["env"] == {}
        assert any("不自洽" in r for r in plan["verdict"]["reasons"])

    def test_同一会话不重复(self, tmp_path, capsys):
        pairs = {"a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")])}
        code, plan = _run(tmp_path, pairs, _report(["a", "a"], []), capsys)
        assert code == 0 and plan["counts"]["total"] == 1
        assert plan["env"]["CP_SESSION_EVENTS_READ_SESSIONS"] == "a"

    def test_写白名单文件只在名单可出时(self, tmp_path, capsys):
        events, sessions = _prepare(tmp_path, {
            "a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")]),
            "b": ([_msg("user", "yo")], [_event("b", 1, "user", "yo")]),
        })
        report_path = tmp_path / "r.json"
        report_path.write_text(json.dumps(_report(["a", "b"], []), ensure_ascii=False),
                               encoding="utf-8")
        target = tmp_path / "session_events" / "_read_whitelist.txt"
        code = L.main(["--report", str(report_path), "--events-dir", str(events),
                       "--sessions-dir", str(sessions),
                       "--write-whitelist-file", str(target)])
        assert code == 0
        assert target.read_text(encoding="utf-8") == "a\nb\n"

        events2, sessions2 = _prepare(tmp_path / "refuse", {
            "a": ([_msg("user", "hi")], [_event("a", 1, "user", "hi")]),
            "c": ([_msg("user", "原文")], [_event("c", 1, "user", "改过")]),
        })
        report2 = tmp_path / "r2.json"
        report2.write_text(json.dumps(_report(
            ["a"], [{"sid": "c", "status": "content", "mismatched": 1}]), ensure_ascii=False),
            encoding="utf-8")
        target2 = tmp_path / "refuse" / "session_events" / "_read_whitelist.txt"
        code2 = L.main(["--report", str(report2), "--events-dir", str(events2),
                        "--sessions-dir", str(sessions2),
                        "--write-whitelist-file", str(target2)])
        assert code2 == 1 and not target2.exists()


class TestMainGuards:
    def test_报告不存在退出2(self, tmp_path):
        events = tmp_path / "session_events"
        events.mkdir()
        sessions = tmp_path / "sessions"
        sessions.mkdir()
        assert L.main(["--events-dir", str(events),
                       "--sessions-dir", str(sessions)]) == L.EXIT_ENV

    def test_事件目录不存在退出2(self, tmp_path):
        sessions = tmp_path / "sessions"
        sessions.mkdir()
        assert L.main(["--events-dir", str(tmp_path / "nope"),
                       "--sessions-dir", str(sessions)]) == L.EXIT_ENV

    def test_env行只在可出时打印(self, tmp_path, capsys):
        events, sessions = _prepare(tmp_path, {"a": ([_msg("user", "hi")],
                                                     [_event("a", 1, "user", "hi")])})
        report_path = tmp_path / "r.json"
        report_path.write_text(json.dumps(_report(["a"], []), ensure_ascii=False), encoding="utf-8")
        code = L.main(["--report", str(report_path), "--events-dir", str(events),
                       "--sessions-dir", str(sessions)])
        out = capsys.readouterr().out
        assert code == 0 and "CP_SESSION_EVENTS_READ_SESSIONS=a" in out
