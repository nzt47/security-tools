# -*- coding: utf-8 -*-
"""观察项每日复跑（零 token）：每日快照落盘 + 可行动条件进消息中心。

为什么需要：
- 一周 / 一个月的观察项（P5 30 天、shadow 7 天、fanout 1-2 周、会话绑定、交接队列、量化基线）
  的数据由服务运行期持续写入台账，**不需要每天人工复跑采集**；但到点要有人注意到并处置。
- 本模块由应用调度器每天 08:40 以 python_func 调一次（zero_token=True），
  调用 scripts/audit/observation_report.py 的只读汇总，写
  data/maintenance/observation/daily/observation-YYYY-MM-DD.json + history.jsonl，
  并按条件 raise/resolve 消息中心提醒（同 key 去重；条件消失自动 resolve）。

口径：
- 只读观察源 + 只写自己的每日快照/历史 + 消息中心 alarms；不调 LLM；
- 告警条件都**可自动恢复**（条件消失/resolve），日期类提醒还要求 handoff_next 条目仍 open；
- 测试隔离：pytest 进程 + 默认 root 不写生产快照、不碰生产 alarms（可传 root/alarm_store）；
- 不读新环境变量（开关/模式沿用既有读点 window_policy.policy_mode / session_events.read_mode）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

ROOT = Path(__file__).resolve().parents[2]
DAILY_REL = ('data', 'maintenance', 'observation', 'daily')
HISTORY_NAME = 'history.jsonl'
JOB_NAME = '维护·观察项日检'

#: 观察期到期日（全部来自 Owner 拍板 / handoff_next 的原话；改日期只改这里）
SHADOW_REVIEW_AT = date(2026, 12, 21)   # Owner 2026-12-14：shadow 先开一周（→12-21 复核）
FANOUT_REVIEW_AT = date(2026, 12, 22)   # 台账清理后从 2026-12-15 起攒 1 周（Owner 原话 1-2 周）
SESSION_LINE_REVIEW_AT = date(2026, 12, 29)  # 会话主线/分身绑定观察 2 周

#: 本作业管理的告警 key（不在活跃条件里就自动 resolve）
ALERT_KEYS = (
    'ops.observation.p5_ready',
    'ops.observation.p5_report_corrupt',
    'ops.observation.shadow_review_due',
    'ops.observation.fanout_review_due',
    'ops.observation.session_line_review_due',
    'ops.observation.handoff_reverted',
    'ops.observation.watchdog_task',
    'ops.observation.watchdog_identity',
)


def _running_under_pytest() -> bool:
    return 'pytest' in sys.modules or '_pytest' in sys.modules


def _today() -> date:
    return date.today()


def _open_handoff_ids(path: Path) -> Set[str]:
    """读 handoff_next.json 的 open id 集合；读不到返回空集（日期提醒不误报）。"""
    try:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set()
    items = doc.get('items') if isinstance(doc, dict) else None
    out: Set[str] = set()
    for item in items or []:
        if isinstance(item, dict) and str(item.get('status') or 'open') == 'open':
            out.add(str(item.get('id') or ''))
    return out


def _policy_mode() -> str:
    try:
        from agent.context.window_policy import policy_mode
        return policy_mode()
    except Exception:  # noqa: BLE001 读不到按未知（不触发日期提醒）
        return ''


def _events_read_mode() -> str:
    try:
        from agent import session_events
        return session_events.read_mode()
    except Exception:  # noqa: BLE001
        return ''


def _compact(rep: Dict[str, Any]) -> Dict[str, Any]:
    """从完整观察报告里抽每日历史行的关键字段（小、可比较）。"""
    p5 = rep.get('p5_shadow_window') if isinstance(rep.get('p5_shadow_window'), dict) else {}
    sh = rep.get('context_policy_shadow') if isinstance(rep.get('context_policy_shadow'), dict) else {}
    cm = rep.get('compaction_metrics') if isinstance(rep.get('compaction_metrics'), dict) else {}
    pr = rep.get('completion_and_repeat_proxy') if isinstance(rep.get('completion_and_repeat_proxy'), dict) else {}
    fo = rep.get('fanout_withheld') if isinstance(rep.get('fanout_withheld'), dict) else {}
    sb = rep.get('session_bindings') if isinstance(rep.get('session_bindings'), dict) else {}
    wd = rep.get('watchdog') if isinstance(rep.get('watchdog'), dict) else {}
    hq = rep.get('handoff_queue') if isinstance(rep.get('handoff_queue'), dict) else {}
    backups = hq.get('backups') if isinstance(hq.get('backups'), list) else []
    extra = sorted({str(x) for b in backups if isinstance(b, dict)
                    for x in (b.get('extra_vs_current') or [])})
    savings = cm.get('token_savings') if isinstance(cm.get('token_savings'), dict) else {}
    return {
        'p5': {'total_days': p5.get('total_days'), 'window': p5.get('window'),
               'diff_days': p5.get('diff_days'),
               'consecutive_clean_days': p5.get('consecutive_clean_days'),
               'ready': bool(p5.get('ready')), 'corrupt': bool(p5.get('corrupt'))},
        'shadow': {'total': sh.get('total'), 'would_trigger': sh.get('would_trigger'),
                   'sessions': sh.get('sessions'), 'by_action': sh.get('by_action') or {}},
        'compaction': {'total': cm.get('total'), 'ok': cm.get('ok'),
                       'failed': cm.get('failed'),
                       'avg_saved_ratio': savings.get('avg_saved_ratio')},
        'completion_proxy': {'rate': pr.get('completion_proxy_rate'),
                             'sessions': pr.get('sessions_with_messages')},
        'repeat_question_rate': pr.get('repeat_question_rate'),
        'fanout': {'calls': fo.get('calls'), 'tasks': fo.get('tasks'),
                   'tasks_with_withheld': fo.get('tasks_with_withheld'),
                   'withheld_ratio': fo.get('withheld_ratio')},
        'session_bindings': {'sessions': sb.get('sessions'),
                             'line_bound_total': sb.get('line_bound_total'),
                             'agent_bound_total': sb.get('agent_bound_total'),
                             'mismatch': sb.get('agent_line_mismatch_count')},
        'watchdog': {'task_exists': wd.get('task_exists'),
                     'task_enabled': wd.get('task_enabled'),
                     'identity_problem': bool(wd.get('identity_problem'))},
        'handoff_queue': {'open': hq.get('open'), 'backup_extra': extra},
    }


def evaluate_conditions(
    rep: Dict[str, Any],
    *,
    today: Optional[date] = None,
    policy_mode: Optional[str] = None,
    events_read_mode: Optional[str] = None,
    open_handoff_ids: Optional[Iterable[str]] = None,
) -> List[Dict[str, str]]:
    """活跃的可行动条件 → [{key, severity, title, detail}]（纯函数，便于测试）。"""
    day = today or _today()
    mode = policy_mode if policy_mode is not None else _policy_mode()
    read_mode = events_read_mode if events_read_mode is not None else _events_read_mode()
    if open_handoff_ids is None:
        open_ids = _open_handoff_ids(ROOT / 'data' / 'handoff_next.json')
    else:
        open_ids = {str(x) for x in open_handoff_ids}
    conds: List[Dict[str, str]] = []
    p5 = rep.get('p5_shadow_window') if isinstance(rep.get('p5_shadow_window'), dict) else {}
    if p5.get('corrupt'):
        conds.append({'key': 'ops.observation.p5_report_corrupt',
                      'severity': 'warning',
                      'title': 'P5 零差异日报告文件损坏',
                      'detail': 'data/session_events/_shadow_daily.json 解析失败：%s'
                                % (p5.get('error') or '')})
    if p5.get('ready') and read_mode != 'events':
        detail = (
            f"{p5.get('total_days')}/{p5.get('window')} 天零差异；按 handoff_next "
            "dsh-parity-p5-longterm：scripts/audit/session_events_d1_list.py 生成 D1 名单 → "
            "单会话灰度 CP_SESSION_EVENTS_READ=events → 7 天稳定 → Phase D。"
        )
        conds.append({'key': 'ops.observation.p5_ready',
                      'severity': 'warning',
                      'title': 'P5 会话事件 30 天零差异已达放行条件',
                      'detail': detail})
    sh = rep.get('context_policy_shadow') if isinstance(rep.get('context_policy_shadow'), dict) else {}
    if (day >= SHADOW_REVIEW_AT and mode == 'shadow'
            and 'context-shadow-review-1221' in open_ids):
        detail = (
            f"shadow 判定 {sh.get('total')} 次（would_trigger={sh.get('would_trigger')}，"
            f"动作 {sh.get('by_action')}）；复核后再向 Owner 要量化目标、是否开 L0 / 按线 on。"
            "命令：python scripts/audit/observation_report.py"
        )
        conds.append({'key': 'ops.observation.shadow_review_due',
                      'severity': 'warning',
                      'title': '上下文 shadow / 量化基线 7 天观察到期（2026-12-21）',
                      'detail': detail})
    if day >= FANOUT_REVIEW_AT and 'fanout-gate-withheld-ledger' in open_ids:
        fo = rep.get('fanout_withheld') if isinstance(rep.get('fanout_withheld'), dict) else {}
        detail = (
            f"calls={fo.get('calls')} / tasks={fo.get('tasks')} / "
            f"tasks_with_withheld={fo.get('tasks_with_withheld')}（ratio={fo.get('withheld_ratio')}）；"
            "按 0 / 集中 / 分散判是否恢复默认放宽或按工具白名单处理。"
        )
        conds.append({'key': 'ops.observation.fanout_review_due',
                      'severity': 'warning',
                      'title': 'fan_out 审批扣留观察到期（已攒 ≥1 周）',
                      'detail': detail})
    if (day >= SESSION_LINE_REVIEW_AT
            and ('session-line-usage-watch' in open_ids or 'session-agent-line-scope' in open_ids)):
        sb = rep.get('session_bindings') if isinstance(rep.get('session_bindings'), dict) else {}
        detail = (
            f"sessions={sb.get('sessions')} / line_bound={sb.get('line_bound_total')} / "
            f"agent_bound={sb.get('agent_bound_total')} / "
            f"line≠agent_line={sb.get('agent_line_mismatch_count')}；"
            "评估是否做进行中换线、分身钉线是否参与装配。"
        )
        conds.append({'key': 'ops.observation.session_line_review_due',
                      'severity': 'warning',
                      'title': '会话主线 / 分身绑定观察到期（已观察 2 周）',
                      'detail': detail})
    hq = rep.get('handoff_queue') if isinstance(rep.get('handoff_queue'), dict) else {}
    extra = sorted({str(x) for b in (hq.get('backups') or []) if isinstance(b, dict)
                    for x in (b.get('extra_vs_current') or [])})
    if extra:
        detail = (
            f"当前 open={hq.get('open')}；data.bak-* 备份里多出 {len(extra)} 条 open："
            f"{','.join(extra[:12])}。可从备份找回；检查是否刚装过带走包（安装前备份在 data.bak-*）。"
        )
        conds.append({'key': 'ops.observation.handoff_reverted',
                      'severity': 'critical',
                      'title': '交接队列疑似被旧包/旧备份覆盖（handoff_next.json）',
                      'detail': detail})
    wd = rep.get('watchdog') if isinstance(rep.get('watchdog'), dict) else {}
    if wd and not wd.get('skipped'):
        if wd.get('task_exists') is False or wd.get('task_enabled') is False:
            conds.append({'key': 'ops.observation.watchdog_task',
                          'severity': 'warning',
                          'title': '看护任务 YunshuWorkbench 不存在或被禁用',
                          'detail': 'task_exists=%s task_enabled=%s（07:40 自检应已尝试重建/启用）'
                                    % (wd.get('task_exists'), wd.get('task_enabled'))})
        if wd.get('identity_problem'):
            conds.append({'key': 'ops.observation.watchdog_identity',
                          'severity': 'warning',
                          'title': '后端运行身份是服务账号（身份退化风险）',
                          'detail': str(wd.get('identity_problem'))[:280]})
    return conds


def _detail(summary: Dict[str, Any], conds: List[Dict[str, str]],
            raised: List[str], resolved: List[str]) -> str:
    p5 = summary.get('p5') or {}
    sh = summary.get('shadow') or {}
    cm = summary.get('compaction') or {}
    fo = summary.get('fanout') or {}
    sb = summary.get('session_bindings') or {}
    hq = summary.get('handoff_queue') or {}
    return ('P5 %s/%s %s · shadow %s(trigger %s) · 压缩 %s · fanout %s · 绑定 line/agent %s/%s'
            ' · 交接 open %s · 条件 %s · raised %d resolved %d') % (
        p5.get('total_days'), p5.get('window'),
        '放行' if p5.get('ready') else ('损坏' if p5.get('corrupt') else '未达'),
        sh.get('total'), sh.get('would_trigger'), cm.get('total'), fo.get('calls'),
        sb.get('line_bound_total'), sb.get('agent_bound_total'), hq.get('open'),
        ','.join(c['key'].split('.')[-1] for c in conds) or '无',
        len(raised), len(resolved))


def daily_tick(*, root=None, today: Optional[date] = None,
               report: Optional[Dict[str, Any]] = None,
               alarm_store: Any = None,
               policy_mode: Optional[str] = None,
               events_read_mode: Optional[str] = None,
               open_handoff_ids: Optional[Iterable[str]] = None,
               persist: bool = True) -> Dict[str, Any]:
    """每日复跑：汇总 → 写日快照/历史 → 按条件 raise/resolve 消息中心。永不抛。"""
    base = Path(root) if root is not None else ROOT
    day = today or _today()
    pytest_default = (root is None and _running_under_pytest())
    try:
        if report is None:
            from scripts.audit.observation_report import build_report
            report = build_report(30)
    except Exception as exc:  # noqa: BLE001 报告失败要能被调度器记下（task.failed）
        return {'ok': False, 'detail': '生成观察报告失败: %s: %s' % (type(exc).__name__, exc)}
    if open_handoff_ids is None:
        open_handoff_ids = _open_handoff_ids(base / 'data' / 'handoff_next.json')
    conds = evaluate_conditions(report, today=day, policy_mode=policy_mode,
                                events_read_mode=events_read_mode,
                                open_handoff_ids=open_handoff_ids)
    active = {c['key'] for c in conds}
    summary = _compact(report)
    summary['date'] = day.isoformat()
    summary['generated_at'] = report.get('generated_at') or time.strftime('%Y-%m-%dT%H:%M:%S%z')
    summary['conditions'] = sorted(active)
    raised: List[str] = []
    resolved: List[str] = []
    persist_error = ''
    # alarms：生产默认 root=None 时用进程内消息中心 store；测试传 alarm_store 或 root 则不碰生产
    use_alarms = bool(persist and not pytest_default
                      and (alarm_store is not None or root is None))
    if use_alarms:
        store = alarm_store
        if store is None:
            from agent.alarms.store import get_store
            store = get_store()
        for cond in conds:
            try:
                store.raise_alarm(cond['key'], kind='ops', severity=cond['severity'],
                                  title=cond['title'], detail=cond['detail'],
                                  source='observation_watch')
                raised.append(cond['key'])
            except Exception:  # noqa: BLE001 告警通道坏了不影响日检快照
                pass
        for key in ALERT_KEYS:
            if key not in active:
                try:
                    if store.resolve(key, detail='观察项日检：条件已消失') is not None:
                        resolved.append(key)
                except Exception:  # noqa: BLE001
                    pass
    if persist and not pytest_default:
        try:
            out_dir = base.joinpath(*DAILY_REL)
            out_dir.mkdir(parents=True, exist_ok=True)
            snapshot = {
                'date': day.isoformat(), 'generated_at': summary['generated_at'],
                'summary': summary, 'conditions': conds,
                'alerts_raised': raised, 'alerts_resolved': resolved,
                'report': report,
            }
            snap_path = out_dir / ('observation-%s.json' % day.isoformat())
            tmp = snap_path.with_name(snap_path.name + '.tmp')
            tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1) + '\n',
                           encoding='utf-8')
            os.replace(tmp, snap_path)
            history = out_dir / HISTORY_NAME
            row = {'date': day.isoformat(), 'generated_at': summary['generated_at'],
                   'summary': summary, 'raised': raised, 'resolved': resolved}
            with history.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + '\n')
            summary['snapshot'] = str(snap_path)
        except Exception as exc:  # noqa: BLE001 落盘失败 → 让调度器记 task.failed
            persist_error = '%s: %s' % (type(exc).__name__, exc)
    summary['raised'] = raised
    summary['resolved'] = resolved
    if persist_error:
        summary['persist_error'] = persist_error
    ok = not persist_error
    detail = _detail(summary, conds, raised, resolved)
    if persist_error:
        detail += ' · 落盘失败: ' + persist_error[:160]
    if pytest_default:
        detail += ' · pytest 默认 root 跳过落盘/告警'
    return {'ok': ok, 'detail': detail, 'conditions': sorted(active),
            'raised': raised, 'resolved': resolved, 'summary': summary}


def scheduled_tick() -> None:
    """调度器入口：失败抛 RuntimeError（被 task.failed 记下），条件类提醒走消息中心。"""
    result = daily_tick()
    if not result.get('ok'):
        raise RuntimeError(str(result.get('detail') or '观察项日检失败'))


def register(scheduler: Any = None, *, hour: int = 8, minute: int = 40) -> Dict[str, Any]:
    """把每日观察项日检注册进进程内调度器（缺省自取单例；失败不抛）。"""
    try:
        if scheduler is None:
            from agent.task_scheduler import get_scheduler
            scheduler = get_scheduler()
    except Exception as exc:  # noqa: BLE001
        return {'status': 'error', 'error': type(exc).__name__}
    try:
        scheduler.add_cron_task(
            name=JOB_NAME,
            func=scheduled_tick,
            hour=int(hour), minute=int(minute),
            zero_token=True,
            owner='agent/maintenance/observation_watch.py',
            zero_token_note='只读汇总观察项 + 写 data/maintenance/observation/daily/；不调 LLM',
            description=('每天 %02d:%02d 复跑全部观察项（P5/shadow/压缩/fanout/会话绑定/看护/交接队列），'
                         '落每日快照；P5 达放行 / shadow 到期 / 队列被旧包覆盖等条件进消息中心' % (hour, minute)),
        )
    except Exception as exc:  # noqa: BLE001
        return {'status': 'error', 'error': type(exc).__name__}
    task_id = ''
    for task in reversed(getattr(scheduler, 'tasks', []) or []):
        if task.get('name') == JOB_NAME:
            task_id = str(task.get('task_id') or '')
            break
    return {'status': 'scheduled', 'task_id': task_id, 'at': '%02d:%02d' % (int(hour), int(minute))}


__all__ = [
    'ROOT', 'DAILY_REL', 'HISTORY_NAME', 'JOB_NAME',
    'SHADOW_REVIEW_AT', 'FANOUT_REVIEW_AT', 'SESSION_LINE_REVIEW_AT', 'ALERT_KEYS',
    'evaluate_conditions', 'daily_tick', 'scheduled_tick', 'register',
]
