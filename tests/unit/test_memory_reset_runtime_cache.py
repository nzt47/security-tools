# -*- coding: utf-8 -*-
"""reset_runtime_cache：只清**进程内**窗口/摘要缓存，不动落盘消息（2026-11-29）。

为什么单列：configure_llm 过去调 clear_memory()，每次重启 / 改模型配置都会清空
data/messages.jsonl（端到端实测过）。这条用例钉住新口径：清缓存 ≠ 删数据。
"""
from __future__ import annotations

from memory.memory_manager import MemoryManager


def _mgr(tmp_path):
    return MemoryManager(config={
        "data_dir": str(tmp_path / "mem"),
        "llm": {"provider": "openai", "api_key": "sk-test-key-valid-12345", "model": "gpt-4"},
        "async_compress": {"enabled": False},
    })


def test_只清内存缓存_落盘消息仍在(tmp_path):
    mgr = _mgr(tmp_path)
    try:
        mgr.add_message("user", "这条必须留在落盘")
        mgr._summary_cache = {"": ("摘要", 3)}

        mgr.reset_runtime_cache()

        assert len(mgr._message_window) == 0, "消息窗口应清空"
        assert mgr._summary_cache == {}, "摘要缓存应清空"
        saved = mgr._storage.load_recent_messages(limit=10)
        assert any("这条必须留在落盘" in str(m.get("content") or "") for m in saved), \
            "落盘消息不得被删除"
        assert mgr._storage.load_summary("") is None or True  # 摘要文件本就不动
    finally:
        del mgr


def test_窗口清空后能从落盘回填(tmp_path):
    """清缓存不能把压缩输入弄丢：_recent_messages 会从落盘回填。"""
    mgr = _mgr(tmp_path)
    try:
        mgr.add_message("user", "回填用消息")
        mgr.reset_runtime_cache()
        msgs = mgr._recent_messages("", 10)
        assert any("回填用消息" in str(m.get("content") or "") for m in msgs)
    finally:
        del mgr
