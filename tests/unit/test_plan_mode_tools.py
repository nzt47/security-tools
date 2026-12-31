"""计划模式模型工具（2027-01-01 P2）：enter_plan_mode / exit_plan_mode 合同测试。"""
from __future__ import annotations

import pytest

from agent import tools as T
from agent.context import plan_mode, session_bind, work_mode
from agent.tools import plan_mode_tools


@pytest.fixture
def isolated_plan(tmp_path):
    old_root = plan_mode.get_root()
    plan_mode.set_root(str(tmp_path / 'plan_mode'))
    yield
    plan_mode.set_root(old_root)


def test_enter_and_exit_plan_mode(isolated_plan, monkeypatch):
    plan_mode_tools.register_all()
    calls = []
    monkeypatch.setattr(work_mode, 'is_auto', lambda sid: False)
    monkeypatch.setattr(work_mode, 'set_mode', lambda *a, **k: calls.append((a, k)))
    token = session_bind.bind('sess-plan-1')
    try:
        r = T.get_handler('enter_plan_mode')()
        assert r['ok'] is True and r['plan_mode'] is True
        assert r['status'] == 'planning' and r['session_id'] == 'sess-plan-1'
        assert calls == []
        r2 = T.get_handler('exit_plan_mode')()
        assert r2['ok'] is True and r2['plan_mode'] is False
    finally:
        session_bind.reset(token)


def test_enter_plan_mode_disables_auto_mode(isolated_plan, monkeypatch):
    plan_mode_tools.register_all()
    calls = []
    monkeypatch.setattr(work_mode, 'is_auto', lambda sid: True)
    monkeypatch.setattr(work_mode, 'set_mode', lambda sid, mode, reason='': calls.append((sid, mode, reason)))
    token = session_bind.bind('sess-plan-2')
    try:
        r = T.get_handler('enter_plan_mode')()
        assert r['ok'] is True and '自动工作模式' in r.get('note', '')
        assert calls == [('sess-plan-2', 'manual', 'plan_mode')]
    finally:
        session_bind.reset(token)


def test_plan_mode_tools_fail_closed_without_session(monkeypatch):
    plan_mode_tools.register_all()
    monkeypatch.setattr(plan_mode_tools, '_session_id', lambda: '')
    r = T.get_handler('enter_plan_mode')()
    assert r['ok'] is False and r['code'] == 'no_session'
    r2 = T.get_handler('exit_plan_mode')()
    assert r2['ok'] is False and r2['code'] == 'no_session'


def test_plan_mode_tools_registered_and_visible_in_tool_list(isolated_plan):
    plan_mode_tools.register_all()
    names = {t['name'] for t in T.list_tools()}
    assert {'enter_plan_mode', 'exit_plan_mode'} <= names
    assert T.get_tool_schema('enter_plan_mode')['type'] == 'object'
