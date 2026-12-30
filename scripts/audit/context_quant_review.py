#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""上下文重构量化目标周复核（只读、可复跑）。

口径见 docs/context_engineering/05_2026-12-19_授权代裁_量化目标与灰度.md：
  X  上下文超限报错 = 0 次（logs/*.log 关键词扫描，按文件 mtime >= since）
  Y  任务完成率代理 >= 0.68（compaction_metrics.task_completion_proxy）
  Y' 重复提问率 <= 0.30（compaction_metrics.repeat_question_rate）
  Z  单任务成本代理 <= 1620 token / 完成会话（TokenCounter，user+assistant 正文）
  护栏 1：before_tokens >= 4096 的压缩样本平均 saved_ratio >= 0.30（无样本则 n/a）
  护栏 2：压缩失败率 <= 20%（无样本则 n/a）

【统计口径（2026-12-31 修）】只统计**原生会话**：data/sessions/*/meta.json 带 `imported`
  的导入会话（Trae/DSH/Claude 等历史导出，共 1181 个）不进 Y/Y′/Z 分母 —— 它们不属于
  本轮上下文重构的目标窗口，混入会让 01-02/01-18 复核读数与 2026-12-19 基线不可比
  （实测混入后 Y 0.6804→0.6721、Y′ 0.3351→0.0834 假 PASS、Z 1514.3→5095.9 假 FAIL）。
  排除数量照实回报在 `proxies.imported_sessions_excluded`。

把 2026-12-26 首周复核时的临时脚本固化为可复跑入口，避免 01-02 / 01-18 复核时口径漂移。
只读：不改任何文件、不发 HTTP 请求、不调模型。退出码 0（报告本身不判回退）。

用法::

    python scripts/audit/context_quant_review.py
    python scripts/audit/context_quant_review.py --since 2026-12-19T01:43:34+08:00 --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:  # 允许从任意目录直接运行
    sys.path.insert(0, ROOT)

DEFAULT_SINCE = '2026-12-19T01:43:34+08:00'
SESSIONS_DIR = Path(ROOT) / 'data' / 'sessions'
LOGS_DIR = Path(ROOT) / 'logs'
_TZ = timezone(timedelta(hours=8))

TARGETS = {
    'X_max': 0,
    'Y_min': 0.68,
    'Yp_max': 0.30,
    'Z_max': 1620.0,
    'saved_ratio_min': 0.30,
    'fail_rate_max': 0.20,
}
ERROR_TERMS = ('context length', 'maximum context', 'context_length_exceeded',
               'too many tokens', '超过上下文', '上下文超限', 'prompt is too long')
#: 请求/响应 DEBUG 转储里会出现文档或工具参数里的同名词（2026-12-27 实测 12 条全是这种）：
#: 只统计非 DEBUG/INFO 的日志行，避免把「提到关键词」当成真报错。
_LEVEL_RE = re.compile(r'\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s*\]')


def parse_ts(raw: Any) -> Optional[float]:
    text = str(raw or '').strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_TZ)
    try:
        return dt.timestamp()
    except (OverflowError, OSError):
        return None


