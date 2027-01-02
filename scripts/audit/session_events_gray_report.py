#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P5 单会话灰度（CP_SESSION_EVENTS_READ=events）7 天观察只读报告。

背景：2026-12-26 按 Owner 指示把 `CP_SESSION_EVENTS_READ` 切到 events，白名单只放。
1 个真实会话（7 天观察期，结束后才评估扩名单；Phase D 更晚）。本脚本只读：
  - 生效设置（env > ui_override > config > default，经 agent.settings.resolver）；
  - 灰度起点 = 覆盖层里 `CP_SESSION_EVENTS_READ` 记录的 `updated_at`；
  - 白名单每个会话 messages.jsonl 与事件文件做语义三要素（role/content/timestamp）对拍；
    严格按行比较不等时，再按 timestamp 分组比较 (role, content) 多重集 —— 与 D1 名单
    生成器的「同秒对顺序已解释」（Owner 2026-12-01 选项 B）同一口径，解释通过也算一致，
    但会在输出里标 order_same_ts_explained=true（mismatched 保留按行差异数供透明核对）。
  - 生效白名单 = CP_SESSION_EVENTS_READ_SESSIONS（resolver 口径：env > ui_override > …）
    与白名单文件（默认 data/session_events/_read_whitelist.txt）合并（去重、按
    MAX_READ_WHITELIST 截断），与 agent.session_events.read_whitelist 同一口径。

判据（与 handoff_next `dsh-parity-p5-longterm` 一致）：
  读档=events + 白名单非空 + 7 天窗口已满 + 白名单会话对拍一致 → ready_for_expansion。
只读报告不替代放行决定，也不自动扩名单 / 不触发 Phase D。

用法::

    python scripts/audit/session_events_gray_report.py
    python scripts/audit/session_events_gray_report.py --json
    python scripts/audit/session_events_gray_report.py --window-days 7 --soft

退出码：0 = 已达扩名单前置条件；1 = 未达；2 = 参数错误。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:  # 允许从任意目录直接运行
    sys.path.insert(0, ROOT)

SESSIONS_DIR = Path(ROOT) / 'data' / 'sessions'
EVENTS_DIR = Path(ROOT) / 'data' / 'session_events'
OVERRIDE_PATH = Path(ROOT) / 'data' / 'ui_settings.json'
WINDOW_DAYS = 7
_TZ = timezone(timedelta(hours=8))


def _parse_dt(raw: Any) -> Optional[datetime]:
    text = str(raw or '').strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_TZ)
    return dt


def _session_ref(sid: str) -> str:
    return hashlib.sha256(str(sid or '').encode('utf-8', 'replace')).hexdigest()[:16]


def _read_messages(sid: str, sessions_dir: Optional[Path]) -> List[Dict[str, Any]]:
    path = Path(sessions_dir or SESSIONS_DIR) / sid / 'messages.jsonl'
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


def _group_by_ts(rows: List[Dict[str, Any]]) -> Dict[str, Counter]:
    """按 timestamp 分组统计 (role, content) 多重集（与 D1 生成器同一口径）。"""
    groups: Dict[str, Counter] = {}
    for rec in rows:
        ts = str(rec.get('timestamp') or '')
        key = (str(rec.get('role') or ''), str(rec.get('content') or ''))
        groups.setdefault(ts, Counter())[key] += 1
    return groups


def _compare_one(sid: str, sessions_dir: Optional[Path],
                 events_root: Optional[Path]) -> Dict[str, Any]:
    """只读对拍一个白名单会话（不调用 shadow_compare，避免顺带写计数/日报）。

    先严格按行比三要素；不等时再按 timestamp 分组比 (role, content) 多重集：
    同秒组内只是 user/assistant 行序不同 ⇒ 语义一致（parity_ok=true，标 explained），
    任何时间戳组有缺行/多行/内容差 ⇒ 语义不一致（parity_ok=false）。
    """
    from agent import session_events
    messages = _read_messages(sid, sessions_dir)
    events = session_events.read_events(sid, root=events_root)
    payloads: List[Dict[str, Any]] = []
    for rec in events:
        payload = rec.get('payload') if isinstance(rec, dict) else None
        if isinstance(payload, dict):
            payloads.append(payload)
    ordered_mismatched = 0
    if len(payloads) != len(messages):
        ordered_mismatched = abs(len(payloads) - len(messages)) or 1
    else:
        for event_payload, message in zip(payloads, messages):
            for key in ('role', 'content', 'timestamp'):
                if str(event_payload.get(key) or '') != str(message.get(key) or ''):
                    ordered_mismatched += 1
                    break
    ordered_equal = ordered_mismatched == 0
    semantic_equal = bool(
        len(payloads) == len(messages)
        and _group_by_ts(payloads) == _group_by_ts(messages))
    explained = bool(semantic_equal and not ordered_equal)
    return {
        'session_ref': _session_ref(sid),
        'messages': len(messages),
        'events': len(payloads),
        'mismatched': ordered_mismatched,
        'ordered_equal': ordered_equal,
        'semantic_equal': semantic_equal,
        'order_same_ts_explained': explained,
        'parity_ok': semantic_equal,
    }


