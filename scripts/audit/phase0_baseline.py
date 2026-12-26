#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Phase 0 基线盘点（只读）—— 重复型请求 / 工作流 / 零 token 调度的度量起点。

为什么需要它：0 token 编译闭环的 KPI（L0/L1 命中率、模板采用率、维护代理指标）
必须先在云枢本机基线上量出来，再定目标；本脚本不判断、不改任何东西。

只读：不改文件；--api 只发 GET /api/scheduler/overview 与 /api/cp/settings。

用法::
    python scripts/audit/phase0_baseline.py            # 文本摘要
    python scripts/audit/phase0_baseline.py --json     # 机器可读
    python scripts/audit/phase0_baseline.py --api      # 附带调度/设置（127.0.0.1:5678）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
SESSIONS_DIR = ROOT / 'data' / 'sessions'
WORKFLOWS = ROOT / 'data' / 'learned_workflows.json'
FEEDBACK_DB = ROOT / 'data' / 'feedback' / 'feedback.db'
TOOL_YAML_DIR = ROOT / 'data' / 'tool_definitions'


def _norm(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text or '').strip().lower())


PATTERN_REAL_SESSION = re.compile(r'^sess_\d{8}_\d{6}_.+$')


def _scan_dirs(dirs: List[Path]) -> Dict[str, Any]:
    total_user = 0
    counter: Counter = Counter()
    session_of: Dict[str, set] = {}
    recent_cut = datetime.now(timezone.utc) - timedelta(days=30)
    recent_user = 0
    recent_counter: Counter = Counter()
    sessions = 0
    sessions_with_msgs = 0
    for d in dirs:
        sessions += 1
        p = d / 'messages.jsonl'
        if not p.is_file():
            continue
        sessions_with_msgs += 1
        for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get('role') != 'user':
                continue
            key = _norm(row.get('content') or '')
            if not key:
                continue
            total_user += 1
            counter[key] += 1
            session_of.setdefault(key, set()).add(d.name)
            ts = row.get('timestamp')
            try:
                dt = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt >= recent_cut:
                    recent_user += 1
                    recent_counter[key] += 1
            except Exception:
                pass
    duplicates = sum(v - 1 for v in counter.values() if v > 1)
    cross = sum(v - 1 for k, v in counter.items() if len(session_of.get(k, ())) > 1)
    recent_dup = sum(v - 1 for v in recent_counter.values() if v > 1)
    top = [{'text': k[:120], 'count': v, 'sessions': len(session_of.get(k, ()))}
           for k, v in counter.most_common(40) if v >= 2 and len(k) >= 4]
    return {
        'sessions': sessions,
        'sessions_with_messages': sessions_with_msgs,
        'user_messages': total_user,
        'distinct_normalized': len(counter),
        'duplicate_rate_all': round(duplicates / total_user, 4) if total_user else 0.0,
        'cross_session_duplicate_rate': round(cross / total_user, 4) if total_user else 0.0,
        'recent30_user_messages': recent_user,
        'recent30_duplicate_rate': round(recent_dup / recent_user, 4) if recent_user else 0.0,
        'top_repeated_messages': top[:25],
    }


def sessions_repeat(sessions_dir: Path = SESSIONS_DIR) -> Dict[str, Any]:
    dirs = sorted(p for p in sessions_dir.iterdir() if p.is_dir()) if sessions_dir.is_dir() else []
    return _scan_dirs(dirs)


def sessions_repeat_groups(sessions_dir: Path = SESSIONS_DIR) -> Dict[str, Any]:
    """按会话命名分组：sess_YYYYMMDD_HHMMSS_* 视为真实用户会话，其余视为探针/测试会话。

    为什么分组：真实用户会话与探针会话的重复率差异很大（探针里 ping 出现 98 次），
    直接混算会把「重复型请求占比」抬高，导致 L0/L1 目标失真。
    """
    dirs = sorted(p for p in sessions_dir.iterdir() if p.is_dir()) if sessions_dir.is_dir() else []
    real = [d for d in dirs if PATTERN_REAL_SESSION.match(d.name)]
    other = [d for d in dirs if not PATTERN_REAL_SESSION.match(d.name)]
    return {'real_user_sessions': _scan_dirs(real), 'probe_or_test_sessions': _scan_dirs(other)}


