# -*- coding: utf-8 -*-
"""计划内停机窗口的解析（2026-12-13）：**单一实现** + fail-closed。

钉四件：
  1. 只在有效期内算数（过期自动失效，不需要人来清）；
  2. 坏文件 / 缺 until / until 解析不出 ⇒ 一律 None（写坏标记不能换来无限期"计划内停机"）；
  3. boot_report 与报警采集**读同一份、判同一套**（口径 §36：两处各写一套必然分叉）；
  4. scripts/mark_shutdown.write_marker 写出来的文件，本模块必须读得懂（写方/读方同源）。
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
import mark_shutdown as M  # noqa: E402

from agent.maintenance import intentional_downtime as D  # noqa: E402

NOW = datetime(2026, 12, 13, 22, 0, 0)


def _write(path: Path, doc) -> Path:
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def test_窗口内返回标记(tmp_path: Path):
    p = _write(tmp_path / "m.json", {"until": (NOW + timedelta(hours=8)).isoformat(timespec="seconds"),
                                     "reason": "夜间主动关机"})
    doc = D.read_marker(p, now=NOW)
    assert doc is not None and doc["reason"] == "夜间主动关机"


def test_过期自动失效(tmp_path: Path):
    p = _write(tmp_path / "m.json", {"until": (NOW - timedelta(minutes=1)).isoformat(timespec="seconds")})
    assert D.read_marker(p, now=NOW) is None


def test_坏文件当没有(tmp_path: Path):
    p = tmp_path / "m.json"
    p.write_text("{not json", encoding="utf-8")
    assert D.read_marker(p, now=NOW) is None
    assert D.read_marker(tmp_path / "missing.json", now=NOW) is None
    _write(p, ["不是对象"])
    assert D.read_marker(p, now=NOW) is None


def test_坏until或缺失一律不算(tmp_path: Path):
    """fail-closed：写坏一个标记不能把窗口变成"永久"。"""
    p = _write(tmp_path / "m.json", {"until": "下周", "reason": "x"})
    assert D.read_marker(p, now=NOW) is None
    p = _write(tmp_path / "m.json", {"reason": "没有 until"})
    assert D.read_marker(p, now=NOW) is None


def test_boot_report_与报警采集同一解析(tmp_path: Path):
    """两条读路径对同一份文件必须给出同一结论（否则「开机判 marked」与「报警不标」会矛盾）。"""
    cases = [
        {"until": (NOW + timedelta(hours=2)).isoformat(timespec="seconds")},   # 有效
        {"until": (NOW - timedelta(hours=2)).isoformat(timespec="seconds")},   # 过期
        {"until": "下周"},                                                      # 坏时间
        {},                                                                     # 没有 until
    ]
    for doc in cases:
        p = _write(tmp_path / "m.json", doc)
        assert (B.read_marker(p, now=NOW) is None) == (D.read_marker(p, now=NOW) is None), doc


def test_写方写出来的标记读得懂(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(M, "MARKER_PATH", tmp_path / "m.json")
    monkeypatch.setattr(M, "HISTORY_PATH", tmp_path / "h.jsonl")
    doc = M.write_marker(NOW + timedelta(hours=6), "出差", now=NOW)
    read_back = D.read_marker(tmp_path / "m.json", now=NOW)
    assert read_back is not None
    assert read_back["until"] == doc["until"] and read_back["reason"] == "出差"
    # 历史也要落（否则事后无法解释"这段空窗为什么不算异常"）
    assert (tmp_path / "h.jsonl").read_text(encoding="utf-8").strip()


def test_标签带截止与原因():
    doc = {"until": (NOW + timedelta(hours=3, minutes=30)).isoformat(timespec="seconds"), "reason": "断电维修"}
    text = D.label(doc, now=NOW)
    assert "计划内停机" in text and "断电维修" in text
    assert doc["until"] in text          # 截止时间原样展示，不重算成别的格式
    assert "剩余 3.5 小时" in text


def test_标签对坏时间不猜():
    assert D.label({"until": "下周"}, now=NOW).startswith("计划内停机（至 下周")
