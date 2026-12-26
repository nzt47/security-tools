# -*- coding: utf-8 -*-
"""会话上下文重构的接线验证：事件落盘字段 / business 指标 / MUST_KEEP 透传 / 策略触发开关。"""
from __future__ import annotations

from unittest.mock import MagicMock

from agent.context import compaction_metrics as cm
from agent.context import window_policy as wp
from memory.memory_manager import MemoryManager
from memory import token_meter


def _mgr(tmp_path):
    return MemoryManager(config={
        'data_dir': str(tmp_path / 'mem'),
        'llm': {'provider': 'openai', 'api_key': 'sk-test-key-valid-12345', 'model': 'gpt-4'},
        'async_compress': {'enabled': False},
    })


def test_压缩成功产出可观测事件与指标(tmp_path, monkeypatch):
    captured = []
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: captured.append(dict(ev)))
    called = []

    class _BM:
        def record_memory_compression(self, t, ok):
            called.append((t, ok))

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    mgr = _mgr(tmp_path)
    mgr.add_message('user', '请记住我用 Vue2')
    mgr.add_message('assistant', '好的')
    mgr._summarizer._llm.summarize = MagicMock(return_value='有效摘要')
    assert mgr._execute_compression() is True

    assert captured, '成功压缩必须记录事件'
    ev = captured[-1]
    assert ev['ok'] is True and ev['reason'] == 'ok'
    assert ev['messages'] == 2
    assert int(ev['before_tokens'] or 0) > 0 and int(ev['summary_tokens'] or 0) > 0
    assert ev['saved_ratio'] is not None
    assert called and called[-1][1] is True
    # MUST_KEEP 透传到摘要指令（用户明确说记住的内容必须原样保留）
    first_prompt = mgr._summarizer._llm.summarize.call_args_list[0][0][0]
    text = ''.join(str(m.get('content') or '') for m in first_prompt)
    assert '请记住我用 Vue2' in text and 'MUST_KEEP' in text
    # 确定性保留块（不依赖模型遵守）：摘要里必然有 ctx-keep 且含用户名要求
    saved = mgr._storage.load_summary('')
    assert saved and '<!-- ctx-keep' in saved[0] and '请记住我用 Vue2' in saved[0]


def test_压缩失败也记录事件(tmp_path, monkeypatch):
    captured = []
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: captured.append(dict(ev)))

    class _BM:
        def record_memory_compression(self, t, ok):
            pass

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    mgr = _mgr(tmp_path)
    mgr.add_message('user', '一')
    mgr._summarizer._llm.summarize = MagicMock(side_effect=['', '', ''])
    assert mgr._execute_compression() is False
    ev = captured[-1]
    assert ev['ok'] is False and ev['reason'] == 'empty_summary'


def test_策略默认关_开启后可按减法阈值触发(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    msgs = [{'role': 'user', 'content': 'x' * 10}]
    token_meter.reset('sess-policy')
    try:
        token_meter.record('sess-policy', prompt_tokens=40000, window_tokens=65536, source='probe')
        monkeypatch.delenv(wp.POLICY_ENV, raising=False)
        assert mgr._should_compress_now(msgs, 'sess-policy') is False
        assert mgr.last_compression_trigger() == {}
        monkeypatch.setenv(wp.POLICY_ENV, 'shadow')
        assert mgr._should_compress_now(msgs, 'sess-policy') is False
        detail = mgr.last_compression_trigger()
        assert detail.get('source') == 'window_policy' and detail.get('action') == 'l1_light'
        monkeypatch.setenv(wp.POLICY_ENV, 'on')
        assert mgr._should_compress_now(msgs, 'sess-policy') is True
    finally:
        token_meter.reset('sess-policy')


def test_压缩结果写审计链_context_compact(tmp_path, monkeypatch):
    """2026-12-19 代裁重开 context-audit-bridge：成功压缩也要有 context.compact 审计记录。"""
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: None)

    class _BM:
        def record_memory_compression(self, t, ok):
            pass

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    from agent.audit.facade import audit as _audit
    captured = []
    monkeypatch.setattr(_audit, 'record', lambda action, **kw: captured.append((action, kw)))
    mgr = _mgr(tmp_path)
    mgr.add_message('user', '请记住我用 Vue2')
    mgr.add_message('assistant', '好的')
    mgr._summarizer._llm.summarize = MagicMock(return_value='有效摘要')
    assert mgr._execute_compression() is True
    rows = [c for c in captured if c[0] == 'context.compact']
    assert rows, '压缩必须写 context.compact 审计记录'
    action_kw = rows[-1][1]
    assert action_kw.get('status') == 'ok'
    payload = action_kw.get('payload') or {}
    assert payload.get('ok') is True and payload.get('reason') == 'ok'
    assert payload.get('messages') == 2
    assert payload.get('version_after') is not None
    assert payload.get('before_tokens') and payload.get('summary_tokens') is not None
    assert 'saved_ratio' in payload and 'duration_ms' in payload


