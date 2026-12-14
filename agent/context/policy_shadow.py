# -*- coding: utf-8 -*-
"""窗口策略 shadow 判定的只读观测：把「若按新策略会怎么判」追加到 JSONL。

背景（2026-12-14 Owner 拍板「先只开 shadow 一周收集判定分布」）：
CP_CONTEXT_POLICY=shadow 原来只把判定写进 MemoryManager._last_trigger_detail
（进程内、会被下一次判定覆盖），无法回答「一周里多少轮会触发 l1/l2/l3」。
本模块只做落盘与汇总，**不改任何行为**；写入 best-effort，失败绝不拖垮消息写入/压缩判定。

口径：
- 只在 shadow 模式、且来自「会话新增消息后的压缩检查」（_maybe_request_compress）时记录；
  on/off 不写（on 的真实触发已有 context_compaction_events.jsonl），
  维护线程的重复检查不写（否则 60s 一次的快照会放大权重）；
- action 为 window_policy.decide 的原样返回值；usage_tokens 为本次判定所用 token 数
  （max(记忆窗口正文 counted, token_meter 实测)）；counted_tokens/tool_tokens 一并保留，
  方便回看「新策略比旧阈值早/晚多少触发」。

测试隔离与 compaction_metrics 同款：测试进程里未显式传 root 不写仓库 data/；
用 sys.modules.get('pytest') 判断（不读环境变量，避免 settings 零缺口扫描误报）。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

DECISIONS_REL = ("data", "maintenance", "context_policy_shadow.jsonl")
MAX_RECORDS_READ = 5000
_LOCK = threading.Lock()


def decisions_path(root: Optional[Path] = None) -> Path:
    """判定日志路径：仓库根/data/maintenance/context_policy_shadow.jsonl（测试可传 root）。"""
    base = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    return base.joinpath(*DECISIONS_REL)


def record_decision(
    decision: Dict[str, Any],
    *,
    session_id: str = "",
    mode: str = "shadow",
    usage_tokens: Any = None,
    policy: Optional[Dict[str, Any]] = None,
    counted_tokens: Any = None,
    tool_tokens: Any = None,
    source: str = "message",
    root: Optional[Path] = None,
    now: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """追加一条 shadow 判定（best-effort，永不抛）；返回写下的记录（失败返回 None）。"""
    try:
        if root is None and sys.modules.get('pytest') is not None:
            return None
        ts = float(now if now is not None else time.time())
        pol = policy or {}
        dec = decision or {}
        try:
            usage_i = int(usage_tokens if usage_tokens is not None else 0)
        except (TypeError, ValueError):
            usage_i = 0
        rec = {
            "at": ts,
            "at_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts)),
            "mode": str(mode or "shadow"),
            "session_id": str(session_id or ""),
            "action": str(dec.get("action") or "none"),
            "reasons": [str(r) for r in (dec.get("reasons") or [])],
            "usage_tokens": usage_i,
            "counted_tokens": counted_tokens,
            "tool_tokens": tool_tokens,
            "window": pol.get("window"),
            "l1": pol.get("l1"),
            "l2": pol.get("l2"),
            "l3": pol.get("l3"),
            "hard": pol.get("hard"),
            "source": str(source or "message"),
        }
        path = decisions_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _LOCK:
            with path.open('a', encoding='utf-8') as fh:
                fh.write(line)
        return rec
    except Exception:
        return None


def read_decisions(*, root: Optional[Path] = None,
                   limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """读判定日志（坏行跳过）；limit 为最近 N 条。"""
    path = decisions_path(root)
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []
    out: List[Dict[str, Any]] = []
    for line in lines[-MAX_RECORDS_READ:]:
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            out.append(doc)
    if limit is not None and int(limit) > 0:
        out = out[-int(limit):]
    return out


def summarize(records: Optional[Sequence[Dict[str, Any]]] = None, *,
              root: Optional[Path] = None,
              session_id: Optional[str] = None) -> Dict[str, Any]:
    """汇总 shadow 判定：次数/动作分布/原因/按日/会话数；可限定会话。"""
    if records is None:
        records = read_decisions(root=root)
    rows = list(records or ())
    if session_id:
        rows = [r for r in rows if str(r.get('session_id') or '') == str(session_id)]
    total = len(rows)
    by_action: Dict[str, int] = {}
    by_reason: Dict[str, int] = {}
    by_day: Dict[str, int] = {}
    sessions = set()
    would_trigger = 0
    for r in rows:
        action = str(r.get('action') or 'none')
        by_action[action] = by_action.get(action, 0) + 1
        if action in ('l1_light', 'l2_heavy', 'l3_rollover', 'hard_backstop'):
            would_trigger += 1
        for reason in (r.get('reasons') or ()):
            key = str(reason or '')
            if key:
                by_reason[key] = by_reason.get(key, 0) + 1
        day = str(r.get('at_iso') or '')[:10]
        if day:
            by_day[day] = by_day.get(day, 0) + 1
        sid = str(r.get('session_id') or '')
        if sid:
            sessions.add(sid)
    return {
        "total": total,
        "would_trigger": would_trigger,
        "by_action": by_action,
        "by_reason": by_reason,
        "by_day": by_day,
        "sessions": len(sessions),
        "first_at": (rows[0].get("at_iso") if rows else None),
        "last_at": (rows[-1].get("at_iso") if rows else None),
        "session_id": session_id or "",
        "source": "/".join(DECISIONS_REL),
    }


__all__ = [
    "DECISIONS_REL", "MAX_RECORDS_READ", "decisions_path",
    "record_decision", "read_decisions", "summarize",
]
