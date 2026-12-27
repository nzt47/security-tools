"""工作模式（自动）SSE 驱动测试（2026-12-27 #149）。

钉住：
  · auto 模式下，一轮收尾发 work_mode 事件（先于 done）：待办未完成 ⇒ auto_continue+next_prompt；
  · 全部完成 ⇒ tasks_completed 不续跑；没有待办计划 ⇒ no_plan 不续跑；
  · 手动（默认）⇒ 不产生 work_mode 事件；
  · 目标 driver 已接管续跑时，自动模式不重复续跑；
  · auto 模式系统提示注入「[工作模式：自动]」；
  · 工作台路径 todo_write 会话键绑定为 session_id（不再落到 default 共享槽位）。
"""
from __future__ import annotations

import json
import sys
import types

import pytest

import memory.llm_service as llm_module
import plugins.chat as chat_module  # noqa: F401
from agent.context import goal as G
from agent.context import plan_mode as PM
from agent.context import work_mode as W
from agent.tools import plan_tools as PT


class FakeLLM:
    instances: list = []
    system_prompts: list = []

    def __init__(self, **kwargs):
        FakeLLM.instances.append(self)

    def chat_stream(self, messages, system_prompt="", max_tokens=1024, temperature=0.7,
                    on_tool_call=None, tools=None, on_reasoning=None):
        FakeLLM.system_prompts.append(system_prompt)
        yield "自动"
        yield "推进"


class _Counter:
    def count(self, text):
        return len(text or "")


class _SessionMgr:
    def __init__(self):
        self.by_session = {}

    def get_session(self, sid):
        return self.by_session.get(sid)

    def create_session(self, session_id=None, title=""):
        self.by_session[session_id] = {"id": session_id, "messages": []}
        return {"id": session_id}

    def get_messages(self, sid, limit=50):
        return list(self.by_session.get(sid, {}).get("messages", []))

    def add_message(self, sid, role, content, **kw):
        entry = {"role": role, "content": content}
        entry.update(kw)
        self.by_session.setdefault(sid, {"id": sid}).setdefault("messages", []).append(entry)
        return entry

    def set_current(self, sid):
        return True


class _Yunshu:
    def __init__(self):
        self._memory = types.SimpleNamespace(add_message=lambda *a, **k: "ts")

    def chat(self, question, *, session_id=None, session_mgr=None):
        return "完整链路回答"

    def last_response_metadata(self, session_id=None):
        return {}

    def _set_turn_state(self, session_id=None, **kw):
        pass


@pytest.fixture(autouse=True)
def _roots(tmp_path):
    W.set_root(str(tmp_path / "work_mode"))
    PM.set_root(str(tmp_path / "plan_mode"))
    G.set_root(str(tmp_path / "goals"))
    old_override = PT._TODOS_PATH_OVERRIDE
    PT._TODOS_PATH_OVERRIDE = str(tmp_path / "todos.json")
    PT._reset_state()
    yield
    PT._reset_state()
    PT._TODOS_PATH_OVERRIDE = old_override
    W.set_root(None)
    PM.set_root(None)
    G.set_root(None)


@pytest.fixture()
def client(monkeypatch):
    from flask import Flask
    from plugins.chat import bp

    FakeLLM.instances = []
    FakeLLM.system_prompts = []
    monkeypatch.setattr(llm_module, "LLMService", lambda **kw: FakeLLM(**kw), raising=True)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_API_KEY", "sk-" + "x" * 40)
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    fake = types.ModuleType("app_server")
    fake._Yunshu = _Yunshu()
    fake._session_mgr = _SessionMgr()
    fake._get_current_session_id = lambda: "s1"
    fake._get_token_counter = lambda: _Counter()
    fake._cfg = types.SimpleNamespace(get=lambda s, k, default=None: default)
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "app_server", fake)
    app = Flask("work_mode_driver")
    app.config.update(TESTING=True)
    app.register_blueprint(bp)
    return app.test_client()