def workflows() -> Dict[str, Any]:
    if not WORKFLOWS.is_file():
        return {'present': False}
    try:
        raw = json.loads(WORKFLOWS.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        return {'present': True, 'error': str(exc)}
    items = raw if isinstance(raw, list) else (raw.get('workflows') if isinstance(raw, dict) else None)
    if items is None and isinstance(raw, dict):
        items = [v for v in raw.values() if isinstance(v, dict)]
    items = [x for x in (items or []) if isinstance(x, dict)]
    status = Counter(str(x.get('status')) for x in items)
    types = Counter(str(x.get('workflow_type')) for x in items)
    runs = [int(x.get('success_count') or 0) + int(x.get('failure_count') or 0) for x in items]
    active = [x for x in items if str(x.get('status')) == 'active']
    return {
        'present': True,
        'total': len(items),
        'status': dict(status),
        'types': dict(types),
        'enabled': sum(1 for x in items if x.get('enabled')),
        'active_with_runs': sum(1 for x in active if (int(x.get('success_count') or 0) + int(x.get('failure_count') or 0)) > 0),
        'total_success': sum(int(x.get('success_count') or 0) for x in items),
        'total_failure': sum(int(x.get('failure_count') or 0) for x in items),
    }


def feedback() -> Dict[str, Any]:
    if not FEEDBACK_DB.is_file():
        return {'present': False}
    try:
        con = sqlite3.connect('file:' + str(FEEDBACK_DB) + '?mode=ro', uri=True)
        rows = con.execute('select feedback_type, category, status from feedback').fetchall()
        con.close()
    except Exception as exc:  # noqa: BLE001
        return {'present': True, 'error': str(exc)}
    return {
        'present': True,
        'total': len(rows),
        'by_status': dict(Counter(str(r[2]) for r in rows)),
        'by_type': dict(Counter(str(r[0]) for r in rows)),
        'by_category': dict(Counter(str(r[1]) for r in rows)),
    }


def _api(path: str) -> Optional[Dict[str, Any]]:
    tok = ''
    env = ROOT / '.env'
    if env.is_file():
        for line in env.read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('FLASK_API_TOKEN='):
                tok = line.split('=', 1)[1].strip().strip('\"').strip("'")
                break
    req = urllib.request.Request('http://127.0.0.1:5678' + path,
                                 headers={'Authorization': 'Bearer ' + tok})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode('utf-8', 'replace'))
    except Exception as exc:  # noqa: BLE001
        return {'error': str(exc)}


def api_section() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    sched = _api('/api/scheduler/overview')
    tasks = (sched or {}).get('data', {}).get('tasks') if isinstance(sched, dict) else None
    if isinstance(tasks, list):
        out['scheduler'] = {
            'total': len(tasks),
            'enabled': sum(1 for t in tasks if t.get('enabled')),
            'types': dict(Counter(str(t.get('type')) for t in tasks)),
            'zero_token': dict(Counter(str(t.get('zero_token')) for t in tasks)),
        }
    else:
        out['scheduler'] = {'error': 'no tasks'}
    st = _api('/api/cp/settings')
    items = (st or {}).get('items') if isinstance(st, dict) else None
    if isinstance(items, list):
        out['settings'] = {
            'total': len(items),
            'by_risk': dict(Counter(str(i.get('risk')) for i in items)),
            'by_source': dict(Counter(str(i.get('source')) for i in items)),
        }
    else:
        out['settings'] = {'error': 'no items'}
    return out


def build(with_api: bool = False) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'sessions_repeat': sessions_repeat(),
        'sessions_repeat_groups': sessions_repeat_groups(),
        'workflows': workflows(),
        'feedback': feedback(),
        'tool_yaml_files': len(list(TOOL_YAML_DIR.glob('*.yaml'))) if TOOL_YAML_DIR.is_dir() else 0,
    }
    if with_api:
        report.update(api_section())
    return report


def _md(report: Dict[str, Any]) -> str:
    sr = report.get('sessions_repeat') or {}
    wf = report.get('workflows') or {}
    fb = report.get('feedback') or {}
    lines = [
        '# Phase 0 基线盘点（只读，%s）' % report.get('generated_at'),
        '',
        '## 重复型请求（会话日志口径）',
        '- 会话 %s / 有消息 %s；用户消息 %s 条；去重后 %s' % (sr.get('sessions'), sr.get('sessions_with_messages'), sr.get('user_messages'), sr.get('distinct_normalized')),
        '- 全量重复率（同文本出现次数-1 / 用户消息）：%s' % sr.get('duplicate_rate_all'),
        '- 跨会话重复率：%s；近 30 天用户消息 %s 条、重复率 %s' % (sr.get('cross_session_duplicate_rate'), sr.get('recent30_user_messages'), sr.get('recent30_duplicate_rate')),
        '- 分组：%s' % json.dumps(report.get('sessions_repeat_groups'), ensure_ascii=False),
        '',
        '### 高频重复用户消息（前 25）',
    ]
    for row in (sr.get('top_repeated_messages') or [])[:25]:
        lines.append('- x%s（%s 会话）：%s' % (row.get('count'), row.get('sessions'), row.get('text')))
    lines += [
        '',
        '## 工作流学习层',
        '- 文件存在：%s；总数 %s；status %s；type %s；enabled %s' % (wf.get('present'), wf.get('total'), wf.get('status'), wf.get('types'), wf.get('enabled')),
        '- 成功/失败：%s / %s；active 且有运行：%s' % (wf.get('total_success'), wf.get('total_failure'), wf.get('active_with_runs')),
        '',
        '## 反馈',
        '- %s' % json.dumps(fb, ensure_ascii=False),
        '',
        '## 工具 YAML',
        '- 文件数：%s' % report.get('tool_yaml_files'),
    ]
    if report.get('scheduler'):
        lines += ['', '## 调度（API）', '- %s' % json.dumps(report.get('scheduler'), ensure_ascii=False)]
    if report.get('settings'):
        lines += ['', '## 设置面（API）', '- %s' % json.dumps(report.get('settings'), ensure_ascii=False)]
    return '\n'.join(lines) + '\n'


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description='Phase 0 baseline (read-only)')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--api', action='store_true')
    ap.add_argument('--out', default='')
    args = ap.parse_args(argv)
    report = build(with_api=args.api)
    text = json.dumps(report, ensure_ascii=False, indent=2) if args.json else _md(report)
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')
        print('written', args.out)
    else:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace') if hasattr(sys.stdout, 'reconfigure') else None
        print(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())