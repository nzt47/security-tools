# -*- coding: utf-8 -*-
"""scripts/handoff_export.py 的契约（2026-11-29 建）。

为什么测这个脚本：它是"交接材料 = 日志的纯函数"这条口径的落点 —— 一旦它开始编数字、
把 data/ 运行期脏文件算进改动面、或在缺读数时瞎写，交接文档就会带着假事实进下一轮
（比没有文档更坏）。所以这里钉四件小事：只读、可降级、不编数、表格不破。
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NL = chr(10)   # 换行：避免测试源码里出现转义字面量被工具链吃掉（2026-11-29 踩过）

_SPEC = importlib.util.spec_from_file_location(
    "handoff_export", ROOT / "scripts" / "handoff_export.py")
hx = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(hx)


def _msg(role, content, ts="2026-11-29T08:00:00", steps=None, **extra):
    row = {"role": role, "content": content, "timestamp": ts}
    if steps is not None:
        row["steps"] = steps
    row.update(extra)
    return row


def _tool_step(name):
    return {"id": "orch-tool-%s-1" % name, "title": "工具调用：%s" % name,
            "detail": "", "status": "done"}


FACTS = {
    "head": "abc1234def",
    "branch": "master",
    "tracked_dirty": [" M agent/x.py"],
    "commits": ["abc1234def feat: 示例"],
    "behind": 0,
    "ahead": 0,
}


class TestDirtyScope:
    def test_忽略_data_与未跟踪(self):
        lines = [" M agent/x.py", " M data/feedback.db", "?? data/_probe.py", "A  docs/a.md"]
        assert hx.tracked_dirty(lines) == [" M agent/x.py", "A  docs/a.md"]

    def test_空输入不炸(self):
        assert hx.tracked_dirty([]) == []


class TestRender:
    def test_轮次表与工具统计(self):
        messages = [
            _msg("user", "看一下这个文件"),
            _msg("assistant", "我读了，内容是 X", steps=[_tool_step("read_file")]),
            _msg("user", "再改一下"),
            _msg("assistant", "改好了"),
        ]
        text = hx.render("sess-demo", messages, FACTS, {}, {}, [])
        assert "## 2. 轮次表" in text
        assert "| 1 |" in text and "| 2 |" in text
        assert "read_file" in text
        assert "## 3. 工具使用" in text
        assert "| read_file | 1 |" in text

    def test_缺读数时如实写未取到而不是空值(self):
        facts = dict(FACTS, behind=None, ahead=None, commits=[])
        text = hx.render("sess-demo", [_msg("user", "hi")], facts, {}, {}, [])
        assert "None" not in text
        assert "未取到" in text          # CI / 同步状态
        assert "未探到" in text          # /api/version

    def test_表格里的竖线被转义(self):
        messages = [_msg("user", "a|b"), _msg("assistant", "c|d")]
        text = hx.render("sess-demo", messages, FACTS, {}, {}, [])
        assert "a\\|b" in text, "竖线必须转义，否则表格会错位"

    def test_未完成条目原样列出(self):
        pending = [{"id": "x-1", "priority": "P1", "title": "标题一"}]
        text = hx.render("sess-demo", [_msg("user", "hi")], FACTS, {}, {}, pending)
        assert "**x-1**（P1）：标题一" in text

    def test_提示词骨架四要素齐(self):
        pending = [{"id": "x-1", "priority": "P1", "title": "标题一"}]
        text = hx.render("sess-demo", [_msg("user", "hi")], FACTS,
                         {"id": "123", "sha": "abc1234de", "conclusion": "success"},
                         {"backend": "abc1234de", "build_commit": "abc1234de", "bundle": "index-x.js"},
                         pending)
        block = text.split("```text", 1)[1]
        assert "预期 HEAD = abc1234def" in block
        assert "无未推送提交" in block
        assert "run 123 success" in block
        assert "backend=abc1234de" in block
        assert "TODO(人补)" in block, "没有判断的地方必须显式留给人，不许编"


class TestIO:
    def test_容忍坏行与缺失文件(self, tmp_path):
        good = tmp_path / "messages.jsonl"
        good.write_text(
            json.dumps({"role": "user", "content": "hi"}, ensure_ascii=False) + NL
            + "{ bad json " + NL
            + "[]" + NL, encoding="utf-8")
        rows = hx._read_jsonl(good)
        assert len(rows) == 1 and rows[0]["content"] == "hi"
        assert hx._read_jsonl(tmp_path / "nope.jsonl") == []

    def test_latest_session_选最新(self, tmp_path):
        base = tmp_path / "data" / "sessions"
        for name, stamp in (("old", 1_000_000), ("new", 2_000_000)):
            d = base / name
            d.mkdir(parents=True)
            f = d / "messages.jsonl"
            f.write_text("{}" + NL, encoding="utf-8")
            os.utime(f, (stamp, stamp))
        assert hx.latest_session(tmp_path) == "new"

    def test_没有会话时返回空串(self, tmp_path):
        assert hx.latest_session(tmp_path) == ""

    def test_open_items_只取_open(self, tmp_path):
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "handoff_next.json").write_text(json.dumps([
            {"id": "a", "status": "open", "priority": "P1", "title": "A"},
            {"id": "b", "status": "done", "priority": "P2", "title": "B"},
        ], ensure_ascii=False), encoding="utf-8")
        items = hx.open_items(tmp_path)
        assert [i["id"] for i in items] == ["a"]
