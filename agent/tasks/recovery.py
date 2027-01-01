"""任务台账的恢复/看护/投影重建（Phase 0/2）。

- startup_scan / watchdog_tick：把中断的 running 收敛为 blocked（只读候选，不自动恢复）；
- rebuild_projection / check_projection：从 task_events 重放任务状态投影（步骤明细不从事件重建，
  但计数器会按 steps 表重算）；用于损坏恢复与一致性检查。
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .model import now_iso, parse_iso, task_terminal
from .service import TaskService, default_db_path, get_service, truthy
from .store import TaskStore, fetch_task


def startup_scan(force: bool = True) -> Dict[str, Any]:
    """启动扫描（best-effort）：异常不外抛，返回 ok=False。"""
    try:
        return get_service().recover_startup(force_all=bool(force))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:200],
                "blocked": [], "cancelled": [], "skipped": 0}


def watchdog_tick() -> Dict[str, Any]:
    try:
        return get_service().watchdog()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:200],
                "blocked": [], "cancelled": [], "skipped": 0}


_WATCHDOG_LOCK = threading.Lock()
_WATCHDOG_STATE: Dict[str, Any] = {"thread": None, "interval": 10.0}
_WATCHDOG_STOP = threading.Event()


def start_watchdog(interval: float = 10.0) -> bool:
    """启动单守护线程：每 interval 秒 watchdog_tick；每 6 次顺带 TTL sweep。

    仅当 CP_TASK_LEDGER_ENABLED 打开时有意义（调用方保证）；重复调用不重复起线程。
    守护线程只收敛中断/过期状态，不自动恢复任务。
    """
    try:
        interval = max(1.0, float(interval))
    except (TypeError, ValueError):
        interval = 10.0
    with _WATCHDOG_LOCK:
        th = _WATCHDOG_STATE.get("thread")
        if th is not None and getattr(th, "is_alive", lambda: False)():
            return False
        _WATCHDOG_STATE["interval"] = interval
        _WATCHDOG_STOP.clear()

        def _loop() -> None:
            ticks = 0
            while not _WATCHDOG_STOP.is_set():
                if _WATCHDOG_STOP.wait(interval):
                    break
                ticks += 1
                try:
                    watchdog_tick()
                except Exception:  # noqa: BLE001
                    pass
                if ticks % 6 == 0:
                    try:
                        get_service().sweep()
                    except Exception:  # noqa: BLE001
                        pass

        th = threading.Thread(target=_loop, daemon=True, name="task-watchdog")
        th.start()
        _WATCHDOG_STATE["thread"] = th
        return True


def reset_watchdog_for_tests() -> None:
    _WATCHDOG_STOP.set()
    with _WATCHDOG_LOCK:
        _WATCHDOG_STATE["thread"] = None


def _payload(event: Dict[str, Any]) -> Dict[str, Any]:
    try:
        data = json.loads(event.get("payload") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def derive_task_state(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从 task.* 事件重放任务状态字段（纯函数）。"""
    state: Dict[str, Any] = {
        "status": "queued", "block_reason": "", "block_detail": "", "waiting_on": "[]",
        "error_code": "", "error_message": "", "result_summary": "",
        "started_at": "", "ended_at": "", "cancel_requested_at": "", "resume_count": 0,
        "updated_at": "",
    }
    for ev in events:
        etype = str(ev.get("type") or "")
        at = str(ev.get("at") or "")
        p = _payload(ev)
        state["updated_at"] = at or state["updated_at"]
        if etype == "task.created":
            state["status"] = str(ev.get("to_status") or "queued")
            state["block_reason"] = str(p.get("block_reason") or "")
            waiting = p.get("waiting_on") or []
            state["waiting_on"] = json.dumps(waiting if isinstance(waiting, list) else [], ensure_ascii=False)
            state["started_at"] = ""
            state["ended_at"] = ""
            state["resume_count"] = 0
        elif etype == "task.started":
            state["status"] = "running"
            state["block_reason"] = ""
            state["block_detail"] = ""
            state["waiting_on"] = "[]"
            state["started_at"] = at
            state["ended_at"] = ""
            state["cancel_requested_at"] = ""
        elif etype == "task.blocked":
            state["status"] = "blocked"
            state["block_reason"] = str(p.get("reason") or "")
            state["block_detail"] = str(p.get("detail") or "")[:500]
            waiting = p.get("waiting_on") or []
            state["waiting_on"] = json.dumps(waiting if isinstance(waiting, list) else [], ensure_ascii=False)
        elif etype == "task.dependency_satisfied":
            state["status"] = "queued"
            state["block_reason"] = ""
            state["block_detail"] = ""
            state["waiting_on"] = "[]"
        elif etype == "task.resumed":
            state["status"] = "running"
            state["block_reason"] = ""
            state["block_detail"] = ""
            state["waiting_on"] = "[]"
            state["resume_count"] = int(state.get("resume_count") or 0) + 1
        elif etype == "task.cancel_requested":
            state["status"] = "cancelling"
            state["cancel_requested_at"] = at
        elif etype == "task.cancelled":
            state["status"] = "cancelled"
            state["ended_at"] = at
            state["block_reason"] = ""
            state["block_detail"] = ""
            state["waiting_on"] = "[]"
            state["error_code"] = ""
            state["error_message"] = str(p.get("reason") or p.get("summary") or "")[:300]
            state["result_summary"] = str(p.get("summary") or "")[:500]
        elif etype == "task.completed":
            state["status"] = str(p.get("status") or "succeeded")
            state["ended_at"] = at
            state["result_summary"] = str(p.get("summary") or "")[:500]
            state["unresolved_failures"] = int(p.get("unresolved_failures") or 0)
            state["warnings"] = int(p.get("warnings") or 0)
            state["error_code"] = str(p.get("error_code") or "")[:64]
            state["error_message"] = str(p.get("error_message") or "")[:300]
        elif etype == "task.failed":
            state["status"] = "failed"
            state["ended_at"] = at
            state["error_code"] = str(p.get("code") or "failed")[:64]
            state["error_message"] = str(p.get("message") or "")[:300]
    return state


