# -*- coding: utf-8 -*-
"""交接卡上的 P5 窗口行（scripts/handoff_snapshot.py::_p5_window / _render_p5）

为什么要测：这一行是「30 天零差异」放行判据的唯一日常读数，写错会直接误导
是否该开灰度；读数失败也必须显式上屏，不能被折算成 0（L5 口径）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import session_events as se  # noqa: E402
from scripts import handoff_snapshot as H  # noqa: E402


def _summary(days, diff_days=0, consecutive=None, compared=100, diff=0):
    rows = [{"date": "2026-11-%02d" % (i + 1), "compared": compared, "diff": diff, "clean": diff == 0}
            for i in range(days)]
    return {"days": rows, "total_days": days, "diff_days": diff_days,
            "consecutive_clean_days": days if consecutive is None else consecutive,
            "sessions": {}, "window": 30}


def test_未满30天显示未达放行(monkeypatch):
    monkeypatch.setattr(se, "shadow_daily", lambda days=30, root=None: _summary(3, compared=2747))
    p5 = H._p5_window()
    assert p5["total_days"] == 3 and p5["compared"] == 8241
    assert p5["ready"] is False
    text = H._render_p5(p5)
    assert "3/30 天" in text and "未达放行" in text


def test_满30天零差异才算达放行(monkeypatch):
    monkeypatch.setattr(se, "shadow_daily", lambda days=30, root=None: _summary(30))
    p5 = H._p5_window()
    assert p5["ready"] is True
    assert "未达放行" not in H._render_p5(p5)


def test_天数够但有差异日不算放行(monkeypatch):
    monkeypatch.setattr(se, "shadow_daily", lambda days=30, root=None: _summary(30, diff_days=1, diff=2))
    p5 = H._p5_window()
    assert p5["ready"] is False
    assert "未达放行" in H._render_p5(p5)


def test_读数失败要上屏不写成0(monkeypatch):
    def boom(days=30, root=None):
        raise ImportError("cannot import name 'session_events' from 'agent'")

    monkeypatch.setattr(se, "shadow_daily", boom)
    p5 = H._p5_window()
    assert p5.get("error") and "ImportError" in p5["error"]
    text = H._render_p5(p5)
    assert "读数不可用" in text and "0/30" not in text


def test_卡片里有P5行(monkeypatch):
    monkeypatch.setattr(se, "shadow_daily", lambda days=30, root=None: _summary(3, compared=2747))
    card = H.render_card({"repo": {}, "service": {}, "skills": {}, "scheduler": {},
                          "units": {}, "tools": {}, "p5": H._p5_window()})
    assert "- P5 窗口：3/30 天" in card

def test_覆盖跨度与有数据天数分开给(monkeypatch):
    """日桶只在有对话的日子出现：缺的日子没有证据，跨度要单独显示。"""
    rows = [{"date": "2026-11-28", "compared": 10, "diff": 0, "clean": True},
            {"date": "2026-11-30", "compared": 10, "diff": 0, "clean": True}]
    monkeypatch.setattr(se, "shadow_daily", lambda days=30, root=None: {
        "days": rows, "total_days": 2, "diff_days": 0, "consecutive_clean_days": 2,
        "sessions": {}, "window": 30})
    p5 = H._p5_window()
    assert p5["total_days"] == 2 and p5["span_days"] == 3
    text = H._render_p5(p5)
    assert "2026-11-28..2026-11-30" in text and "3 天" in text


def test_日桶文件坏掉要上屏不折算成0(monkeypatch, tmp_path):
    monkeypatch.setattr(se, "EVENTS_DIR", tmp_path)
    (tmp_path / se.SHADOW_DAILY_FILE).write_text("{oops", encoding="utf-8")
    p5 = H._p5_window()
    assert p5.get("error") and "解析失败" in p5["error"]
    text = H._render_p5(p5)
    assert "读数不可用" in text and "0/30" not in text
