"""E1-4c 会话智能路由：轮次大纲 / 每轮统计 / 导出 /（E4-5）轨迹

四条只读端点（都按 `session_id` 取会话，**不新增采集**，全部现算）：
  · GET /api/sessions/<session_id>/outline        → 每轮：用户问题 / 工具名 / 结论一句
  · GET /api/sessions/<session_id>/stats          → 每轮 tokens/工具数与汇总
  · GET /api/sessions/<session_id>/export?format=md|zip → 文件流（文件名 sha256 派生）
  · GET /api/sessions/<session_id>/trajectory     → E4-5 Inspector：消息/步骤只读投影（默认关）
  · GET /api/sessions/interrupted                 → P3 P0：上次进程遗留的中断回合候选（只读，默认关）
  · POST /api/sessions/<session_id>/resume        → P3 P1：显式恢复一个中断回合（默认关；不继承旧授权）
  · POST /api/sessions/<session_id>/dismiss       → P3 P1：丢弃一个中断回合候选（默认关；幂等）

【为什么文件名要派生】会话 ID 来自客户端（`sess_...` / 自定义），直接拼进
`Content-Disposition` 会有引号/控制字符注入面；这里只用 `sha256(sid)[:12]`。
"""
from __future__ import annotations

import logging
import os

from flask import Response, jsonify, request

from agent.server_auth import require_token
from agent.server_routes.tracing_decorator import trace_route
from agent.server_routes._errors import safe_error as _safe

logger = logging.getLogger(__name__)

EXPORT_FORMATS = ("md", "zip")

#: E4-5 Inspector 开关（默认关；判据只在这一处与 registry 登记项）
TRAJECTORY_ENABLED_ENV = "CP_INSPECTOR_ENABLED"


def _trajectory_enabled() -> bool:
    return str(os.environ.get(TRAJECTORY_ENABLED_ENV, "") or "").strip().lower() in (
        "1", "true", "yes", "on")


