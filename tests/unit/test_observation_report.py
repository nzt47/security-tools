# -*- coding: utf-8 -*-
"""观察项统一只读报告（scripts/audit/observation_report.py）的合成数据测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit import observation_report as OR  # noqa: E402
from scripts.audit import session_events_shadow_report as P5  # noqa: E402
from agent.context import policy_shadow as PS  # noqa: E402
from agent.context import compaction_metrics as CM  # noqa: E402
from agent.tools import fan_out_tools as F  # noqa: E402
from agent.lines import usage_observation as UO  # noqa: E402


def test_汇总包含全部观察项(monkeypatch, tmp_path):
    monkeypatch.setattr(P5, 'build_report', lambda days: {
        'ready': True, 'total_days': days, 'window': days, 'diff_days': 0,
        'consecutive_clean_days': days, 'reason': '已达放行条件'})
    monkeypatch.setattr(PS, 'summarize', lambda **kw: {'total': 5, 'would_trigger': 1})
    monkeypatch.setattr(CM, 'summarize', lambda **kw: {'total': 4})
    monkeypatch.setattr(F, 'summarize_withheld_observations',
                        lambda **kw: {'calls': 3, 'tasks': 6})
    monkeypatch.setattr(UO, 'summarize_session_bindings',
                        lambda **kw: {'sessions': 2, 'line_bound_total': 0})
    monkeypatch.setattr(OR, '_watchdog_state', lambda: {'skipped': 'test'})
    (tmp_path / 'sessions').mkdir()
    (tmp_path / 'handoff_next.json').write_text(json.dumps(
        {'updated_at': 'now', 'items': [{'id': 'a', 'status': 'open'},
                                        {'id': 'b', 'status': 'done'},
                                        {'id': 'c', 'status': 'open'}]}), encoding='utf-8')
    monkeypatch.setattr(OR, 'SESSIONS_DIR', tmp_path / 'sessions')
    monkeypatch.setattr(OR, 'HANDOFF_NEXT', tmp_path / 'handoff_next.json')
    rep = OR.build_report(30)
    assert rep['days'] == 30 and rep['p5_shadow_window']['ready'] is True
    assert rep['context_policy_shadow'] == {'total': 5, 'would_trigger': 1}
    assert rep['compaction_metrics'] == {'total': 4}
    assert rep['fanout_withheld']['calls'] == 3
    assert rep['session_bindings']['sessions'] == 2
    assert rep['completion_and_repeat_proxy']['sessions_with_messages'] == 0
    assert rep['watchdog'] == {'skipped': 'test'}
    assert rep['handoff_queue']['open'] == 2
    assert rep['handoff_queue']['open_ids'] == ['a', 'c']


def test_完成重复代理排除导入会话(tmp_path):
    root = tmp_path / 'sessions'
    for sid, meta in (('native', None), ('imp', {'imported': {'format': 'trae.session.v1'}})):
        d = root / sid
        d.mkdir(parents=True)
        (d / 'messages.jsonl').write_text(
            json.dumps({'role': 'user', 'content': 'hello', 'timestamp': '2026-12-20T10:00:00+08:00'}) + '\n'
            + json.dumps({'role': 'assistant', 'content': 'world', 'timestamp': '2026-12-20T10:00:01+08:00'}) + '\n',
            encoding='utf-8')
        if meta is not None:
            (d / 'meta.json').write_text(json.dumps({'id': sid, **meta}), encoding='utf-8')
    out = OR._sessions_proxy(root)
    assert out['sessions_with_messages'] == 1
    assert out['imported_sessions_excluded'] == 1


def test_交接备份能指出被旧包覆盖丢掉的open项(monkeypatch, tmp_path):
    monkeypatch.setattr(OR, 'ROOT', str(tmp_path))
    monkeypatch.setattr(OR, 'HANDOFF_NEXT', tmp_path / 'data' / 'handoff_next.json')
    (tmp_path / 'data').mkdir()
    OR.HANDOFF_NEXT.write_text(json.dumps({'updated_at': 'x', 'items': [
        {'id': 'a', 'status': 'open'}]}), encoding='utf-8')
    bak = tmp_path / 'data.bak-20261214-120000' / 'handoff_next.json'
    bak.parent.mkdir()
    bak.write_text(json.dumps({'items': [{'id': 'a', 'status': 'open'},
                                         {'id': 'b', 'status': 'open'},
                                         {'id': 'c', 'status': 'open'}]}), encoding='utf-8')
    hq = OR._handoff_queue()
    assert hq['open'] == 1 and hq['backups'][0]['open'] == 3
    assert hq['backups'][0]['extra_vs_current'] == ['b', 'c']
    assert hq['backups'][0]['missing_vs_current'] == []


def test_主入口_json(monkeypatch, capsys):
    monkeypatch.setattr(OR, 'build_report', lambda days: {'days': days, 'x': 1})
    assert OR.main(['--days', '7', '--json']) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {'days': 7, 'x': 1}


def test_人读输出不崩(capsys):
    rep = {
        'generated_at': 't',
        'p5_shadow_window': {'total_days': 30, 'window': 30, 'diff_days': 0,
                             'consecutive_clean_days': 30, 'ready': True,
                             'reason': 'ok'},
        'context_policy_shadow': {'total': 0},
        'compaction_metrics': {'total': 0},
        'completion_and_repeat_proxy': {},
        'fanout_withheld': {},
        'session_bindings': {},
        'watchdog': {'skipped': 'not-windows'},
        'handoff_queue': {'open': 1, 'updated_at': 'x', 'backups': []},
    }
    OR._print_human(rep)
    out = capsys.readouterr().out
    assert 'P5 窗口' in out and '已达放行' in out and '交接队列' in out