def test_压缩失败审计记录_status_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: None)

    class _BM:
        def record_memory_compression(self, t, ok):
            pass

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    from agent.audit.facade import audit as _audit
    captured = []
    monkeypatch.setattr(_audit, 'record', lambda action, **kw: captured.append((action, kw)))
    mgr = _mgr(tmp_path)
    mgr.add_message('user', '一')
    mgr._summarizer._llm.summarize = MagicMock(side_effect=['', '', ''])
    assert mgr._execute_compression() is False
    rows = [c for c in captured if c[0] == 'context.compact']
    assert rows and rows[-1][1].get('status') == 'failed'
    assert (rows[-1][1].get('payload') or {}).get('reason') == 'empty_summary'


def test_摘要超长被拒_旧摘要不动(tmp_path, monkeypatch):
    """2026-12-19 代裁重开 context-summary-verbosity：摘要超过原文比例上限就不落盘。"""
    captured = []
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: captured.append(dict(ev)))

    class _BM:
        def record_memory_compression(self, t, ok):
            pass

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    mgr = _mgr(tmp_path)
    mgr.add_message('user', '请帮我检查这个文件' * 20)
    old = mgr._storage.load_summary('')
    mgr._summarizer._llm.summarize = MagicMock(return_value='很长' * 3000)
    assert mgr._execute_compression() is False
    assert captured[-1]['reason'] == 'summary_too_long'
    assert mgr._storage.load_summary('') == old


def test_摘要长度上限比例可置0关闭(tmp_path, monkeypatch):
    monkeypatch.setenv('CP_SUMMARY_MAX_RATIO', '0')
    monkeypatch.setattr(cm, 'record_event', lambda ev, **kw: None)

    class _BM:
        def record_memory_compression(self, t, ok):
            pass

    monkeypatch.setattr(
        'agent.monitoring.business_metrics.get_business_metrics_collector',
        lambda: _BM())
    mgr = _mgr(tmp_path)
    mgr.add_message('user', '请帮我检查这个文件' * 20)
    mgr._summarizer._llm.summarize = MagicMock(return_value='很长' * 3000)
    assert mgr._execute_compression() is True



def test_L3换会话不被水位早退或旧阈值抢先(tmp_path, monkeypatch):
    """QuickNote #145 / 2026-12-26：policy=on 时 L3 要先于 floor 早退与旧 0.8× 阈值判定。"""
    mgr = _mgr(tmp_path)
    monkeypatch.setattr(mgr, '_token_limit', 65536)
    sid = 'sess-l3-priority'
    token_meter.reset(sid)
    try:
        token_meter.record(sid, prompt_tokens=49152, window_tokens=65536, source='probe')
        # 水位落在 43,909：再长 10% 才到 48,300，旧实现会在这一步早退、连 L3 都不判。
        mgr._set_floor(sid, 43909)
        monkeypatch.setenv(wp.POLICY_ENV, 'on')
        monkeypatch.setenv('CP_CONTEXT_ROLLOVER', 'on')
        msgs = [{'role': 'user', 'content': 'x' * 10}]
        assert mgr._should_compress_now(msgs, sid) is False
        detail = mgr.last_compression_trigger()
        assert detail.get('source') == 'window_policy'
        assert detail.get('action') == 'l3_rollover'
        assert int(detail.get('l3') or 0) == 49152
        assert detail.get('session_id') == sid
    finally:
        token_meter.reset(sid)


def test_后台压缩失败不清pending但退避_连续三次熔断(tmp_path):
    """QuickNote #145 / 2026-12-26：失败不再立刻紧循环重试，连续 3 次失败熔断本次 pending。"""
    import asyncio
    from memory.memory_manager import AsyncCompressor
    mgr = _mgr(tmp_path)
    comp = AsyncCompressor(mgr, interval=60)
    comp._is_skill_enabled_static = lambda _sid: True
    calls = []
    mgr._execute_compression = lambda: calls.append(1) or False
    comp.request()
    assert comp.has_pending() is True
    for _ in range(2):
        assert asyncio.run(comp._do_compress()) is False
        assert comp.has_pending() is True
    assert asyncio.run(comp._do_compress()) is False
    assert comp.has_pending() is False
    assert len(calls) == 3


def test_后台压缩技能停用时清pending不空转(tmp_path):
    import asyncio
    from memory.memory_manager import AsyncCompressor
    mgr = _mgr(tmp_path)
    comp = AsyncCompressor(mgr, interval=60)
    comp._is_skill_enabled_static = lambda _sid: False
    comp.request()
    assert asyncio.run(comp._do_compress()) is True
    assert comp.has_pending() is False

