"""工作模式（自动）路由（/api/work-mode/*，2026-12-27 Owner QuickNote #149）

两条端点：
  · GET  /api/work-mode/state?session_id=   工作模式状态（只读；无记录返回 manual 默认态）
  · POST /api/work-mode/mode                {session_id, mode: manual|auto}（需令牌）

【为什么 GET 不挂令牌】与计划模式同口径：只读、与会话同权限的界面数据，主 UI 未配置
UI 令牌时也要能回填开关状态；写端点一律 require_token。
"""
from __future__ import annotations

import logging

from flask import jsonify, request

from agent.server_auth import require_token
from agent.server_routes.tracing_decorator import trace_route
from agent.server_routes._errors import safe_error as _safe

logger = logging.getLogger(__name__)


def _flatten(state: dict) -> dict:
    return {
        "ok": True,
        "session_id": state.get("session_id", ""),
        "mode": state.get("mode", "manual"),
        "is_auto": state.get("mode") == "auto",
        "round": int(state.get("round") or 0),
        "max_rounds": int(state.get("max_rounds") or 0),
        "stop_reason": state.get("stop_reason", ""),
        "updated_at": state.get("updated_at", ""),
    }


def _request_session_id() -> str:
    body = request.get_json(silent=True) or {}
    return str(body.get("session_id") or request.args.get("session_id") or "").strip()


def register_routes(app, state=None):
    from agent.context import work_mode

    @app.route("/api/work-mode/state", methods=["GET"])
    @trace_route("WorkModeState")
    def api_work_mode_state():
        """工作模式状态（只读；默认 manual）"""
        sid = _request_session_id()
        if not sid:
            return jsonify({"ok": False, "error": "session_id 不能为空"}), 400
        try:
            return jsonify(_flatten(work_mode.get_state(sid)))
        except work_mode.WorkModeError as exc:
            return jsonify({"ok": False, "code": exc.code, "error": exc.message}), 400
        except Exception as exc:  # noqa: BLE001
            logger.warning("[work-mode] 读取状态失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500

    @app.route("/api/work-mode/mode", methods=["POST"])
    @trace_route("WorkModeSetMode")
    @require_token
    def api_work_mode_set_mode():
        """切换工作模式 {session_id, mode: manual|auto}"""
        sid = _request_session_id()
        if not sid:
            return jsonify({"ok": False, "error": "session_id 不能为空"}), 400
        body = request.get_json(silent=True) or {}
        mode = str(body.get("mode") or "").strip().lower()
        if mode not in work_mode.MODES:
            return jsonify({"ok": False, "error": "mode 必须是 manual/auto 之一"}), 400
        try:
            result = work_mode.set_mode(sid, mode)
        except work_mode.WorkModeError as exc:
            # plan_mode_active 属于冲突 ⇒ 409；其余参数错误 400
            code = 409 if exc.code == "plan_mode_active" else 400
            return jsonify({"ok": False, "code": exc.code, "error": exc.message}), code
        except Exception as exc:  # noqa: BLE001
            logger.warning("[work-mode] 切换模式失败: %s", exc)
            return jsonify({"ok": False, "error": _safe(exc, logger)}), 500
        payload = _flatten(result)
        payload["ok"] = True
        logger.info("[work-mode] 切换 session=%s -> %s", sid, mode)
        return jsonify(payload)