def _all_events(conn, task_id: str) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM task_events WHERE task_id=? ORDER BY seq ASC", (task_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def rebuild_projection(path: Optional[str] = None) -> Dict[str, Any]:
    """从 task_events 重放 tasks 状态字段，并按其 steps 表重算计数器。"""
    svc = TaskService(path or default_db_path())
    rebuilt = 0
    with svc.store.write_tx() as conn:
        ids = [str(r["task_id"]) for r in conn.execute("SELECT task_id FROM tasks").fetchall()]
        for task_id in ids:
            events = _all_events(conn, task_id)
            if not events:
                continue
            state = derive_task_state(events)
            updates = {
                "status": state["status"], "block_reason": state["block_reason"],
                "block_detail": state["block_detail"], "waiting_on": state["waiting_on"],
                "error_code": state["error_code"], "error_message": state["error_message"],
                "result_summary": state["result_summary"], "started_at": state["started_at"],
                "ended_at": state["ended_at"],
                "cancel_requested_at": state["cancel_requested_at"],
                "resume_count": state["resume_count"],
                "updated_at": state["updated_at"] or now_iso(),
            }
            svc._update_task(conn, task_id, updates, now_iso())
            rebuilt += 1
        # 第二遍：计数器（依赖子任务/依赖状态可能在第一遍刚被恢复）
        for task_id in ids:
            svc._refresh_counters(conn, task_id, now_iso())
    return {"ok": True, "rebuilt": rebuilt}


def check_projection(path: Optional[str] = None) -> Dict[str, Any]:
    """只读一致性检查：events 重放出的状态字段与 tasks 投影是否一致。"""
    svc = TaskService(path or default_db_path())
    diffs: List[Dict[str, Any]] = []
    with svc.store.read() as conn:
        ids = [str(r["task_id"]) for r in conn.execute("SELECT task_id FROM tasks").fetchall()]
        for task_id in ids:
            events = _all_events(conn, task_id)
            if not events:
                continue
            state = derive_task_state(events)
            row = fetch_task(conn, task_id) or {}
            for key in ("status", "block_reason", "error_code", "ended_at"):
                if str(row.get(key) or "") != str(state.get(key) or ""):
                    diffs.append({"task_id": task_id, "field": key,
                                  "projection": row.get(key), "events": state.get(key)})
    return {"ok": not diffs, "diffs": diffs, "diff_count": len(diffs)}
