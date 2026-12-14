# -*- coding: utf-8 -*-
"""窗口策略 shadow 判定落盘与汇总（Owner 2026-12-14：先 shadow 一周收集判定分布）。"""
from __future__ import annotations

from unittest.mock import MagicMock

from agent.context import policy_shadow as ps
from agent.context import window_policy as wp
from memory import token_meter
from memory.memory_manager import MemoryManager


def _mgr(tmp_path):
    return MemoryManager(config={
        'data_dir': str(tmp_path / 'mem'),
        'llm': {'provider': 'openai', 'api_key': 'sk-test-key-valid-12345', 'model': 'gpt-4'},
        'async_compress': {'enabled': False},
    })


def test_记录与汇总按动作原因会话分组(tmp_path):
    root = tmp_path
    d1 = {'action': 'l1_light', 'reasons': ['usage>=l1']}
    d2 = {'action': 'l2_heavy', 'reasons': ['usage>=l2']}
    d3 = {'action': 'none', 'reasons': []}
    pol = {'window': 65536, 'l1': 34079, 'l2': 43909, 'l3': 49152, 'hard': 64512}
    rec1 = ps.record_decision(d1, session_id='s1', usage_tokens=36000, policy=pol,
                              counted_tokens=30000, tool_tokens=0, root=root, now=1765728000)
    rec2 = ps.record_decision(d2, session_id='s1', usage_tokens=45000, policy=pol,
                              counted_tokens=42000, tool_tokens=100, root=root, now=1765728060)
    rec3 = ps.record_decision(d3, session_id='s2', usage_tokens=100, policy=pol,
                              counted_tokens=100, tool_tokens=0, root=root, now=1765728120)
    assert rec1 and rec2 and rec3
    assert rec1['action'] == 'l1_light' and rec1['reasons'] == ['usage>=l1']
    assert rec1['l1'] == 34079 and rec1['counted_tokens'] == 30000
    rows = ps.read_decisions(root=root)
    assert len(rows) == 3
    s = ps.summarize(rows)
    assert s['total'] == 3 and s['would_trigger'] == 2
    assert s['by_action'] == {'l1_light': 1, 'l2_heavy': 1, 'none': 1}
    assert s['by_reason'] == {'usage>=l1': 1, 'usage>=l2': 1}
    assert s['sessions'] == 2
    assert s['source'].endswith('context_policy_shadow.jsonl')
    one = ps.summarize(rows, session_id='s1')
    assert one['total'] == 2 and one['sessions'] == 1


def test_坏行跳过且无文件返回空(tmp_path):
    assert ps.read_decisions(root=tmp_path) == []
    assert ps.summarize(root=tmp_path)['total'] == 0
    path = ps.decisions_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('not-json\n{"action":"none","session_id":"s","reasons":[]}\n',
                    encoding='utf-8')
    rows = ps.read_decisions(root=tmp_path)
    assert len(rows) == 1 and rows[0]['action'] == 'none'


def test_测试进程未显式传root不写仓库(tmp_path, monkeypatch):
    # pytest 进程内 root=None ⇒ 不写仓库 data/（隔离真实指标，口径同 compaction_metrics）
    rec = ps.record_decision({'action': 'none', 'reasons': []}, session_id='s')
    assert rec is None


def test_shadow仅从消息检查记录_维护检查不写(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    captured = []
    monkeypatch.setattr(ps, 'record_decision', lambda d, **kw: captured.append((dict(d), dict(kw))))
    msgs = [{'role': 'user', 'content': 'x' * 10}]
    token_meter.reset('sess-shadow-rec')
    try:
        token_meter.record('sess-shadow-rec', prompt_tokens=40000, window_tokens=65536, source='probe')
        monkeypatch.delenv(wp.POLICY_ENV, raising=False)
        assert mgr._should_compress_now(msgs, 'sess-shadow-rec', shadow_source='message') is False
        assert captured == [], 'off 模式不得写 shadow 判定'
        monkeypatch.setenv(wp.POLICY_ENV, 'shadow')
        # 维护线程/无 source 的调用：只更新内存读数，不落盘（避免重复检查放大权重）
        assert mgr._should_compress_now(msgs, 'sess-shadow-rec') is False
        assert captured == []
        # 会话新增消息后的检查：记录判定，行为不变（仍返回 False）
        assert mgr._should_compress_now(msgs, 'sess-shadow-rec', shadow_source='message') is False
        assert len(captured) == 1
        dec, kw = captured[0]
        assert dec['action'] == 'l1_light' and dec['reasons'] == ['usage>=l1']
        assert kw['session_id'] == 'sess-shadow-rec' and kw['source'] == 'message'
        assert kw['usage_tokens'] == 40000 and kw['policy']['l1'] == 34079
        # on 模式：按策略触发，不再写 shadow 观测
        monkeypatch.setenv(wp.POLICY_ENV, 'on')
        assert mgr._should_compress_now(msgs, 'sess-shadow-rec', shadow_source='message') is True
        assert len(captured) == 1
    finally:
        token_meter.reset('sess-shadow-rec')


def test_add_message触发shadow记录端到端(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    captured = []
    monkeypatch.setattr(ps, 'record_decision', lambda d, **kw: captured.append((dict(d), dict(kw))))
    token_meter.reset('sess-shadow-add')
    try:
        token_meter.record('sess-shadow-add', prompt_tokens=40000, window_tokens=65536, source='probe')
        monkeypatch.setenv(wp.POLICY_ENV, 'shadow')
        # 压缩器请求不应真的启动后台线程（本用例只验观测接线）
        req = MagicMock()
        monkeypatch.setattr(mgr, '_async_compressor', req)
        mgr.add_message('user', '你好', session_id='sess-shadow-add')
        assert len(captured) == 1, 'add_message 的压缩检查必须带 message source 记录 shadow 判定'
        dec, kw = captured[0]
        assert dec['action'] == 'l1_light' and kw['source'] == 'message'
        assert kw['session_id'] == 'sess-shadow-add'
        # shadow 不改行为：不点亮压缩请求
        assert req.request.call_count == 0
    finally:
        token_meter.reset('sess-shadow-add')
