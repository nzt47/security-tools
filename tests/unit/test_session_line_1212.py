"""会话级主线（2026-12-12）：优先级 / 存储 / 派发继承。

钉住三件事：
  1. 解析优先级：显式 > 会话绑定 > 全局激活指针；复位后回全局；
  2. 会话存储：create(line=…) 与 set_session_line 同时落索引与 meta（两处都读得到）；
  3. 派发继承：fan_out 解析主线时，会话绑定优先于全局（母体与分身同一装配口径）。
"""
from __future__ import annotations

import pytest

from agent import lines as L
from agent.lines import registry as REG


def _registry_active():
    return L.get_line_registry().get_active()


class TestResolvePrecedence:
    def test_会话绑定优先于全局(self):
        baseline = _registry_active()
        token = L.set_session_line("netops")
        try:
            assert L.resolve_line_id() == "netops"
            assert L.resolve_line_id("security") == "security"   # 显式最优先
        finally:
            L.reset_session_line(token)
        assert L.resolve_line_id() == baseline

    def test_复位后回全局(self):
        global_line = _registry_active()
        token = L.set_session_line("dev")
        assert L.resolve_line_id() == "dev"
        L.reset_session_line(token)
        assert L.resolve_line_id() == global_line

    def test_空串等于不绑定(self):
        global_line = _registry_active()
        token = L.set_session_line("")
        try:
            assert L.resolve_line_id() == global_line
        finally:
            L.reset_session_line(token)


class TestSessionStorage:
    def _mgr(self, tmp_path):
        from agent.session_manager import SessionManager
        return SessionManager(str(tmp_path / "sessions"))

    def test_创建时可绑定并两处可读(self, tmp_path):
        mgr = self._mgr(tmp_path)
        s = mgr.create_session(title="t", line="netops")
        assert s["line"] == "netops"
        assert mgr.get_session_metadata(s["id"])["line"] == "netops"
        listed = [x for x in mgr.list_sessions() if x["id"] == s["id"]][0]
        assert listed["line"] == "netops"

    def test_改与清空(self, tmp_path):
        mgr = self._mgr(tmp_path)
        s = mgr.create_session(title="t")
        assert s.get("line") is None
        assert mgr.set_session_line(s["id"], "security") is True
        assert mgr.get_session_metadata(s["id"])["line"] == "security"
        assert mgr.set_session_line(s["id"], None) is True
        assert mgr.get_session_metadata(s["id"]).get("line") is None

    def test_不存在的会话返回False(self, tmp_path):
        mgr = self._mgr(tmp_path)
        assert mgr.set_session_line("sess_missing", "dev") is False


class TestDispatchInheritance:
    def test_fan_out缺省继承会话主线(self):
        from agent.tools.fan_out_tools import _resolve_line
        reg = L.get_line_registry()
        token = L.set_session_line("recon")
        try:
            assert _resolve_line("", reg) == "recon"      # 会话绑定
            assert _resolve_line("netops", reg) == "netops"  # 显式优先
        finally:
            L.reset_session_line(token)
        assert _resolve_line("", reg) == str(reg.get_active() or "")