def _events(resp):
    body = b"".join(resp.response).decode("utf-8", "replace")
    out = []
    for line in body.splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload:
                out.append(json.loads(payload))
    return out


def _turn(client, message="继续做"):
    return _events(client.post("/api/chat/stream",
                               json={"message": message, "session_id": "s1"}))


class TestWorkModeDriver:
    def test_未开启自动不产生_work_mode_事件(self, client):
        events = _turn(client)
        assert "work_mode" not in [e["type"] for e in events]

    def test_自动模式未完成待办_续跑事件先于_done(self, client):
        W.set_mode("s1", "auto")
        PT.write_todos([{"content": "a", "status": "in_progress"},
                        {"content": "b", "status": "pending"}], session_key="s1")
        events = _turn(client)
        kinds = [e["type"] for e in events]
        assert "work_mode" in kinds and "done" in kinds
        assert kinds.index("work_mode") < kinds.index("done")
        payload = [e for e in events if e["type"] == "work_mode"][-1]["work_mode"]
        assert payload["auto_continue"] is True
        assert payload["round"] == 1 and payload["todo_total"] == 2 and payload["todo_remaining"] == 2
        assert "自动模式" in payload["next_prompt"]

    def test_全部完成不续跑_记_tasks_completed(self, client):
        W.set_mode("s1", "auto")
        PT.write_todos([{"content": "a", "status": "completed"}], session_key="s1")
        events = _turn(client)
        payload = [e for e in events if e["type"] == "work_mode"][-1]["work_mode"]
        assert payload["auto_continue"] is False
        assert payload["stop_reason"] == "tasks_completed"

    def test_没有待办计划不续跑_no_plan(self, client):
        W.set_mode("s1", "auto")
        events = _turn(client)
        payload = [e for e in events if e["type"] == "work_mode"][-1]["work_mode"]
        assert payload["auto_continue"] is False and payload["stop_reason"] == "no_plan"

    def test_目标驱动接管时不重复续跑(self, client):
        W.set_mode("s1", "auto")
        PT.write_todos([{"content": "a", "status": "pending"}], session_key="s1")
        G.create("s1", "目标")
        events = _turn(client)
        goal_payload = [e for e in events if e["type"] == "goal"][-1]["goal"]
        wm_payload = [e for e in events if e["type"] == "work_mode"][-1]["work_mode"]
        assert goal_payload["auto_continue"] is True
        assert wm_payload["auto_continue"] is False
        assert wm_payload["round"] == 1

    def test_自动模式注入系统提示词(self, client):
        W.set_mode("s1", "auto")
        _turn(client)
        assert any("[工作模式：自动]" in sp for sp in FakeLLM.system_prompts)

    def test_手动模式不注入自动提示词(self, client):
        _turn(client)
        assert all("[工作模式：自动]" not in sp for sp in FakeLLM.system_prompts)


class TestTodoSessionBinding:
    def test_绑定会话键后写入按会话隔离(self):
        tok = PT.bind_session("sess-a")
        try:
            PT.write_todos([{"content": "A 任务", "status": "pending"}])
        finally:
            PT.reset_session(tok)
        tok2 = PT.bind_session("sess-b")
        try:
            PT.write_todos([{"content": "B 任务", "status": "pending"}])
        finally:
            PT.reset_session(tok2)
        assert [t["content"] for t in PT.load_todos(session_key="sess-a")] == ["A 任务"]
        assert [t["content"] for t in PT.load_todos(session_key="sess-b")] == ["B 任务"]

    def test_工作台回合内_todo_write_绑定到当前会话(self, client, monkeypatch):
        seen = []
        orig = PT.bind_session

        def spy(session_key):
            seen.append(session_key)
            return orig(session_key)

        monkeypatch.setattr(PT, "bind_session", spy)
        _turn(client)
        assert "s1" in seen
