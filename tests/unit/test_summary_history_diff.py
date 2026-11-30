# -*- coding: utf-8 -*-
"""摘要历史「完整版」：版本对比（diff）+ 恢复到某一版（回滚）的契约。

钉三件事：
  · 对比是**纯本地计算**（不调 LLM）：行级 kind/行号/增删计数都要对，超长要标 truncated；
  · 没留存的版本一律如实说"未留存"，不拿当前摘要冒充历史；
  · 恢复走**摘要唯一写点** Storage.save_summary ⇒ 历史里多一条 source=restore（带 restored_from），
    并且只换摘要、不动消息；非法/不存在的版本给可判定的错误码。
"""
from __future__ import annotations

import pytest

from agent.context import summary_history as hist
from memory.memory_manager import MemoryManager
from memory.storage import Storage


TOKEN = "0123456789abcdef"


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.delenv("CP_SESSION_SUMMARY_SCOPED", raising=False)
    mgr = MemoryManager(config={
        "data_dir": str(tmp_path / "memory_data"),
        "token_limit": 1000,
        "compress_threshold": 0.8,
        "llm": {"provider": "openai", "api_key": "sk-test-key-valid-12345", "model": "gpt-4"},
        "async_compress": {"enabled": False},
    })
    return mgr


class TestDiffTexts:
    def test_相同文本没有差异行(self):
        result = hist.diff_texts("第一行\n第二行", "第一行\n第二行")
        assert result["added"] == 0 and result["removed"] == 0
        assert result["lines"] == [], "两版相同不该回满屏 ctx（界面据此显示两版相同）"
        assert result["truncated"] is False

    def test_增删按行计数并给行号(self):
        left = "a\nb\nc"
        right = "a\nX\nc\nd"
        result = hist.diff_texts(left, right)
        assert result["removed"] == 1 and result["added"] == 2
        dels = [row for row in result["lines"] if row["kind"] == "del"]
        adds = [row for row in result["lines"] if row["kind"] == "add"]
        assert dels[0]["text"] == "b" and dels[0]["a"] == 2
        assert adds[0]["text"] == "X" and adds[0]["b"] == 2
        assert [row["text"] for row in adds] == ["X", "d"]

    def test_相同段被省略成_gap(self):
        left = "\n".join(["行%d" % i for i in range(40)])
        right = left.replace("行20", "行20改")
        result = hist.diff_texts(left, right)
        kinds = [row["kind"] for row in result["lines"]]
        assert "gap" in kinds, "中间的 30+ 行相同内容不该全塞进响应"
        assert any(row["kind"] == "add" or row["kind"] == "del" for row in result["lines"])

    def test_超长标_trucated(self):
        left = "\n".join("旧%d" % i for i in range(50))
        right = "\n".join("新%d" % i for i in range(50))
        result = hist.diff_texts(left, right, max_lines=20)
        assert result["truncated"] is True
        assert len(result["lines"]) == 20

    def test_空文本也能比(self):
        result = hist.diff_texts("", "只有一行")
        assert result["added"] == 1 and result["removed"] == 0


class TestDiffVersions:
    def test_两个留存版本可比且带元信息(self, data_dir):
        hist.record(data_dir, TOKEN, 1, "旧摘要\n第二行")
        hist.record(data_dir, TOKEN, 2, "新摘要\n第二行")
        result = hist.diff_versions(data_dir, TOKEN, 1, 2)
        assert result["available"] is True
        assert result["from"]["version"] == 1 and result["to"]["version"] == 2
        assert result["added"] == 1 and result["removed"] == 1

    def test_没留存的版本如实说不可比(self, data_dir):
        hist.record(data_dir, TOKEN, 1, "只有一版")
        result = hist.diff_versions(data_dir, TOKEN, 1, 9)
        assert result["available"] is False
        assert result["missing"] == [{"side": "to", "version": 9}]


class TestRestore:
    def _seed(self, manager):
        storage = manager._storage
        storage.save_summary("第一版摘要", 1, meta={"source": "compression"})
        storage.save_summary("第二版摘要", 2, meta={"source": "compression"})
        return storage

    def test_恢复成新的一版且历史可追溯(self, manager):
        storage = self._seed(manager)
        assert storage.load_summary()[0] == "第二版摘要"
        result = manager.restore_summary_version(None, 1)
        assert result["ok"] is True
        assert result["restored_from"] == 1 and result["version"] == 3
        assert storage.load_summary()[0] == "第一版摘要", "恢复后当前摘要必须是那一版"
        rows = manager.summary_versions(None, limit=hist.MAX_VERSIONS)
        newest = rows[0]
        assert newest["version"] == 3
        assert newest["source"] == "restore"
        # 历史里能追到"从哪一版恢复的"
        detail = manager.summary_version_text(None, 3)
        assert detail["text"] == "第一版摘要"
        import json
        from pathlib import Path
        idx = Path(manager._storage.data_dir) / hist.DIR_NAME / "global" / "index.json"
        meta = json.loads(idx.read_text(encoding="utf-8"))
        entry = [row for row in meta["versions"] if int(row["version"]) == 3][0]
        assert entry["source"] == "restore" and int(entry["restored_from"]) == 1

    def test_恢复不动消息(self, manager):
        self._seed(manager)
        manager._storage.save_message({"role": "user", "content": "别删我", "timestamp": "2026-11-30T00:00:00+00:00"})
        before = len(manager._storage.load_recent_messages(limit=100))
        manager.restore_summary_version(None, 1)
        assert len(manager._storage.load_recent_messages(limit=100)) == before

    def test_没留存的版本回错误码(self, manager):
        self._seed(manager)
        assert manager.restore_summary_version(None, 9)["code"] == "version_not_found"

    def test_非法版本号回错误码(self, manager):
        assert manager.restore_summary_version(None, 0)["code"] == "bad_version"
        assert manager.restore_summary_version(None, "abc")["code"] == "bad_version"
