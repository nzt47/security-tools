# -*- coding: utf-8 -*-
"""压缩 / 换会话多信号接线（Owner QuickNote #145，2026-12-26）

覆盖：纯函数提取（工具失败/检索命中）→ MemoryManager 累积 → window_policy.decide 判定
（轮次≥30 / 工具调用≥60 → L1；污染度 / 任务边界 → L3；检索/同错 → defer；摘要超长 → 换会话）。
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock

from agent.context import turn_signals as ts
from agent.context import window_policy as wp
from memory import token_meter
from memory.memory_manager import MemoryManager


def _mgr(tmp_path):
    return MemoryManager(config={
        'data_dir': str(tmp_path / 'mem'),
        'llm': {'provider': 'openai', 'api_key': 'sk-test-key-valid-12345', 'model': 'gpt-4'},
        'async_compress': {'enabled': False},
    })


def _tool_step(tool, ok=True, detail_obj=None, failed_text=""):
    if detail_obj is None:
        detail_obj = {'ok': bool(ok)}
    if failed_text:
        detail = '结果: ' + failed_text
    else:
        detail = '结果: ' + json.dumps(detail_obj, ensure_ascii=False)
    return {'id': 'tool-real-' + tool, 'title': '工具调用：' + tool,
            'status': 'done', 'detail': detail}


def test_工具步骤信号提取_失败与检索命中():
    steps = [
        {'id': 'retrieval', 'title': '记忆/知识检索', 'status': 'done',
         'detail': '命中并注入 1011 token 的检索片段'},
        _tool_step('read_file', ok=True),
        _tool_step('grep', detail_obj={'ok': False, 'error_code': 'E_NOT_FOUND'}),
        {'id': 'tool-real-shell_execute', 'title': 'x', 'status': 'done',
         'detail': '结果: {"ok": false, "blocked": true, "error_code": "APPROVAL_REQUIRED"}'},
        {'id': 'reasoning', 'title': '思考', 'status': 'done', 'detail': 'x'},
    ]
    out = ts.summarize_turn(steps)
    assert out['tool_calls'] == 3
    assert out['retrieval'] is True
    assert [f['tool'] for f in out['failures']] == ['grep', 'shell_execute']
    assert out['failures'][0]['error_code'] == 'E_NOT_FOUND'
    assert out['failures'][1]['error_code'] == 'APPROVAL_REQUIRED'
    assert ts.summarize_turn([{'id': 'retrieval', 'detail': '未命中'}])['retrieval'] is False


def test_轮次30触发l1压缩(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-turns-145'
    token_meter.reset(sid)
    try:
        for _ in range(29):
            mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is False
        mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is True
        d = mgr.last_compression_trigger()
        assert d.get('source') == 'window_policy' and d.get('action') == 'l1_light'
        assert any(str(r).startswith('turns>=') for r in (d.get('reasons') or []))
    finally:
        token_meter.reset(sid)


def test_工具调用60触发l1压缩(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-toolcalls-145'
    token_meter.reset(sid)
    try:
        steps = [_tool_step('read_file') for _ in range(60)]
        mgr.note_turn_signals(sid, steps=steps)
        mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is True
        d = mgr.last_compression_trigger()
        assert d.get('action') == 'l1_light'
        assert any('tool_calls>=' in str(r) for r in (d.get('reasons') or []))
    finally:
        token_meter.reset(sid)


def test_连续失败污染在窗口占比达标时才换会话不压缩(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-pollution-145'
    token_meter.reset(sid)
    try:
        # 2027-01-02 成本口径：污染也要窗口占用 ≥ pollution_min_ratio（默认 30%）才换会话
        token_meter.record(sid, prompt_tokens=40000, window_tokens=65536, source='probe')
        steps = [_tool_step('shell_execute', detail_obj={'ok': False, 'error_code': 'E_BOOM'})
                 for _ in range(3)]
        mgr.note_turn_signals(sid, steps=steps)
        mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is False
        d = mgr.last_compression_trigger()
        assert d.get('action') == 'l3_rollover'
        assert 'pollution' in (d.get('reasons') or [])
    finally:
        token_meter.reset(sid)


def test_低占用污染不触发换会话(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-pollution-low-145'
    token_meter.reset(sid)
    try:
        steps = [_tool_step('shell_execute', detail_obj={'ok': False, 'error_code': 'E_BOOM'})
                 for _ in range(3)]
        mgr.note_turn_signals(sid, steps=steps)
        mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is False
        d = mgr.last_compression_trigger()
        assert d.get('action') != 'l3_rollover'
        assert 'pollution_below_min_ratio' in (d.get('reasons') or [])
    finally:
        token_meter.reset(sid)


def test_检索命中推迟压缩最多两轮(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-retrieval-145'
    token_meter.reset(sid)
    try:
        token_meter.record(sid, prompt_tokens=40000, window_tokens=65536, source='probe')
        mgr.note_turn_signals(sid, steps=[{'id': 'retrieval', 'status': 'done',
                                         'detail': '命中并注入 1011 token 的检索片段'}])
        for _ in range(2):
            mgr.add_message('user', 'hi', session_id=sid)
            assert mgr._need_compress is False
            d = mgr.last_compression_trigger()
            assert d.get('action') == 'defer'
            assert 'defer:fresh_retrieval' in (d.get('reasons') or [])
            mgr.note_turn_signals(sid, steps=[])
        mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is True
        d = mgr.last_compression_trigger()
        assert d.get('action') == 'l1_light'
    finally:
        token_meter.reset(sid)


def test_任务完成边界触发换会话(tmp_path, monkeypatch):
    from agent.context import goal as goal_mod
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-goal-145'
    token_meter.reset(sid)
    old_root = goal_mod.get_root()
    goal_mod.set_root(str(tmp_path / 'goals'))
    try:
        goal_mod.create(sid, '测试目标')
        assert mgr._update_task_boundary(sid) is False
        goal_mod.complete(sid, '已完成', 'summary')
        # 2026-12-30：任务边界需达到最低上下文比例才换会话（30% × 65536 ≈ 19661）
        token_meter.record(sid, prompt_tokens=20000, window_tokens=65536, source='probe')
        assert mgr._should_compress_now([{'role': 'user', 'content': 'x'}], sid) is False
        d = mgr.last_compression_trigger()
        assert d.get('action') == 'l3_rollover'
        assert 'task_boundary' in (d.get('reasons') or [])
        # 任务边界在同一轮的 user/assistant 两次 add_message 间保持；下一轮 note_turn_signals 清掉
        assert mgr._turn_signals.get(sid, {}).get('task_boundary') is True
        mgr.note_turn_signals(sid, steps=[])
        assert mgr._turn_signals.get(sid, {}).get('task_boundary') is False
    finally:
        goal_mod.set_root(old_root)
        token_meter.reset(sid)


def test_小上下文任务边界不换会话(tmp_path, monkeypatch):
    from agent.context import goal as goal_mod
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-small-boundary-145'
    token_meter.reset(sid)
    old_root = goal_mod.get_root()
    goal_mod.set_root(str(tmp_path / 'goals'))
    try:
        goal_mod.create(sid, '小任务')
        assert mgr._update_task_boundary(sid) is False
        goal_mod.complete(sid, '已完成', 'summary')
        assert mgr._should_compress_now([{'role': 'user', 'content': 'x'}], sid) is False
        d = mgr.last_compression_trigger()
        assert d.get('action') != 'l3_rollover'
        assert 'task_boundary' not in (d.get('reasons') or [])
        assert mgr._turn_signals.get(sid, {}).get('task_boundary') is True
        mgr.note_turn_signals(sid, steps=[])
        assert mgr._turn_signals.get(sid, {}).get('task_boundary') is False
    finally:
        goal_mod.set_root(old_root)
        token_meter.reset(sid)


def test_新用户轮次清除任务边界(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'off')
    sid = 'sess-boundary-clear-145'
    token_meter.reset(sid)
    try:
        mgr.note_turn_signals(sid, steps=[])
        mgr._turn_signals[sid]['task_boundary'] = True
        mgr.add_message('user', 'next task', session_id=sid)
        assert mgr._turn_signals[sid]['task_boundary'] is False
    finally:
        token_meter.reset(sid)


def test_同错误三次推迟压缩(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
    monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
    sid = 'sess-debug-145'
    token_meter.reset(sid)
    try:
        tools = ['grep', 'read_file', 'list_directory']
        for tool in tools:
            steps = [_tool_step(tool, detail_obj={'ok': False, 'error_code': 'E_SAME'}),
                     _tool_step('get_status')]
            mgr.note_turn_signals(sid, steps=steps)
        assert mgr._turn_signals[sid]['pollution'] is False
        assert mgr._turn_signals[sid]['debug_left'] == 2
        token_meter.record(sid, prompt_tokens=40000, window_tokens=65536, source='probe')
        mgr.add_message('user', 'hi', session_id=sid)
        assert mgr._need_compress is False
        d = mgr.last_compression_trigger()
        assert d.get('action') == 'defer'
        assert 'defer:debugging_same_error' in (d.get('reasons') or [])
    finally:
        token_meter.reset(sid)


def test_摘要超长标记需要换会话(tmp_path, monkeypatch):
    from agent.context import compaction_metrics as cm
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: None)

    class _BM:
        def record_memory_compression(self, t, ok):
            pass

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    sid = 'sess-density-145'
    token_meter.reset(sid)
    try:
        mgr.add_message('user', '请帮我检查这个文件' * 20, session_id=sid)
        mgr._pending_session = sid
        mgr._summarizer._llm.summarize = MagicMock(return_value='很长' * 3000)
        assert mgr._execute_compression(session_id=sid) is False
        assert mgr._rollover_due.get(sid) == 'summary_too_long'
        monkeypatch.setenv('CP_CONTEXT_POLICY', 'on')
        monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
        assert mgr._should_compress_now([{'role': 'user', 'content': 'x'}], sid) is False
        d = mgr.last_compression_trigger()
        assert d.get('source') == 'window_policy' and d.get('action') == 'l3_rollover'
        assert any('summary_density' in str(r) for r in (d.get('reasons') or []))
    finally:
        token_meter.reset(sid)
