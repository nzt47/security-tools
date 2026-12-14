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
