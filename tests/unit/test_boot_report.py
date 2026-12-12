"""停机性质判定（2026-12-12）：主动关机 vs 非预期。

钉四件：
  1. 1074 紧挨 6006 ⇒ 主动（消息里带发起者）；
  2. 6008 / 41 ⇒ 非预期；
  3. **6013 不是开机事件**（那是每天 12:00 的运行时长日报）—— 把它当开机点会得出假读数；
  4. 显式标记只在有效期内有意义；卡片渲染对"未记录/坏文件"如实说。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import boot_report as B  # noqa: E402
import handoff_snapshot as H  # noqa: E402


def _ev(eid, when, msg=""):
    return {"id": eid, "time": when, "message": msg}


def test_1074_紧挨6006_判主动():
    boot = datetime(2026, 12, 4, 1, 40, 24)
    out = B.classify([
        _ev(6005, boot),
        _ev(6006, boot - timedelta(seconds=66)),
        _ev(1074, boot - timedelta(seconds=68),
            "The process RuntimeBroker.exe has initiated the 关闭电源 ... on behalf of user DESKTOP-CN00D5I\\AdminWT"),
    ])
    assert out["kind"] == "intentional"
    assert "1074" in out["reason"]
    assert out["boot_at"] == "2026-12-04T01:40:24"
    assert "AdminWT" in out["evidence"]["clean_message"]


def test_6008_判非预期():
    boot = datetime(2026, 12, 4, 9, 0, 0)
    out = B.classify([_ev(6005, boot), _ev(6008, boot - timedelta(seconds=5))])
    assert out["kind"] == "unexpected" and "6008" in out["reason"]


def test_41_判非预期():
    boot = datetime(2026, 12, 4, 9, 0, 0)
    out = B.classify([_ev(6005, boot), _ev(41, boot - timedelta(seconds=5))])
    assert out["kind"] == "unexpected" and "41" in out["reason"]


def test_6013_不算开机():
    """只有 6013（每日运行时长日报）时必须判未知，而不是"12:00 开机"。"""
    out = B.classify([
        _ev(6013, datetime(2026, 12, 12, 12, 0, 0), "系统启动时间为 728401 秒。"),
    ])
    assert out["kind"] == "unknown"
    assert out["boot_at"] == ""


def test_无证据但带有效标记_判计划内():
    marker = {"until": (datetime.now() + timedelta(hours=8)).isoformat(timespec="seconds"),
              "reason": "夜间主动关机"}
    out = B.classify([], marker)
    assert out["kind"] == "marked" and "夜间主动关机" in out["reason"]


def test_标记过期即忽略(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"until": (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")}),
                 encoding="utf-8")
    assert B.read_marker(p) is None
    p.write_text(json.dumps({"until": (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")}),
                 encoding="utf-8")
    assert B.read_marker(p) is not None


def test_坏标记文件不抛(tmp_path):
    p = tmp_path / "m.json"
    p.write_text("{not json", encoding="utf-8")
    assert B.read_marker(p) is None


def test_卡片渲染_未记录与坏文件都说清楚():
    assert "未记录" in H._render_last_shutdown({"missing": True})
    assert "读数不可用" in H._render_last_shutdown({"error": "ValueError: x"})
    text = H._render_last_shutdown({"kind": "intentional", "reason": "1074 主动发起关机",
                                    "boot_at": "2026-12-04T01:40:24", "age_days": 0})
    assert text.startswith("主动") and "开机 2026-12-04" in text
    stale = H._render_last_shutdown({"kind": "unexpected", "reason": "6008", "age_days": 9})
    assert "记录偏旧" in stale
