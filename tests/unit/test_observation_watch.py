# -*- coding: utf-8 -*-
"""观察项每日复跑（agent/maintenance/observation_watch.py）的合成数据测试。

钉住：①可行动条件的判定（含日期与 handoff_next open 门槛、可自动恢复）；
②daily_tick 的每日快照/历史落盘与消息中心 raise/resolve；
③pytest 默认 root 不写生产；④调度器注册（08:40 / zero_token）。
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.maintenance import observation_watch as OW  # noqa: E402
from agent.alarms.store import AlarmStore  # noqa: E402


def _make(**over):
    rep = {
        'generated_at': '2026-12-15T08:40:00+0800',
        'p5_shadow_window': {'total_days': 17, 'window': 30, 'diff_days': 0,
                             'consecutive_clean_days': 17, 'ready': False,
                             'corrupt': False, 'error': None},
        'context_policy_shadow': {'total': 2, 'would_trigger': 0, 'sessions': 1,
                                  'by_action': {'none': 2}},
        'compaction_metrics': {'total': 4, 'ok': 2, 'failed': 2,
                               'token_savings': {'avg_saved_ratio': -3.88}},
        'completion_and_repeat_proxy': {'completion_proxy_rate': 0.6,
                                        'sessions_with_messages': 84,
                                        'repeat_question_rate': 0.35},
        'fanout_withheld': {'calls': 0, 'tasks': 0, 'tasks_with_withheld': 0,
                            'withheld_ratio': None},
        'session_bindings': {'sessions': 91, 'line_bound_total': 0,
                             'agent_bound_total': 2, 'agent_line_mismatch_count': 0},
        'watchdog': {'task_exists': True, 'task_enabled': None, 'identity_problem': ''},
        'handoff_queue': {'open': 15, 'open_ids': [], 'backups': []},
    }
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(rep.get(k), dict):
            rep[k] = {**rep[k], **v}
        else:
            rep[k] = v
    return rep


ALL_OPEN = {'context-shadow-review-1221', 'fanout-gate-withheld-ledger',
            'session-line-usage-watch', 'session-agent-line-scope'}


def _keys(conds):
    return {c['key'] for c in conds}


class TestConditions:
    def test_平静日无条件(self):
        conds = OW.evaluate_conditions(
            _make(), today=date(2026, 12, 15), policy_mode='shadow',
            events_read_mode='shadow', open_handoff_ids=ALL_OPEN)
        assert conds == []

    def test_P5达放行_切换events后不再提醒(self):
        rep = _make(p5_shadow_window={'ready': True, 'total_days': 30,
                                      'consecutive_clean_days': 30})
        on = OW.evaluate_conditions(rep, today=date(2026, 12, 15),
                                    policy_mode='shadow', events_read_mode='shadow',
                                    open_handoff_ids=ALL_OPEN)
        assert _keys(on) == {'ops.observation.p5_ready'}
        off = OW.evaluate_conditions(rep, today=date(2026, 12, 15),
                                     policy_mode='shadow', events_read_mode='events',
                                     open_handoff_ids=ALL_OPEN)
        assert off == []

    def test_P5报告损坏(self):
        rep = _make(p5_shadow_window={'corrupt': True, 'error': '_shadow_daily.json 解析失败'})
        conds = OW.evaluate_conditions(rep, today=date(2026, 12, 15),
                                       policy_mode='shadow', events_read_mode='shadow',
                                       open_handoff_ids=ALL_OPEN)
        assert _keys(conds) == {'ops.observation.p5_report_corrupt'}
        assert '解析失败' in conds[0]['detail']

    def test_shadow到期_要求仍shadow且条目仍open(self):
        rep = _make()
        kw = dict(policy_mode='shadow', events_read_mode='shadow',
                  open_handoff_ids=ALL_OPEN)
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 20), **kw)) == set()
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 21), **kw)) == {
            'ops.observation.shadow_review_due'}
        kw_on = dict(policy_mode='on', events_read_mode='shadow', open_handoff_ids=ALL_OPEN)
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 21), **kw_on)) == set()
        kw_done = dict(policy_mode='shadow', events_read_mode='shadow', open_handoff_ids=set())
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 21), **kw_done)) == set()

    def test_fanout与会话绑定观察到期(self):
        rep = _make()
        kw = dict(policy_mode='shadow', events_read_mode='shadow', open_handoff_ids={
            'fanout-gate-withheld-ledger', 'session-line-usage-watch',
            'session-agent-line-scope'})
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 21), **kw)) == set()
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 22), **kw)) == {
            'ops.observation.fanout_review_due'}
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 28), **kw)) == {
            'ops.observation.fanout_review_due'}
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 29), **kw)) == {
            'ops.observation.fanout_review_due', 'ops.observation.session_line_review_due'}
        done = dict(policy_mode='shadow', events_read_mode='shadow', open_handoff_ids=set())
        assert _keys(OW.evaluate_conditions(rep, today=date(2026, 12, 29), **done)) == set()

    def test_交接队列被旧包覆盖(self):
        rep = _make(handoff_queue={'open': 2, 'backups': [
            {'dir': 'data.bak-20261214-120000', 'open': 4,
             'extra_vs_current': ['c', 'd'], 'missing_vs_current': []}]})
        conds = OW.evaluate_conditions(rep, today=date(2026, 12, 15),
                                       policy_mode='shadow', events_read_mode='shadow',
                                       open_handoff_ids=ALL_OPEN)
        assert _keys(conds) == {'ops.observation.handoff_reverted'}
        assert conds[0]['severity'] == 'critical'
        assert 'c,d' in conds[0]['detail']

    def test_看护任务与身份异常(self):
        rep = _make(watchdog={'task_exists': False, 'task_enabled': None,
                              'identity_problem': '后端运行身份是服务账号 SYSTEM'})
        conds = OW.evaluate_conditions(rep, today=date(2026, 12, 15),
                                       policy_mode='shadow', events_read_mode='shadow',
                                       open_handoff_ids=ALL_OPEN)
        assert _keys(conds) == {'ops.observation.watchdog_task',
                                'ops.observation.watchdog_identity'}
        rep2 = _make(watchdog={'task_exists': True, 'task_enabled': False,
                               'identity_problem': ''})
        assert _keys(OW.evaluate_conditions(rep2, today=date(2026, 12, 15),
                                            policy_mode='shadow', events_read_mode='shadow',
                                            open_handoff_ids=ALL_OPEN)) == {
            'ops.observation.watchdog_task'}
        skip = _make(watchdog={'skipped': 'not-windows'})
        assert OW.evaluate_conditions(skip, today=date(2026, 12, 15),
                                      policy_mode='shadow', events_read_mode='shadow',
                                      open_handoff_ids=ALL_OPEN) == []


class TestDailyTick:
    def _store(self, tmp_path):
        return AlarmStore(state_path=tmp_path / 'alarms_state.json',
                          events_path=tmp_path / 'alarms_events.jsonl')

    def test_落盘快照历史_并raise与resolve(self, tmp_path):
        store = self._store(tmp_path)
        rep = _make(p5_shadow_window={'ready': True, 'total_days': 30,
                                      'consecutive_clean_days': 30},
                    context_policy_shadow={'total': 7, 'would_trigger': 2,
                                           'by_action': {'none': 5, 'l1_light': 2}},
                    handoff_queue={'open': 2, 'backups': [
                        {'dir': 'data.bak-20261214-120000', 'open': 4,
                         'extra_vs_current': ['c', 'd'], 'missing_vs_current': []}]})
        out = OW.daily_tick(root=tmp_path, today=date(2026, 12, 22), report=rep,
                            alarm_store=store, policy_mode='shadow',
                            events_read_mode='shadow',
                            open_handoff_ids={'context-shadow-review-1221'})
        assert out['ok'] is True
        assert set(out['conditions']) == {'ops.observation.p5_ready',
                                          'ops.observation.shadow_review_due',
                                          'ops.observation.handoff_reverted'}
        day_dir = tmp_path / 'data' / 'maintenance' / 'observation' / 'daily'
        snap = day_dir / 'observation-2026-12-22.json'
        assert snap.is_file()
        sd = json.loads(snap.read_text(encoding='utf-8'))
        assert sd['date'] == '2026-12-22' and sd['summary']['p5']['ready'] is True
        assert len(sd['report']) >= 7 and sd['conditions']
        lines = [json.loads(x) for x in (day_dir / OW.HISTORY_NAME).read_text(
            encoding='utf-8').splitlines() if x.strip()]
        assert len(lines) == 1 and lines[0]['date'] == '2026-12-22'
        firing = {r['key'] for r in store.list(state='firing')}
        assert firing == {'ops.observation.p5_ready',
                          'ops.observation.shadow_review_due',
                          'ops.observation.handoff_reverted'}
        # 条件消失（切 events / 条目做完 / 备份差异消失）→ 自动 resolve
        calm = _make(p5_shadow_window={'ready': True, 'total_days': 30,
                                       'consecutive_clean_days': 30})
        out2 = OW.daily_tick(root=tmp_path, today=date(2026, 12, 23), report=calm,
                             alarm_store=store, policy_mode='shadow',
                             events_read_mode='events', open_handoff_ids=set())
        assert out2['ok'] is True and out2['conditions'] == []
        assert set(out2['resolved']) == {'ops.observation.p5_ready',
                                         'ops.observation.shadow_review_due',
                                         'ops.observation.handoff_reverted'}
        assert not any(r['key'] in out2['resolved'] for r in store.list(state='firing'))
        lines2 = [json.loads(x) for x in (day_dir / OW.HISTORY_NAME).read_text(
            encoding='utf-8').splitlines() if x.strip()]
        assert len(lines2) == 2

    def test_pytest默认root_不写生产不碰告警(self):
        calm = _make()
        out = OW.daily_tick(report=calm, today=date(2026, 12, 15),
                            policy_mode='shadow', events_read_mode='shadow',
                            open_handoff_ids=set())
        assert out['ok'] is True and 'pytest' in out['detail']
        assert 'snapshot' not in out['summary']
        assert out['raised'] == [] and out['resolved'] == []

    def test_报告生成失败_ok为False(self, tmp_path, monkeypatch):
        import scripts.audit.observation_report as OR

        def _boom(days=30):
            raise RuntimeError('report failed')
        monkeypatch.setattr(OR, 'build_report', _boom)
        out = OW.daily_tick(root=tmp_path, today=date(2026, 12, 15))
        assert out['ok'] is False and 'report failed' in out['detail']


class TestRegistration:
    class _Sched:
        def __init__(self):
            self.tasks = []

        def add_cron_task(self, **kw):
            self.tasks.append(kw)

    def test_注册_08点40_零token(self):
        sch = self._Sched()
        out = OW.register(sch)
        assert out['status'] == 'scheduled' and out['at'] == '08:40'
        task = sch.tasks[0]
        assert task['name'] == OW.JOB_NAME
        assert task['hour'] == 8 and task['minute'] == 40
        assert task['zero_token'] is True
        assert task['func'] is OW.scheduled_tick
        assert 'observation_watch' in task['owner']

    def test_调度入口_失败抛RuntimeError(self, monkeypatch):
        monkeypatch.setattr(OW, 'daily_tick', lambda **kw: {'ok': False, 'detail': 'boom'})
        with pytest.raises(RuntimeError) as exc:
            OW.scheduled_tick()
        assert 'boom' in str(exc.value)
        monkeypatch.setattr(OW, 'daily_tick', lambda **kw: {'ok': True, 'detail': 'fine'})
        assert OW.scheduled_tick() is None
