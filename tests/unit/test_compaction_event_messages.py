# -*- coding: utf-8 -*-
"""压缩事件环的 messages 字段必须是**真实并入条数**（2026-11-29 端到端发现恒 0）。

为什么单列一条：_note_compaction 是嵌套函数，最初写成
`messages=len(locals().get("recent_messages") or [])` —— 那是**它自己的** locals（只有 ok/reason），
读不到外层变量 ⇒ 生产里 events.messages 永远是 0，面板「最近压缩」永远显示「0 条」。
在本机端到端（真实对话 → 手动压缩）时暴露：history 里 messages=2，事件里却是 0。
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from agent.context import compaction_log as clog
from memory.memory_manager import MemoryManager


@pytest.fixture(autouse=True)
def _clean():
    clog.reset()
    yield
    clog.reset()


def _mgr(tmp_path):
    return MemoryManager(config={
        "data_dir": str(tmp_path / "mem"),
        "llm": {"provider": "openai", "api_key": "sk-test-key-valid-12345", "model": "gpt-4"},
        "async_compress": {"enabled": False},
    })


def test_成功压缩记录并入条数(tmp_path):
    mgr = _mgr(tmp_path)
    mgr.add_message("user", "一")
    mgr.add_message("assistant", "二")
    mgr._summarizer._llm.summarize = MagicMock(return_value="一份有效摘要")
    assert mgr._execute_compression() is True

    rows = clog.recent("")
    assert rows and rows[0]["ok"] is True
    assert rows[0]["messages"] == 2, "事件里的条数 = 真正送进摘要的消息数，不是 0"


def test_失败分支也记录并入条数(tmp_path):
    mgr = _mgr(tmp_path)
    mgr.add_message("user", "一")
    mgr._summarizer._llm.summarize = MagicMock(side_effect=["", "", ""])  # 500/2000/4000 三次仍空
    assert mgr._execute_compression() is False

    rows = clog.recent("")
    assert rows and rows[0]["reason"] == "empty_summary"
    assert rows[0]["messages"] == 1, "失败也要说清'本来要并几条'，否则面板只能显示 0 条"
