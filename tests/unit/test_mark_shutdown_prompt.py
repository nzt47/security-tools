# -*- coding: utf-8 -*-
"""mark_shutdown 的交互模式（2026-12-13，桌面快捷方式入口）。

钉四件：
  1. 直接回车 = 默认 8 小时 / 原因「主动关机」（双击就能用，不逼人背参数）；
  2. 非法输入（不是数字 / <=0 / 超上限）⇒ 退出码 2 且**不写标记**（宁可不标，不可标错）；
  3. 被中断（Ctrl+C / EOF）⇒ 退出码 1 且不写标记；
  4. --prompt 走交互分支，不落进 --status 分支。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import mark_shutdown as M  # noqa: E402


@pytest.fixture
def mark(tmp_path: Path, monkeypatch):
    """标记/历史都指到 tmp：交互模式会真的写文件，绝不许碰生产那份。"""
    monkeypatch.setattr(M, "MARKER_PATH", tmp_path / "intentional_shutdown.json")
    monkeypatch.setattr(M, "HISTORY_PATH", tmp_path / "intentional_shutdown_history.jsonl")
    return tmp_path


def _feed(monkeypatch, answers):
    seq = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(seq))


def _hours_from_now(mark: Path) -> float:
    doc = M.read_marker()
    return (datetime.fromisoformat(doc["until"]) - datetime.now()).total_seconds() / 3600.0


def test_回车走默认8小时(mark, monkeypatch):
    _feed(monkeypatch, ["", ""])
    assert M.prompt_marker() == 0
    doc = M.read_marker()
    assert doc["reason"] == "主动关机"
    assert 7.9 <= _hours_from_now(mark) <= 8.1


def test_指定时长与原因(mark, monkeypatch):
    _feed(monkeypatch, ["12", "出差"])
    assert M.prompt_marker() == 0
    doc = M.read_marker()
    assert doc["reason"] == "出差"
    assert 11.9 <= _hours_from_now(mark) <= 12.1


def test_带BOM的输入也认(mark, monkeypatch):
    """从管道/编辑器粘进来的数字常带 UTF-8 BOM：输入是对的，不该让人重打。"""
    _feed(monkeypatch, ["\ufeff6", "\ufeff断电"])
    assert M.prompt_marker() == 0
    doc = M.read_marker()
    assert doc["reason"] == "断电"
    assert 5.9 <= _hours_from_now(mark) <= 6.1


@pytest.mark.parametrize("answer", ["abc", "0", "-3", "99999"])
def test_非法时长不写标记(mark, monkeypatch, answer):
    _feed(monkeypatch, [answer, "x"])
    assert M.prompt_marker() == 2
    assert not (mark / "intentional_shutdown.json").exists()


def test_中断不写标记(mark, monkeypatch):
    def _boom(prompt=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", _boom)
    assert M.prompt_marker() == 1
    assert not (mark / "intentional_shutdown.json").exists()


def test_prompt走交互分支(mark, monkeypatch):
    called = []

    def _fake_prompt():
        called.append(True)
        return 0

    monkeypatch.setattr(M, "prompt_marker", _fake_prompt)
    assert M.main(["--prompt"]) == 0
    assert called == [True]