def _read_messages(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _is_imported_session(session_dir: Path) -> bool:
    """该会话是否是导入的历史会话（meta.json 的 imported 非空）"""
    try:
        meta = json.loads((session_dir / 'meta.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return bool(meta.get('imported')) if isinstance(meta, dict) else False


def _session_stats(rows: List[Dict[str, Any]], counter: Any) -> Dict[str, Any]:
    from agent.context import compaction_metrics as CM
    completed = bool(CM.task_completion_proxy(rows).get('completed'))
    rep = CM.repeat_question_rate([str(r.get('content') or '') for r in rows
                                   if r.get('role') == 'user'])
    tokens = sum(counter.count(str(r.get('content') or '')) for r in rows
                 if r.get('role') in ('user', 'assistant'))
    return {'completed': completed, 'turns': int(rep.get('turns') or 0),
            'duplicates': int(rep.get('duplicates') or 0), 'tokens': tokens}


def _aggregate(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    sessions = len(items)
    completed = sum(1 for x in items if x['completed'])
    turns = sum(x['turns'] for x in items)
    dups = sum(x['duplicates'] for x in items)
    done_tokens = sum(x['tokens'] for x in items if x['completed'])
    return {
        'sessions': sessions,
        'completed': completed,
        'completion_rate': round(completed / sessions, 4) if sessions else None,
        'user_turns': turns,
        'duplicates': dups,
        'repeat_rate': round(dups / turns, 4) if turns else None,
        'completed_tokens': round(done_tokens, 1),
        'tokens_per_completed': round(done_tokens / completed, 1) if completed else None,
    }


def compute_proxies(sessions_dir: Optional[Path] = None, *,
                    since_iso: Optional[str] = None,
                    counter: Any = None) -> Dict[str, Any]:
    """全量 / 窗口（含窗口内新消息的会话）/ 仅窗口内消息 三档代理指标。"""
    from memory.token_counter import TokenCounter
    counter = counter or TokenCounter()
    since_ts = parse_ts(since_iso) if since_iso else None
    base = Path(sessions_dir or SESSIONS_DIR)
    all_items: List[Dict[str, Any]] = []
    win_items: List[Dict[str, Any]] = []
    win_rows_items: List[Dict[str, Any]] = []
    paths = sorted(base.glob('*/messages.jsonl')) if base.is_dir() else []
    imported_excluded = 0
    for p in paths:
        rows = _read_messages(p)
        if not rows:
            continue
        if _is_imported_session(p.parent):
            imported_excluded += 1
            continue
        all_items.append(_session_stats(rows, counter))
        if since_ts is None:
            continue
        def _ts(row: Dict[str, Any]) -> float:
            return parse_ts(row.get('timestamp')) or 0.0
        wrows = [r for r in rows if _ts(r) >= since_ts]
        if any(_ts(r) >= since_ts for r in rows):
            win_items.append(_session_stats(rows, counter))
        if wrows:
            win_rows_items.append(_session_stats(wrows, counter))
    out: Dict[str, Any] = {'all': _aggregate(all_items)}
    if since_ts is not None:
        out['window'] = _aggregate(win_items)
        out['window_rows'] = _aggregate(win_rows_items)
    else:
        out['window'] = None
        out['window_rows'] = None
    out['imported_sessions_excluded'] = imported_excluded
    return out


def scan_context_limit_errors(logs_dir: Optional[Path] = None, *,
                              since_ts: Optional[float] = None) -> Dict[str, Any]:
    """扫 logs/*.log 里的上下文超限真报错（X）。"""
    base = Path(logs_dir or LOGS_DIR)
    files_scanned = 0
    hits: List[Dict[str, Any]] = []
    noise_filtered = 0
    if not base.is_dir():
        return {'files_scanned': 0, 'hits': 0, 'noise_filtered': 0, 'samples': []}
    for p in sorted(base.glob('*.log')):
        if not p.is_file():
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if since_ts is not None and st.st_mtime < since_ts:
            continue
        if st.st_size <= 0:
            continue
        files_scanned += 1
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text = raw.decode('gbk', errors='ignore')
        for idx, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            if any(term in low for term in ERROR_TERMS):
                m = _LEVEL_RE.search(line)
                if ('request options:' in low
                        or (m and m.group(1) in ('DEBUG', 'INFO'))):
                    noise_filtered += 1
                    continue
                if len(hits) < 15:
                    hits.append({'file': p.name, 'line': idx, 'excerpt': line[:180]})
    return {'files_scanned': files_scanned, 'hits': len(hits),
            'noise_filtered': noise_filtered, 'samples': hits}


def compaction_guardrail(events: Optional[List[Dict[str, Any]]] = None, *,
                         root: Optional[Path] = None,
                         since_ts: Optional[float] = None) -> Dict[str, Any]:
    from agent.context import compaction_metrics as CM
    rows = list(events) if events is not None else CM.read_events(root=root)
    if since_ts is not None:
        def _ev_ts(e: Dict[str, Any]) -> float:
            at = e.get('at')
            try:
                if at is not None:
                    return float(at)
            except (TypeError, ValueError):
                pass
            return parse_ts(e.get('at_iso')) or 0.0
        rows = [e for e in rows if _ev_ts(e) >= since_ts]
    summary = CM.summarize(events=rows)
    total = int(summary.get('total') or 0)
    ok = int(summary.get('ok') or 0)
    failed = int(summary.get('failed') or 0)
    ratios: List[float] = []
    for e in rows:
        try:
            bt = int(e.get('before_tokens') or 0)
        except (TypeError, ValueError):
            continue
        if bt < 4096:
            continue
        ratio = e.get('saved_ratio')
        if ratio is None:
            try:
                st = int(e.get('summary_tokens') or 0)
            except (TypeError, ValueError):
                continue
            ratio = 1.0 - (st / bt)
        try:
            ratios.append(float(ratio))
        except (TypeError, ValueError):
            continue
    return {
        'total': total, 'ok': ok, 'failed': failed,
        'failure_rate': round(failed / total, 4) if total else None,
        'gated_samples': len(ratios),
        'gated_avg_saved_ratio': round(sum(ratios) / len(ratios), 4) if ratios else None,
        'avg_saved_ratio_raw': (summary.get('token_savings') or {}).get('avg_saved_ratio'),
        'failed_by_reason': summary.get('failed_by_reason') or {},
        'by_trigger': summary.get('by_trigger') or {},
    }


def evaluate(report: Dict[str, Any]) -> Dict[str, Any]:
    """对照目标给通过/未达/不适用（只读报告，不触发回退）。"""
    allp = ((report.get('proxies') or {}).get('all') or {})
    x = int(((report.get('context_limit_errors') or {}).get('hits')) or 0)
    y = allp.get('completion_rate')
    yp = allp.get('repeat_rate')
    z = allp.get('tokens_per_completed')
    cg = report.get('compaction_guardrail') or {}
    gs = cg.get('gated_avg_saved_ratio')
    fr = cg.get('failure_rate')
    checks: Dict[str, Dict[str, Any]] = {
        'X': {'value': x, 'target': '== 0', 'pass': x == TARGETS['X_max']},
        'Y': {'value': y, 'target': '>= 0.68',
              'pass': (y is not None and y >= TARGETS['Y_min'])},
        'Yp': {'value': yp, 'target': '<= 0.30',
               'pass': (yp is not None and yp <= TARGETS['Yp_max'])},
        'Z': {'value': z, 'target': '<= 1620',
              'pass': (z is not None and z <= TARGETS['Z_max'])},
        'saved_ratio': {'value': gs, 'target': '>= 0.30', 'pass': None,
                        'note': '无 before>=4096 样本' if gs is None else ''},
        'failure_rate': {'value': fr, 'target': '<= 0.20', 'pass': None,
                         'note': '无压缩事件' if fr is None else ''},
    }
    if gs is not None:
        checks['saved_ratio']['pass'] = gs >= TARGETS['saved_ratio_min']
    if fr is not None:
        checks['failure_rate']['pass'] = fr <= TARGETS['fail_rate_max']
    failed = [k for k, v in checks.items() if v.get('pass') is False]
    return {'checks': checks, 'failed': failed, 'all_met': not failed}


def build_report(*, since_iso: str = DEFAULT_SINCE,
                 sessions_dir: Optional[Path] = None,
                 logs_dir: Optional[Path] = None,
                 events_root: Optional[Path] = None,
                 events: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    since_ts = parse_ts(since_iso)
    report: Dict[str, Any] = {
        'generated_at': datetime.now(_TZ).isoformat(timespec='seconds'),
        'since': since_iso,
        'targets': dict(TARGETS),
        'proxies': compute_proxies(sessions_dir, since_iso=since_iso),
        'context_limit_errors': scan_context_limit_errors(logs_dir, since_ts=since_ts),
        'compaction_guardrail': compaction_guardrail(events=events, root=events_root,
                                                     since_ts=since_ts),
    }
    report['verdict'] = evaluate(report)
    return report


def _print_human(report: Dict[str, Any]) -> None:
    v = report.get('verdict') or {}
    checks = v.get('checks') or {}
    print('== 上下文重构量化目标周复核（since %s）==' % report.get('since'))
    p_all = ((report.get('proxies') or {}).get('all') or {})
    print('全量      : 会话 %s · 完成 %s（%s）· 重复 %s/%s（%s）· Z=%s' % (
        p_all.get('sessions'), p_all.get('completed'), p_all.get('completion_rate'),
        p_all.get('duplicates'), p_all.get('user_turns'), p_all.get('repeat_rate'),
        p_all.get('tokens_per_completed')))
    print('口径      : 仅统计原生会话；已排除导入会话 %s 个（与 2026-12-19 基线 / 12-26 首周同口径）' % (
        (report.get('proxies') or {}).get('imported_sessions_excluded') or 0))
    p_win = (report.get('proxies') or {}).get('window') or {}
    if p_win:
        print('窗口会话  : 会话 %s · 完成 %s（%s）· 重复 %s/%s（%s）· Z=%s' % (
            p_win.get('sessions'), p_win.get('completed'), p_win.get('completion_rate'),
            p_win.get('duplicates'), p_win.get('user_turns'), p_win.get('repeat_rate'),
            p_win.get('tokens_per_completed')))
    x = report.get('context_limit_errors') or {}
    print('X 超限报错: %s（扫描 %s 文件）' % (x.get('hits'), x.get('files_scanned')))
    cg = report.get('compaction_guardrail') or {}
    print('压缩护栏  : 事件 %s（失败率 %s）· >=4096 样本 %s · 平均节省率 %s' % (
        cg.get('total'), cg.get('failure_rate'), cg.get('gated_samples'),
        cg.get('gated_avg_saved_ratio')))
    for key in ('X', 'Y', 'Yp', 'Z', 'saved_ratio', 'failure_rate'):
        c = checks.get(key) or {}
        mark = 'n/a' if c.get('pass') is None else ('PASS' if c.get('pass') else 'FAIL')
        print('  %-12s %-6s 值=%s 目标=%s %s' % (
            key, mark, c.get('value'), c.get('target'), c.get('note') or ''))
    print('结论      : %s（未达：%s）' % (
        '全部达成' if v.get('all_met') else '有未达项',
        ','.join(v.get('failed') or []) or '无'))


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description='上下文重构量化目标周复核（只读、可复跑）')
    parser.add_argument('--since', default=DEFAULT_SINCE,
                        help='观察窗口起点 ISO 时间（默认 %s）' % DEFAULT_SINCE)
    parser.add_argument('--json', action='store_true', help='输出完整 JSON')
    args = parser.parse_args(argv)
    if parse_ts(args.since) is None:
        print('--since 不是合法 ISO 时间：%r' % args.since, file=sys.stderr)
        return 2
    try:
        report = build_report(since_iso=args.since)
    except Exception as exc:  # noqa: BLE001 脚本失败只报类型，不搬 traceback
        print('生成复核报告失败：%s' % type(exc).__name__, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
