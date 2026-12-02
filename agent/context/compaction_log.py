"""压缩事件环（运行时内存，不落盘、不入库）：让"这轮压了什么/为什么失败"看得见。

【为什么需要】2026-11-29 Owner 问「为什么压缩只在面板上是一个次数」。此前一次压缩的结果
只活在三处：日志（人要翻）、黑匣子（memory_compress / memory_compress_empty）、以及
compress_now() 的返回体（只对**手动**压缩可见）。于是：自动压缩失败（空摘要/合并空）
除了面板次数不动、日志里一行 error 之外，界面上没有任何痕迹。

【口径】
  · 只在**真实执行点**记（MemoryManager._execute_compression），不在调用方各记一份 ——
    否则手动/自动两条路会写出两套；
  · 记的是**结果**，不是意图：ok=False 必须带 reason（no_messages / empty_summary /
    merge_empty / error），界面据此说"为什么没压成"，不把失败显示成"压了 0 条"；
  · 纯内存、按会话分桶、每会话最多 _MAX_PER_SESSION 条；进程重启即清空（面板显示"无记录"，
    不伪造历史）；
  · 只存计数与版本号，**不存摘要正文**（正文仍只在 summary 存储里，避免第二份真相）。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

#: 每个会话保留多少条（面板只看最近几条；留够排障即可）
_MAX_PER_SESSION = 20
#: 一次读取最多回多少条
DEFAULT_LIMIT = 5

_lock = threading.Lock()
_events: Dict[str, List[Dict[str, Any]]] = {}

#: 已知的失败原因（**界面文案的唯一来源**；新增原因要同时改这里与前端映射）
REASONS = {
    "ok": "已压缩",
    "no_messages": "没有可压缩的消息",
    "empty_summary": "摘要为空，已拒绝落盘",
    "merge_empty": "与旧摘要合并为空，已保留旧摘要",
    "error": "执行异常",
}


def record(session_id: Any, *, ok: bool, reason: str = "ok",
           version_before: Optional[int] = None, version_after: Optional[int] = None,
           messages: int = 0, scope: str = "", used_prefix: Optional[bool] = None,
           trigger: str = "auto") -> Dict[str, Any]:
    """记一条压缩结果（永不抛；失败原因必须是 REASONS 里的键，否则归 error）。"""
    key = str(session_id or "")
    reason = reason if reason in REASONS else "error"
    event = {
        "ts": time.time(),
        "ok": bool(ok),
        "reason": reason,
        "version_before": (int(version_before) if version_before is not None else None),
        "version_after": (int(version_after) if version_after is not None else None),
        "messages": int(messages or 0),
        "scope": str(scope or ""),
        "used_prefix": (bool(used_prefix) if used_prefix is not None else None),
        "trigger": "manual" if str(trigger or "") == "manual" else "auto",
    }
    try:
        with _lock:
            bucket = _events.setdefault(key, [])
            bucket.append(event)
            if len(bucket) > _MAX_PER_SESSION:
                del bucket[: len(bucket) - _MAX_PER_SESSION]
    except Exception:  # noqa: BLE001 读数失败绝不影响压缩
        pass
    return event


def recent(session_id: Any, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
    """最近几条（**新→旧**；没有记录返回空表，不伪造）。"""
    key = str(session_id or "")
    try:
        with _lock:
            rows = list(_events.get(key) or [])
    except Exception:  # noqa: BLE001
        return []
    try:
        n = max(1, min(int(limit), _MAX_PER_SESSION))
    except (TypeError, ValueError):
        n = DEFAULT_LIMIT
    return list(reversed(rows[-n:]))


def recent_failures(*, within_sec: float = 3600.0,
                    limit: int = 20) -> List[Dict[str, Any]]:
    """最近 **失败** 的压缩（每个会话只取最新一条；新→旧）。

    【为什么不是 recent 的过滤版】recent 按会话取，报警器等「全局看板」没有会话
    上下文；而失败是**事件**，重复失败的同一会话只该提醒一次（键按会话稳定，
    重复上报只会 count+1，不会刷屏）。返回值里带上 session_id 供调用方组键。

    【事件语义】环是纯内存的：进程重启后这里为空 ⇒ 调用方应把该源当「没有候选」，
    这与「恢复」不是一回事 —— 告警详情里要如实写「事件型，重启后不再显示」。
    """
    try:
        window = max(0.0, float(within_sec))
    except (TypeError, ValueError):
        window = 0.0
    try:
        cap = max(1, int(limit))
    except (TypeError, ValueError):
        cap = DEFAULT_LIMIT
    cutoff = time.time() - window
    out: List[Dict[str, Any]] = []
    try:
        with _lock:
            for session_id, bucket in _events.items():
                for event in reversed(bucket):
                    if event.get("ok"):
                        continue
                    if float(event.get("ts") or 0.0) < cutoff:
                        break
                    out.append(dict(event, session_id=session_id))
                    break
    except Exception:  # noqa: BLE001 读数失败绝不影响压缩
        return []
    out.sort(key=lambda item: float(item.get("ts") or 0.0), reverse=True)
    return out[:cap]


def reset(session_id: Any = None) -> None:
    """清空（测试与"换会话"用）；None = 全部。"""
    try:
        with _lock:
            if session_id is None:
                _events.clear()
            else:
                _events.pop(str(session_id or ""), None)
    except Exception:  # noqa: BLE001
        pass


__all__ = ["MAX_PER_SESSION", "DEFAULT_LIMIT", "REASONS", "record", "recent",
           "recent_failures", "reset"]

#: 别名（给测试/调用方读上界）
MAX_PER_SESSION = _MAX_PER_SESSION
