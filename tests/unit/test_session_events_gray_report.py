# -*- coding: utf-8 -*-
"""P5 单会话灰度 7 天观察只读报告（scripts/audit/session_events_gray_report.py）的合成测试。"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit import session_events_gray_report as G  # noqa: E402

TZ = timezone(timedelta(hours=8))
SID = 'sess_gray_probe_001'


def _setup(tmp_path: Path, *, updated_at: str = '2026-12-26T18:19:16+0800',
           whitelist: str = SID, extra_event: bool = False):
    sessions = tmp_path / 'sessions'
    events = tmp_path / 'events'
    (sessions / SID).mkdir(parents=True)
    events.mkdir(parents=True)
    msg = {'role': 'user', 'content': '你好', 'timestamp': '2026-12-26T18:20:00+08:00'}
    (sessions / SID / 'messages.jsonl').write_text(
        json.dumps(msg, ensure_ascii=False) + '\n', encoding='utf-8')
    ev = {'v': 1, 'type': 'message.user', 'sid': SID, 'seq': 1, 'id': 'evt_1',
          'ts': msg['timestamp'], 'payload': msg, 'src': 'live'}
    lines = [json.dumps(ev, ensure_ascii=False)]
    if extra_event:
        ev2 = dict(ev, seq=2, id='evt_2')
        lines.append(json.dumps(ev2, ensure_ascii=False))
    (events / (SID + '.jsonl')).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    override = tmp_path / 'ui_settings.json'
    override.write_text(json.dumps({'schema_version': 1, 'overrides': {
        'CP_SESSION_EVENTS_READ': {'key': 'CP_SESSION_EVENTS_READ', 'value': 'events',
                                   'updated_at': updated_at, 'actor': 't', 'risk': 'A'},
        'CP_SESSION_EVENTS_READ_SESSIONS': {'key': 'CP_SESSION_EVENTS_READ_SESSIONS',
                                            'value': whitelist, 'updated_at': updated_at},
        'CP_SESSION_EVENTS_WRITE': {'key': 'CP_SESSION_EVENTS_WRITE', 'value': True,
                                    'updated_at': updated_at},
    }}, ensure_ascii=False), encoding='utf-8')
    return sessions, events, override


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in ('CP_SESSION_EVENTS_READ', 'CP_SESSION_EVENTS_READ_SESSIONS',
                'CP_SESSION_EVENTS_WRITE'):
        monkeypatch.delenv(key, raising=False)


def _build(tmp_path, now, **kw):
    sessions, events, override = _setup(tmp_path, **kw)
    return G.build_report(now=now, sessions_dir=sessions, events_root=events,
                          override_path=override)


def test_窗口未满时不放行(tmp_path):
    rep = _build(tmp_path, datetime(2026, 12, 27, 19, 0, tzinfo=TZ))
    assert rep['mode'] == 'events' and rep['whitelist_count'] == 1
    assert rep['started_at'] == '2026-12-26T18:19:16+08:00'
    assert rep['window_ok'] is False and rep['ready_for_expansion'] is False
    assert rep['parity_ok'] is True
    assert '窗口未满' in rep['reason']


def test_满七天且对拍一致才可达扩名单复核(tmp_path):
    rep = _build(tmp_path, datetime(2027, 1, 2, 18, 20, tzinfo=TZ))
    assert rep['window_ok'] is True and rep['parity_ok'] is True
    assert rep['ready_for_expansion'] is True
    assert '可进入扩名单复核' in rep['reason']


def test_对拍不一致时即使满七天也不放行(tmp_path):
    rep = _build(tmp_path, datetime(2027, 1, 2, 18, 20, tzinfo=TZ), extra_event=True)
    assert rep['window_ok'] is True and rep['parity_ok'] is False
    assert rep['ready_for_expansion'] is False
    assert rep['sessions'][0]['mismatched'] > 0
    assert '对拍不一致' in rep['reason']


def test_白名单为空时不放行(tmp_path):
    rep = _build(tmp_path, datetime(2027, 1, 2, 18, 20, tzinfo=TZ), whitelist='')
    assert rep['whitelist_count'] == 0 and rep['ready_for_expansion'] is False
    assert '白名单为空' in rep['reason']


def test_主入口_json与退出码(monkeypatch, capsys):
    monkeypatch.setattr(G, 'build_report', lambda **kw: {
        'window_days': kw.get('window_days'), 'ready_for_expansion': False})
    assert G.main(['--window-days', '7', '--json']) == 1
    out = json.loads(capsys.readouterr().out)
    assert out == {'window_days': 7, 'ready_for_expansion': False}
    assert G.main(['--window-days', '7', '--soft']) == 0


def test_人读输出不崩(capsys):
    rep = {
        'mode': 'events', 'mode_source': 'ui_override',
        'write_enabled': True, 'write_source': 'ui_override',
        'whitelist_count': 1, 'whitelist_source': 'ui_override',
        'started_at': '2026-12-26T18:19:16+08:00',
        'due_at': '2027-01-02T18:19:16+08:00', 'elapsed_days': 1.0,
        'days_remaining': 6.0, 'window_ok': False,
        'sessions': [{'session_ref': 'abc', 'messages': 7, 'events': 7,
                      'mismatched': 0, 'parity_ok': True}],
        'ready_for_expansion': False, 'reason': '7 天窗口未满',
    }
    G._print_human(rep)
    out = capsys.readouterr().out
    assert 'P5 单会话灰度' in out and '未达' in out and '窗口未满' in out