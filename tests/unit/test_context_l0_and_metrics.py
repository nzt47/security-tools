# -*- coding: utf-8 -*-
"""L0 预算 + 压缩事件指标（纯函数）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.context import l0_budget as L0  # noqa: E402
from agent.context import compaction_metrics as CM  # noqa: E402


def test_工具预算按窗口比例并夹紧():
    assert L0.tool_budget_for_window(16384) == 2949
    assert L0.tool_budget_for_window(32768) == 5898
    assert L0.tool_budget_for_window(65536) == 11796
    assert L0.tool_budget_for_window(131072) == 20000
    assert L0.tool_budget_for_window(0) == 0


def test_assistant_线_L0_实测超线():
    m = L0.measure(16384, system_prompt_tokens=236, tools_tokens=5360)
    assert m['l0_total'] == 5596 and m['share'] == 0.3416
    assert m['over_warn_line'] is True
    assert m['tools_exceed_budget'] is True
    ok = L0.measure(65536, system_prompt_tokens=236, tools_tokens=11217)
    assert ok['over_warn_line'] is False and ok['tools_exceed_budget'] is False


def test_压缩事件落盘与汇总(tmp_path):
    CM.record_event({'session_id': 's1', 'ok': True, 'reason': 'ok', 'trigger': 'manual',
                     'messages': 10, 'version_before': 1, 'version_after': 2,
                     'before_tokens': 1000, 'summary_tokens': 200, 'duration_ms': 12.5},
                    root=tmp_path, now=100.0)
    CM.record_event({'session_id': 's1', 'ok': False, 'reason': 'empty_summary',
                     'trigger': 'auto', 'messages': 5}, root=tmp_path, now=200.0)
    CM.record_event({'session_id': 's2', 'ok': True, 'trigger': 'auto',
                     'before_tokens': 500, 'summary_tokens': 400}, root=tmp_path, now=300.0)
    events = CM.read_events(root=tmp_path)
    assert len(events) == 3
    s = CM.summarize(events)
    assert s['total'] == 3 and s['ok'] == 2 and s['failed'] == 1
    assert s['token_savings']['samples'] == 2
    assert s['token_savings']['avg_saved_ratio'] == round((0.8 + 0.2) / 2, 4)
    assert s['failed_by_reason'] == {'empty_summary': 1}
    only = CM.summarize(events, session_id='s1')
    assert only['total'] == 2 and only['token_savings']['samples'] == 1


def test_坏行跳过与空文件(tmp_path):
    p = CM.events_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('not-json\n{"ok": true}\n', encoding='utf-8')
    rows = CM.read_events(root=tmp_path)
    assert len(rows) == 1 and rows[0]['ok'] is True
    assert CM.read_events(root=tmp_path / 'missing') == []


def test_重复提问率():
    r = CM.repeat_question_rate([' Hello ', 'hello', 'world', ''])
    assert r['turns'] == 3 and r['duplicates'] == 1 and r['rate'] == round(1 / 3, 4)
    assert CM.repeat_question_rate([])['rate'] is None
