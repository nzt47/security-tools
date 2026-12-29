"""2026-12-29 工作台流式对话自动转向量：开关默认只开 retrieval/full_stream，full 不重复。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from plugins import chat


class _FakeMemory:
    def __init__(self):
        self.messages = []

    def add_message(self, role, content, session_id=""):
        self.messages.append((role, content, session_id))
        return "msg_x"

    def note_turn_signals(self, session_id, steps=None):
        self.signals = (session_id, steps)


class _FakeVector:
    def __init__(self, boom=False):
        self.items = []
        self.boom = boom

    def add(self, content, metadata=None):
        if self.boom:
            raise RuntimeError("VECTOR-BOOM")
        self.items.append((content, metadata or {}))
        return "mem_test"


def _fake_yunshu(vector=None, memory=None):
    return SimpleNamespace(
        _memory=memory if memory is not None else _FakeMemory(),
        _vector_memory=vector,
        _set_turn_state=None,
    )


def _wire(monkeypatch, yunshu):
    monkeypatch.setattr(chat, "_app_server_or_none",
                        lambda: SimpleNamespace(_Yunshu=yunshu))


class TestSwitch:
    def test_默认只开_retrieval_与_full_stream(self, monkeypatch):
        monkeypatch.delenv("CP_CHAT_VECTOR_AUTO", raising=False)
        assert chat._chat_vector_auto_enabled("retrieval") is True
        assert chat._chat_vector_auto_enabled("full_stream") is True
        assert chat._chat_vector_auto_enabled("plain") is False
        assert chat._chat_vector_auto_enabled("full") is False
        assert chat._chat_vector_auto_enabled("auto") is False

    def test_关掉与全开与逗号列表(self, monkeypatch):
        for value in ("0", "off", "false", "none", "disabled"):
            monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", value)
            assert not chat._chat_vector_auto_enabled("retrieval")
            assert not chat._chat_vector_auto_enabled("full_stream")
        for value in ("1", "all", "on", "true"):
            monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", value)
            assert chat._chat_vector_auto_enabled("plain")
            assert chat._chat_vector_auto_enabled("retrieval")
            assert chat._chat_vector_auto_enabled("full_stream")
            assert not chat._chat_vector_auto_enabled("full")
        monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", "plain, retrieval")
        assert chat._chat_vector_auto_enabled("plain")
        assert chat._chat_vector_auto_enabled("retrieval")
        assert not chat._chat_vector_auto_enabled("full_stream")

    def test_空值或非法值回落默认(self, monkeypatch):
        monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", "")
        assert chat._chat_vector_auto_enabled("retrieval")
        assert not chat._chat_vector_auto_enabled("plain")
        monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", "bogus")
        assert chat._chat_vector_auto_enabled("retrieval")
        assert chat._chat_vector_auto_enabled("full_stream")
        assert not chat._chat_vector_auto_enabled("plain")


class TestVectorWrite:
    def test_retrieval_成功轮写向量且正文只取真实产出(self, monkeypatch):
        monkeypatch.delenv("CP_CHAT_VECTOR_AUTO", raising=False)
        vec = _FakeVector(); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        chat._persist_turn_side_effects(
            "sess_1", "问题", "完整回答（含兜底拼接）", [],
            mode="retrieval", memory_answer="真实回答")
        assert len(vec.items) == 1
        content, meta = vec.items[0]
        assert content == "用户: 问题\n云枢: 真实回答"
        assert meta["type"] == "conversation"
        assert meta["session_id"] == "sess_1"
        assert meta["mode"] == "retrieval"
        assert meta["origin"] == "workbench_stream"
        assert "topic" in meta
        assert [(r, c) for r, c, _ in mem.messages] == [("user", "问题"), ("assistant", "真实回答")]

    def test_plain_默认只写对话缓冲不写向量(self, monkeypatch):
        monkeypatch.delenv("CP_CHAT_VECTOR_AUTO", raising=False)
        vec = _FakeVector(); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        chat._persist_turn_side_effects("sess_1", "问题", "回答", [], mode="plain")
        assert vec.items == []
        assert len(mem.messages) == 2

    def test_full_不重复写向量(self, monkeypatch):
        monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", "all")
        vec = _FakeVector(); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        # 与调用方一致：full 模式 write_memory=False（编排器已写）
        chat._persist_turn_side_effects("sess_1", "问题", "回答", [],
                                        mode="full", write_memory=False)
        assert vec.items == [] and mem.messages == []
        # 即便误传 write_memory=True，full 也不在此处写向量（防同轮写两遍）
        chat._persist_turn_side_effects("sess_1", "问题", "回答", [], mode="full")
        assert vec.items == []

    def test_兜底文案不写向量(self, monkeypatch):
        monkeypatch.delenv("CP_CHAT_VECTOR_AUTO", raising=False)
        vec = _FakeVector(); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        chat._persist_turn_side_effects("sess_1", "问题", "LLM 调用失败", [],
                                        mode="full_stream", memory_answer="")
        assert vec.items == [] and mem.messages == []

    def test_向量写入失败不影响对话与缓冲(self, monkeypatch):
        monkeypatch.delenv("CP_CHAT_VECTOR_AUTO", raising=False)
        vec = _FakeVector(boom=True); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        chat._persist_turn_side_effects("sess_1", "问题", "回答", [], mode="full_stream")
        assert len(mem.messages) == 2

    def test_开关关掉后不写向量(self, monkeypatch):
        monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", "0")
        vec = _FakeVector(); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        chat._persist_turn_side_effects("sess_1", "问题", "回答", [], mode="retrieval")
        assert vec.items == []
        assert len(mem.messages) == 2

    def test_all_时_plain_也写向量(self, monkeypatch):
        monkeypatch.setenv("CP_CHAT_VECTOR_AUTO", "all")
        vec = _FakeVector(); mem = _FakeMemory()
        _wire(monkeypatch, _fake_yunshu(vector=vec, memory=mem))
        chat._persist_turn_side_effects("sess_1", "问题", "回答", [], mode="plain")
        assert len(vec.items) == 1 and vec.items[0][1]["mode"] == "plain"
