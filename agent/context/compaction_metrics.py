# -*- coding: utf-8 -*-
"""会话压缩的可观测性：事件落盘 + 汇总指标。

过去「这次压成没成」只在进程内存事件环里（重启即空），Prometheus 的
yunshu_memory_compression_total 钩子没有调用方，四个指标一个都测不出。
本模块把每次压缩/失败的结果追加到 data/maintenance/context_compaction_events.jsonl，
并给出只读汇总（频率、节省率、失败原因分布）。写入 best-effort：失败绝不拖垮压缩。

口径：token 节省率 = 1 - 摘要 tokens / 被替换正文 tokens（两者都由调用方实测后
用 TokenCounter 计；本模块不估算）。无 before/after 样本的事件不参与节省率。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

EVENTS_REL = ("data", "maintenance", "context_compaction_events.jsonl")
MAX_EVENTS_READ = 5000
_LOCK = threading.Lock()


def events_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    return base.joinpath(*EVENTS_REL)


def record_event(event: Dict[str, Any], *, root: Optional[Path] = None,
                 now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """追加一条压缩事件（best-effort，永不抛）；返回写下的记录（失败返回 None）。"""
    try:
        # 单元测试隔离：测试进程里没有显式 root 时（经 MemoryManager 触发的路径）不写仓库 data/，
        # 避免测试把假的 empty_summary 事件混进真实指标；需要测落盘时显式传 root。
        # 【为什么用 sys.modules 而不是 PYTEST_CURRENT_TEST】直接读环境变量会被
        # settings_registry 的零缺口扫描判成「未登记的 env 读点」（CI 实测）；导入状态不涉 env。
        if root is None and sys.modules.get("pytest") is not None:
            return None
        ts = float(event.get("at") if event.get("at") is not None else (now or time.time()))
        rec = {
            "at": ts,
            "at_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts)),
            "session_id": str(event.get("session_id") or ""),
            "ok": bool(event.get("ok")),
            "reason": str(event.get("reason") or ""),
            "trigger": str(event.get("trigger") or "auto"),
            "messages": int(event.get("messages") or 0),
            "version_before": event.get("version_before"),
            "version_after": event.get("version_after"),
            "before_tokens": event.get("before_tokens"),
            "summary_tokens": event.get("summary_tokens"),
            "saved_ratio": event.get("saved_ratio"),
            "duration_ms": event.get("duration_ms"),
            "used_prefix": bool(event.get("used_prefix")),
            "source": str(event.get("source") or "memory_manager"),
        }
        path = events_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _LOCK:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        return rec
    except Exception:
        return None


def read_events(*, root: Optional[Path] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """读事件（坏行跳过）；limit 为最近 N 条。"""
    path = events_path(root)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: List[Dict[str, Any]] = []
    for line in lines[-MAX_EVENTS_READ:]:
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


def summarize(events: Optional[Sequence[Dict[str, Any]]] = None, *,
              root: Optional[Path] = None, session_id: Optional[str] = None) -> Dict[str, Any]:
    """汇总：压缩次数/成功率/节省率/触发分布/失败原因；可限定会话。"""
    if events is None:
        events = read_events(root=root)
    rows = list(events or ())
    if session_id:
        rows = [e for e in rows if str(e.get("session_id") or "") == str(session_id)]
    total = len(rows)
    ok = sum(1 for e in rows if e.get("ok"))
    failed = total - ok
    saved_ratios: List[float] = []
    before_sum = 0
    summary_sum = 0
    by_trigger: Dict[str, int] = {}
    by_reason: Dict[str, int] = {}
    for e in rows:
        trig = str(e.get("trigger") or "auto")
        by_trigger[trig] = by_trigger.get(trig, 0) + 1
        if not e.get("ok"):
            key = str(e.get("reason") or "unknown")
            by_reason[key] = by_reason.get(key, 0) + 1
        bt, st = e.get("before_tokens"), e.get("summary_tokens")
        try:
            bt_i, st_i = int(bt), int(st)
        except (TypeError, ValueError):
            continue
        if bt_i > 0 and st_i >= 0:
            before_sum += bt_i
            summary_sum += st_i
            saved_ratios.append(round(1.0 - (st_i / bt_i), 4))
    avg_ratio = round(sum(saved_ratios) / len(saved_ratios), 4) if saved_ratios else None
    return {
        "total": total,
        "ok": ok,
        "failed": failed,
        "token_savings": {
            "samples": len(saved_ratios),
            "avg_saved_ratio": avg_ratio,
            "before_tokens_sum": before_sum,
            "summary_tokens_sum": summary_sum,
            "saved_tokens_sum": max(0, before_sum - summary_sum),
        },
        "by_trigger": by_trigger,
        "failed_by_reason": by_reason,
        "last_at": (rows[-1].get("at_iso") if rows else None),
        "session_id": session_id or "",
    }


def repeat_question_rate(user_messages: Iterable[str]) -> Dict[str, Any]:
    """重复提问率（代理指标）：同会话用户消息完全重复占比（去空白/小写后比较）。"""
    seen = {}
    total = 0
    dup = 0
    for text in user_messages or ():
        norm = " ".join(str(text or "").split()).lower()
        if not norm:
            continue
        total += 1
        if norm in seen:
            dup += 1
        else:
            seen[norm] = 1
    return {"turns": total, "duplicates": dup,
            "rate": round(dup / total, 4) if total else None}


#: 「末条 assistant 像报错」的保守标记（只做代理读数，不改任何行为）
_ERROR_MARKERS = ('traceback (most recent call last)', 'error:', 'exception:', '错误：', '失败：')


def task_completion_proxy(messages: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """单会话任务完成率代理（Owner 2026-12-14 拍板先沿用；确定性、只读）。

    定义（docs/context_engineering/04 §2 的代理，业务定义仍待拍板）：
      - 末条消息是 assistant 且正文非空；
      - 末条 assistant 正文不含明显错误标记（traceback / error: / exception: / 错误： / 失败：）；
      - 同会话用户消息没有完全重复（repeat_question_rate 口径：去空白/小写后相同）。
    返回 {completed, reasons, turns, duplicates}；不调模型、不写任何文件。
    """
    rows = list(messages or ())
    user_texts = [str(m.get('content') or '') for m in rows
                  if isinstance(m, Mapping) and str(m.get('role') or '') == 'user']
    rep = repeat_question_rate(user_texts)
    reasons: List[str] = []
    last = rows[-1] if rows else None
    if not isinstance(last, Mapping) or str(last.get('role') or '') != 'assistant':
        reasons.append('last_not_assistant')
    else:
        text = str(last.get('content') or '')
        if not text.strip():
            reasons.append('empty_assistant')
        else:
            low = text.lower()
            if any(marker in low for marker in _ERROR_MARKERS):
                reasons.append('error_marker')
    if int(rep.get('duplicates') or 0) > 0:
        reasons.append('user_repeated')
    return {
        'completed': not reasons,
        'reasons': reasons,
        'turns': rep.get('turns'),
        'duplicates': rep.get('duplicates'),
    }


__all__ = [
    "EVENTS_REL", "MAX_EVENTS_READ", "events_path", "record_event",
    "read_events", "summarize", "repeat_question_rate", "task_completion_proxy",
]
