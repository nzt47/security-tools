#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""观察项统一只读报告（2026-12-15）：一次看全「还在等时间 / 等数据」的观察项。

覆盖：
  - P5 30 天零差异窗口（session_events.shadow_daily + shadow_report 的放行判据）；
  - 上下文策略 shadow 一周判定分布（policy_shadow）；
  - 压缩事件基线（compaction_metrics）+ 任务完成代理 / 重复提问率（逐会话汇总）；
  - fan_out 审批扣留台账（比率 / 工具与主线分布 / 按日）；
  - 会话主线与会话分身绑定（session-line-usage-watch / session-agent-line-scope）；
  - 看护任务与运行身份（watchdog-task-recurrence-1207）；
  - 交接队列当前 open 项与 data.bak-* 安装备份的差异（handoff-queue-reverted-1210）。

只读：不改任何文件、不发 HTTP 请求。退出码 0（报告本身不判放行；看各段结论）。
用法::

    python scripts/audit/observation_report.py
    python scripts/audit/observation_report.py --days 30 --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:  # 允许从任意目录直接运行
    sys.path.insert(0, ROOT)

SESSIONS_DIR = Path(ROOT) / 'data' / 'sessions'
HANDOFF_NEXT = Path(ROOT) / 'data' / 'handoff_next.json'
BACKUP_GLOB = 'data.bak-*'


def _safe(fn, label: str = '') -> Dict[str, Any]:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 任一段失败不拖垮整份报告
        return {'error': '%s: %s' % (type(exc).__name__, exc), 'section': label}


