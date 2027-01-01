"""会话任务台账路由（Phase 1 只读查询；Phase 2 动作后续加入）。

· GET /api/session-tasks/summary                     → 各状态计数/阻塞原因/最老 running/stale
· GET /api/session-tasks?status=&session_id=&kind=   → 任务列表（默认摘要，分页 <=100）
· GET /api/session-tasks/<task_id>                   → 任务详情（步骤/阻塞/失败步骤/trace 链接）
· GET /api/session-tasks/<task_id>/events            → 原始事件时间线（after_seq/limit）

开关 CP_TASK_LEDGER_ENABLED（默认关）：关时全部 404（与 session_turns 路由同口径）。
只读接口不加写审计；读取失败返回 503 store_unavailable（不裸 500）。
"""
from __future__ import annotations

import logging

from flask import jsonify, request

from agent.server_auth import require_token
from agent.server_routes._errors import safe_error as _safe
from agent.server_routes.tracing_decorator import trace_route

logger = logging.getLogger(__name__)


def _disabled():
    return jsonify({"ok": False, "code": "disabled",
                    "error": "会话任务台账未启用（CP_TASK_LEDGER_ENABLED=0）"}), 404


def _status_for_code(code: str) -> int:
    if code in ("not_found", "step_not_found"):
        return 404
    if code in ("invalid_resolution", "invalid_status", "invalid_paging", "empty_input",
                "input_too_long", "invalid_session"):
        return 400
    if code in ("store_unavailable",):
        return 503
    return 409


def _int_arg(name: str, default: int, low: int, high: int):
    raw = request.args.get(name, None)
    if raw is None or str(raw).strip() == "":
        return default, None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None, (jsonify({"ok": False, "code": "invalid_paging",
                               "error": "%s 必须为整数" % name}), 400)
    return max(low, min(value, high)), None


