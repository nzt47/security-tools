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

class TestEntryBinding:
    """入口挂载：读会话元数据 → 挂上下文（2026-12-13 补工作台四档）。

    【为什么单列一组】原实现只有编排器入口挂这层，工作台流式四档
    （plain / retrieval / full_stream / auto）没挂 ⇒ 会话线选了不生效，而且**不报错**。
    这一组钉住"入口函数本身"的口径，真机再由探针验一次（日志里的主线 id）。
    """

    def _mgr(self, tmp_path):
        from agent.session_manager import SessionManager
        return SessionManager(str(tmp_path / "sessions"))

    def test_按会话元数据绑定并复位(self, tmp_path):
        mgr = self._mgr(tmp_path)
        s = mgr.create_session(title="t", line="recon")
        baseline = L.resolve_line_id()
        token = L.bind_session_line(s["id"], mgr)
        try:
            assert L.resolve_line_id() == "recon"
            assert L.resolve_line_id("netops") == "netops"   # 显式仍最优先
        finally:
            L.reset_session_line(token)
        assert L.resolve_line_id() == baseline

    def test_会话没绑线时跟随全局(self, tmp_path):
        mgr = self._mgr(tmp_path)
        s = mgr.create_session(title="t")
        baseline = L.resolve_line_id()
        token = L.bind_session_line(s["id"], mgr)
        try:
            assert L.resolve_line_id() == baseline
        finally:
            L.reset_session_line(token)

    def test_元数据读不到时跟随全局且不抛(self):
        class _Broken:
            def get_session_metadata(self, sid):
                raise RuntimeError("db is down")
        baseline = L.resolve_line_id()
        token = L.bind_session_line("sess_x", _Broken())
        try:
            assert L.resolve_line_id() == baseline
        finally:
            L.reset_session_line(token)

    def test_空会话id不绑定(self):
        assert L.bind_session_line("", None) is None
        assert L.bind_session_line(None, None) is None

    def test_工作台流式入口挂了绑定与复位(self):
        """源级守卫：入口漏挂 = 四档全落回全局线（真机只表现为"选了没生效"）。"""
        import inspect
        from plugins import chat as C
        # 【B0 2026-12-23】会话回合入口抽成模块级 workbench_turn_stream，路由只是 yield from；
        # 守卫跟着移到真正挂/复位上下文的地方（api_chat_stream 仍须委托给它，防又长出第二条链）。
        src = inspect.getsource(C.workbench_turn_stream)
        assert "bind_session_line" in src, "工作台入口必须在开流前挂会话主线"
        assert "reset_session_line" in src, "工作台入口必须在 finally 复位（否则串线）"
        assert "workbench_turn_stream(" in inspect.getsource(C.api_chat_stream), \
            "api_chat_stream 必须委托 workbench_turn_stream（不要两条会话链路）"


class TestWorkbenchPromptNote:
    """工作台档也要注入本线 prompt_note（口径 §33：主线决定 prompt 片段）。"""

    def _use_temp_lines(self, tmp_path, monkeypatch):
        import yaml
        d = tmp_path / "lines"
        d.mkdir()
        (d / "probe_line.yaml").write_text(yaml.safe_dump({
            "id": "probe_line",
            "name": "测试线",
            "enabled": True,
            "max_tools": 3,
            "prompt_note": "本线测试片段：先给结论再给依据。",
        }, allow_unicode=True), encoding="utf-8")
        (d / "_active.json").write_text('{"active": "probe_line"}', encoding="utf-8")
        monkeypatch.setenv("YUNSHU_AGENT_LINES_DIR", str(d))

    def test_有prompt_note时追加在模板之后(self, tmp_path, monkeypatch):
        self._use_temp_lines(tmp_path, monkeypatch)
        from plugins.chat import _append_line_note
        out = _append_line_note("本体身份段")
        assert out.startswith("本体身份段")
        assert "本线测试片段：先给结论再给依据。" in out

    def test_没装线时逐字不变(self, tmp_path, monkeypatch):
        d = tmp_path / "empty"
        d.mkdir()
        monkeypatch.setenv("YUNSHU_AGENT_LINES_DIR", str(d))
        from plugins.chat import _append_line_note
        assert _append_line_note("本体身份段") == "本体身份段"

