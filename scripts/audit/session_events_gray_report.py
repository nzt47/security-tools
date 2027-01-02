#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P5 单会话灰度（CP_SESSION_EVENTS_READ=events）7 天观察只读报告。

背景：2026-12-26 按 Owner 指示把 `CP_SESSION_EVENTS_READ` 切到 events，白名单只放。
1 个真实会话（7 天观察期，结束后才评估扩名单；Phase D 更晚）。本脚本只读：
  - 生效设置（env > ui_override > config > default，经 agent.settings.resolver）；
  - 灰度起点 = 覆盖层里 `CP_SESSION_EVENTS_READ` 记录的 `updated_at`；
  - 白名单每个会话 messages.jsonl 与事件文件做语义三要素（role/content/timestamp）对拍。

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


def _compare_one(sid: str, sessions_dir: Optional[Path],
                 events_root: Optional[Path]) -> Dict[str, Any]:
    """只读对拍一个白名单会话（不调用 shadow_compare，避免顺带写计数/日报）。"""
    from agent import session_events
    messages = _read_messages(sid, sessions_dir)
    events = session_events.read_events(sid, root=events_root)
    payloads: List[Dict[str, Any]] = []
    for rec in events:
        payload = rec.get('payload') if isinstance(rec, dict) else None
        if isinstance(payload, dict):
            payloads.append(payload)
    mismatched = 0
    if len(payloads) != len(messages):
        mismatched = abs(len(payloads) - len(messages)) or 1
    else:
        for event_payload, message in zip(payloads, messages):
            for key in ('role', 'content', 'timestamp'):
                if str(event_payload.get(key) or '') != str(message.get(key) or ''):
                    mismatched += 1
                    break
    return {
        'session_ref': _session_ref(sid),
        'messages': len(messages),
        'events': len(payloads),
        'mismatched': mismatched,
        'parity_ok': mismatched == 0,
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

    mode, mode_source = _setting('CP_SESSION_EVENTS_READ')
    mode = str(mode or 'off').strip().lower()
    whitelist_raw, whitelist_source = _setting('CP_SESSION_EVENTS_READ_SESSIONS')
    write_raw, write_source = _setting('CP_SESSION_EVENTS_WRITE')
    whitelist = [str(p).strip() for p in str(whitelist_raw or '').split(',') if str(p).strip()]
    # 去重保序
    whitelist = list(dict.fromkeys(whitelist))

    read_rec = store.get('CP_SESSION_EVENTS_READ')
    started = _parse_dt(getattr(read_rec, 'updated_at', '')) if read_rec is not None else None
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
        'whitelist_source': whitelist_source,
        'started_at': started.isoformat(timespec='seconds') if started else None,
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
    print('灰度起点    : %s' % (report.get('started_at') or '（未知）'))
    if report.get('due_at'):
        print('7 天到期    : %s（已过 %s 天，还差 %s 天，窗口%s）' % (
            report.get('due_at'), report.get('elapsed_days'),
            report.get('days_remaining'),
            '已满' if report.get('window_ok') else '未满'))
    for row in report.get('sessions') or []:
        print('  会话 %s : messages=%s events=%s mismatched=%s %s' % (
            row.get('session_ref'), row.get('messages'), row.get('events'),
            row.get('mismatched'), 'ok' if row.get('parity_ok') else 'DIFF'))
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