def build_report(*, now: Optional[datetime] = None,
                 sessions_dir: Optional[Path] = None,
                 events_root: Optional[Path] = None,
                 override_path: Optional[Path] = None,
                 window_days: int = WINDOW_DAYS) -> Dict[str, Any]:
    from agent.settings.overrides import OverrideStore, get_override_store
    from agent.settings.resolver import resolve

    now = now or datetime.now(_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=_TZ)
    store = OverrideStore(override_path) if override_path else get_override_store()

    def _setting(key: str):
        res = resolve(key, store=store)
        return (getattr(res, 'value', None), getattr(res, 'source', '') or '')

    from agent import session_events as _se

    mode, mode_source = _setting('CP_SESSION_EVENTS_READ')
    mode = str(mode or 'off').strip().lower()
    whitelist_raw, whitelist_source = _setting('CP_SESSION_EVENTS_READ_SESSIONS')
    write_raw, write_source = _setting('CP_SESSION_EVENTS_WRITE')
    # 生效白名单 = resolver 解析的名单值（env/ui_override 等）+ 白名单文件，与运行时
    # session_events.read_whitelist 同一口径（去重、按 MAX_READ_WHITELIST 截断）。
    # 传了 events_root（测试/演练）时白名单文件也取该目录，避免读到仓库真实名单。
    if events_root is not None and not _se.READ_SESSIONS_FILE:
        wl_file = Path(events_root) / _se.READ_SESSIONS_FILE_NAME
    else:
        wl_file = _se.whitelist_file_path()
    file_ids = _se.read_whitelist_file(wl_file)
    whitelist = list(_se.merge_whitelist(str(whitelist_raw or ''), file_ids))
    env_only = list(_se.merge_whitelist(str(whitelist_raw or ''), ()))
    source_text = str(whitelist_source or '')
    if file_ids:
        source_text = (source_text + '+file') if source_text else 'file'

    # 观察窗口起点：READ 覆盖层、名单覆盖层、白名单文件 mtime 三者中最晚的
    # （名单生效即进入新一轮观察；单会话 env 灰度时退回 READ 覆盖层时间，保持旧口径）。
    read_rec = store.get('CP_SESSION_EVENTS_READ')
    read_started = _parse_dt(getattr(read_rec, 'updated_at', '')) if read_rec is not None else None
    sessions_rec = store.get('CP_SESSION_EVENTS_READ_SESSIONS')
    sessions_started = (_parse_dt(getattr(sessions_rec, 'updated_at', ''))
                        if sessions_rec is not None else None)
    file_started = None
    if file_ids:
        try:
            file_started = datetime.fromtimestamp(wl_file.stat().st_mtime, _TZ)
        except OSError:
            file_started = None
    candidates = [(dt, src) for dt, src in (
        (read_started, 'read_override'),
        (sessions_started, 'sessions_override'),
        (file_started, 'whitelist_file'),
    ) if dt is not None]
    if candidates:
        started, started_source = max(candidates, key=lambda item: item[0])
    else:
        started, started_source = None, ''
    due = (started + timedelta(days=int(window_days))) if started is not None else None
    elapsed_days = ((now - started).total_seconds() / 86400.0) if started is not None else None
    days_remaining = max(0.0, float(window_days) - elapsed_days) if elapsed_days is not None else None
    window_ok = bool(due is not None and now >= due)

    sessions = [_compare_one(sid, sessions_dir, events_root) for sid in whitelist]
    parity_ok = bool(sessions) and all(s['parity_ok'] for s in sessions)

    if mode != 'events':
        reason = '读档不是 events（当前 %s）' % mode
    elif not whitelist:
        reason = '白名单为空（events 档对所有会话都回落 off）'
    elif started is None:
        reason = '覆盖层无 CP_SESSION_EVENTS_READ 记录，无法确定灰度起点'
    elif not window_ok:
        reason = '7 天窗口未满（已过 %.2f 天，还差 %.2f 天）' % (elapsed_days, days_remaining)
    elif not parity_ok:
        reason = '白名单会话 messages/events 对拍不一致'
    else:
        reason = '7 天窗口已满且白名单会话对拍一致 → 可进入扩名单复核（不自动放行 Phase D）'
    ready = bool(mode == 'events' and whitelist and window_ok and parity_ok)
    return {
        'generated_at': now.isoformat(timespec='seconds'),
        'mode': mode, 'mode_source': mode_source,
        'write_enabled': bool(write_raw), 'write_source': write_source,
        'whitelist_count': len(whitelist),
        'whitelist_source': source_text,
        'whitelist_env_count': len(env_only),
        'whitelist_file': str(wl_file) if file_ids else '',
        'whitelist_file_count': len(file_ids),
        'started_at': started.isoformat(timespec='seconds') if started else None,
        'started_source': started_source,
        'window_days': int(window_days),
        'due_at': due.isoformat(timespec='seconds') if due else None,
        'elapsed_days': round(elapsed_days, 2) if elapsed_days is not None else None,
        'days_remaining': round(days_remaining, 2) if days_remaining is not None else None,
        'window_ok': window_ok,
        'sessions': sessions,
        'parity_ok': parity_ok,
        'ready_for_expansion': ready,
        'reason': reason,
        'next_step': '扩名单前复核：7 天无回落/无报障 + 当前对拍一致；Phase D 仍不提前',
    }


