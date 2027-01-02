# -*- coding: utf-8 -*-
"""LLM 监控：会话维度完整记录落盘（2026-12-27 Owner #151）。

Owner 报：「上下文监视器 → 查看完整请求 →」跳转总提示「还没有 LLM 调用记录」。
根因：监控记录只在内存环形缓冲（上限 200）+ 重启只回填最近 30 条整体快照，
旧会话的调用早已被淘汰，按会话过滤恒为空。

本用例钉住：
  1. record() 把完整记录追加到 data/sessions/<sid>/llm_monitor.jsonl（会话目录存在才写）；
  2. get_records(session_id=) 合并内存 + 落盘（去重；最新在前），环形缓冲淘汰/重启后仍可取回；
  3. 超过保留上限时压缩最近 N 条；clear() 同时清掉会话落盘记录；
  4. 无会话目录 / 非法 sid 不写孤儿文件，不影响记录主链路。
"""
from __future__ import annotations

import pytest

import agent.llm_monitor as lm
from agent import session_usage as su


@pytest.fixture
def sessions_dir(tmp_path, monkeypatch):
    d = tmp_path / "sessions"
    (d / "sess_test_1").mkdir(parents=True)
    (d / "sess_test_2").mkdir(parents=True)
    monkeypatch.setattr(su, "DEFAULT_SESSIONS_DIR", d)
    monkeypatch.setattr(lm, "PERSIST_FILE", str(tmp_path / "llm_monitor_last.json"))
    lm.reset_llm_monitor()
    yield d
    lm.reset_llm_monitor()


def _rec(sid: str = "sess_test_1", i: int = 0, **kw) -> lm.LLMInteraction:
    base = dict(
        session_id=sid, source="chat", model="m", provider="p",
        system_prompt="SYS", messages=[{"role": "user", "content": f"hi {i}"}],
        response_text=f"ok {i}", request_tokens=10, response_tokens=5,
        timestamp=1000.0 + i,
    )
    base.update(kw)
    return lm.LLMInteraction(**base)


class TestSessionRecordPersistence:
    def test_record_写入会话目录且重启后仍能按会话取回完整请求(self, sessions_dir):
        m = lm.LLMMonitor(max_records=10)
        m.record(_rec(i=1))
        p = sessions_dir / "sess_test_1" / su.MONITOR_RECORDS_FILE_NAME
        assert p.exists()
        # 新实例（模拟重启、内存为空）仍能取回完整 system prompt / messages / 响应
        m2 = lm.LLMMonitor(max_records=10)
        recs, total = m2.get_records(session_id="sess_test_1")
        assert total == 1
        assert recs[0]["system_prompt"] == "SYS"
        assert recs[0]["messages"][0]["content"] == "hi 1"
        assert recs[0]["response_text"] == "ok 1"

    def test_环形缓冲淘汰后仍能从落盘取回(self, sessions_dir):
        m = lm.LLMMonitor(max_records=1)
        m.record(_rec(i=1))
        m.record(_rec(i=2))
        # 别的会话再记一条，把 sess_test_1 从容量 1 的环形缓冲里挤掉
        m.record(_rec(sid="sess_test_2", i=3))
        recs, total = m.get_records(session_id="sess_test_1")
        assert total == 2
        assert [r["response_text"] for r in recs] == ["ok 2", "ok 1"]  # 最新在前

    def test_内存与落盘同一条去重且来源过滤生效(self, sessions_dir):
        m = lm.LLMMonitor(max_records=10)
        m.record(_rec(i=1))
        recs, total = m.get_records(session_id="sess_test_1")
        assert total == 1
        assert recs[0]["response_text"] == "ok 1"
        recs2, total2 = m.get_records(session_id="sess_test_1", source="summarize")
        assert total2 == 0 and recs2 == []

    def test_无会话目录时不写孤儿文件且不影响内存记录(self, sessions_dir):
        m = lm.LLMMonitor(max_records=10)
        m.record(_rec(sid="sess_missing", i=1))
        assert not (sessions_dir / "sess_missing").exists()
        assert m.record_count == 1

    def test_非法session_id不落盘(self, sessions_dir):
        m = lm.LLMMonitor(max_records=10)
        m.record(_rec(sid="../../escape", i=1))
        assert not (sessions_dir.parent / "escape").exists()

    def test_落盘超过上限时压缩保留最近N条(self, sessions_dir, monkeypatch):
        monkeypatch.setattr(lm, "SESSION_RECORD_KEEP", 3)
        monkeypatch.setattr(lm, "SESSION_RECORD_COMPACT_BYTES", 1)
        m = lm.LLMMonitor(max_records=10)
        for i in range(6):
            m.record(_rec(i=i))
        p = sessions_dir / "sess_test_1" / su.MONITOR_RECORDS_FILE_NAME
        lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 3
        # 用全新实例验证磁盘只保留了最近 3 条（旧实例内存里仍有 6 条，合并后会是 6）
        from pathlib import Path as _Path
        _Path(lm.PERSIST_FILE).unlink(missing_ok=True)  # 隔离整体快照回填
        recs, total = lm.LLMMonitor(max_records=10).get_records(session_id="sess_test_1")
        assert total == 3
        assert [r["response_text"] for r in recs] == ["ok 5", "ok 4", "ok 3"]

    def test_clear_同时清除会话落盘记录(self, sessions_dir):
        m = lm.LLMMonitor(max_records=10)
        m.record(_rec(i=1))
        p = sessions_dir / "sess_test_1" / su.MONITOR_RECORDS_FILE_NAME
        assert p.exists()
        m.clear()
        assert not p.exists()
        recs, total = m.get_records(session_id="sess_test_1")
        assert total == 0 and recs == []

    def test_损坏行被跳过不影响其余记录(self, sessions_dir):
        m = lm.LLMMonitor(max_records=10)
        m.record(_rec(i=1))
        p = sessions_dir / "sess_test_1" / su.MONITOR_RECORDS_FILE_NAME
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("{ 不是合法 JSON\n")
        m2 = lm.LLMMonitor(max_records=10)
        recs, total = m2.get_records(session_id="sess_test_1")
        assert total == 1
        assert recs[0]["response_text"] == "ok 1"

    def test_无会话过滤时合并最近会话落盘记录与统计(self, sessions_dir):
        # 2027-01-02：重启/换会话后「LLM 通信监控」总览不再只显示上一次会话快照
        m = lm.LLMMonitor(max_records=1)
        m.record(_rec(sid="sess_test_2", i=2))
        m.record(_rec(sid="sess_test_1", i=3))
        # 新实例模拟重启：内存为空（不恢复全局快照），只应看到落盘合并结果
        from pathlib import Path as _Path
        _Path(lm.PERSIST_FILE).unlink(missing_ok=True)
        m2 = lm.LLMMonitor(max_records=10)
        recs, total = m2.get_records()
        assert total == 2
        assert {r["session_id"] for r in recs} == {"sess_test_1", "sess_test_2"}
        stats = m2.get_stats()
        assert stats["total"] == 2
        assert stats["total_request_tokens"] == 20
