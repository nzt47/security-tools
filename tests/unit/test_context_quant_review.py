# -*- coding: utf-8 -*-
"""上下文重构量化目标周复核（scripts/audit/context_quant_review.py）的合成测试。"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit import context_quant_review as C  # noqa: E402

TZ = timezone(timedelta(hours=8))


def _write_session(base: Path, sid: str, rows):
    d = base / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / 'messages.jsonl').write_text(
        '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n',
        encoding='utf-8')


def test_compute_proxies_全量与窗口口径(tmp_path):
    from memory.token_counter import TokenCounter
    sessions = tmp_path / 'sessions'
    _write_session(sessions, 's1', [
        {'role': 'user', 'content': 'hello', 'timestamp': '2026-12-20T10:00:00+08:00'},
        {'role': 'assistant', 'content': 'world', 'timestamp': '2026-12-20T10:00:01+08:00'},
    ])
    _write_session(sessions, 's2', [
        {'role': 'user', 'content': 'q', 'timestamp': '2026-12-10T10:00:00+08:00'},
        {'role': 'assistant', 'content': 'error: boom', 'timestamp': '2026-12-10T10:00:01+08:00'},
    ])
    _write_session(sessions, 's3', [
        {'role': 'user', 'content': 'dup', 'timestamp': '2026-12-20T11:00:00+08:00'},
        {'role': 'assistant', 'content': 'ok', 'timestamp': '2026-12-20T11:00:01+08:00'},
        {'role': 'user', 'content': 'dup', 'timestamp': '2026-12-20T11:00:02+08:00'},
        {'role': 'assistant', 'content': 'ok2', 'timestamp': '2026-12-20T11:00:03+08:00'},
    ])
    out = C.compute_proxies(sessions, since_iso='2026-12-19T00:00:00+08:00')
    a = out['all']
    assert a['sessions'] == 3 and a['completed'] == 1
    assert a['completion_rate'] == round(1 / 3, 4)
    assert a['user_turns'] == 4 and a['duplicates'] == 1
    assert a['repeat_rate'] == 0.25
    counter = TokenCounter()
    expected = counter.count('hello') + counter.count('world')
    assert a['tokens_per_completed'] == round(expected, 1)
    w = out['window']
    assert w['sessions'] == 2 and w['completed'] == 1
    wr = out['window_rows']
    assert wr['sessions'] == 2 and wr['user_turns'] == 3


def test_compute_proxies_排除导入会话(tmp_path):
    """导入的历史会话不进 Y/Y′/Z 分母（与 2026-12-19 基线同口径），只回报排除数。"""
    sessions = tmp_path / 'sessions'
    _write_session(sessions, 'native', [
        {'role': 'user', 'content': 'hello', 'timestamp': '2026-12-20T10:00:00+08:00'},
        {'role': 'assistant', 'content': 'world', 'timestamp': '2026-12-20T10:00:01+08:00'},
    ])
    _write_session(sessions, 'imported1', [
        {'role': 'user', 'content': 'old question', 'timestamp': '2025-08-01T10:00:00+08:00'},
        {'role': 'assistant', 'content': 'old answer', 'timestamp': '2025-08-01T10:00:01+08:00'},
    ])
    (sessions / 'imported1' / 'meta.json').write_text(
        json.dumps({'id': 'imported1', 'imported': {'format': 'trae.session.v1', 'fingerprint': 'x'}}),
        encoding='utf-8')
    out = C.compute_proxies(sessions, since_iso='2026-12-19T00:00:00+08:00')
    assert out['imported_sessions_excluded'] == 1
    assert out['all']['sessions'] == 1 and out['all']['completed'] == 1
    assert out['window']['sessions'] == 1


def test_scan_context_limit_errors_忽略调试引用行(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / 'a.log').write_text(
        "10:00:00 [DEBUG   ] openai._base_client : Request options: {'context_length_exceeded': True}\n"
        "10:00:01 [INFO    ] 文档引用 maximum context length 说明\n"
        "10:00:02 [ERROR   ] openai.BadRequestError: Error code: 400 - maximum context length exceeded\n",
        encoding='utf-8')
    out = C.scan_context_limit_errors(logs, since_ts=0)
    assert out['files_scanned'] == 1 and out['hits'] == 1
    assert out['noise_filtered'] == 2
    assert 'maximum context length exceeded' in out['samples'][0]['excerpt']


def test_compaction_guardrail_只看窗口内并只算大样本(tmp_path):
    since = datetime(2026, 12, 19, 1, 43, 34, tzinfo=TZ).timestamp()
    events = [
        {'at': since - 3600, 'ok': False, 'reason': 'empty_summary',
         'before_tokens': 5000, 'summary_tokens': 0, 'saved_ratio': 1.0},
        {'at': since + 10, 'ok': True, 'before_tokens': 5000, 'summary_tokens': 2000,
         'saved_ratio': 0.6, 'trigger': 'auto'},
        {'at': since + 20, 'ok': True, 'before_tokens': 1000, 'summary_tokens': 900,
         'saved_ratio': 0.1, 'trigger': 'auto'},
    ]
    out = C.compaction_guardrail(events=events, since_ts=since)
    assert out['total'] == 2 and out['failed'] == 0 and out['failure_rate'] == 0.0
    assert out['gated_samples'] == 1 and out['gated_avg_saved_ratio'] == 0.6


def test_evaluate_对照目标():
    base = {
        'proxies': {'all': {'completion_rate': 0.70, 'repeat_rate': 0.29,
                            'tokens_per_completed': 1500.0}},
        'context_limit_errors': {'hits': 0},
        'compaction_guardrail': {'gated_avg_saved_ratio': None, 'failure_rate': None},
    }
    v = C.evaluate(base)
    assert v['all_met'] is True and v['failed'] == []
    assert v['checks']['saved_ratio']['pass'] is None
    bad = json.loads(json.dumps(base))
    bad['proxies']['all']['completion_rate'] = 0.60
    bad['proxies']['all']['repeat_rate'] = 0.35
    bad['context_limit_errors']['hits'] = 2
    bad['compaction_guardrail'] = {'gated_avg_saved_ratio': 0.2, 'failure_rate': 0.5}
    v2 = C.evaluate(bad)
    assert v2['all_met'] is False
    assert set(v2['failed']) == {'X', 'Y', 'Yp', 'saved_ratio', 'failure_rate'}


def test_主入口_json与参数校验(monkeypatch, capsys):
    monkeypatch.setattr(C, 'build_report', lambda **kw: {'since': kw.get('since_iso')})
    assert C.main(['--since', '2026-12-19T01:43:34+08:00', '--json']) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {'since': '2026-12-19T01:43:34+08:00'}
    assert C.main(['--since', 'not-a-date']) == 2


def test_人读输出不崩(capsys):
    rep = {
        'since': '2026-12-19T01:43:34+08:00',
        'proxies': {
            'all': {'sessions': 98, 'completed': 66, 'completion_rate': 0.6735,
                    'duplicates': 193, 'user_turns': 577, 'repeat_rate': 0.3345,
                    'tokens_per_completed': 1514.3},
            'window': {'sessions': 13, 'completed': 13, 'completion_rate': 1.0,
                       'duplicates': 0, 'user_turns': 16, 'repeat_rate': 0.0,
                       'tokens_per_completed': 351.8},
        },
        'context_limit_errors': {'hits': 0, 'files_scanned': 2},
        'compaction_guardrail': {'total': 0, 'failure_rate': None, 'gated_samples': 0,
                                 'gated_avg_saved_ratio': None},
        'verdict': {'all_met': False, 'failed': ['Y', 'Yp'], 'checks': {
            'X': {'value': 0, 'target': '== 0', 'pass': True},
            'Y': {'value': 0.6735, 'target': '>= 0.68', 'pass': False},
            'Yp': {'value': 0.3345, 'target': '<= 0.30', 'pass': False},
            'Z': {'value': 1514.3, 'target': '<= 1620', 'pass': True},
            'saved_ratio': {'value': None, 'target': '>= 0.30', 'pass': None},
            'failure_rate': {'value': None, 'target': '<= 0.20', 'pass': None},
        }},
    }
    C._print_human(rep)
    out = capsys.readouterr().out
    assert '上下文重构量化目标周复核' in out and '有未达项' in out and 'Y,Yp' in out