def _print_human(report: Dict[str, Any]) -> None:
    print('== P5 单会话灰度 7 天观察报告 ==')
    print('读档/写开关 : %s（%s）/ write=%s（%s）' % (
        report.get('mode'), report.get('mode_source'),
        report.get('write_enabled'), report.get('write_source')))
    print('白名单      : %s 个会话（来源 %s）' % (
        report.get('whitelist_count'), report.get('whitelist_source')))
    if report.get('whitelist_file'):
        print('白名单文件  : %s（%s 条）' % (
            report.get('whitelist_file'), report.get('whitelist_file_count')))
    print('灰度起点    : %s' % (report.get('started_at') or '（未知）'))
    if report.get('due_at'):
        print('7 天到期    : %s（已过 %s 天，还差 %s 天，窗口%s）' % (
            report.get('due_at'), report.get('elapsed_days'),
            report.get('days_remaining'),
            '已满' if report.get('window_ok') else '未满'))
    for row in report.get('sessions') or []:
        note = 'ok' if row.get('parity_ok') else 'DIFF'
        if row.get('order_same_ts_explained'):
            note += '（同秒顺序已解释）'
        print('  会话 %s : messages=%s events=%s mismatched=%s %s' % (
            row.get('session_ref'), row.get('messages'), row.get('events'),
            row.get('mismatched'), note))
    print('结论        : %s（%s）' % (
        '可达扩名单复核' if report.get('ready_for_expansion') else '未达',
        report.get('reason')))


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description='P5 单会话灰度 7 天观察只读报告（不自动放行/不扩名单）')
    parser.add_argument('--window-days', type=int, default=WINDOW_DAYS,
                        help='观察窗口天数（1-60，默认 7）')
    parser.add_argument('--json', action='store_true', help='输出完整 JSON')
    parser.add_argument('--soft', action='store_true', help='未达条件也退出 0')
    args = parser.parse_args(argv)
    if args.window_days < 1 or args.window_days > 60:
        print('--window-days 只支持 1-60', file=sys.stderr)
        return 2
    try:
        report = build_report(window_days=args.window_days)
    except Exception as exc:  # noqa: BLE001 脚本失败只报类型，不搬 traceback
        print('读取灰度报告失败：%s' % type(exc).__name__, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)
    if args.soft:
        return 0
    return 0 if report.get('ready_for_expansion') else 1


if __name__ == '__main__':
    sys.exit(main())