def register_routes(app, state=None):
    from agent.tasks import model as _task_model
    from agent.tasks import service as _tasks

    @app.route("/api/session-tasks/summary", methods=["GET"])
    @require_token
    @trace_route("TaskSummary")
    def api_tasks_summary():
        if not _tasks.enabled():
            return _disabled()
        try:
            return jsonify(_tasks.get_service().summary())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] summary 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503

    @app.route("/api/session-tasks", methods=["GET"])
    @require_token
    @trace_route("TaskList")
    def api_tasks_list():
        if not _tasks.enabled():
            return _disabled()
        raw_status = str(request.args.get("status") or "")
        statuses = [s.strip() for s in raw_status.split(",") if s.strip()]
        invalid = [s for s in statuses if s not in _task_model.TASK_STATUSES]
        if invalid:
            return jsonify({"ok": False, "code": "invalid_status",
                            "error": "非法状态：%s" % ",".join(invalid)}), 400
        limit, err = _int_arg("limit", 50, 1, 100)
        if err is not None:
            return err
        offset, err = _int_arg("offset", 0, 0, 1_000_000)
        if err is not None:
            return err
        try:
            out = _tasks.get_service().list_tasks(
                statuses=statuses or None,
                session_id=str(request.args.get("session_id") or ""),
                kind=str(request.args.get("kind") or ""),
                limit=int(limit), offset=int(offset),
            )
            return jsonify(out)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] list 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503

    @app.route("/api/session-tasks/<task_id>", methods=["GET"])
    @require_token
    @trace_route("TaskDetail")
    def api_tasks_detail(task_id):
        if not _tasks.enabled():
            return _disabled()
        try:
            out = _tasks.get_service().detail(str(task_id))
            if out is None:
                return jsonify({"ok": False, "code": "not_found",
                                "error": "任务不存在：%s" % task_id}), 404
            return jsonify(out)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] detail 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503

    @app.route("/api/session-tasks/<task_id>/events", methods=["GET"])
    @require_token
    @trace_route("TaskEvents")
    def api_tasks_events(task_id):
        if not _tasks.enabled():
            return _disabled()
        after, err = _int_arg("after_seq", 0, 0, 1_000_000)
        if err is not None:
            return err
        limit, err = _int_arg("limit", 200, 1, 1000)
        if err is not None:
            return err
        try:
            svc = _tasks.get_service()
            if svc.get_task(str(task_id)) is None:
                return jsonify({"ok": False, "code": "not_found",
                                "error": "任务不存在：%s" % task_id}), 404
            return jsonify({"ok": True, "task_id": str(task_id),
                            "events": svc.events(str(task_id), after_seq=int(after),
                                                 limit=int(limit))})
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] events 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503

    @app.route("/api/session-tasks/<task_id>/cancel", methods=["POST"])
    @require_token
    @trace_route("TaskCancel")
    def api_tasks_cancel(task_id):
        if not _tasks.enabled():
            return _disabled()
        data = request.get_json(silent=True) or {}
        try:
            res = _tasks.get_service().cancel(
                str(task_id), reason=str(data.get("reason") or "user_cancel"),
                cmd_id=str(data.get("cmd_id") or ""), actor="user")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] cancel 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503
        if res.get("ok"):
            return jsonify(res)
        return jsonify(res), _status_for_code(str(res.get("code") or ""))

    @app.route("/api/session-tasks/<task_id>/resume", methods=["POST"])
    @require_token
    @trace_route("TaskResume")
    def api_tasks_resume(task_id):
        if not _tasks.enabled():
            return _disabled()
        data = request.get_json(silent=True) or {}
        if not _tasks.resume_runner_available():
            return jsonify({"ok": False, "code": "resume_unavailable",
                            "error": "恢复执行器不可用（启动期未注入 resume runner）"}), 409
        try:
            svc = _tasks.get_service()
            res = svc.resume(
                str(task_id), confirm_crash_loop=bool(data.get("confirm_crash_loop")),
                cmd_id=str(data.get("cmd_id") or ""), actor="user")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] resume 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503
        if not res.get("ok"):
            return jsonify(res), _status_for_code(str(res.get("code") or ""))
        if res.get("already") is True:
            return jsonify(res)
        try:
            task = svc.get_task(str(task_id)) or {}
            prompt = svc.resume_prompt(str(task_id))
        except Exception:  # noqa: BLE001
            prompt = ""
        if not prompt:
            return jsonify({"ok": False, "code": "resume_prompt_unavailable",
                            "error": "恢复已登记但无法构造续跑提示", "task_id": str(task_id)}), 409
        launched = _tasks.launch_task_resume(
            str(task_id), str(task.get("session_id") or ""), prompt,
            str(task.get("turn_id") or ""))
        if not launched.get("started"):
            return jsonify({"ok": False, "code": str(launched.get("code") or "resume_start_failed"),
                            "error": "恢复已登记但执行器未能启动（详见服务日志）",
                            "task_id": str(task_id)}), 500
        out = dict(res)
        out["started"] = True
        return jsonify(out), 202

    @app.route("/api/session-tasks/<task_id>/steps/<step_id>/reconcile", methods=["POST"])
    @require_token
    @trace_route("TaskStepReconcile")
    def api_tasks_step_reconcile(task_id, step_id):
        if not _tasks.enabled():
            return _disabled()
        data = request.get_json(silent=True) or {}
        resolution = str(data.get("resolution") or "").strip().lower()
        if resolution not in ("succeeded", "failed"):
            return jsonify({"ok": False, "code": "invalid_resolution",
                            "error": "resolution 必须是 succeeded 或 failed"}), 400
        try:
            res = _tasks.get_service().reconcile(
                str(task_id), str(step_id), resolution,
                note=str(data.get("note") or ""), cmd_id=str(data.get("cmd_id") or ""),
                actor="operator")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[tasks] reconcile 失败: %s", exc)
            return jsonify({"ok": False, "code": "store_unavailable",
                            "error": _safe(exc, logger)}), 503
        if res.get("ok"):
            return jsonify(res)
        return jsonify(res), _status_for_code(str(res.get("code") or ""))