def _is_imported_session(session_dir: Path) -> bool:
    """导入的历史会话（meta.json 带 imported）—— 不混进完成/重复代理（与量化复核同口径）。"""
    try:
        meta = json.loads((session_dir / 'meta.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return bool(meta.get('imported')) if isinstance(meta, dict) else False


def _sessions_proxy(sessions_dir=None) -> Dict[str, Any]:
    """逐会话读 messages.jsonl → 重复提问率（用户消息完全重复）+ 任务完成代理。

    【口径】只统计原生会话；导入会话（Trae/DSH/Claude 等历史导出，meta.json 带
    `imported`）不计入分母，单独回报 `imported_sessions_excluded`。
    """
    from agent.context import compaction_metrics as CM
    root = Path(sessions_dir) if sessions_dir else SESSIONS_DIR
    with_msgs = turns = dups = done = 0
    imported_excluded = 0
    if root.is_dir():
        for d in sorted(p for p in root.iterdir() if p.is_dir()):
            p = d / 'messages.jsonl'
            if not p.is_file():
                continue
            if _is_imported_session(d):
                imported_excluded += 1
                continue
            rows: List[Dict[str, Any]] = []
            try:
                for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        rows.append(row)
            except OSError:
                continue
            if not rows:
                continue
            with_msgs += 1
            rep = CM.repeat_question_rate([
                str(r.get('content') or '') for r in rows if r.get('role') == 'user'])
            turns += int(rep.get('turns') or 0)
            dups += int(rep.get('duplicates') or 0)
            if CM.task_completion_proxy(rows).get('completed'):
                done += 1
    return {
        'sessions_with_messages': with_msgs,
        'completion_proxy_completed': done,
        'completion_proxy_rate': round(done / with_msgs, 4) if with_msgs else None,
        'user_turns': turns,
        'repeated_user_messages': dups,
        'repeat_question_rate': round(dups / turns, 4) if turns else None,
        'imported_sessions_excluded': imported_excluded,
    }


def _watchdog_state() -> Dict[str, Any]:
    if not sys.platform.startswith('win'):
        return {'skipped': 'not-windows'}
    from scripts import service_install as S
    from agent.build_info import process_identity
    state: Dict[str, Any] = {'task_exists': S.task_exists(),
                             'task_enabled': S.task_enabled()}
    try:
        state['identity'] = process_identity()
    except Exception as exc:  # noqa: BLE001
        state['identity_error'] = type(exc).__name__
    try:
        state['identity_problem'] = S.identity_problem() or ''
    except Exception as exc:  # noqa: BLE001
        state['identity_problem'] = 'read_error:%s' % type(exc).__name__
    return state


def _handoff_queue() -> Dict[str, Any]:
    doc = json.loads(HANDOFF_NEXT.read_text(encoding='utf-8'))
    items = doc.get('items') if isinstance(doc, dict) else []
    open_ids = [str(i.get('id')) for i in (items or [])
                if isinstance(i, dict) and str(i.get('status') or 'open') == 'open']
    try:
        mtime = HANDOFF_NEXT.stat().st_mtime
        mtime_iso = time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(mtime))
    except OSError:
        mtime_iso = ''
    backups: List[Dict[str, Any]] = []
    for b in sorted(Path(ROOT).glob(BACKUP_GLOB)):
        bp = b / 'handoff_next.json'
        if not bp.is_file():
            continue
        try:
            bd = json.loads(bp.read_text(encoding='utf-8'))
            bi = [str(i.get('id')) for i in (bd.get('items') or [])
                  if isinstance(i, dict) and str(i.get('status') or 'open') == 'open']
            backups.append({
                'dir': b.name, 'open': len(bi),
                'extra_vs_current': sorted(set(bi) - set(open_ids)),
                'missing_vs_current': sorted(set(open_ids) - set(bi)),
            })
        except Exception as exc:  # noqa: BLE001
            backups.append({'dir': b.name, 'error': type(exc).__name__})
    return {'updated_at': doc.get('updated_at') if isinstance(doc, dict) else None,
            'mtime': mtime_iso, 'open': len(open_ids), 'open_ids': open_ids,
            'backups': backups}


def _workflow_proxy() -> Dict[str, Any]:
    """工作流模板治理 + 编译/检索评测的只读摘要（Phase 3 看板接入）。"""
    from agent.workflow_learning.governance import report as gov_report
    from agent.workflow_learning.models import LearnedWorkflow
    p = Path(ROOT) / 'data' / 'learned_workflows.json'
    raw = json.loads(p.read_text(encoding='utf-8')) if p.is_file() else []
    items = raw if isinstance(raw, list) else [v for v in (raw or {}).values()]
    wfs = []
    for it in items:
        if isinstance(it, dict):
            try:
                wfs.append(LearnedWorkflow(**it))
            except Exception:  # noqa: BLE001
                pass
    gov = gov_report(wfs)
    out: Dict[str, Any] = {
        'total': gov['total'], 'active': gov['active'],
        'archive_candidates': len(gov['archive_candidates']),
        'owner_unassigned': len(gov['owner_unassigned']),
        'low_health': len(gov['low_health']),
        'duplicates': len(gov.get('duplicates') or []),
        'conflicts': len(gov.get('conflicts') or []),
    }
    try:
        ep = Path(ROOT) / 'docs' / 'plan' / '2026-12-27-Phase2-编译评测结果.json'
        ev = json.loads(ep.read_text(encoding='utf-8'))
        out['compile_eval_pass_rate'] = (ev.get('summary') or {}).get('pass_rate')
        out['compile_eval_total'] = (ev.get('summary') or {}).get('total')
    except Exception:  # noqa: BLE001
        out['compile_eval_pass_rate'] = None
    try:
        from scripts.audit.workflow_retrieval_eval import evaluate as _ret_eval
        r = _ret_eval(top_k=3)
        out['retrieval_eval'] = {k: r.get(k) for k in (
            'positives', 'hits', 'hit_rate', 'negatives', 'false_matches', 'false_match_rate')}
    except Exception:  # noqa: BLE001
        out['retrieval_eval'] = None
    return out


def build_report(days: int = 30) -> Dict[str, Any]:
    from agent.context import compaction_metrics as CM
    from agent.context import policy_shadow as PS
    from agent.tools import fan_out_tools as F
    from agent.lines import usage_observation as UO
    from scripts.audit import session_events_shadow_report as P5
    rep: Dict[str, Any] = {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'days': int(days),
        'p5_shadow_window': _safe(lambda: P5.build_report(int(days)), 'p5'),
        'context_policy_shadow': _safe(PS.summarize, 'shadow'),
        'compaction_metrics': _safe(CM.summarize, 'compaction'),
        'completion_and_repeat_proxy': _safe(_sessions_proxy, 'proxy'),
        'fanout_withheld': _safe(F.summarize_withheld_observations, 'fanout'),
        'session_bindings': _safe(UO.summarize_session_bindings, 'bindings'),
        'watchdog': _safe(_watchdog_state, 'watchdog'),
        'handoff_queue': _safe(_handoff_queue, 'handoff'),
        'workflow_proxy': _safe(_workflow_proxy, 'workflow'),
    }
    return rep


def _print_human(rep: Dict[str, Any]) -> None:
    print('== 观察项只读报告 %s ==' % rep.get('generated_at', ''))
    p5 = rep.get('p5_shadow_window') or {}
    if p5.get('error'):
        print('P5 窗口      : 读取失败 %s' % p5['error'])
    else:
        print('P5 窗口      : %s/%s 天 · 差异 %s 天 · 连续干净 %s 天 ⇒ %s（%s）' % (
            p5.get('total_days'), p5.get('window'), p5.get('diff_days'),
            p5.get('consecutive_clean_days'),
            '已达放行' if p5.get('ready') else '未达', p5.get('reason', '')))
    sh = rep.get('context_policy_shadow') or {}
    if 'error' in sh:
        print('上下文 shadow: 读取失败 %s' % sh['error'])
    else:
        print('上下文 shadow: 判定 %s 次（若按新策略会触发 %s）· 动作 %s · 会话 %s' % (
            sh.get('total'), sh.get('would_trigger'),
            sh.get('by_action'), sh.get('sessions')))
    cm = rep.get('compaction_metrics') or {}
    if 'error' in cm:
        print('压缩事件     : 读取失败 %s' % cm['error'])
    else:
        print('压缩事件     : %s 次（成功 %s / 失败 %s）· 失败原因 %s · 平均节省率 %s' % (
            cm.get('total'), cm.get('ok'), cm.get('failed'),
            cm.get('failed_by_reason'),
            (cm.get('token_savings') or {}).get('avg_saved_ratio')))
    pr = rep.get('completion_and_repeat_proxy') or {}
    if 'error' in pr:
        print('完成/重复代理: 读取失败 %s' % pr['error'])
    else:
        print('完成/重复代理: 完成率 %s（%s/%s 原生会话）· 重复提问率 %s（%s/%s 条用户消息）· 已排除导入会话 %s 个' % (
            pr.get('completion_proxy_rate'), pr.get('completion_proxy_completed'),
            pr.get('sessions_with_messages'), pr.get('repeat_question_rate'),
            pr.get('repeated_user_messages'), pr.get('user_turns'),
            pr.get('imported_sessions_excluded') or 0))
    fo = rep.get('fanout_withheld') or {}
    if 'error' in fo:
        print('fan_out 扣留 : 读取失败 %s' % fo['error'])
    else:
        print('fan_out 扣留 : %s 次调用 / %s 个任务 · 带扣留任务 %s（比率 %s）· 工具 %s · 主线 %s' % (
            fo.get('calls'), fo.get('tasks'), fo.get('tasks_with_withheld'),
            fo.get('withheld_ratio'), fo.get('withheld_tools'),
            fo.get('withheld_by_line')))
    sb = rep.get('session_bindings') or {}
    if 'error' in sb:
        print('会话绑定     : 读取失败 %s' % sb['error'])
    else:
        print('会话绑定     : 会话 %s · 主线绑定 %s（%s）· 分身绑定 %s（%s）· 主线≠分身钉线 %s' % (
            sb.get('sessions'), sb.get('line_bound_total'), sb.get('line_bound'),
            sb.get('agent_bound_total'), sb.get('agent_bound'),
            sb.get('agent_line_mismatch_count')))
    wd = rep.get('watchdog') or {}
    if 'error' in wd:
        print('看护/身份    : 读取失败 %s' % wd['error'])
    elif wd.get('skipped'):
        print('看护/身份    : 跳过（%s）' % wd.get('skipped'))
    else:
        print('看护/身份    : 任务存在=%s 启用=%s 身份=%s 身份问题=%s' % (
            wd.get('task_exists'), wd.get('task_enabled'),
            wd.get('identity'), (wd.get('identity_problem') or '无')))
    hq = rep.get('handoff_queue') or {}
    if 'error' in hq:
        print('交接队列     : 读取失败 %s' % hq['error'])
    else:
        print('交接队列     : open %s 项 · updated_at=%s' % (
            hq.get('open'), hq.get('updated_at')))
        for b in hq.get('backups') or []:
            if b.get('error'):
                print('  data.bak %s: 读取失败 %s' % (b.get('dir'), b['error']))
            elif b.get('extra_vs_current'):
                print('  ⚠ data.bak %s 比当前多 %s 条 open：%s（可能被旧包覆盖，可从备份找回）' % (
                    b.get('dir'), len(b['extra_vs_current']), b['extra_vs_current'][:8]))
    wp = rep.get('workflow_proxy') or {}
    if 'error' in wp:
        print('工作流代理   : 读取失败 %s' % wp['error'])
    else:
        print('工作流代理   : 模板 %s / active %s · 归档候选 %s · 未认领 %s · 重复 %s/冲突 %s · 编译评测 %s · 检索命中率 %s / 误匹配率 %s' % (
            wp.get('total'), wp.get('active'), wp.get('archive_candidates'),
            wp.get('owner_unassigned'), wp.get('duplicates'), wp.get('conflicts'),
            wp.get('compile_eval_pass_rate'),
            (wp.get('retrieval_eval') or {}).get('hit_rate'),
            (wp.get('retrieval_eval') or {}).get('false_match_rate')))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='观察项统一只读报告（P5/shadow/压缩/fanout/绑定/看护/交接队列）')
    ap.add_argument('--days', type=int, default=30, help='P5 窗口天数（1-60，默认 30）')
    ap.add_argument('--json', action='store_true', help='输出完整 JSON')
    args = ap.parse_args(argv)
    rep = build_report(max(1, min(60, int(args.days))))
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        _print_human(rep)
    return 0


if __name__ == '__main__':
    sys.exit(main())
