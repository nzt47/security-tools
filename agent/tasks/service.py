"""会话任务台账服务（Phase 0/1）。

设计见 docs/plan/2027-01-01-会话任务管理重构方案.md。
- TaskService：create/start/block/resume/cancel/finish_cancel/complete/fail/step_*/reconcile/heartbeat；
- 所有写命令：SQLite 单事务 + commands(cmd_id) 重放 + expected_version CAS（可选）+ savepoint 回滚；
- 任务状态唯一事实源是 task_events；tasks/steps/deps 是同事务投影；
- 开关 CP_TASK_LEDGER_ENABLED 默认关（关闭时挂接方不调用本服务）；
- 默认不自动恢复：recover_startup() 只把上次 running 收敛为 blocked(process_lost/needs_reconcile)，
  恢复由显式 resume() 触发。
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import model
from .model import (
    BLOCK_REASONS, BLOCK_TTL_REASONS, DEFAULT_BLOCKED_TTL_SEC, DEFAULT_LEASE_SEC,
    DEFAULT_QUEUE_TTL_SEC, ERROR_CLASSES, HARD_MAX_PROMPT_CHARS, MAX_DEPS,
    MAX_ERROR_MESSAGE, MAX_EVENT_PAYLOAD_BYTES, MAX_PROMPT_PREVIEW, MAX_RESULT_SUMMARY,
    MAX_STEP_PREVIEW, MAX_STEPS_PER_TASK, MAX_TITLE, STEP_STATUSES, TASK_STATUSES,
    TERMINAL_STATUSES, TaskError, clip, hash_text, now_iso, parse_iso, preview,
    task_terminal, waiting_on_list,
)
from .store import (
    StoreUnavailable, TaskStore, fetch_events, fetch_step, fetch_steps, fetch_task,
    next_event_seq, rows_to_dicts,
)

ENABLED_ENV = "CP_TASK_LEDGER_ENABLED"
DB_ENV = "CP_TASKS_DB"
SESSION_SERIAL_ENV = "CP_TASK_SESSION_SERIAL"

_TASK_UPDATE_COLUMNS = frozenset((
    "status", "block_reason", "block_detail", "waiting_on", "current_step_id",
    "version", "resume_count", "unresolved_failures", "warnings", "result_summary",
    "error_code", "error_message", "started_at", "ended_at", "updated_at",
    "heartbeat_at", "cancel_requested_at", "trace_id", "title",
))

_CURRENT_TASK: contextvars.ContextVar = contextvars.ContextVar("yunshu_task_id", default="")
_CURRENT_TRACE: contextvars.ContextVar = contextvars.ContextVar("yunshu_task_trace", default="")
_CURRENT_KIND: contextvars.ContextVar = contextvars.ContextVar("yunshu_task_kind", default="")


def bind_kind(kind: str):
    """绑定本线程接下来创建的任务类型（user/inbox/scheduled/goal_round/resume）。"""
    return _CURRENT_KIND.set(str(kind or ""))


def reset_kind(token) -> None:
    try:
        _CURRENT_KIND.reset(token)
    except Exception:  # noqa: BLE001
        try:
            _CURRENT_KIND.set("")
        except Exception:  # noqa: BLE001
            pass


def current_kind() -> str:
    try:
        return str(_CURRENT_KIND.get() or "")
    except Exception:  # noqa: BLE001
        return ""

_DEFAULT_LOCK = threading.RLock()
_DEFAULT_SERVICE: Optional["TaskService"] = None

#: 任务 id -> 当前执行器的中止回调（ToolCallingService.abort 等）；cancel 提交后触发
_ABORT_HOOKS: Dict[str, Any] = {}
_ABORT_LOCK = threading.Lock()


def register_abort(task_id: str, fn) -> bool:
    """把一个中止回调挂到任务上（当前 run）；返回是否登记成功。"""
    if not str(task_id or "").strip() or not callable(fn):
        return False
    with _ABORT_LOCK:
        _ABORT_HOOKS[str(task_id)] = fn
    return True


def unregister_abort(task_id: str, fn=None) -> None:
    """注销任务的中止回调（传 fn 时只在仍是同一回调时注销）。"""
    with _ABORT_LOCK:
        cur = _ABORT_HOOKS.get(str(task_id or ""))
        if cur is not None and (fn is None or cur is fn):
            _ABORT_HOOKS.pop(str(task_id or ""), None)


def _trigger_abort(task_id: str) -> None:
    try:
        with _ABORT_LOCK:
            fn = _ABORT_HOOKS.get(str(task_id or ""))
        if callable(fn):
            fn()
    except Exception:  # noqa: BLE001 中止回调故障不得影响取消命令落账
        pass


#: resume 执行器（由 plugins/chat.py 启动期注入；agent 层不反向 import plugins）
_RESUME_RUNNER = None
_RESUME_LOCK = threading.Lock()


def register_resume_runner(fn) -> bool:
    """注入任务恢复执行器 fn(task_id, session_id, prompt, turn_id)。"""
    global _RESUME_RUNNER
    with _RESUME_LOCK:
        if fn is not None and not callable(fn):
            return False
        _RESUME_RUNNER = fn
        return True


def resume_runner_available() -> bool:
    with _RESUME_LOCK:
        return callable(_RESUME_RUNNER)


def launch_task_resume(task_id: str, session_id: str, prompt: str, turn_id: str = "") -> Dict[str, Any]:
    """后台线程执行显式恢复（不阻塞 HTTP 请求）；恢复失败只写审计。"""
    with _RESUME_LOCK:
        runner = _RESUME_RUNNER
    if not callable(runner):
        return {"started": False, "code": "runner_unavailable"}
    if not str(prompt or "").strip():
        return {"started": False, "code": "no_prompt"}
    tid = str(task_id or "")
    sid = str(session_id or "")
    tid_turn = str(turn_id or "")

    def _run() -> None:
        try:
            runner(tid, sid, str(prompt), tid_turn)
        except Exception as exc:  # noqa: BLE001 runner 崩溃不拖垮服务
            _audit("task.resume.runner_failed", {
                "task_id": tid, "error": type(exc).__name__ + ": " + str(exc)[:160],
            }, "error")

    try:
        thread = threading.Thread(target=_run, daemon=True,
                                  name="task-resume-%s" % (tid[:8] or "task"))
        thread.start()
    except Exception:  # noqa: BLE001
        return {"started": False, "code": "thread_start_failed"}
    return {"started": True, "task_id": tid}


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    """任务台账总开关（CP_TASK_LEDGER_ENABLED=1/true/yes/on 才开；缺省关）。"""
    return truthy(os.environ.get(ENABLED_ENV, ""))


def default_db_path() -> str:
    override = str(os.environ.get(DB_ENV, "") or "").strip()
    if override:
        return override
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "data", "tasks.db")


def _audit(action: str, payload: Dict[str, Any], status: str = "ok") -> None:
    """审计镜像（best-effort；失败不影响任务台账与主链路）。"""
    try:
        from agent.audit.facade import audit as _audit_facade
        _audit_facade.record(
            action, subject="tasks", payload=dict(payload), status=status)
    except Exception:  # noqa: BLE001
        pass


def bind_task(task_id: str, trace_id: str = ""):
    """绑定当前线程/异步上下文的任务 id（返回 token，配合 reset_task 还原）。"""
    token = (_CURRENT_TASK.set(str(task_id or "")), _CURRENT_TRACE.set(str(trace_id or "")))
    return token


def reset_task(token) -> None:
    if not token:
        return
    try:
        t1, t2 = token
        _CURRENT_TASK.reset(t1)
        _CURRENT_TRACE.reset(t2)
    except Exception:  # noqa: BLE001
        try:
            _CURRENT_TASK.set("")
            _CURRENT_TRACE.set("")
        except Exception:  # noqa: BLE001
            pass


def current_task_id() -> str:
    try:
        return str(_CURRENT_TASK.get() or "")
    except Exception:  # noqa: BLE001
        return ""


def current_trace_id() -> str:
    try:
        return str(_CURRENT_TRACE.get() or "")
    except Exception:  # noqa: BLE001
        return ""


class TaskService:
    def __init__(
        self,
        path: Optional[str] = None,
        *,
        lease_seconds: float = DEFAULT_LEASE_SEC,
        queue_ttl_seconds: float = DEFAULT_QUEUE_TTL_SEC,
        blocked_ttl_seconds: float = DEFAULT_BLOCKED_TTL_SEC,
        serialize_sessions: Optional[bool] = None,
        clock=None,
    ):
        self.store = TaskStore(path or default_db_path())
        self.store.init_schema()
        self.lease_seconds = float(lease_seconds)
        self.queue_ttl_seconds = float(queue_ttl_seconds)
        self.blocked_ttl_seconds = float(blocked_ttl_seconds)
        if serialize_sessions is None:
            serialize_sessions = truthy(os.environ.get(SESSION_SERIAL_ENV, ""))
        self.serialize_sessions = bool(serialize_sessions)
        self._clock = clock

    # ── 时间/视图 ──────────────────────────────────────────────
    def _now_dt(self) -> datetime:
        if callable(self._clock):
            value = self._clock()
            if isinstance(value, datetime):
                return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return datetime.now(timezone.utc)

    def _now(self) -> str:
        return self._now_dt().isoformat(timespec="seconds")

    @staticmethod
    def _view(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        out = dict(row)
        out["waiting_on"] = waiting_on_list(out.get("waiting_on"))
        return out

    @staticmethod
    def _step_view(row: Dict[str, Any]) -> Dict[str, Any]:
        return dict(row)

    def _is_stale(self, task: Dict[str, Any], now: Optional[datetime] = None) -> bool:
        if str(task.get("status") or "") not in ("running", "cancelling"):
            return False
        hb = parse_iso(task.get("heartbeat_at")) or parse_iso(task.get("updated_at"))
        if hb is None:
            return True
        current = now or self._now_dt()
        return (current - hb).total_seconds() > self.lease_seconds

    # ── 命令入口（幂等 + CAS + savepoint） ─────────────────────
    def _command(
        self,
        cmd_id: str,
        task_id: str,
        apply_fn,
        *,
        actor: str = "runner",
        expected_version: Optional[int] = None,
        command_name: str = "",
    ) -> Dict[str, Any]:
        cid = str(cmd_id or "").strip() or ("cmd_" + uuid.uuid4().hex)
        with self.store.write_tx() as conn:
            hit = conn.execute("SELECT result FROM commands WHERE cmd_id=?", (cid,)).fetchone()
            if hit is not None:
                res = json.loads(hit["result"])
                res["replayed"] = True
                return res
            conn.execute("SAVEPOINT task_cmd")
            now = self._now()
            try:
                task = fetch_task(conn, task_id)
                if task is not None and expected_version is not None:
                    if int(task["version"]) != int(expected_version):
                        raise TaskError(
                            "version_conflict",
                            "任务版本已变化（当前 %d）" % int(task["version"]), 409)
                res = apply_fn(conn, task, now)
                res = dict(res or {})
                res.setdefault("ok", True)
                res["task_id"] = str(task_id)
                res["cmd_id"] = cid
            except TaskError as exc:
                conn.execute("ROLLBACK TO task_cmd")
                res = {
                    "ok": False, "code": exc.code, "error": exc.message,
                    "task_id": str(task_id), "cmd_id": cid,
                }
                try:
                    cur = fetch_task(conn, task_id)
                    if cur is not None:
                        res["current_status"] = cur.get("status")
                        res["current_version"] = int(cur.get("version") or 0)
                except Exception:  # noqa: BLE001
                    pass
            conn.execute("RELEASE task_cmd")
            conn.execute(
                "INSERT INTO commands(cmd_id, task_id, result, created_at) VALUES(?,?,?,?)",
                (cid, str(task_id), json.dumps(res, ensure_ascii=False, default=str), now),
            )
        audit_payload = {
            "task_id": str(task_id), "cmd_id": cid, "command": command_name or "",
            "actor": str(actor or ""), "ok": bool(res.get("ok")),
            "code": str(res.get("code") or ""), "status": str(res.get("status") or ""),
            "version": res.get("version"),
        }
        _audit("task.command" if res.get("ok") else "task.command_rejected",
               audit_payload, "ok" if res.get("ok") else "denied")
        return res

    # ── 更新/事件助手 ─────────────────────────────────────────
    @staticmethod
    def _update_task(conn: sqlite3.Connection, task_id: str, updates: Dict[str, Any], now: str) -> None:
        sets: List[str] = []
        values: List[Any] = []
        for key, value in updates.items():
            if key not in _TASK_UPDATE_COLUMNS:
                continue
            sets.append(key + "=?")
            values.append(value)
        if not sets:
            return
        sets.append("updated_at=?")
        values.append(now)
        values.append(str(task_id))
        conn.execute("UPDATE tasks SET " + ", ".join(sets) + " WHERE task_id=?", values)

    def _append_event(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        etype: str,
        actor: str,
        from_status: str,
        to_status: str,
        payload: Dict[str, Any],
        at: str,
    ) -> int:
        seq = next_event_seq(conn, task_id)
        data = dict(payload or {})
        text = json.dumps(data, ensure_ascii=False, default=str)
        if len(text.encode("utf-8")) > MAX_EVENT_PAYLOAD_BYTES:
            data = {"truncated": True, "preview": text[:2000]}
            text = json.dumps(data, ensure_ascii=False, default=str)
        conn.execute(
            "INSERT INTO task_events(task_id, seq, type, at, actor, from_status, to_status, payload) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (str(task_id), seq, str(etype), at, str(actor or "system"),
             str(from_status or ""), str(to_status or ""), text),
        )
        return seq

    # ── 计数/依赖/中断链上下文 ─────────────────────────────────
    @staticmethod
    def _deps(conn: sqlite3.Connection, task_id: str) -> List[Dict[str, Any]]:
        rows = conn.execute(
            "SELECT depends_on, on_failure FROM deps WHERE task_id=? ORDER BY depends_on",
            (str(task_id),),
        ).fetchall()
        return rows_to_dicts(rows)

    def _counters(self, conn: sqlite3.Connection, task_id: str) -> Dict[str, int]:
        tid = str(task_id or "")
        step_rows = conn.execute(
            "SELECT status, error_class, error_message, resolved_by FROM steps WHERE task_id=?",
            (tid,),
        ).fetchall()
        unresolved = 0
        warnings = 0
        for s in step_rows:
            if s["status"] not in ("failed", "uncertain"):
                continue
            if str(s["resolved_by"] or "").strip():
                continue
            if str(s["error_class"] or "") == "warning":
                warnings += 1
            else:
                unresolved += 1
        children = conn.execute(
            "SELECT status FROM tasks WHERE parent_task_id=?", (tid,),
        ).fetchall()
        failed_children = sum(1 for c in children if c["status"] in ("partial", "failed", "cancelled"))
        pending_children = sum(1 for c in children if c["status"] in ("queued", "running", "blocked", "cancelling"))
        cont = conn.execute(
            "SELECT t.status FROM deps d JOIN tasks t ON t.task_id=d.depends_on "
            "WHERE d.task_id=? AND d.on_failure='continue'", (tid,),
        ).fetchall()
        continue_failed = sum(1 for d in cont if d["status"] in ("partial", "failed", "cancelled"))
        has_uncertain = any(s["status"] == "uncertain" for s in step_rows)
        running_steps = sum(1 for s in step_rows if s["status"] == "running")
        return {
            "unresolved": unresolved, "warnings": warnings,
            "failed_children": failed_children, "pending_children": pending_children,
            "continue_failed_deps": continue_failed,
            "has_uncertain": 1 if has_uncertain else 0,
            "running_steps": running_steps,
        }

    def _refresh_counters(self, conn: sqlite3.Connection, task_id: str, now: str) -> None:
        c = self._counters(conn, task_id)
        total = c["unresolved"] + c["failed_children"] + c["continue_failed_deps"]
        conn.execute(
            "UPDATE tasks SET unresolved_failures=?, warnings=?, updated_at=? WHERE task_id=?",
            (int(total), int(c["warnings"]), now, str(task_id)),
        )

    def _interrupted_chain(self, conn: sqlite3.Connection, task_id: str) -> int:
        task = fetch_task(conn, task_id)
        if task is None:
            return 0
        own = 0
        for ev in fetch_events(conn, task_id, 0, 1000):
            if ev["type"] != "task.blocked":
                continue
            try:
                payload = json.loads(ev["payload"] or "{}")
            except Exception:  # noqa: BLE001
                continue
            if str(payload.get("reason") or "") == "process_lost":
                own += 1
        prior = 0
        rows = conn.execute(
            "SELECT task_id, status, block_reason, created_at FROM tasks "
            "WHERE session_id=? AND created_at < ? ORDER BY created_at DESC, task_id DESC",
            (task["session_id"], task["created_at"]),
        ).fetchall()
        for row in rows:
            if row["status"] == "blocked" and row["block_reason"] == "process_lost":
                prior += 1
            else:
                break
        return own + prior

    def _ctx(self, conn: sqlite3.Connection, task: Dict[str, Any], now: str) -> Dict[str, Any]:
        counters = self._counters(conn, task["task_id"])
        deps = self._deps(conn, task["task_id"])
        dep_rows = []
        for d in deps:
            t = fetch_task(conn, d["depends_on"])
            dep_rows.append((t, d["on_failure"]))
        deps_settled = all(t is not None and task_terminal(t["status"]) for t, _ in dep_rows)
        deps_satisfied = all(
            t is not None and (
                t["status"] == "succeeded"
                or (task_terminal(t["status"]) and policy == "continue")
            )
            for t, policy in dep_rows
        )
        # 同会话并发：serialize_sessions 决定是否拦截（保持原有口径：仅当前任务不是 subagent
        # 时才查其它 running/cancelling）；拦截关闭时仍观测非子代理任务之间的冲突
        # （task.concurrent_conflict，见设计 §2.3「Phase 1 只观测不改行为」）。
        kind_value = str(task.get("kind") or "")
        session_busy = False
        if self.serialize_sessions and kind_value != "subagent":
            row = conn.execute(
                "SELECT task_id FROM tasks WHERE session_id=? AND status IN ('running','cancelling') "
                "AND task_id<>? LIMIT 1",
                (task["session_id"], task["task_id"]),
            ).fetchone()
            session_busy = row is not None
        other_running_id = ""
        if kind_value != "subagent":
            # 子代理子任务与父任务在同一 session 下并发是常态，不计入同会话冲突观测；
            # 冲突只统计非子代理任务（手工回合 / 收件箱投递 / 计划 / goal / resume）。
            other_row = conn.execute(
                "SELECT task_id FROM tasks WHERE session_id=? AND status IN ('running','cancelling') "
                "AND task_id<>? AND kind<>'subagent' LIMIT 1",
                (task["session_id"], task["task_id"]),
            ).fetchone()
            other_running_id = str(other_row["task_id"]) if other_row is not None else ""
        return {
            "now": now,
            "deps_satisfied": bool(deps_satisfied),
            "deps_settled": bool(deps_settled),
            "session_busy": bool(session_busy),
            "other_running_task_id": other_running_id,
            "chain": self._interrupted_chain(conn, task["task_id"]),
            "unresolved": counters["unresolved"],
            "warnings": counters["warnings"],
            "failed_children": counters["failed_children"],
            "pending_children": counters["pending_children"],
            "continue_failed_deps": counters["continue_failed_deps"],
            "has_uncertain": bool(counters["has_uncertain"]),
            "running_steps": counters["running_steps"],
        }

    def _task_cmd(
        self,
        conn: sqlite3.Connection,
        task: Dict[str, Any],
        cmd: str,
        payload: Dict[str, Any],
        now: str,
        *,
        actor: str = "runner",
        propagate: bool = True,
    ) -> Dict[str, Any]:
        fresh = fetch_task(conn, task["task_id"])
        if fresh is None:
            raise TaskError("not_found", "任务不存在：%s" % task["task_id"], 404)
        ctx = self._ctx(conn, fresh, now)
        decision = model.decide(fresh, cmd, payload, ctx)
        updates = dict(decision["updates"])
        new_version = int(fresh["version"]) + 1
        updates["version"] = new_version
        self._update_task(conn, fresh["task_id"], updates, now)
        new_status = str(updates.get("status") or fresh["status"])
        for ev in decision["events"]:
            self._append_event(
                conn, fresh["task_id"], ev["type"], actor,
                fresh["status"], new_status, ev.get("payload") or {}, now)
        self._refresh_counters(conn, fresh["task_id"], now)
        if propagate and task_terminal(new_status):
            self._propagate_dependencies(conn, fresh["task_id"], now)
        out = dict(decision["result"])
        out.setdefault("status", new_status)
        out["version"] = new_version
        if cmd == "start":
            other_id = str(ctx.get("other_running_task_id") or "")
            if other_id:
                out["concurrent_conflict"] = other_id
        return out

    def _evaluate_task_dependency(self, conn: sqlite3.Connection, task_id: str, now: str) -> bool:
        """按依赖终态结算一个 queued/blocked(dependency) 任务；返回它是否变成了终态。"""
        task = fetch_task(conn, task_id)
        if task is None or task["status"] not in ("queued", "blocked"):
            return False
        if task["status"] == "blocked" and str(task.get("block_reason") or "") != "dependency":
            return False
        deps = self._deps(conn, task_id)
        if not deps:
            return False
        states: List[Tuple[str, str, str]] = []
        for d in deps:
            dep = fetch_task(conn, d["depends_on"])
            if dep is None:
                states.append((d["depends_on"], "missing", d["on_failure"]))
            else:
                states.append((d["depends_on"], str(dep["status"]), d["on_failure"]))
        if any(not task_terminal(st) for _, st, _ in states if st != "missing"):
            return False
        if any(st == "missing" for _, st, _ in states):
            # 依赖任务不存在：按失败传播
            if task["status"] == "queued" or task["status"] == "blocked":
                self._task_cmd(conn, task, "fail", {
                    "code": "dependency_failed", "message": "依赖任务不存在"},
                    now, actor="system", propagate=False)
                return True
            return False
        bad = next((s for s in states if s[1] != "succeeded"), None)
        if bad is not None and bad[2] == "fail_parent":
            if task["status"] == "blocked" and str(task.get("block_reason") or "") == "dependency":
                # blocked(dependency) 直接 fail 允许（decide 的 fail 允许 blocked）
                pass
            self._task_cmd(conn, task, "fail", {
                "code": "dependency_failed",
                "message": "依赖未成功：%s（%s）" % (bad[0], bad[1])},
                now, actor="system", propagate=False)
            return True
        if task["status"] == "blocked":
            self._task_cmd(conn, task, "dependency_settled", {}, now,
                           actor="system", propagate=False)
        return False

    def _propagate_dependencies(self, conn: sqlite3.Connection, finished_task_id: str, now: str) -> None:
        queue: List[str] = [str(finished_task_id)]
        seen = set()
        while queue:
            dep_id = queue.pop(0)
            if dep_id in seen:
                continue
            seen.add(dep_id)
            rows = conn.execute(
                "SELECT task_id FROM deps WHERE depends_on=?", (dep_id,),
            ).fetchall()
            for row in rows:
                dependent_id = row["task_id"]
                before = fetch_task(conn, dependent_id)
                if before is None:
                    continue
                if before["status"] not in ("queued", "blocked"):
                    continue
                terminal_now = self._evaluate_task_dependency(conn, dependent_id, now)
                if terminal_now:
                    queue.append(dependent_id)

    # ── 创建 ─────────────────────────────────────────────────
    def create(
        self,
        *,
        session_id: str,
        prompt: str,
        turn_id: str = "",
        kind: str = "user",
        task_id: str = "",
        parent_task_id: str = "",
        goal_id: str = "",
        retry_of: str = "",
        depends_on: Sequence[str] = (),
        on_failure: str = "fail_parent",
        title: str = "",
        trace_id: str = "",
        cmd_id: str = "",
        actor: str = "user",
        deadline_at: str = "",
    ) -> Dict[str, Any]:
        tid = str(task_id or "").strip() or ("t_" + uuid.uuid4().hex[:16])
        cid = str(cmd_id or "").strip() or ("create_" + tid)
        deps: List[str] = []
        for d in (depends_on or ()):
            s = str(d or "").strip()
            if s and s not in deps:
                deps.append(s)

        def apply(conn, _task, now):
            if fetch_task(conn, tid) is not None:
                raise TaskError("duplicate_task", "任务已存在：%s" % tid, 409)
            sid = str(session_id or "").strip()
            if not sid:
                raise TaskError("invalid_session", "session_id 不能为空")
            text = str(prompt if prompt is not None else "")
            if not text.strip():
                raise TaskError("empty_input", "任务描述不能为空", 400)
            if len(text) > HARD_MAX_PROMPT_CHARS:
                raise TaskError("input_too_long", "任务描述超过硬上限", 413)
            if on_failure not in ("fail_parent", "continue"):
                raise TaskError("invalid_on_failure", "on_failure 必须是 fail_parent 或 continue")
            if len(deps) > MAX_DEPS:
                raise TaskError("too_many_deps", "依赖最多 %d 项" % MAX_DEPS)
            if parent_task_id:
                parent = fetch_task(conn, str(parent_task_id))
                if parent is None:
                    raise TaskError("parent_not_found", "父任务不存在：%s" % parent_task_id, 404)
                if str(parent_task_id) == tid:
                    raise TaskError("dependency_cycle", "任务不能成为自己的父任务")
            for d in deps:
                if d == tid:
                    raise TaskError("dependency_cycle", "任务不能依赖自己")
                if fetch_task(conn, d) is None:
                    raise TaskError("dependency_unknown", "依赖任务不存在：%s" % d)
            if deps and self._dep_cycle(conn, tid, deps):
                raise TaskError("dependency_cycle", "依赖成环")
            root = tid
            if parent_task_id:
                parent = fetch_task(conn, str(parent_task_id))
                root = str((parent or {}).get("root_task_id") or tid)
            title_text = clip(title or text.strip().splitlines()[0] if (title or text.strip()) else "", MAX_TITLE)
            preview_text = clip(text, MAX_PROMPT_PREVIEW)
            digest = hash_text(text)
            status = "queued"
            block_reason = ""
            waiting: List[str] = []
            unmet = []
            for d in deps:
                dep = fetch_task(conn, d)
                if dep is None:
                    unmet.append(d)
                elif dep["status"] == "succeeded":
                    pass
                elif task_terminal(dep["status"]) and on_failure == "continue":
                    pass
                else:
                    unmet.append(d)
            if unmet:
                status = "blocked"
                block_reason = "dependency"
                waiting = unmet
            row = {
                "task_id": tid, "session_id": sid, "turn_id": str(turn_id or ""),
                "parent_task_id": str(parent_task_id or ""), "root_task_id": root,
                "retry_of": str(retry_of or ""), "goal_id": str(goal_id or ""),
                "kind": clip(kind or "user", 32), "title": title_text,
                "prompt_preview": preview_text, "input_hash": digest, "status": status,
                "block_reason": block_reason,
                "block_detail": ("等待依赖：" + ", ".join(unmet)) if unmet else "",
                "waiting_on": json.dumps(waiting, ensure_ascii=False),
                "current_step_id": "", "version": 1, "resume_count": 0,
                "unresolved_failures": 0, "warnings": 0, "result_summary": "",
                "error_code": "", "error_message": "", "trace_id": str(trace_id or ""),
                "created_at": now, "started_at": "", "ended_at": "", "updated_at": now,
                "heartbeat_at": "", "deadline_at": str(deadline_at or ""),
                "cancel_requested_at": "",
            }
            cols = ", ".join(row.keys())
            marks = ", ".join(["?"] * len(row))
            conn.execute("INSERT INTO tasks(" + cols + ") VALUES(" + marks + ")", list(row.values()))
            for d in deps:
                conn.execute(
                    "INSERT OR IGNORE INTO deps(task_id, depends_on, on_failure) VALUES(?,?,?)",
                    (tid, d, on_failure),
                )
            self._append_event(conn, tid, "task.created", actor, "", status, {
                "session_id": sid, "turn_id": row["turn_id"], "kind": row["kind"],
                "parent_task_id": row["parent_task_id"], "goal_id": row["goal_id"],
                "trace_id": row["trace_id"], "depends_on": deps, "on_failure": on_failure,
                "block_reason": block_reason, "waiting_on": waiting,
            }, now)
            if deps:
                self._evaluate_task_dependency(conn, tid, now)
            final = fetch_task(conn, tid)
            return {
                "ok": True, "task_id": tid, "status": final["status"],
                "version": int(final["version"]),
            }

        result = self._command(cid, tid, apply, actor=actor, command_name="create")
        return result

    @staticmethod
    def _dep_cycle(conn: sqlite3.Connection, task_id: str, deps: Sequence[str]) -> bool:
        stack = list(deps)
        seen = set()
        while stack:
            cur = stack.pop()
            if cur == task_id:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            rows = conn.execute("SELECT depends_on FROM deps WHERE task_id=?", (cur,)).fetchall()
            stack.extend(str(r["depends_on"]) for r in rows)
        return False

    # ── 任务命令 ─────────────────────────────────────────────
    def _task_command(self, task_id: str, cmd: str, payload: Dict[str, Any], *,
                      cmd_id: str = "", expected_version: Optional[int] = None,
                      actor: str = "runner") -> Dict[str, Any]:
        def apply(conn, task, now):
            if task is None:
                raise TaskError("not_found", "任务不存在：%s" % task_id, 404)
            if expected_version is not None and int(task["version"]) != int(expected_version):
                raise TaskError("version_conflict",
                                "任务版本已变化（当前 %d）" % int(task["version"]), 409)
            return self._task_cmd(conn, task, cmd, payload, now, actor=actor)

        return self._command(cmd_id, task_id, apply, actor=actor,
                             expected_version=None, command_name=cmd)

    def start(self, task_id: str, *, cmd_id: str = "", expected_version: Optional[int] = None,
              actor: str = "runner") -> Dict[str, Any]:
        res = self._task_command(task_id, "start", {}, cmd_id=cmd_id,
                                  expected_version=expected_version, actor=actor)
        other_id = str(res.get("concurrent_conflict") or "")
        if res.get("ok") and other_id:
            try:
                cur = self.get_task(task_id) or {}
                _audit("task.concurrent_conflict", {
                    "task_id": str(task_id),
                    "session_id": str(cur.get("session_id") or ""),
                    "other_task_id": other_id,
                    "serialize_sessions": bool(self.serialize_sessions),
                }, "warning")
            except Exception:  # noqa: BLE001 观测失败不影响 start
                pass
        return res

    def block(self, task_id: str, reason: str, *, detail: str = "",
              waiting_on: Optional[Sequence[str]] = None, cmd_id: str = "",
              expected_version: Optional[int] = None, actor: str = "runner") -> Dict[str, Any]:
        return self._task_command(task_id, "block", {
            "reason": reason, "detail": detail, "waiting_on": list(waiting_on or []),
        }, cmd_id=cmd_id, expected_version=expected_version, actor=actor)

    def resume(self, task_id: str, *, confirm_crash_loop: bool = False,
               cmd_id: str = "", expected_version: Optional[int] = None,
               actor: str = "user") -> Dict[str, Any]:
        return self._task_command(task_id, "resume", {
            "confirm_crash_loop": bool(confirm_crash_loop),
        }, cmd_id=cmd_id, expected_version=expected_version, actor=actor)

    def cancel(self, task_id: str, *, reason: str = "user_cancel", cmd_id: str = "",
               expected_version: Optional[int] = None, actor: str = "user",
               cascade: bool = True) -> Dict[str, Any]:
        res = self._task_command(task_id, "cancel", {"reason": reason}, cmd_id=cmd_id,
                                 expected_version=expected_version, actor=actor)
        if res.get("ok") and res.get("status") == "cancelling":
            _trigger_abort(task_id)
        if res.get("ok") and cascade and res.get("status") in ("cancelling", "cancelled"):
            self._cascade_cancel_children(task_id, reason)
        if res.get("ok"):
            self._discard_inbox_item(task_id, reason)
        return res

    def _discard_inbox_item(self, task_id: str, reason: str) -> None:
        """取消 queued 收件箱任务时反向撤下对应条目（避免取消后仍被 drainer 投递）；fail-soft。"""
        try:
            task = self.get_task(str(task_id)) or {}
            if str(task.get("kind") or "") != "inbox":
                return
            from agent.session_inbox import discard_by_task
            discard_by_task(str(task.get("session_id") or ""), str(task_id), reason=reason)
        except Exception:  # noqa: BLE001
            pass

    def finish_cancel(self, task_id: str, *, summary: str = "", cmd_id: str = "",
                      actor: str = "runner") -> Dict[str, Any]:
        res = self._task_command(task_id, "finish_cancel", {
            "summary": summary, "reason": "finished_cancel",
        }, cmd_id=cmd_id, actor=actor)
        if res.get("ok"):
            self._mark_running_steps_cancelled(task_id)
        return res

    def complete(self, task_id: str, *, delivered: bool = True, summary: str = "",
                 cmd_id: str = "", expected_version: Optional[int] = None,
                 actor: str = "runner") -> Dict[str, Any]:
        if not delivered:
            return self.fail(task_id, code="no_deliverable", message="没有可交付结果",
                             cmd_id=cmd_id, expected_version=expected_version, actor=actor)
        res = self._task_command(task_id, "complete", {
            "delivered": True, "summary": summary,
        }, cmd_id=cmd_id, expected_version=expected_version, actor=actor)
        if res.get("ok"):
            self._mark_running_steps_cancelled(task_id)
            self._cascade_cancel_children(task_id, "parent_completed")
        return res

    def fail(self, task_id: str, *, code: str = "failed", message: str = "",
             cmd_id: str = "", expected_version: Optional[int] = None,
             actor: str = "runner") -> Dict[str, Any]:
        res = self._task_command(task_id, "fail", {
            "code": code, "message": message,
        }, cmd_id=cmd_id, expected_version=expected_version, actor=actor)
        if res.get("ok") and res.get("status") == "failed":
            self._mark_running_steps_cancelled(task_id)
            self._cascade_cancel_children(task_id, "parent_failed")
        return res

    def expire(self, task_id: str, code: str = "expired", message: str = "",
               cmd_id: str = "", actor: str = "system") -> Dict[str, Any]:
        return self._task_command(task_id, "expire", {"code": code, "message": message},
                                  cmd_id=cmd_id, actor=actor)

    def _cascade_cancel_children(self, parent_id: str, reason: str) -> None:
        try:
            with self.store.read() as conn:
                rows = conn.execute(
                    "SELECT task_id FROM tasks WHERE parent_task_id=? "
                    "AND status IN ('queued','running','blocked','cancelling')",
                    (str(parent_id),),
                ).fetchall()
                children = [str(r["task_id"]) for r in rows]
        except Exception:  # noqa: BLE001
            return
        for child_id in children:
            try:
                self.cancel(child_id, reason="parent_" + str(reason),
                            cmd_id="cascade:%s:%s" % (parent_id, child_id),
                            actor="system", cascade=False)
            except Exception:  # noqa: BLE001
                continue
        # 递归处理更深层（子任务取消可能仍触发其子任务）
        for child_id in children:
            self._cascade_cancel_children(child_id, reason)

    def _mark_running_steps_cancelled(self, task_id: str) -> None:
        try:
            with self.store.write_tx() as conn:
                rows = conn.execute(
                    "SELECT step_id FROM steps WHERE task_id=? AND status='running'",
                    (str(task_id),),
                ).fetchall()
                now = self._now()
                for r in rows:
                    conn.execute(
                        "UPDATE steps SET status='cancelled', ended_at=?, error_code='cancelled' "
                        "WHERE task_id=? AND step_id=? AND status='running'",
                        (now, str(task_id), r["step_id"]),
                    )
                    self._append_event(conn, str(task_id), "step.cancelled", "system",
                                       "", "", {"step_id": r["step_id"], "reason": "task_cancelled"},
                                       now)
        except Exception:  # noqa: BLE001
            pass

    # ── 步骤 ─────────────────────────────────────────────────
    def step_begin(
        self,
        task_id: str,
        *,
        step_id: str = "",
        kind: str = "tool",
        name: str = "",
        step_key: str = "",
        input_hash: str = "",
        input_preview: str = "",
        attempt: int = 1,
        idempotency_key: str = "",
        trace_id: str = "",
        parent_step_id: str = "",
        seq: Optional[int] = None,
        checkpoint_id: str = "",
        cmd_id: str = "",
        expected_version: Optional[int] = None,
        actor: str = "runner",
    ) -> Dict[str, Any]:
        sid = str(step_id or "").strip() or ("s_" + uuid.uuid4().hex[:12])
        att = max(1, int(attempt or 1))

        def apply(conn, task, now):
            if task is None:
                raise TaskError("not_found", "任务不存在：%s" % task_id, 404)
            if task["status"] == "cancelling":
                raise TaskError("cancel_in_progress", "任务正在取消", 409)
            if task["status"] != "running":
                raise TaskError("not_running", "任务不在 running（%s）" % task["status"], 409)
            if expected_version is not None and int(task["version"]) != int(expected_version):
                raise TaskError("version_conflict",
                                "任务版本已变化（当前 %d）" % int(task["version"]), 409)
            existing = fetch_step(conn, task_id, sid)
            if existing is not None:
                if str(existing["status"]) == "running" and int(existing["attempt"]) == att:
                    raise TaskError("step_already_started", "步骤已在运行", 409)
                if att <= int(existing["attempt"]):
                    raise TaskError("step_already_started", "attempt 必须递增", 409)
                if str(existing["status"]) == "succeeded":
                    raise TaskError("step_already_finished", "步骤已成功，不能重试", 409)
                conn.execute(
                    "UPDATE steps SET status='running', attempt=?, started_at=?, ended_at='', "
                    "duration_ms=0, output_hash='', output_preview='', error_code='', "
                    "error_message='', error_class='', resolved_by='' "
                    "WHERE task_id=? AND step_id=?",
                    (att, now, str(task_id), sid),
                )
                ev_type = "step.retried"
                payload = {"step_id": sid, "name": existing["name"], "attempt": att}
            else:
                count_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM steps WHERE task_id=?", (str(task_id),),
                ).fetchone()
                if int(count_row["c"] or 0) >= MAX_STEPS_PER_TASK:
                    raise TaskError("max_steps", "步骤数超过上限 %d" % MAX_STEPS_PER_TASK, 409)
                max_seq_row = conn.execute(
                    "SELECT COALESCE(MAX(seq),0) AS m FROM steps WHERE task_id=?", (str(task_id),),
                ).fetchone()
                seqv = int(seq) if seq is not None else int(max_seq_row["m"] or 0) + 1
                conn.execute(
                    "INSERT INTO steps(task_id, step_id, seq, kind, name, status, attempt, step_key, "
                    "input_hash, input_preview, trace_id, parent_step_id, idempotency_key, "
                    "checkpoint_id, started_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (str(task_id), sid, seqv, clip(kind or "tool", 32), clip(name or "", 160),
                     "running", att, clip(step_key, 200), clip(input_hash, 64),
                     clip(input_preview, MAX_STEP_PREVIEW), clip(trace_id, 80),
                     clip(parent_step_id, 80), clip(idempotency_key, 200),
                     clip(checkpoint_id, 80), now),
                )
                ev_type = "step.started"
                payload = {"step_id": sid, "name": clip(name or "", 160),
                           "kind": clip(kind or "tool", 32), "attempt": att}
            new_version = int(task["version"]) + 1
            self._update_task(conn, str(task_id), {
                "current_step_id": sid, "version": new_version,
            }, now)
            self._append_event(conn, str(task_id), ev_type, actor, "", "", payload, now)
            return {"ok": True, "step_id": sid, "status": "running",
                    "attempt": att, "version": new_version}

        return self._command(cmd_id, task_id, apply, actor=actor,
                             expected_version=expected_version, command_name="step_begin")

    def step_finish(
        self,
        task_id: str,
        step_id: str,
        *,
        status: str = "succeeded",
        output_hash: str = "",
        output_preview: str = "",
        error_code: str = "",
        error_message: str = "",
        error_class: str = "",
        duration_ms: int = 0,
        cmd_id: str = "",
        expected_version: Optional[int] = None,
        actor: str = "runner",
    ) -> Dict[str, Any]:
        st = str(status or "succeeded").strip().lower()
        if st not in ("succeeded", "failed", "uncertain"):
            st = "failed"

        def apply(conn, task, now):
            if task is None:
                raise TaskError("not_found", "任务不存在：%s" % task_id, 404)
            if expected_version is not None and int(task["version"]) != int(expected_version):
                raise TaskError("version_conflict",
                                "任务版本已变化（当前 %d）" % int(task["version"]), 409)
            step = fetch_step(conn, task_id, step_id)
            if step is None:
                raise TaskError("step_not_found", "步骤不存在：%s" % step_id, 404)
            if str(step["status"]) != "running":
                raise TaskError("step_not_running", "步骤不在运行态（%s）" % step["status"], 409)
            ec = clip(error_code, 64)
            em = clip(error_message, MAX_ERROR_MESSAGE)
            if st == "succeeded":
                ec = ""
                em = ""
                ecls = ""
            else:
                ecls = str(error_class or "").strip().lower()
                if ecls not in ERROR_CLASSES:
                    ecls = model.classify_error_code(ec, em)
            duration = max(0, int(duration_ms or 0))
            conn.execute(
                "UPDATE steps SET status=?, output_hash=?, output_preview=?, error_code=?, "
                "error_message=?, error_class=?, ended_at=?, duration_ms=? "
                "WHERE task_id=? AND step_id=?",
                (st, clip(output_hash, 64), clip(output_preview, MAX_STEP_PREVIEW), ec, em,
                 ecls, now, duration, str(task_id), step_id),
            )
            resolved: List[str] = []
            if st == "succeeded" and str(step.get("step_key") or "").strip():
                key = str(step["step_key"])
                rows = conn.execute(
                    "SELECT step_id FROM steps WHERE task_id=? AND step_key=? AND step_id<>? "
                    "AND status IN ('failed','uncertain') AND resolved_by=''",
                    (str(task_id), key, step_id),
                ).fetchall()
                for r in rows:
                    conn.execute(
                        "UPDATE steps SET resolved_by=? WHERE task_id=? AND step_id=?",
                        (step_id, str(task_id), r["step_id"]),
                    )
                    resolved.append(r["step_id"])
            task_status = str(task["status"])
            updates: Dict[str, Any] = {}
            if task_status == "running":
                running_row = conn.execute(
                    "SELECT step_id FROM steps WHERE task_id=? AND status='running' "
                    "ORDER BY seq DESC LIMIT 1", (str(task_id),),
                ).fetchone()
                updates["current_step_id"] = str(running_row["step_id"]) if running_row else ""
                updates["version"] = int(task["version"]) + 1
                self._update_task(conn, str(task_id), updates, now)
            if task_status not in TERMINAL_STATUSES:
                self._refresh_counters(conn, str(task_id), now)
            ev_type = "step.succeeded" if st == "succeeded" else (
                "step.uncertain" if st == "uncertain" else "step.failed")
            self._append_event(conn, str(task_id), ev_type, actor, "", "", {
                "step_id": step_id, "name": step["name"], "status": st,
                "error_code": ec, "error_class": ecls, "resolved": resolved,
            }, now)
            return {"ok": True, "step_id": step_id, "status": st, "resolved": resolved}

        return self._command(cmd_id, task_id, apply, actor=actor,
                             expected_version=expected_version, command_name="step_finish")

    def reconcile(self, task_id: str, step_id: str, resolution: str, *,
                  note: str = "", cmd_id: str = "", actor: str = "operator") -> Dict[str, Any]:
        res_value = str(resolution or "").strip().lower()
        if res_value not in ("succeeded", "failed"):
            return {"ok": False, "code": "invalid_resolution",
                    "error": "resolution 必须是 succeeded 或 failed", "task_id": task_id}

        def apply(conn, task, now):
            if task is None:
                raise TaskError("not_found", "任务不存在：%s" % task_id, 404)
            step = fetch_step(conn, task_id, step_id)
            if step is None:
                raise TaskError("step_not_found", "步骤不存在：%s" % step_id, 404)
            if str(step["status"]) != "uncertain":
                raise TaskError("step_not_reconcilable",
                                "只有 uncertain 步骤可 reconcile（当前 %s）" % step["status"], 409)
            new_status = "succeeded" if res_value == "succeeded" else "failed"
            if res_value == "succeeded":
                conn.execute(
                    "UPDATE steps SET status='succeeded', error_code='', error_message='', "
                    "error_class='', resolved_by='' WHERE task_id=? AND step_id=?",
                    (str(task_id), step_id),
                )
            else:
                conn.execute(
                    "UPDATE steps SET status='failed', error_class='fatal' "
                    "WHERE task_id=? AND step_id=?",
                    (str(task_id), step_id),
                )
            new_version = int(task["version"]) + 1
            self._update_task(conn, str(task_id), {"version": new_version}, now)
            self._refresh_counters(conn, str(task_id), now)
            self._append_event(conn, str(task_id), "step.reconciled", actor, "", "", {
                "step_id": step_id, "resolution": res_value, "note": clip(note, 300),
            }, now)
            return {"ok": True, "step_id": step_id, "status": new_status,
                    "version": new_version}

        return self._command(cmd_id, task_id, apply, actor=actor,
                             command_name="reconcile")

    def heartbeat(self, task_id: str) -> bool:
        try:
            with self.store.write_tx() as conn:
                task = fetch_task(conn, str(task_id))
                if task is None or task["status"] not in ("running", "cancelling"):
                    return False
                conn.execute("UPDATE tasks SET heartbeat_at=? WHERE task_id=?",
                             (self._now(), str(task_id)))
                return True
        except StoreUnavailable:
            return False

    # ── 恢复/超时扫描 ─────────────────────────────────────────
    def recover_startup(self, *, force_all: bool = True) -> Dict[str, Any]:
        """启动扫描：把上次 running/cancelling 收敛为 blocked/cancelled（不自动恢复）。"""
        return self._recover(force_all=force_all)

    def watchdog(self) -> Dict[str, Any]:
        """同进程看护：只收敛心跳过期（>lease）的 running/cancelling。"""
        return self._recover(force_all=False)

    def _recover(self, *, force_all: bool) -> Dict[str, Any]:
        blocked: List[str] = []
        cancelled: List[str] = []
        skipped = 0
        with self.store.write_tx() as conn:
            now_dt = self._now_dt()
            now = self._now()
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status IN ('running','cancelling')",
            ).fetchall()
            for row in rows:
                if not force_all:
                    hb = parse_iso(row["heartbeat_at"]) or parse_iso(row["updated_at"])
                    if hb is not None and (now_dt - hb).total_seconds() <= self.lease_seconds:
                        skipped += 1
                        continue
                if row["status"] == "cancelling":
                    self._task_cmd(conn, dict(row), "finish_cancel", {
                        "summary": "", "reason": "process_lost_cancel",
                        "watchdog": True,
                    }, now, actor="system", propagate=True)
                    cancelled.append(row["task_id"])
                    continue
                running_steps = conn.execute(
                    "SELECT * FROM steps WHERE task_id=? AND status='running'",
                    (row["task_id"],),
                ).fetchall()
                uncertain_ids: List[str] = []
                for s in running_steps:
                    new_status = "interrupted" if str(s["kind"]) == "llm" else "uncertain"
                    conn.execute(
                        "UPDATE steps SET status=?, ended_at=?, error_code=?, error_message=?, "
                        "error_class='fatal' WHERE task_id=? AND step_id=?",
                        (new_status, now, "process_lost", "进程中断时步骤未完成",
                         row["task_id"], s["step_id"]),
                    )
                    self._append_event(
                        conn, row["task_id"],
                        "step.uncertain" if new_status == "uncertain" else "step.interrupted",
                        "system", "", "", {"step_id": s["step_id"], "reason": "process_lost"}, now)
                    if new_status == "uncertain":
                        uncertain_ids.append(s["step_id"])
                c = self._counters(conn, row["task_id"])
                reason = "needs_reconcile" if (c["has_uncertain"] or uncertain_ids) else "process_lost"
                fresh = fetch_task(conn, row["task_id"])
                if fresh is None or fresh["status"] != "running":
                    skipped += 1
                    continue
                self._task_cmd(conn, fresh, "block", {
                    "reason": reason,
                    "detail": "进程重启/心跳超时：未完成步骤已标记 interrupted/uncertain",
                    "waiting_on": list(uncertain_ids) or [str(row["task_id"])],
                }, now, actor="system", propagate=False)
                blocked.append(row["task_id"])
        result = {"ok": True, "blocked": blocked, "cancelled": cancelled, "skipped": skipped}
        if blocked or cancelled:
            _audit("task.recovery", {
                "blocked": blocked[:50], "cancelled": cancelled[:50], "skipped": skipped,
            }, "ok")
        return result

    def sweep(self, now: Optional[Any] = None) -> Dict[str, Any]:
        """TTL 到期清理：queued 的 queue_ttl、blocked(approval/dependency/external) 的 blocked_ttl。"""
        current = now
        if current is None:
            current_dt = self._now_dt()
        elif isinstance(current, datetime):
            current_dt = current if current.tzinfo else current.replace(tzinfo=timezone.utc)
        else:
            current_dt = parse_iso(current) or self._now_dt()
        expired: List[str] = []
        with self.store.write_tx() as conn:
            now_iso_value = current_dt.isoformat(timespec="seconds")
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status IN ('queued','blocked')",
            ).fetchall()
            for row in rows:
                task = dict(row)
                due = False
                code = ""
                if task["status"] == "queued":
                    created = parse_iso(task["created_at"])
                    if created and (current_dt - created).total_seconds() >= self.queue_ttl_seconds:
                        due = True
                        code = "queue_timeout"
                elif task["status"] == "blocked" and task["block_reason"] in BLOCK_TTL_REASONS:
                    since = parse_iso(task["updated_at"])
                    if since and (current_dt - since).total_seconds() >= self.blocked_ttl_seconds:
                        due = True
                        code = "blocked_timeout"
                if due:
                    self._task_cmd(conn, task, "expire", {
                        "code": code, "message": "TTL 到期（%s）" % code,
                    }, now_iso_value, actor="system", propagate=True)
                    expired.append(task["task_id"])
        return {"ok": True, "expired": expired}

    # ── 检查点（消息断点；单文件 <=4MB，原子写） ───────────────
    def checkpoint_dir(self) -> str:
        return os.path.join(os.path.dirname(os.path.abspath(self.store.path)), "tasks", "ckpt")

    def checkpoint_path(self, task_id: str) -> str:
        """检查点文件路径：文件名用任务行的整数 rowid，不让调用方传入的 task_id 进入路径。

        对应 CodeQL py/path-injection #837（read_checkpoint 的 open）按「用户输入不进路径」口径处理：
        任务 id 只用于参数化查询，文件名由数据库返回的 rowid 生成；未知任务用固定占位名
        （读写都会落空/被忽略，所有调用方均为 fail-soft）。
        """
        raw = str(task_id or "")
        rid = 0
        try:
            with self.store.read() as conn:
                row = conn.execute(
                    "SELECT rowid AS rid FROM tasks WHERE task_id=?", (raw,),
                ).fetchone()
            if row is not None:
                rid = int(row["rid"] or 0)
        except Exception:  # noqa: BLE001
            rid = 0
        name = ("ckpt_%d.json" % rid) if rid > 0 else "ckpt_invalid.json"
        return os.path.join(self.checkpoint_dir(), name)

    def write_checkpoint(self, task_id: str, payload: Dict[str, Any]) -> bool:
        try:
            path = self.checkpoint_path(task_id)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            body = {
                "v": 1, "task_id": str(task_id),
                "round_idx": int((payload or {}).get("round_idx") or 0),
                "messages": (payload or {}).get("messages") or [],
                "created_at": self._now(),
            }
            text = json.dumps(body, ensure_ascii=False, default=str)
            if len(text.encode("utf-8")) > 4 * 1024 * 1024:
                body = {"v": 1, "task_id": str(task_id), "oversize": True,
                        "round_idx": body["round_idx"], "created_at": body["created_at"]}
                text = json.dumps(body, ensure_ascii=False)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except Exception:  # noqa: BLE001
                    pass
            os.replace(tmp, path)
            return True
        except Exception:  # noqa: BLE001 检查点是旁路，失败不得影响主链路
            return False

    def read_checkpoint(self, task_id: str) -> Optional[Dict[str, Any]]:
        try:
            with open(self.checkpoint_path(task_id), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001
            return None

    def delete_checkpoint(self, task_id: str) -> None:
        try:
            os.remove(self.checkpoint_path(task_id))
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.checkpoint_path(task_id) + ".tmp")
        except Exception:  # noqa: BLE001
            pass

    def resume_prompt(self, task_id: str) -> str:
        """从步骤账本/检查点构造续跑提示（有界、只含摘要；供显式 resume 使用）。"""
        detail = self.detail(str(task_id))
        if not detail:
            return ""
        task = detail.get("task") or {}
        lines = [
            "[任务恢复] 上一轮任务中断（%s）。请从断点继续完成同一任务，不要重复已经成功的副作用。"
            % (task.get("block_reason") or "process_lost"),
            "原任务：" + (str(task.get("title") or "") or str(task.get("prompt_preview") or "")),
        ]
        if task.get("block_detail"):
            lines.append("中断说明：" + str(task.get("block_detail"))[:300])
        done = [s for s in (detail.get("steps") or []) if s.get("status") == "succeeded"]
        if done:
            lines.append("已成功步骤（不要重复）：")
            for s in done[-12:]:
                lines.append("- %s [%s] %s" % (
                    s.get("name"), s.get("kind"), (s.get("output_preview") or "")[:120]))
        bad = [s for s in (detail.get("steps") or [])
               if s.get("status") in ("failed", "uncertain", "interrupted") and not s.get("resolved_by")]
        if bad:
            lines.append("未完成/失败步骤：")
            for s in bad[-8:]:
                lines.append("- %s [%s] %s %s" % (
                    s.get("name"), s.get("status"), s.get("error_code") or "",
                    (s.get("error_message") or "")[:120]))
        try:
            ck = self.read_checkpoint(str(task_id)) or {}
        except Exception:  # noqa: BLE001
            ck = {}
        if ck.get("messages"):
            lines.append("断点检查点存在（round=%s，%d 条消息）。" % (
                ck.get("round_idx"), len(ck.get("messages") or [])))
        lines.append("请先检查当前工作区/文件现状，再继续未完成的步骤；不要重复已成功的写操作。")
        return "\n".join(lines)[:4000]

    # ── 查询 ─────────────────────────────────────────────────
    def active_task_id(self, session_id: str) -> str:
        """同会话当前 running/cancelling 的非子代理任务 id（无则空串）；供 409 session_busy 预检。"""
        try:
            with self.store.read() as conn:
                row = conn.execute(
                    "SELECT task_id FROM tasks WHERE session_id=? AND status IN ('running','cancelling') "
                    "AND kind<>'subagent' ORDER BY created_at ASC, task_id ASC LIMIT 1",
                    (str(session_id or ""),),
                ).fetchone()
            return str(row["task_id"]) if row is not None else ""
        except Exception:  # noqa: BLE001
            return ""

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self.store.read() as conn:
            return self._view(fetch_task(conn, str(task_id)))

    def detail(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self.store.read() as conn:
            row = fetch_task(conn, str(task_id))
            if row is None:
                return None
            task = self._view(row) or {}
            steps = fetch_steps(conn, str(task_id))
            now_dt = self._now_dt()
            hb = parse_iso(task.get("heartbeat_at")) or parse_iso(task.get("updated_at"))
            heartbeat_age = None
            if hb is not None:
                heartbeat_age = max(0.0, (now_dt - hb).total_seconds())
            blocked = None
            if task.get("status") == "blocked":
                since = parse_iso(task.get("updated_at"))
                ttl_at = ""
                if task.get("block_reason") in BLOCK_TTL_REASONS and since is not None:
                    ttl_at = (since + timedelta(seconds=self.blocked_ttl_seconds)).isoformat(timespec="seconds")
                blocked = {
                    "reason": task.get("block_reason") or "",
                    "detail": task.get("block_detail") or "",
                    "waiting_on": task.get("waiting_on") or [],
                    "since": task.get("updated_at") or "",
                    "ttl_at": ttl_at,
                }
            failed_steps = [s for s in steps if s["status"] in ("failed", "uncertain") and not s["resolved_by"]]
            return {
                "ok": True, "task": task, "steps": steps[-50:],
                "steps_total": len(steps), "blocked": blocked,
                "stale": self._is_stale(task, now_dt),
                "heartbeat_age_s": heartbeat_age,
                "failed_steps": failed_steps,
                "links": {"trace_id": task.get("trace_id") or "",
                          "goal_id": task.get("goal_id") or "",
                          "parent_task_id": task.get("parent_task_id") or ""},
            }

    def events(self, task_id: str, *, after_seq: int = 0, limit: int = 200) -> List[Dict[str, Any]]:
        with self.store.read() as conn:
            rows = fetch_events(conn, str(task_id), int(after_seq or 0), int(limit or 200))
        out = []
        for r in rows:
            try:
                payload = json.loads(r.get("payload") or "{}")
            except Exception:  # noqa: BLE001
                payload = {}
            item = dict(r)
            item["payload"] = payload
            out.append(item)
        return out

    def list_tasks(
        self,
        *,
        statuses: Optional[Sequence[str]] = None,
        session_id: str = "",
        kind: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        lim = max(1, min(int(limit or 50), 100))
        off = max(0, int(offset or 0))
        clauses: List[str] = []
        params: List[Any] = []
        if statuses:
            values = [str(s).strip() for s in statuses if str(s).strip()]
            if values:
                clauses.append("status IN (" + ",".join(["?"] * len(values)) + ")")
                params.extend(values)
        if session_id:
            clauses.append("session_id=?")
            params.append(str(session_id))
        if kind:
            clauses.append("kind=?")
            params.append(str(kind))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.store.read() as conn:
            total_row = conn.execute(
                "SELECT COUNT(*) AS c FROM tasks" + where, params,
            ).fetchone()
            rows = conn.execute(
                "SELECT * FROM tasks" + where + " ORDER BY updated_at DESC, task_id DESC LIMIT ? OFFSET ?",
                params + [lim, off],
            ).fetchall()
        now_dt = self._now_dt()
        tasks = []
        for r in rows:
            view = self._view(dict(r)) or {}
            view["stale"] = self._is_stale(view, now_dt)
            tasks.append(view)
        return {"ok": True, "tasks": tasks, "count": len(tasks),
                "total": int(total_row["c"] if total_row else 0), "limit": lim, "offset": off}

    def summary(self) -> Dict[str, Any]:
        with self.store.read() as conn:
            counts_rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM tasks GROUP BY status",
            ).fetchall()
            counts = {s: 0 for s in TASK_STATUSES}
            for r in counts_rows:
                counts[str(r["status"])] = int(r["c"])
            running_rows = conn.execute(
                "SELECT * FROM tasks WHERE status='running'").fetchall()
            blocked_rows = conn.execute(
                "SELECT block_reason, COUNT(*) AS c FROM tasks WHERE status='blocked' GROUP BY block_reason",
            ).fetchall()
            now_dt = self._now_dt()
            oldest_age = 0.0
            stale_running = 0
            for r in running_rows:
                t = self._view(dict(r)) or {}
                started = parse_iso(t.get("started_at")) or parse_iso(t.get("created_at"))
                if started is not None:
                    oldest_age = max(oldest_age, (now_dt - started).total_seconds())
                if self._is_stale(t, now_dt):
                    stale_running += 1
            blocked_by_reason = {str(r["block_reason"] or ""): int(r["c"]) for r in blocked_rows}
            since = (now_dt - timedelta(hours=24)).isoformat(timespec="seconds")
            recent = conn.execute(
                "SELECT COUNT(*) AS c FROM tasks WHERE status IN ('failed','partial') AND ended_at>=?",
                (since,),
            ).fetchone()
        open_count = sum(v for k, v in counts.items() if k not in TERMINAL_STATUSES)
        return {
            "ok": True, "counts": counts, "open_tasks": open_count,
            "oldest_running_age_s": round(oldest_age, 1),
            "stale_running": stale_running,
            "blocked_by_reason": blocked_by_reason,
            "failed_or_partial_24h": int(recent["c"] if recent else 0),
            "server_time": now_dt.isoformat(timespec="seconds"),
        }

    def children(self, task_id: str) -> List[Dict[str, Any]]:
        with self.store.read() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE parent_task_id=? ORDER BY created_at ASC",
                (str(task_id),),
            ).fetchall()
        return [self._view(dict(r)) or {} for r in rows]

    def system_prompt_note(self) -> str:
        """给模型/系统提示用的一句话（详细展示由查询接口提供）。"""
        s = self.summary()
        return "任务库：open=%d (queued=%d running=%d blocked=%d) stale_running=%d" % (
            s["open_tasks"], s["counts"].get("queued", 0), s["counts"].get("running", 0),
            s["counts"].get("blocked", 0), s["stale_running"],
        )


def get_service() -> TaskService:
    """进程级默认服务（懒创建；测试可用 reset_service_for_tests 清空）。"""
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        if _DEFAULT_SERVICE is None:
            _DEFAULT_SERVICE = TaskService()
        return _DEFAULT_SERVICE


def reset_service_for_tests() -> None:
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        _DEFAULT_SERVICE = None


def reset_for_tests() -> None:
    reset_service_for_tests()
    try:
        _CURRENT_TASK.set("")
        _CURRENT_TRACE.set("")
        _CURRENT_KIND.set("")
    except Exception:  # noqa: BLE001
        pass