def _truthy_flag(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _latest_user_prompt(mgr, session_id: str) -> str:
    """取会话历史里最近一条非空用户提问（P3 P1：恢复时只重做这一条）。"""
    try:
        msgs = mgr.get_messages(session_id, limit=200) or []
    except Exception:  # noqa: BLE001 历史读失败按没有提问处理
        return ""
    for msg in reversed(msgs):
        if not isinstance(msg, dict):
            continue
        if str(msg.get("role") or "").strip().lower() not in ("user", "human"):
            continue
        content = str(msg.get("content") or "").strip()
        if content:
            return content
    return ""


def register_routes(app, state=None):
    from agent.context import session_insight as _insight
    from agent.context import trajectory as _trajectory

    def _mgr():
        from app_server import _session_mgr

        return _session_mgr

    def _load(session_id: str):
        """取 (meta, messages)；会话不存在回 (None, None)。"""
        mgr = _mgr()
        meta = mgr.get_session_metadata(session_id)
        if not meta:
            return None, None
        messages = mgr.get_messages(session_id, limit=_insight.MAX_ROUNDS * 8)
        return meta, messages

    @app.route("/api/sessions/<session_id>/outline", methods=["GET"])
    @trace_route("SessionOutline")
    def api_session_outline(session_id):
        """轮次大纲（只读）"""
        try:
            meta, messages = _load(session_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-insight] 读会话失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500
        if meta is None:
            return jsonify({"ok": False, "error": "会话不存在"}), 404
        doc = _insight.outline(messages)
        return jsonify({"ok": True, "session_id": session_id,
                        "title": meta.get("title", ""), **doc})

    @app.route("/api/sessions/<session_id>/stats", methods=["GET"])
    @trace_route("SessionStats")
    def api_session_stats(session_id):
        """每轮统计 + 汇总（只读）"""
        try:
            meta, messages = _load(session_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-insight] 读会话失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500
        if meta is None:
            return jsonify({"ok": False, "error": "会话不存在"}), 404
        doc = _insight.stats(messages)
        return jsonify({"ok": True, "session_id": session_id,
                        "message_count": meta.get("message_count", len(messages or [])),
                        **doc})

    @app.route("/api/sessions/<session_id>/trajectory", methods=["GET"])
    @trace_route("SessionTrajectory")
    def api_session_trajectory(session_id):
        """E4-5 Inspector：轨迹只读投影（默认关；开关关时不读会话）"""
        if not _trajectory_enabled():
            return jsonify({"ok": False, "code": "disabled",
                            "error": "轨迹查看未启用（CP_INSPECTOR_ENABLED=0）"})
        try:
            meta, messages = _load(session_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-insight] 读会话失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500
        if meta is None:
            return jsonify({"ok": False, "error": "会话不存在"}), 404
        doc = _trajectory.build(messages, limit=request.args.get("limit"),
                                offset=request.args.get("offset"))
        return jsonify({"ok": True, "session_id": session_id,
                        "title": meta.get("title", ""), **doc})

    # 【2026-12-25 P3 P0】会话重启恢复只读候选：GET /api/sessions/interrupted
    # 开关 CP_SESSION_TURNS_ENABLED（默认关）；关时 404，不读台账/会话。
    # 只读：不提供 resume/dismiss，不自动续跑（P3 P1 才做显式动作与前端待决定卡片）。
    @app.route("/api/sessions/interrupted", methods=["GET"])
    @require_token
    @trace_route("SessionInterrupted")
    def api_sessions_interrupted():
        """中断会话候选（只读；上次进程遗留的未结束回合；默认关）"""
        from agent import session_turns as _turns_mod

        if not _turns_mod.enabled():
            return jsonify({"ok": False, "code": "disabled",
                            "error": "会话回合台账未启用（CP_SESSION_TURNS_ENABLED=0）"}), 404
        try:
            rows = _turns_mod.interrupted_candidates(limit=request.args.get("limit"))
            try:
                mgr = _mgr()
            except Exception:  # noqa: BLE001 会话管理器不可用仍回候选（如实标 null）
                mgr = None
            for row in rows:
                meta = None
                exists = None
                title = ""
                if mgr is not None:
                    try:
                        meta = mgr.get_session_metadata(str(row.get("session_id") or ""))
                        exists = bool(meta)
                        title = str((meta or {}).get("title") or "")
                    except Exception:  # noqa: BLE001 单条会话读失败不影响候选列表
                        exists = None
                row["session_exists"] = exists
                row["session_title"] = title
            _turns_mod.audit_list(rows)
            return jsonify({"ok": True, "sessions": rows, "count": len(rows),
                            "enabled": True})
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-turns] 读取中断候选失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500

    # 【2026-12-25/26 P3 P1】显式恢复 / 丢弃中断会话回合（默认关；写动作 require_token）。
    # 恢复：只对当前候选或同一旧 turn 的幂等重放生效；旧会话已删除则拒绝；权限/审批/
    # 主线/工具集按当前环境重算（不继承旧授权）；新回合由注入的 runner 在后台执行。
    @app.route("/api/sessions/<session_id>/resume", methods=["POST"])
    @require_token
    @trace_route("SessionResume")
    def api_session_resume(session_id):
        """显式恢复一个中断会话回合（P3 P1；默认关；不继承旧授权/凭据）"""
        from agent import session_turns as _turns_mod

        if not _turns_mod.enabled():
            return jsonify({"ok": False, "code": "disabled",
                            "error": "会话回合台账未启用（CP_SESSION_TURNS_ENABLED=0）"}), 404
        data = request.get_json(silent=True) or {}
        turn_id = str(data.get("turn_id") or data.get("session_turn_id") or "").strip()
        confirm = _truthy_flag(data.get("confirm_crash_loop"))
        if not _turns_mod.resume_runner_available():
            _turns_mod.audit_event("session.turns.resume.denied",
                                   {"session_id": session_id, "turn_id": turn_id,
                                    "code": "resume_unavailable"}, "denied")
            return jsonify({"ok": False, "code": "resume_unavailable",
                            "error": "恢复执行器不可用（启动期未注入 resume runner）"}), 409
        try:
            mgr = _mgr()
            meta = mgr.get_session_metadata(session_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-turns] 恢复前读会话失败: %s", exc)
            return jsonify({"ok": False, "code": "session_lookup_failed",
                            "error": "会话读取失败（详见服务日志）"}), 500
        if not meta:
            _turns_mod.audit_event("session.turns.resume.denied",
                                   {"session_id": session_id, "turn_id": turn_id,
                                    "code": "session_not_found"}, "denied")
            return jsonify({"ok": False, "code": "session_not_found",
                            "error": "会话不存在或已删除，不能恢复"}), 404
        cand = _turns_mod.lookup_candidate(session_id, turn_id)
        prompt = ""
        if cand is not None:
            prompt = _latest_user_prompt(mgr, session_id)
            if not prompt:
                _turns_mod.audit_event("session.turns.resume.denied",
                                       {"session_id": session_id, "turn_id": turn_id,
                                        "code": "no_user_prompt"}, "denied")
                return jsonify({"ok": False, "code": "no_user_prompt",
                                "error": "会话历史里找不到最近一条用户提问，不能恢复"}), 409
        res = _turns_mod.resume_turn(session_id, turn_id, confirm_crash_loop=confirm)
        if res.get("ok") is not True:
            code = str(res.get("code") or "")
            status = 404 if code in ("session_not_found", "turn_not_found") else (
                500 if code == "write_failed" else 409)
            return jsonify(res), status
        if res.get("already") is True:
            return jsonify(res)
        if not prompt:
            prompt = _latest_user_prompt(mgr, session_id)
        if not prompt:
            return jsonify({"ok": False, "code": "no_user_prompt",
                            "error": "恢复已登记但会话历史里找不到用户提问",
                            "session_id": session_id, "turn_id": res.get("turn_id"),
                            "new_turn_id": res.get("new_turn_id")}), 409
        launched = _turns_mod.launch_resume(session_id, prompt,
                                             str(res.get("new_turn_id") or ""))
        if not launched.get("started"):
            code = str(launched.get("code") or "resume_start_failed")
            _turns_mod.audit_event("session.turns.resume.denied",
                                   {"session_id": session_id, "turn_id": res.get("turn_id"),
                                    "new_turn_id": res.get("new_turn_id"),
                                    "code": code}, "error")
            return jsonify({"ok": False, "code": code,
                            "error": "恢复已登记但执行器未能启动（详见服务日志）",
                            "session_id": session_id, "turn_id": res.get("turn_id"),
                            "new_turn_id": res.get("new_turn_id")}), 500
        out = dict(res)
        out["status"] = "resuming"
        out["started"] = True
        return jsonify(out), 202

    @app.route("/api/sessions/<session_id>/dismiss", methods=["POST"])
    @require_token
    @trace_route("SessionDismissInterrupted")
    def api_session_dismiss_interrupted(session_id):
        """丢弃一个中断会话候选（P3 P1；默认关；幂等）"""
        from agent import session_turns as _turns_mod

        if not _turns_mod.enabled():
            return jsonify({"ok": False, "code": "disabled",
                            "error": "会话回合台账未启用（CP_SESSION_TURNS_ENABLED=0）"}), 404
        data = request.get_json(silent=True) or {}
        turn_id = str(data.get("turn_id") or data.get("session_turn_id") or "").strip()
        res = _turns_mod.dismiss_turn(session_id, turn_id)
        if res.get("ok") is True:
            return jsonify(res)
        code = str(res.get("code") or "")
        status = 404 if code in ("session_not_found", "turn_not_found") else (
            500 if code == "write_failed" else 409)
        return jsonify(res), status

    # 【2026-12-05】导出一整段会话（md/zip）是本页最敏感的读面，与资产/健康度导出同档：
    #   require_token 放最外层（trace_route 的 wrapper 不用 functools.wraps，会丢标记）。
    @app.route("/api/sessions/<session_id>/export", methods=["GET"])
    @require_token
    @trace_route("SessionExport")
    def api_session_export(session_id):
        """导出会话（md 文本 / zip 包；文件名 sha256 派生）"""
        fmt = str(request.args.get("format") or "md").strip().lower()
        if fmt not in EXPORT_FORMATS:
            return jsonify({"ok": False, "error": "format 只支持 md | zip"}), 400
        try:
            meta, messages = _load(session_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-insight] 读会话失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500
        if meta is None:
            return jsonify({"ok": False, "error": "会话不存在"}), 404
        filename = _insight.export_filename(session_id, fmt)
        try:
            if fmt == "md":
                payload = _insight.to_markdown(meta, messages)
                resp = Response(payload, mimetype="text/markdown; charset=utf-8")
            else:
                payload = _insight.to_zip(meta, messages)
                resp = Response(payload, mimetype="application/zip")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[session-insight] 导出失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500
        resp.headers["Content-Disposition"] = 'attachment; filename="%s"' % filename
        resp.headers["Cache-Control"] = "no-store"
        return resp
