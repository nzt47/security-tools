# -*- coding: utf-8 -*-
"""L3 Rollover wiring（2026-12-19）：结构化交接 → 新会话 → 注入 → 旧会话标记。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.context import rollover as R  # noqa: E402
from agent.context import session_handoff as H  # noqa: E402
from agent.session_manager import SessionManager  # noqa: E402


def _seed(tmp_path):
    mgr = SessionManager(sessions_dir=str(tmp_path / "sessions"))
    sess = mgr.create_session(title="长任务：重构登录", line="engineering",
                              project_id="p1", timezone="Asia/Shanghai")
    sid = sess["id"]
    mgr.add_message(sid, "user", "重构登录模块，记住我用 Vue2，禁止改数据库 schema。"
                              "请记住接口路径 C:\\work\\login.ts 与 ERR-401。")
    mgr.add_message(sid, "assistant", "已读取 C:\\work\\login.ts，修改了 README。")
    mgr.add_message(sid, "user", "继续，下一步跑测试")
    return mgr, sid


def test_换会话_建新会话注入交接并标记旧会话(tmp_path):
    mgr, sid = _seed(tmp_path)
    root = tmp_path / "handoffs"
    r = R.rollover_session(sid, session_mgr=mgr, root=root)
    assert r["ok"] and not r["deduped"]
    to = r["to_session_id"]
    assert to and to != sid
    new = mgr.get_session(to)
    assert new["title"].startswith("续 · ") and "重构登录" in new["title"]
    rows = mgr.get_messages(to, limit=0)
    assert len(rows) == 1 and rows[0]["role"] == "user"
    assert "Rollover Handoff" in rows[0]["content"]
    assert "记住我用 Vue2" in rows[0]["content"]
    # 元数据沿用（主线/项目/时区）；旧会话保留全部历史，只加标记
    meta = mgr.get_session_metadata(to) or {}
    assert meta.get("line") == "engineering" and meta.get("project_id") == "p1"
    assert meta.get("parent_session_id") == sid
    old_meta = mgr.get_session_metadata(sid) or {}
    assert old_meta.get("rollover_to") == to and old_meta.get("rollover_handoff_version") == 1
    assert len(mgr.get_messages(sid, limit=0)) == 3
    doc = H.load_handoff(sid, root=root)
    assert doc and doc["session_id"] == sid
    assert r["seeded_chars"] > 0


def test_已换出旧会话_续接仅有种子时允许再次换会话(tmp_path):
    """2026-12-29：旧会话可以再次生成新交接（原续接会话仍只有交接种子 ⇒ 允许）。"""
    mgr, sid = _seed(tmp_path)
    root = tmp_path / "handoffs"
    r1 = R.rollover_session(sid, session_mgr=mgr, root=root)
    n_before = len(mgr.list_sessions(limit=999))
    assert R.continuation_has_input(r1["to_session_id"]) is False
    info = R.rollover_info(sid, session_mgr=mgr)
    assert info["rollover_to"] == r1["to_session_id"] and info["rollover_blocked"] is False
    r2 = R.rollover_session(sid, session_mgr=mgr, root=root)
    assert r2["deduped"] is False and r2["to_session_id"] != r1["to_session_id"]
    assert len(mgr.list_sessions(limit=999)) == n_before + 1
    assert (mgr.get_session_metadata(sid) or {}).get("rollover_to") == r2["to_session_id"]
    # 旧目标仍在（未删除）；旧会话历史不删
    assert mgr.get_session(r1["to_session_id"]) is not None
    assert len(mgr.get_messages(sid, limit=0)) == 3


def test_续接会话已有内容_旧会话锁定且拒绝再换(tmp_path):
    mgr, sid = _seed(tmp_path)
    root = tmp_path / "handoffs"
    r1 = R.rollover_session(sid, session_mgr=mgr, root=root)
    to = r1["to_session_id"]
    n_before = len(mgr.list_sessions(limit=999))
    # 续接会话里出现交接种子之外的内容（任何消息；云枢没有 source 字段）
    mgr.add_message(to, "user", "我在新会话里继续：先补测试")
    assert R.continuation_has_input(to, session_mgr=mgr) is True
    info = R.rollover_info(sid, session_mgr=mgr)
    assert info["rollover_blocked"] is True
    assert info["rollover_to"] == to and info["rollover_target_title"]
    assert "续会话" in info["rollover_block_message"] and info["rollover_target_title"] in info["rollover_block_message"]
    assert R.input_block_message(sid, session_mgr=mgr) == info["rollover_block_message"]
    with pytest.raises(R.RolloverError) as ei:
        R.rollover_session(sid, session_mgr=mgr, root=root)
    assert "续接会话已有内容" in str(ei.value)
    # force 也不能绕过锁定（规则是硬闸门）
    with pytest.raises(R.RolloverError):
        R.rollover_session(sid, session_mgr=mgr, root=root, force=True)
    assert len(mgr.list_sessions(limit=999)) == n_before
    # 无换会话标记的会话：不锁
    other = mgr.create_session(title="普通会话")
    mgr.add_message(other["id"], "user", "你好")
    assert R.rollover_info(other["id"], session_mgr=mgr)["rollover_blocked"] is False
    assert R.input_block_message(other["id"], session_mgr=mgr) == ""


def test_不存在或空会话拒绝(tmp_path):
    mgr = SessionManager(sessions_dir=str(tmp_path / "sessions"))
    with pytest.raises(R.RolloverError):
        R.rollover_session("nope", session_mgr=mgr, root=tmp_path)
    empty = mgr.create_session(title="空")
    with pytest.raises(R.RolloverError):
        R.rollover_session(empty["id"], session_mgr=mgr, root=tmp_path)
    with pytest.raises(R.RolloverError):
        R.rollover_session("", session_mgr=mgr, root=tmp_path)


def test_自动只认_window_policy_on_l3_且开关打开(tmp_path, monkeypatch):
    mgr, sid = _seed(tmp_path)
    root = tmp_path / "handoffs"
    detail = {"source": "window_policy", "mode": "on", "action": "l3_rollover",
              "session_id": sid, "usage_tokens": 50000, "reasons": ["usage>=l3"]}
    monkeypatch.setenv("CP_CONTEXT_ROLLOVER", "off")
    assert R.maybe_auto_rollover(sid, detail, session_mgr=mgr, root=root) is None
    assert not (mgr.get_session_metadata(sid) or {}).get("rollover_to")
    monkeypatch.setenv("CP_CONTEXT_ROLLOVER", "on")
    assert R.maybe_auto_rollover(sid, {**detail, "action": "l1_light"},
                               session_mgr=mgr, root=root) is None
    assert R.maybe_auto_rollover(sid, {**detail, "mode": "shadow"},
                               session_mgr=mgr, root=root) is None
    assert R.maybe_auto_rollover(sid, {**detail, "session_id": "other"},
                               session_mgr=mgr, root=root) is None
    got = R.maybe_auto_rollover(sid, detail, session_mgr=mgr, root=root)
    assert got and got["ok"] and got["deduped"] is False
    assert (mgr.get_session_metadata(sid) or {}).get("rollover_to") == got["to_session_id"]


def test_审计_action_与结构化字段(tmp_path, monkeypatch):
    import agent.audit.facade as facade

    calls = []

    class _Rec:
        def record(self, action, **kw):
            calls.append((action, kw))
            return None

    monkeypatch.setattr(facade, "audit", _Rec())
    mgr, sid = _seed(tmp_path)
    r = R.rollover_session(sid, session_mgr=mgr, root=tmp_path / "handoffs",
                           reason="l3_rollover", usage_tokens=50000,
                           trigger_reasons=["usage>=l3"])
    assert calls and calls[0][0] == "context.rollover"
    action_obj, kw = calls[0]
    payload = kw.get("payload") or {}
    assert payload.get("to_session_id") == r["to_session_id"]
    assert payload.get("usage_tokens") == 50000
    assert payload.get("handoff_version") == 1
    assert "content" not in payload

# ─── SSE 接线：rollover 事件必须先于 done，且随后能看到新会话已注入交接 ───
def test_sse_rollover_event_before_done(tmp_path, monkeypatch):
    import json as _json
    import types

    import memory.llm_service as llm_module
    import plugins.chat as chat_module
    from flask import Flask

    class _FakeLLM:
        def __init__(self, **kw):
            pass

        def chat_stream(self, messages, system_prompt="", max_tokens=1024, temperature=0.7,
                        on_tool_call=None, tools=None, on_reasoning=None):
            yield "云枢"
            yield "回答"

    class _Counter:
        def count(self, text):
            return len(text or "")

    class _Mem:
        def __init__(self):
            self.writes = []
            self.detail = {}

        def add_message(self, role, content, session_id=""):
            self.writes.append((role, content, session_id))

        def last_compression_trigger(self):
            return dict(self.detail)

        def load_summary(self, session_id=None):
            return None

    class _Yunshu:
        def __init__(self, memory):
            self._memory = memory

        def _set_turn_state(self, *a, **k):
            return None

    monkeypatch.setattr(llm_module, "LLMService", _FakeLLM, raising=True)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_API_KEY", "sk-" + "x" * 40)
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    monkeypatch.setenv("CP_CONTEXT_ROLLOVER", "on")
    try:
        from agent.context import session_title as _session_title
        monkeypatch.setattr(_session_title, "maybe_schedule", lambda *a, **k: None)
    except Exception:
        pass

    mgr, sid = _seed(tmp_path)
    mem = _Mem()
    mem.detail = {"source": "window_policy", "mode": "on", "action": "l3_rollover",
                  "session_id": sid, "usage_tokens": 50000, "reasons": ["usage>=l3"]}
    fake = types.ModuleType("app_server")
    fake._Yunshu = _Yunshu(mem)
    fake._session_mgr = mgr
    fake._get_current_session_id = lambda: sid
    fake._get_token_counter = lambda: _Counter()
    fake._cfg = types.SimpleNamespace(get=lambda s, k, default=None: default)
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    fake.require_token = lambda f: f
    fake.log_request = lambda *a, **k: (lambda f: f)
    monkeypatch.setitem(sys.modules, "app_server", fake)

    app = Flask("rollover_sse")
    app.config.update(TESTING=True)
    app.register_blueprint(chat_module.bp)
    client = app.test_client()
    resp = client.post("/api/chat/stream", json={"message": "继续做", "session_id": sid})
    assert resp.status_code == 200
    body = b"".join(resp.response).decode("utf-8", errors="replace")
    events = []
    for block in body.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(_json.loads(line[5:].strip()))
                except ValueError:
                    pass
    types_seen = [e.get("type") for e in events]
    assert "rollover" in types_seen, types_seen[-10:]
    ri = types_seen.index("rollover")
    assert types_seen.index("done") > ri, "rollover 必须先于 done"
    ro = events[ri].get("rollover") or {}
    to = ro.get("to_session_id")
    assert to and to != sid and mgr.get_session(to)
    rows = mgr.get_messages(to, limit=0)
    assert rows and "Rollover Handoff" in rows[0]["content"]
    assert (mgr.get_session_metadata(sid) or {}).get("rollover_to") == to
    # 旧会话照常有本轮落盘：user + assistant（完成）
    tail = mgr.get_messages(sid, limit=0)[-2:]
    assert [r["role"] for r in tail] == ["user", "assistant"]
    assert len(mem.writes) == 2

def test_自动工作模式换会话继承模式与待办(tmp_path, monkeypatch):
    from agent.context import work_mode as WM
    from agent.tools import plan_tools as PT

    WM.set_root(str(tmp_path / "work_mode"))
    old_ov = PT._TODOS_PATH_OVERRIDE
    PT._TODOS_PATH_OVERRIDE = str(tmp_path / "todos.json")
    PT._reset_state()
    try:
        monkeypatch.setenv("CP_CONTEXT_ROLLOVER", "off")
        mgr, sid = _seed(tmp_path)
        root = tmp_path / "handoffs"
        WM.set_mode(sid, "auto")
        PT.write_todos([{"content": "剩余任务", "status": "pending"}], session_key=sid)
        detail = {"source": "window_policy", "mode": "on", "action": "l3_rollover",
                  "session_id": sid, "usage_tokens": 50000, "reasons": ["usage>=l3"]}
        got = R.maybe_auto_rollover(sid, detail, session_mgr=mgr, root=root)
        assert got and got["ok"]
        to = got["to_session_id"]
        # 自动模式与 todo 清单继承到新会话，自动流程不中断
        assert WM.is_auto(to) is True
        assert [t["content"] for t in PT.load_todos(session_key=to)] == ["剩余任务"]
    finally:
        PT._reset_state()
        PT._TODOS_PATH_OVERRIDE = old_ov
        WM.set_root(None)


def test_workbench_turn_stream_旧会话锁定_只回error和done(monkeypatch):
    """2026-12-29：旧会话锁定后（续接会话已有内容），生成器入口直接拒绝，不进入 LLM/落盘。"""
    import json as _json
    import types
    import plugins.chat as chat_module
    from agent.context import rollover as R

    fake = types.ModuleType("app_server")
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "app_server", fake)
    monkeypatch.setattr(R, "input_block_message",
                        lambda sid, **kw: "本会话已换到续会话「续 X」，且续会话已有新内容；当前会话已锁定，请到续会话继续。")
    chunks = list(chat_module.workbench_turn_stream("继续做", session_id="s-old"))
    events = []
    for chunk in chunks:
        for line in chunk.splitlines():
            if line.startswith("data:"):
                events.append(_json.loads(line[5:].strip()))
    assert [e.get("type") for e in events] == ["error", "done"]
    assert "续会话" in events[0]["message"]
