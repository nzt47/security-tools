"""会话任务状态机（纯函数部分）。

重构 Phase 0（见 docs/plan/2027-01-01-会话任务管理重构方案.md）：
- 状态枚举与合法迁移的纯函数 decide()；
- 错误分类 classify_exception()/classify_error_code()；
- 步骤解析键 step_key_for()。

本模块不读写任何存储；SQLite 事务与投影更新在 service.py。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

TASK_STATUSES = (
    "queued", "running", "blocked", "cancelling",
    "succeeded", "partial", "failed", "cancelled",
)
TERMINAL_STATUSES = frozenset(("succeeded", "partial", "failed", "cancelled"))
BLOCK_REASONS = ("need_user", "approval", "dependency", "external", "process_lost", "needs_reconcile")
STEP_STATUSES = ("running", "succeeded", "failed", "uncertain", "interrupted", "cancelled")
ERROR_CLASSES = ("retryable", "fatal", "warning")
EVENT_TYPES = (
    "task.created", "task.started", "task.blocked", "task.dependency_satisfied",
    "task.resumed", "task.cancel_requested", "task.cancelled", "task.completed",
    "task.failed", "task.reconciled",
    "step.started", "step.retried", "step.succeeded", "step.failed", "step.uncertain",
    "step.interrupted", "step.cancelled", "step.reconciled",
    "subtask.created", "subtask.finished",
)

MAX_PROMPT_PREVIEW = 200
MAX_STEP_PREVIEW = 1000
MAX_ERROR_MESSAGE = 300
MAX_TITLE = 120
MAX_RESULT_SUMMARY = 500
MAX_EVENT_PAYLOAD_BYTES = 8192
MAX_STEPS_PER_TASK = 500
MAX_DEPS = 20
HARD_MAX_PROMPT_CHARS = 2_000_000

DEFAULT_QUEUE_TTL_SEC = 1800
DEFAULT_BLOCKED_TTL_SEC = 3600
DEFAULT_LEASE_SEC = 30
HEARTBEAT_INTERVAL_SEC = 10
CANCEL_GRACE_SEC = 10
TERMINAL_RETENTION_DAYS = 90

#: 允许自动重试的错误码（只读/幂等工具与 LLM 瞬态）；写/执行工具由调用方禁止重试
RETRYABLE_ERROR_CODES = frozenset((
    "timeout", "tool_timeout", "rate_limited", "unavailable", "temporarily_unavailable",
    "connection_error", "connection_reset", "sqlite_busy", "store_busy", "llm_timeout",
))
#: 任务内旁路步骤（标题/记忆等）失败只计 warnings，不阻断成功
WARNING_ERROR_CODES = frozenset(("warning", "auxiliary_failed", "telemetry_failed"))

BLOCK_TTL_REASONS = frozenset(("approval", "dependency", "external"))


class TaskError(Exception):
    """状态机/校验拒绝（service 转成结果信封，不裸抛给调用方）。"""

    def __init__(self, code: str, message: str = "", http_status: int = 400):
        super().__init__(message or code)
        self.code = str(code)
        self.message = str(message or code)
        self.http_status = int(http_status)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def hash_text(text: Any) -> str:
    data = str(text if text is not None else "").encode("utf-8", errors="replace")
    return hashlib.sha256(data).hexdigest()


def clip(value: Any, limit: int) -> str:
    text = str(value if value is not None else "")
    return text if len(text) <= limit else text[:limit]


def preview(value: Any, limit: int = MAX_STEP_PREVIEW) -> str:
    """把任意结果转成有界文本摘要（脱敏由调用方/审计脱敏层负责）。"""
    try:
        if isinstance(value, str):
            text = value
        else:
            text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        text = str(value)
    return clip(text, limit)


def _as_list(value: Any) -> List[str]:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x) for x in parsed if str(x).strip()]
        except Exception:  # noqa: BLE001
            pass
        return [text]
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value if str(x).strip()]
    return []


def waiting_on_list(value: Any) -> List[str]:
    return _as_list(value)


def task_terminal(status: Any) -> bool:
    return str(status or "") in TERMINAL_STATUSES


def step_key_for(tool_name: str, params: Any) -> str:
    """步骤解析键：同工具 + 身份参数（路径/URL/命令/查询/参数摘要）一致即视为同一目标。"""
    p = params if isinstance(params, dict) else {}
    ident = ""
    for key in ("file_path", "path", "file", "target_path"):
        v = p.get(key)
        if isinstance(v, str) and v.strip():
            ident = key + ":" + v.strip().replace("\\", "/")
            break
    if not ident:
        for key in ("url",):
            v = p.get(key)
            if isinstance(v, str) and v.strip():
                ident = key + ":" + v.strip()
                break
    if not ident:
        for key in ("command", "cmd"):
            v = p.get(key)
            if isinstance(v, str) and v.strip():
                ident = key + ":" + v.strip()
                break
    if not ident:
        for key in ("query", "q"):
            v = p.get(key)
            if isinstance(v, str) and v.strip():
                ident = key + ":" + v.strip()
                break
    if not ident:
        try:
            ident = json.dumps(p, sort_keys=True, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            ident = str(p)
    return str(tool_name or "tool") + ":" + hash_text(ident)[:16]


def classify_error_code(code: Any, message: Any = "") -> str:
    """错误码 -> error_class（retryable/fatal/warning）。默认 fatal（保守传播）。"""
    c = str(code or "").strip().lower()
    text = str(message or "").lower()
    if c in WARNING_ERROR_CODES:
        return "warning"
    if c in RETRYABLE_ERROR_CODES:
        return "retryable"
    if "timeout" in c or "timed out" in text:
        return "retryable" if c in ("", "timeout", "tool_timeout") else "fatal"
    return "fatal"


def classify_exception(exc: BaseException) -> Dict[str, str]:
    """异常 -> {error_code, error_class}；瞬态超时/连接类可重试，其余 fatal。"""
    name = type(exc).__name__
    text = str(exc or "").lower()
    if isinstance(exc, (TimeoutError,)):
        return {"error_code": "timeout", "error_class": "retryable"}
    if isinstance(exc, (ConnectionError,)):
        return {"error_code": "connection_error", "error_class": "retryable"}
    if "timeout" in name.lower() or "timeout" in text or "timed out" in text:
        return {"error_code": "timeout", "error_class": "retryable"}
    if "connection" in text or "rate limit" in text or "429" in text or "502" in text or "503" in text:
        return {"error_code": "connection_error", "error_class": "retryable"}
    return {"error_code": name, "error_class": "fatal"}


def decide(task: Dict[str, Any], cmd: str, payload: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """纯函数：当前任务投影 + 命令 -> 更新字段与事件；非法迁移/守卫失败抛 TaskError。

    ctx 由 service 在事务内计算：now、deps_satisfied、session_busy、unresolved、
    warnings、failed_children、pending_children、continue_failed_deps、chain、has_uncertain。
    """
    now = str(ctx.get("now") or now_iso())
    status = str(task.get("status") or "")
    payload = payload or {}

    def err(code: str, msg: str = "", http: int = 409):
        raise TaskError(code, msg or code, http)

    if status in TERMINAL_STATUSES:
        err("already_terminal", "任务已处于终态 %s" % status)

    updates: Dict[str, Any] = {"updated_at": now}
    events: List[Dict[str, Any]] = []
    result: Dict[str, Any] = {"ok": True}

    if cmd == "start":
        if status != "queued":
            err("illegal_transition", "只有 queued 可以 start（当前 %s）" % status)
        if not ctx.get("deps_satisfied", True):
            err("dependency_not_done", "任务依赖未全部满足")
        if ctx.get("session_busy"):
            err("session_busy", "同会话已有运行中的任务")
        updates.update({
            "status": "running", "started_at": now, "heartbeat_at": now,
            "block_reason": "", "block_detail": "", "waiting_on": "[]",
            "cancel_requested_at": "",
        })
        result.update({"status": "running"})
        events.append({"type": "task.started", "payload": {"started_at": now}})

    elif cmd == "block":
        if status != "running":
            err("illegal_transition", "只有 running 可以 block（当前 %s）" % status)
        reason = str(payload.get("reason") or "")
        if reason not in BLOCK_REASONS or reason == "dependency":
            err("invalid_block_reason", "block reason 非法（dependency 由依赖结算自动进入）")
        waiting = _as_list(payload.get("waiting_on"))
        if not waiting:
            err("invalid_waiting_on", "block 必须说明 waiting_on（阻塞对象不能为空）")
        detail = clip(payload.get("detail") or "", 500)
        updates.update({
            "status": "blocked", "block_reason": reason,
            "block_detail": detail, "waiting_on": json.dumps(waiting, ensure_ascii=False),
        })
        result.update({"status": "blocked"})
        events.append({"type": "task.blocked", "payload": {
            "reason": reason, "detail": detail, "waiting_on": waiting}})

    elif cmd == "dependency_settled":
        if status != "blocked" or str(task.get("block_reason") or "") != "dependency":
            err("illegal_transition", "只有 blocked(dependency) 可以结算依赖")
        if not ctx.get("deps_settled", False):
            err("dependency_not_done", "仍有未终态的依赖")
        updates.update({
            "status": "queued", "block_reason": "", "block_detail": "", "waiting_on": "[]",
        })
        result.update({"status": "queued"})
        events.append({"type": "task.dependency_satisfied", "payload": {}})

    elif cmd == "resume":
        if status != "blocked":
            err("illegal_transition", "只有 blocked 可以 resume（当前 %s）" % status)
        reason = str(task.get("block_reason") or "")
        if reason == "dependency":
            err("illegal_transition", "依赖阻塞由 dependency_settled 自动解除，不能手工 resume")
        if ctx.get("has_uncertain"):
            err("needs_reconcile", "存在 uncertain 步骤，需先 reconcile 后再 resume")
        chain = int(ctx.get("chain") or 0)
        if chain >= 2 and not bool(payload.get("confirm_crash_loop")):
            err("crash_loop_confirm_required",
                "该会话/任务已连续中断 %d 次，再次恢复必须 confirm_crash_loop=true" % chain)
        updates.update({
            "status": "running", "block_reason": "", "block_detail": "", "waiting_on": "[]",
            "heartbeat_at": now, "resume_count": int(task.get("resume_count") or 0) + 1,
            "cancel_requested_at": "",
        })
        result.update({"status": "running", "resume_count": int(task.get("resume_count") or 0) + 1})
        events.append({"type": "task.resumed", "payload": {
            "block_reason": reason, "resume_count": int(task.get("resume_count") or 0) + 1,
            "crash_loop": chain >= 2}})

    elif cmd == "cancel":
        reason = clip(payload.get("reason") or "user_cancel", 120)
        if status == "cancelling":
            result.update({"status": "cancelling", "already": True})
            return {"ok": True, "updates": {}, "events": [], "result": result}
        if status == "queued" or status == "blocked":
            updates.update({
                "status": "cancelled", "ended_at": now, "updated_at": now,
                "block_reason": "", "block_detail": "", "waiting_on": "[]",
                "error_code": "", "error_message": clip(reason, MAX_ERROR_MESSAGE),
            })
            result.update({"status": "cancelled"})
            events.append({"type": "task.cancelled", "payload": {"reason": reason, "direct": True}})
        elif status == "running":
            updates.update({
                "status": "cancelling", "cancel_requested_at": now,
            })
            result.update({"status": "cancelling", "cancel_requested": True})
            events.append({"type": "task.cancel_requested", "payload": {"reason": reason}})
        else:
            err("illegal_transition", "当前状态 %s 不能 cancel" % status)

    elif cmd == "finish_cancel":
        if status != "cancelling":
            err("illegal_transition", "只有 cancelling 可以 finish_cancel（当前 %s）" % status)
        summary = clip(payload.get("summary") or "", MAX_RESULT_SUMMARY)
        updates.update({
            "status": "cancelled", "ended_at": now, "result_summary": summary,
            "updated_at": now,
        })
        result.update({"status": "cancelled"})
        events.append({"type": "task.cancelled", "payload": {
            "reason": clip(payload.get("reason") or "finished_cancel", 120),
            "summary": summary, "watchdog": bool(payload.get("watchdog"))}})

    elif cmd == "complete":
        if status != "running":
            err("cancel_in_progress" if status == "cancelling" else "illegal_transition",
                "当前状态 %s 不能 complete" % status)
        if not bool(payload.get("delivered", True)):
            err("no_deliverable", "没有可交付结果（delivered=false）")
        if int(ctx.get("pending_children") or 0) > 0:
            err("children_pending", "仍有未结束的必需子任务")
        if int(ctx.get("running_steps") or 0) > 0:
            err("steps_running", "仍有运行中的步骤，不能 complete")
        unresolved = int(ctx.get("unresolved") or 0)
        warnings = int(ctx.get("warnings") or 0)
        failed_children = int(ctx.get("failed_children") or 0)
        failed_deps = int(ctx.get("continue_failed_deps") or 0)
        total_unresolved = unresolved + failed_children + failed_deps
        summary = clip(payload.get("summary") or "", MAX_RESULT_SUMMARY)
        if total_unresolved == 0:
            status_out = "succeeded"
            error_code = ""
            error_message = ""
        else:
            status_out = "partial"
            error_code = "unresolved_step_failures" if (unresolved or failed_deps) else "failed_children"
            error_message = "存在 %d 个未解决的失败步骤/依赖或子任务" % total_unresolved
        updates.update({
            "status": status_out, "ended_at": now, "result_summary": summary,
            "unresolved_failures": total_unresolved, "warnings": warnings,
            "error_code": error_code, "error_message": clip(error_message, MAX_ERROR_MESSAGE),
            "updated_at": now,
        })
        result.update({"status": status_out, "unresolved_failures": total_unresolved,
                       "warnings": warnings})
        events.append({"type": "task.completed", "payload": {
            "status": status_out, "unresolved_failures": total_unresolved,
            "warnings": warnings, "summary": summary,
            "error_code": error_code, "error_message": error_message}})

    elif cmd == "fail":
        if status == "cancelling":
            err("cancel_in_progress", "任务正在取消，失败信息应写入 finish_cancel 的摘要")
        if status not in ("queued", "running", "blocked"):
            err("illegal_transition", "当前状态 %s 不能 fail" % status)
        code = clip(payload.get("code") or "failed", 64)
        message = clip(payload.get("message") or "", MAX_ERROR_MESSAGE)
        updates.update({
            "status": "failed", "ended_at": now, "error_code": code,
            "error_message": message, "updated_at": now,
        })
        result.update({"status": "failed", "code": code})
        events.append({"type": "task.failed", "payload": {"code": code, "message": message}})

    elif cmd == "expire":
        if status not in ("queued", "blocked"):
            err("illegal_transition", "只有 queued/blocked 可以 expire（当前 %s）" % status)
        code = clip(payload.get("code") or "expired", 64)
        message = clip(payload.get("message") or "", MAX_ERROR_MESSAGE)
        updates.update({
            "status": "failed", "ended_at": now, "error_code": code,
            "error_message": message, "updated_at": now,
        })
        result.update({"status": "failed", "code": code})
        events.append({"type": "task.failed", "payload": {"code": code, "message": message,
                                                          "expired": True}})

    else:
        err("illegal_transition", "未知任务命令：%s" % cmd)

    return {"ok": True, "updates": updates, "events": events, "result": result}
