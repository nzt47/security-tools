# -*- coding: utf-8 -*-
"""观察项合成数据场景测试（2026-12-15）。

覆盖手头所有观察项的**数据→读数/判定**链路：
  1. P5 shadow 零差异 30 天窗口（session_events.shadow_daily + shadow_report）；
  2. 看护任务自检/身份（service_install.ensure_task/identity_problem）；
  3. fan_out 扣留台账（比率/工具/主线/按日，14 天合成）；
  4. 会话主线/分身绑定使用（line/agent、工具白名单命中、分身钉线不一致）；
  5. 上下文 shadow 一周判定分布（window_policy.decide + policy_shadow）；
  6. 压缩基线（compaction_metrics + 重复提问率 + 任务完成代理）。

原则：全部在 tmp_path / monkeypatch 隔离下跑，不写生产 data/、不改生产台账。
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import session_events as se  # noqa: E402
from scripts.audit import session_events_shadow_report as SR  # noqa: E402
from scripts import service_install as S  # noqa: E402
from agent.tools import fan_out_tools as F  # noqa: E402
from agent.lines import usage_observation as UO  # noqa: E402
from agent.context import compaction_metrics as CM  # noqa: E402
from agent.context import policy_shadow as PS  # noqa: E402
from agent.context import window_policy as WP  # noqa: E402


def _days(n: int, start: date = date(2026, 11, 1)) -> list:
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


def _clean_bucket(n: int = 5) -> dict:
    return {'compared': {'digest%02d' % i: n for i in range(3)}, 'diff': {}}


def _daily(tmp_path: Path, mapping: dict, monkeypatch) -> Path:
    (tmp_path / '_shadow_daily.json').write_text(
        json.dumps({'version': 1, 'days': mapping}), encoding='utf-8')
    monkeypatch.setattr(se, 'EVENTS_DIR', tmp_path)
    return tmp_path


class TestP5ZeroDiffWindow:
    def test_30天连续干净_放行(self, tmp_path, monkeypatch):
        days = _days(30)
        _daily(tmp_path, {d: _clean_bucket() for d in days}, monkeypatch)
        rep = SR.build_report(30)
        assert rep['ready'] is True and rep['total_days'] == 30
        assert rep['diff_days'] == 0 and rep['consecutive_clean_days'] == 30
        assert SR.main(['--days', '30', '--soft']) == 0
        assert SR.main(['--days', '30']) == 0

    def test_29天_窗口天数不足(self, tmp_path, monkeypatch):
        days = _days(29)
        _daily(tmp_path, {d: _clean_bucket() for d in days}, monkeypatch)
        rep = SR.build_report(30)
        assert rep['ready'] is False and '29/30' in rep['reason']
        assert SR.main(['--days', '30']) == 1

    def test_窗口内有一天差异_不放行(self, tmp_path, monkeypatch):
        days = _days(30)
        m = {d: _clean_bucket() for d in days}
        m[days[10]] = {'compared': {'x': 3}, 'diff': {'x': 1}}
        _daily(tmp_path, m, monkeypatch)
        rep = SR.build_report(30)
        assert rep['ready'] is False and rep['diff_days'] == 1
        assert rep['consecutive_clean_days'] == 19
        assert 'diff_days=1' in rep['reason']

    def test_最后一天零对拍_连续干净天数断(self, tmp_path, monkeypatch):
        days = _days(30)
        m = {d: _clean_bucket() for d in days}
        m[days[-1]] = {'compared': {}, 'diff': {}}
        _daily(tmp_path, m, monkeypatch)
        rep = SR.build_report(30)
        assert rep['total_days'] == 30 and rep['diff_days'] == 0
        assert rep['consecutive_clean_days'] == 0 and rep['ready'] is False

    def test_最老一天零对拍_连续只有29天(self, tmp_path, monkeypatch):
        days = _days(30)
        m = {d: _clean_bucket() for d in days}
        m[days[0]] = {'compared': {}, 'diff': {}}
        _daily(tmp_path, m, monkeypatch)
        rep = SR.build_report(30)
        assert rep['total_days'] == 30 and rep['consecutive_clean_days'] == 29
        assert rep['ready'] is False and 'consecutive=29' in rep['reason']

    def test_31天里最老一天有差异_只算最近30天(self, tmp_path, monkeypatch):
        days = _days(31)
        m = {d: _clean_bucket() for d in days}
        m[days[0]] = {'compared': {'x': 2}, 'diff': {'x': 1}}
        _daily(tmp_path, m, monkeypatch)
        rep = SR.build_report(30)
        assert rep['total_days'] == 30 and rep['diff_days'] == 0
        assert rep['ready'] is True

    def test_损坏的日报告_如实报错不假装0(self, tmp_path, monkeypatch):
        (tmp_path / '_shadow_daily.json').write_text('not-json', encoding='utf-8')
        monkeypatch.setattr(se, 'EVENTS_DIR', tmp_path)
        d = se.shadow_daily(30)
        assert d['corrupt'] is True and d['error']
        rep = SR.build_report(30)
        assert rep['ready'] is False and rep['corrupt'] is True

    def test_没有报告文件_0天不算放行(self, tmp_path, monkeypatch):
        monkeypatch.setattr(se, 'EVENTS_DIR', tmp_path)
        rep = SR.build_report(30)
        assert rep['total_days'] == 0 and rep['ready'] is False
        assert rep['corrupt'] is False


class _Proc:
    def __init__(self, rc: int = 0, out: str = '', err: str = '') -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


class _FakeSchtasks:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, *args):
        self.calls.append([str(a) for a in args])
        return self.responses.pop(0) if self.responses else _Proc(1)


def _xml(enabled: bool) -> _Proc:
    return _Proc(0, '<Task><Settings><Enabled>%s</Enabled></Settings></Task>'
                 % ('true' if enabled else 'false'))


class TestWatchdogObservation:
    def test_身份判定矩阵(self, monkeypatch):
        import agent.build_info as BI
        monkeypatch.setattr(BI, 'process_identity',
                            lambda: {'service_account': True, 'user': 'NT AUTHORITY\\SYSTEM'})
        msg = S.identity_problem()
        assert '服务账号' in msg and '请以交互用户重新拉起后端' in msg
        monkeypatch.setattr(BI, 'process_identity',
                            lambda: {'service_account': False, 'user': 'DESKTOP-CN00D5I\\AdminWT'})
        assert S.identity_problem() == ''

        def _boom():
            raise RuntimeError('no win32')

        monkeypatch.setattr(BI, 'process_identity', _boom)
        assert S.identity_problem() == ''

    def test_任务XML读不到_不猜成禁用(self, monkeypatch):
        fake = _FakeSchtasks([_Proc(0), _Proc(0, '<Task/>')])
        monkeypatch.setattr(S, '_schtasks', fake)
        out = S.ensure_task(platform='win32', python_exe='py.exe')
        assert out['ok'] is True and out['exists'] is True and out['enabled'] is None
        assert not any('/Create' in c for c in fake.calls)

    def test_任务被禁用且启用失败_ok为False(self, monkeypatch):
        fake = _FakeSchtasks([_Proc(0),
                              _Proc(0, '<Task><Enabled>false</Enabled></Task>'),
                              _Proc(1, err='denied')])
        monkeypatch.setattr(S, '_schtasks', fake)
        out = S.ensure_task(platform='win32', python_exe='py.exe')
        assert out['ok'] is False and '启用失败' in out['error']

    def test_缺失重建走S4U_Highest_不回落SYSTEM(self, monkeypatch):
        # 2026-12-15 Owner 拍板：看护任务缺失自愈也必须用当前用户 S4U/Highest，
        # 与 12-14 的「看护主体保持 AdminWT/S4U」一致（不再 /RU SYSTEM）。
        fake = _FakeSchtasks([_Proc(1), _Proc(0), _Proc(0), _xml(True)])
        monkeypatch.setattr(S, '_schtasks', fake)
        out = S.ensure_task(platform='win32', python_exe='py.exe',
                            subject='DESKTOP-CN00D5I\\AdminWT')
        assert out['ok'] is True and out['created'] is True
        create = [c for c in fake.calls if '/Create' in c][0]
        assert '/XML' in create and 'SYSTEM' not in create and '/RU' not in create
        xml = S.s4u_task_xml(python_exe='py.exe', interval=5,
                             subject='DESKTOP-CN00D5I\\AdminWT')
        assert '<LogonType>S4U</LogonType>' in xml
        assert '<RunLevel>HighestAvailable</RunLevel>' in xml
        assert 'DESKTOP-CN00D5I\\AdminWT' in xml


class TestFanoutWithheldObservation:
    @staticmethod
    def _row(ts, tasks, withheld_by_task, withheld_tools=None, tasks_with=None):
        tw = tasks_with if tasks_with is not None else sum(
            1 for x in withheld_by_task if x.get('tools'))
        tools = withheld_tools if withheld_tools is not None else sorted(
            {t for x in withheld_by_task for t in (x.get('tools') or [])})
        return {'ts': ts, 'tasks': tasks, 'tasks_with_withheld': tw,
                'withheld_tools': tools, 'withheld_by_task': withheld_by_task}

    def test_14天无扣留_比率为0(self):
        rows = []
        for i in range(14):
            day = (date(2026, 12, 1) + timedelta(days=i)).isoformat()
            rows.append(self._row(day + 'T10:00:00', 3, [
                {'index': 0, 'line': 'netops', 'tools': []},
                {'index': 1, 'line': 'dev', 'tools': []},
                {'index': 2, 'line': 'recon', 'tools': []}]))
        s = F.summarize_withheld_observations(rows)
        assert s['calls'] == 14 and s['calls_with_withheld'] == 0
        assert s['tasks'] == 42 and s['tasks_with_withheld'] == 0
        assert s['withheld_ratio'] == 0.0 and s['withheld_tools'] == {}
        assert s['withheld_tools_spread'] == 0 and len(s['by_day']) == 14
        assert s['first_ts'].startswith('2026-12-01')
        assert s['last_ts'].startswith('2026-12-14')

    def test_集中在一个工具与一条线(self):
        rows = [
            self._row('2026-12-13T10:00:00', 4, [
                {'index': 0, 'line': 'netops', 'tools': ['shell_execute']},
                {'index': 1, 'line': 'netops', 'tools': []},
                {'index': 2, 'line': 'engineering', 'tools': []},
                {'index': 3, 'line': 'engineering', 'tools': []}]),
            self._row('2026-12-14T10:00:00', 4, [
                {'index': 0, 'line': 'netops', 'tools': ['shell_execute']},
                {'index': 1, 'line': 'netops', 'tools': ['shell_execute']},
                {'index': 2, 'line': 'netops', 'tools': []},
                {'index': 3, 'line': 'netops', 'tools': []}]),
        ]
        s = F.summarize_withheld_observations(rows)
        assert s['calls'] == 2 and s['calls_with_withheld'] == 2
        assert s['tasks'] == 8 and s['tasks_with_withheld'] == 3
        assert s['withheld_ratio'] == 0.375
        assert s['withheld_tools'] == {'shell_execute': 3}
        assert s['withheld_tools_spread'] == 1
        assert s['withheld_by_line'] == {'netops': 3}
        assert s['by_day']['2026-12-13'] == {
            'calls': 1, 'tasks': 4, 'tasks_with_withheld': 1}
        assert s['by_day']['2026-12-14'] == {
            'calls': 1, 'tasks': 4, 'tasks_with_withheld': 2}

    def test_分散在多个工具与多条线(self):
        rows = [
            self._row('2026-12-13T10:00:00', 3, [
                {'index': 0, 'line': 'netops', 'tools': ['shell_execute']},
                {'index': 1, 'line': 'dev', 'tools': ['write_file']},
                {'index': 2, 'line': 'recon', 'tools': ['terminal']}]),
            self._row('2026-12-14T10:00:00', 3, [
                {'index': 0, 'line': 'netops', 'tools': ['terminal']},
                {'index': 1, 'line': 'dev', 'tools': []},
                {'index': 2, 'line': 'recon', 'tools': []}]),
        ]
        s = F.summarize_withheld_observations(rows)
        assert s['tasks'] == 6 and s['tasks_with_withheld'] == 4
        assert s['withheld_tools'] == {
            'terminal': 2, 'shell_execute': 1, 'write_file': 1}
        assert s['withheld_tools_spread'] == 3
        assert s['withheld_by_line'] == {'dev': 1, 'netops': 2, 'recon': 1}

    def test_坏行跳过与缺文件(self, tmp_path):
        p = tmp_path / 'w.jsonl'
        p.write_text('not-json\n' + json.dumps(self._row(
            '2026-12-14T10:00:00', 1,
            [{'index': 0, 'line': 'dev', 'tools': ['a']}])) + '\n', encoding='utf-8')
        rows = F.read_withheld_observations(path=str(p))
        assert len(rows) == 1
        s = F.summarize_withheld_observations(path=str(p))
        assert s['calls'] == 1 and s['tasks_with_withheld'] == 1
        assert s['withheld_ratio'] == 1.0
        missing = F.summarize_withheld_observations(path=str(tmp_path / 'nope.jsonl'))
        assert missing['calls'] == 0 and missing['tasks'] == 0
        assert missing['withheld_ratio'] is None

    def test_没有逐任务明细时用withheld_tools兜底(self):
        row = {'ts': '2026-12-14T10:00:00', 'tasks': 2, 'tasks_with_withheld': 1,
               'withheld_tools': ['a', 'b'], 'withheld_by_task': []}
        s = F.summarize_withheld_observations([row])
        assert s['tasks'] == 2 and s['withheld_tools'] == {'a': 1, 'b': 1}


def _mk_session(root: Path, sid: str, meta: dict, rows: list) -> None:
    d = root / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    (d / 'messages.jsonl').write_text(
        ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')


def _tool_msg(*tools: str) -> dict:
    steps = []
    for t in tools:
        if t.startswith('title:'):
            steps.append({'title': t[len('title:'):]})
        else:
            steps.append({'id': 'tool-real-' + t})
    return {'role': 'assistant', 'content': 'ok', 'steps': steps}


class TestSessionBindingObservation:
    def _fixture(self, tmp_path: Path):
        sessions = tmp_path / 'sessions'
        sessions.mkdir()
        _mk_session(sessions, 's1', {'id': 's1', 'line': 'recon'}, [
            {'role': 'user', 'content': 'hi'},
            _tool_msg('read_file', 'title:工具调用：search_files')])
        _mk_session(sessions, 's2', {'id': 's2', 'line': 'netops'}, [
            _tool_msg('shell_execute')])
        _mk_session(sessions, 's3', {'id': 's3'}, [
            _tool_msg('read_file')])
        _mk_session(sessions, 's4', {'id': 's4', 'agent': 'neteng'}, [])
        _mk_session(sessions, 's5', {'id': 's5', 'line': 'recon', 'agent': 'webdev'}, [
            _tool_msg('read_file')])
        _mk_session(sessions, 's6', {'id': 's6', 'line': 'recon'}, [
            _tool_msg('write_file')])
        _mk_session(sessions, 's7', {'id': 's7', 'agent': 'network-engineer'}, [])
        bad = sessions / 's8_bad_meta'
        bad.mkdir()
        (bad / 'meta.json').write_text('not-json', encoding='utf-8')
        sub = tmp_path / 'subagents'
        sub.mkdir()
        (sub / 'neteng-a1.json').write_text(json.dumps(
            {'name': 'neteng', 'config': {'line_id': 'netops'}}), encoding='utf-8')
        (sub / 'webdev-b2.json').write_text(json.dumps(
            {'name': 'webdev', 'config': {'line_id': 'dev'}}), encoding='utf-8')
        tpl = tmp_path / 'templates'
        tpl.mkdir()
        (tpl / 'network-engineer.yaml').write_text(
            'schema_version: 1\nid: network-engineer\ntitle: 网络工程师\n'
            'capability:\n  line: netops\n', encoding='utf-8')
        active = tmp_path / 'active.json'
        active.write_text(json.dumps({'active': 'engineering'}), encoding='utf-8')
        return dict(sessions_dir=sessions, subagents_dir=sub,
                    templates_dir=tpl, active_line_path=active,
                    line_tools={'recon': ['read_file', 'search_files'],
                                'netops': ['shell_execute']})

    def test_绑定与工具命中全文(self, tmp_path):
        s = UO.summarize_session_bindings(**self._fixture(tmp_path))
        assert s['sessions'] == 7  # s8 坏 meta 跳过
        assert s['line_bound_total'] == 4
        assert s['line_bound'] == {'netops': 1, 'recon': 3}
        assert s['agent_bound_total'] == 3
        assert s['agent_bound'] == {'neteng': 1, 'network-engineer': 1, 'webdev': 1}
        assert s['both_bound'] == 1 and s['active_line'] == 'engineering'
        assert s['agent_pinned_lines'] == {
            'neteng': 'netops', 'network-engineer': 'netops',
            'webdev': 'dev', '网络工程师': 'netops'}
        assert s['pinned_agent_sessions'] == 3
        assert s['agent_line_mismatch_count'] == 3
        by_sid = {x['session_id']: x for x in s['agent_line_mismatch_examples']}
        assert by_sid['s4']['effective_line'] == 'engineering'
        assert by_sid['s5']['session_line'] == 'recon'
        assert by_sid['s5']['agent_line'] == 'dev'
        assert by_sid['s7']['effective_line'] == 'engineering'
        assert s['tool_calls_total'] == 6
        assert s['tool_calls'] == {'read_file': 3, 'search_files': 1,
                                   'shell_execute': 1, 'write_file': 1}
        assert s['sessions_with_tools'] == 5
        recon = s['line_bound_tool_usage']['recon']
        assert recon == {'sessions': 3, 'calls': 4, 'in_whitelist': 3,
                         'outside_whitelist': 1, 'outside_tools': {'write_file': 1},
                         'whitelist_known': True, 'whitelist_size': 2}
        netops = s['line_bound_tool_usage']['netops']
        assert netops['calls'] == 1 and netops['in_whitelist'] == 1
        assert netops['outside_whitelist'] == 0 and netops['whitelist_size'] == 1

    def test_白名单未知时如实标未知(self, tmp_path):
        kw = self._fixture(tmp_path)
        kw['line_tools'] = {}
        s = UO.summarize_session_bindings(**kw)
        recon = s['line_bound_tool_usage']['recon']
        assert recon['whitelist_known'] is False
        assert recon['in_whitelist'] == 0 and recon['outside_whitelist'] == 0

    def test_空目录与坏JSON都能读(self, tmp_path):
        s = UO.summarize_session_bindings(
            sessions_dir=tmp_path / 'nope', subagents_dir=tmp_path / 'nope2',
            templates_dir=tmp_path / 'nope3', active_line_path=tmp_path / 'nope.json',
            line_tools={})
        assert s['sessions'] == 0 and s['line_bound_total'] == 0
        assert s['agent_bound_total'] == 0 and s['tool_calls_total'] == 0
        assert s['active_line'] == '' and s['agent_line_mismatch_count'] == 0


class TestContextObservation:
    def test_shadow一周合成数据_动作分布与按日(self, tmp_path):
        pol = WP.derive_policy(65536, 16384)
        assert pol['l1'] == 34079 and pol['l2'] == 43909
        assert pol['l3'] == 49152 and pol['hard'] == 64512
        cases = [
            ('s1', 1000, 'none', [], 0),
            ('s1', 35000, 'l1_light', ['usage>=l1'], 1),
            ('s2', 44000, 'l2_heavy', ['usage>=l2'], 1),
            ('s2', 50000, 'l3_rollover', ['usage>=l3'], 2),
            ('s3', 65000, 'hard_backstop', ['usage>=hard'], 3),
        ]
        base = 1797264000.0
        for sid, usage, action, reasons, day_off in cases:
            d = WP.decide(usage, pol)
            assert d['action'] == action and d['reasons'] == reasons
            PS.record_decision(d, session_id=sid, usage_tokens=usage, policy=pol,
                               root=tmp_path, now=base + day_off * 86400)
        s = PS.summarize(root=tmp_path)
        assert s['total'] == 5 and s['would_trigger'] == 4 and s['sessions'] == 3
        assert s['by_action'] == {'none': 1, 'l1_light': 1, 'l2_heavy': 1,
                                  'l3_rollover': 1, 'hard_backstop': 1}
        assert s['by_reason'] == {'usage>=l1': 1, 'usage>=l2': 1,
                                  'usage>=l3': 1, 'usage>=hard': 1}
        assert sum(s['by_day'].values()) == 5 and len(s['by_day']) == 4

    def test_压缩事件汇总与失败原因与节省率(self, tmp_path):
        CM.record_event({'session_id': 's1', 'ok': True, 'reason': 'ok',
                         'trigger': 'auto', 'before_tokens': 1000,
                         'summary_tokens': 200}, root=tmp_path, now=1.0)
        CM.record_event({'session_id': 's1', 'ok': True, 'reason': 'ok',
                         'trigger': 'manual', 'before_tokens': 500,
                         'summary_tokens': 400}, root=tmp_path, now=2.0)
        CM.record_event({'session_id': 's2', 'ok': False, 'reason': 'empty_summary',
                         'trigger': 'auto', 'before_tokens': 300},
                        root=tmp_path, now=3.0)
        s = CM.summarize(root=tmp_path)
        assert s['total'] == 3 and s['ok'] == 2 and s['failed'] == 1
        assert s['failed_by_reason'] == {'empty_summary': 1}
        assert s['by_trigger'] == {'auto': 2, 'manual': 1}
        assert s['token_savings']['samples'] == 2
        assert s['token_savings']['avg_saved_ratio'] == 0.5
        assert s['token_savings']['before_tokens_sum'] == 1500
        assert s['token_savings']['summary_tokens_sum'] == 600
        assert CM.summarize(root=tmp_path, session_id='s1')['total'] == 2
        assert CM.summarize(root=tmp_path / 'nope')['total'] == 0

    def test_重复提问率与任务完成代理(self):
        rep = CM.repeat_question_rate(['你好', ' 你好 ', '继续', '?'])
        assert rep == {'turns': 4, 'duplicates': 1, 'rate': 0.25}
        ok = CM.task_completion_proxy([
            {'role': 'user', 'content': '做X'},
            {'role': 'assistant', 'content': '完成了'}])
        assert ok['completed'] is True and ok['reasons'] == []
        last_user = CM.task_completion_proxy([{'role': 'user', 'content': '做X'}])
        assert last_user['completed'] is False
        assert last_user['reasons'] == ['last_not_assistant']
        empty = CM.task_completion_proxy([
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': '   '}])
        assert empty['reasons'] == ['empty_assistant']
        err = CM.task_completion_proxy([
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': 'Traceback (most recent call last): boom'}])
        assert err['reasons'] == ['error_marker']
        rep_user = CM.task_completion_proxy([
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': 'a'},
            {'role': 'user', 'content': ' HI '},
            {'role': 'assistant', 'content': 'b'}])
        assert rep_user['reasons'] == ['user_repeated']
        nothing = CM.task_completion_proxy([])
        assert nothing['completed'] is False
        assert nothing['reasons'] == ['last_not_assistant']


class TestTestIsolation:
    def test_子代理运行期落点被重定向到tmp且不碰仓库(self, tmp_path):
        from agent.tools import fan_out_tools as F
        from agent.subagent import runs as R
        from agent.subagent.task_board import task_board
        assert F._WITHHELD_LEDGER_PATH.startswith(str(tmp_path))
        assert R.run_registry._snapshot_path.startswith(str(tmp_path))
        assert R.run_registry._root.startswith(str(tmp_path))
        assert task_board._path.startswith(str(tmp_path))
        repo_root = Path(__file__).resolve().parents[2]
        repo_ledger = repo_root / 'data' / 'monitoring' / 'fan_out_withheld.jsonl'
        before = repo_ledger.read_text(encoding='utf-8') if repo_ledger.exists() else None
        assert F.record_withheld_observation([{'withheld_approval': ['x']}]) is True
        assert (tmp_path / 'fan_out_withheld.jsonl').is_file()
        after = repo_ledger.read_text(encoding='utf-8') if repo_ledger.exists() else None
        assert after == before, '单测不得再往仓库的扣留台账写'
