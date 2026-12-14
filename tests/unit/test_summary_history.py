# -*- coding: utf-8 -*-
"""摘要版本历史（agent/context/summary_history.py + Storage.save_summary 落盘）的契约。

为什么要钉：这张表回答"摘要每一版长什么样、怎么变的"。一旦它把旧版本丢掉、把两个摘要的
历史混在一起、或者没留存时伪造一条，界面展示的就是假历史 —— 比"只有一个版本号"更糟。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.context import summary_history as hist
from memory.storage import Storage


TOKEN = "0123456789abcdef"


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


def test_按版本留存_新到旧_带增量(data_dir):
    hist.record(data_dir, TOKEN, 1, "第一版", meta={"messages": 3})
    hist.record(data_dir, TOKEN, 2, "第二版更长一点", meta={"messages": 5, "trigger": "manual"})
    rows = hist.versions(data_dir, TOKEN)
    assert [r["version"] for r in rows] == [2, 1], "列表必须是新→旧"
    assert rows[0]["delta_chars"] == len("第二版更长一点") - len("第一版")
    assert rows[0]["messages"] == 5 and rows[0]["trigger"] == "manual"
    assert rows[0]["preview"].startswith("第二版")
    assert rows[1]["delta_chars"] is None, "最早一版没有可比的前一版"


def test_正文按需读取_没留存就是_none(data_dir):
    hist.record(data_dir, TOKEN, 7, "第七版正文")
    detail = hist.read(data_dir, TOKEN, 7)
    assert detail["text"] == "第七版正文"
    assert detail["chars"] == len("第七版正文")
    assert hist.read(data_dir, TOKEN, 6) is None, "没留存 ≠ 拿当前摘要冒充"


def test_只留最近_max_versions_个_旧文件真删(data_dir):
    for v in range(1, hist.MAX_VERSIONS + 4):
        hist.record(data_dir, TOKEN, v, "v%d" % v)
    assert hist.count(data_dir, TOKEN) == hist.MAX_VERSIONS
    rows = hist.versions(data_dir, TOKEN, limit=hist.MAX_VERSIONS)
    assert rows[0]["version"] == hist.MAX_VERSIONS + 3
    assert rows[-1]["version"] == 4, "最早的 3 个版本应被裁掉"
    base = data_dir / hist.DIR_NAME / TOKEN
    assert not (base / "v3.txt").exists(), "裁掉的不只是索引条目，正文文件也要删"
    assert (base / ("v%d.txt" % (hist.MAX_VERSIONS + 3))).exists()


def test_同一版本重写是替换而不是重复(data_dir):
    hist.record(data_dir, TOKEN, 2, "旧正文")
    hist.record(data_dir, TOKEN, 2, "新正文")
    rows = hist.versions(data_dir, TOKEN)
    assert [r["version"] for r in rows] == [2]
    assert rows[0]["chars"] == len("新正文")


def test_不同摘要互不串味(data_dir):
    other = "fedcba9876543210"
    hist.record(data_dir, TOKEN, 1, "A 的摘要")
    hist.record(data_dir, other, 1, "B 的摘要")
    assert hist.versions(data_dir, TOKEN)[0]["preview"] == "A 的摘要"
    assert hist.versions(data_dir, other)[0]["preview"] == "B 的摘要"
    assert hist.count(data_dir, "global") == 0


def test_没有历史时是空表(data_dir):
    assert hist.versions(data_dir, TOKEN) == []
    assert hist.count(data_dir, TOKEN) == 0
    assert hist.read(data_dir, TOKEN, 1) is None


def test_非法_token_不落盘也不越界(data_dir):
    assert hist.record(data_dir, "../evil", 1, "x") is None
    assert hist.versions(data_dir, "../evil") == []
    assert not (data_dir / hist.DIR_NAME).exists() or not any(
        (data_dir / hist.DIR_NAME).iterdir())


def test_索引损坏时按版本文件重建(data_dir):
    base = data_dir / hist.DIR_NAME / TOKEN
    base.mkdir(parents=True)
    (base / "v3.txt").write_text("第三个版本", encoding="utf-8")
    (base / "v5.txt").write_text("第五个版本，更长一些", encoding="utf-8")
    (base / "index.json").write_text("{坏掉的 json", encoding="utf-8")
    rows = hist.versions(data_dir, TOKEN)
    assert [r["version"] for r in rows] == [5, 3], "正文是事实：索引坏了也要能列出来"
    assert rows[0]["chars"] == len("第五个版本，更长一些")
    assert rows[0]["preview"].startswith("第五个版本"), "重建后按文件补预览"


def test_清空历史_连文件一起删(data_dir):
    hist.record(data_dir, TOKEN, 1, "a")
    hist.record(data_dir, TOKEN, 2, "b")
    assert hist.clear(data_dir, TOKEN) is True
    assert hist.count(data_dir, TOKEN) == 0
    assert hist.read(data_dir, TOKEN, 2) is None
    assert list((data_dir / hist.DIR_NAME / TOKEN).glob("v*.txt")) == []


class TestStorageIntegration:
    """摘要**唯一**落盘点是 Storage.save_summary：压缩与手工编辑都要经过它。"""

    def test_保存摘要自动留快照(self, tmp_path):
        storage = Storage(data_dir=str(tmp_path / "mem"))
        storage.save_summary("第一版摘要", 1, meta={"source": "compression", "messages": 4})
        rows = hist.versions(tmp_path / "mem", "global")
        assert [r["version"] for r in rows] == [1]
        assert rows[0]["messages"] == 4 and rows[0]["source"] == "compression"
        assert hist.read(tmp_path / "mem", "global", 1)["text"] == "第一版摘要"

    def test_会话摘要与全局摘要_history_分开(self, tmp_path):
        storage = Storage(data_dir=str(tmp_path / "mem"))
        storage.save_summary("全局摘要", 1)
        storage.save_summary("会话摘要", 1, session_id="sess-A")
        token_a = storage.summary_token("sess-A")
        assert token_a != "global" and len(token_a) == 16
        assert hist.versions(tmp_path / "mem", token_a)[0]["preview"] == "会话摘要"
        assert hist.versions(tmp_path / "mem", "global")[0]["preview"] == "全局摘要"

    def test_清空摘要时历史一并清空(self, tmp_path):
        storage = Storage(data_dir=str(tmp_path / "mem"))
        storage.save_summary("要清的摘要", 3)
        assert hist.count(tmp_path / "mem", "global") == 1
        storage.clear_summary()
        assert hist.count(tmp_path / "mem", "global") == 0, "版本号会重计，旧条目必须一起走"

    def test_压缩链路把元数据写进历史(self, tmp_path):
        """_execute_compression 存的是事实：并入几条、手动还是自动、走没走前缀。"""
        from unittest.mock import MagicMock

        from memory.memory_manager import MemoryManager

        mgr = MemoryManager(config={
            "data_dir": str(tmp_path / "mem"),
            "llm": {"provider": "openai", "api_key": "sk-test-key-valid-12345", "model": "gpt-4"},
            "async_compress": {"enabled": False},
        })
        try:
            mgr.add_message("user", "你好")
            mgr._summarizer._llm.summarize = MagicMock(return_value="压缩后的摘要")
            mgr._compress_trigger = "manual"
            assert mgr._execute_compression() is True

            rows = mgr.summary_versions()
            assert [r["version"] for r in rows] == [1]
            assert rows[0]["messages"] >= 1
            assert rows[0]["trigger"] == "manual"
            assert rows[0]["source"] == "compression"
            detail = mgr.summary_version_text(None, 1)
            # 2026-12-14：保存前确定性追加 <!-- ctx-keep ... --> 保留块，正文以摘要开头
            assert detail is not None and detail["text"].startswith("压缩后的摘要")
        finally:
            del mgr

    def test_历史写失败不影响摘要保存(self, tmp_path):
        storage = Storage(data_dir=str(tmp_path / "mem"))
        # 让历史目录不可创建：summary_versions 先占成文件（父目录要先存在）
        (tmp_path / "mem").mkdir(parents=True, exist_ok=True)
        (tmp_path / "mem" / hist.DIR_NAME).write_text("占位", encoding="utf-8")
        storage.save_summary("摘要照常落盘", 1)
        assert storage.load_summary()[0] == "摘要照常落盘"
        assert hist.versions(tmp_path / "mem", "global") == []
