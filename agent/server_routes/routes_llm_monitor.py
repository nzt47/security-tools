"""
云枢 · LLM 通信监控路由
提供收发记录查询、统计、详情和清除 API
"""

import logging
from flask import jsonify, request
from agent.server_auth import require_token
from agent.server_routes.tracing_decorator import trace_route
from agent.server_routes._errors import safe_error as _safe

logger = logging.getLogger(__name__)


def register_routes(app, state):
    """注册 LLM 监控相关路由"""

    def _get_monitor():
        from ..llm_monitor import get_monitor
        return get_monitor()

    # ═══════════════════════════════════════════════════
    #  获取记录列表
    # ═══════════════════════════════════════════════════

    @app.route("/api/llm-monitor/records", methods=["GET"])
    @trace_route("LLMMonitor")
    def api_llm_monitor_records():
        """获取 LLM 通信记录列表（倒序）"""
        try:
            limit = request.args.get("limit", 50, type=int)
            offset = request.args.get("offset", 0, type=int)
            session_id = request.args.get("session_id", "")
            source = request.args.get("source", "")

            monitor = _get_monitor()
            records, total = monitor.get_records(
                limit=min(limit, 200),
                offset=offset,
                session_id=session_id,
                source=source,
            )
            return jsonify({
                "records": records,
                "total": total,
                "limit": limit,
                "offset": offset,
            })
        except Exception as e:
            logger.error("获取 LLM 监控记录失败: %s", e)
            return jsonify({"ok": False, "error": _safe(e, logger)}), 500

    # ═══════════════════════════════════════════════════
    #  获取统计概览
    # ═══════════════════════════════════════════════════

    @app.route("/api/llm-monitor/stats", methods=["GET"])
    @trace_route("LLMMonitor")
    def api_llm_monitor_stats():
        """获取 LLM 通信统计概览（含会话快照持久化信息）"""
        try:
            monitor = _get_monitor()
            # 【2026-11-29】按会话取数：面板的「Token 用量 / 输出速度」必须跟选中会话走
            #   （记录本身带 session_id；不传 = 全局，保持旧行为）。
            _sid = str(request.args.get("session_id") or "").strip()
            stats = monitor.get_stats(_sid)
            stats.update({
                "enabled": monitor.enabled,
                "max_records": monitor._max,
                "buffer_usage": f"{monitor.record_count}/{monitor._max}",
                # 服务关闭时会话最后一条通信的落盘快照（重开后回填并展示）
                "persisted": monitor.persisted_info(),
                "restored_from_disk": bool(getattr(monitor, "restored_from_disk", False)),
            })
            return jsonify(stats)
        except Exception as e:
            logger.error("获取 LLM 监控统计失败: %s", e)
            return jsonify({"ok": False, "error": _safe(e, logger)}), 500

    # ═══════════════════════════════════════════════════
    #  启用/禁用/清除
    # ═══════════════════════════════════════════════════

    @app.route("/api/llm-monitor/toggle", methods=["POST"])
    @trace_route("LLMMonitor")
    @require_token
    def api_llm_monitor_toggle():
        """启用或禁用监控"""
        try:
            data = request.get_json(silent=True) or {}
            enabled = data.get("enabled", True)
            monitor = _get_monitor()
            monitor.set_enabled(enabled)
            return jsonify({"ok": True, "enabled": enabled})
        except Exception as e:
            return jsonify({"ok": False, "error": _safe(e, logger)}), 500

    @app.route("/api/llm-monitor/clear", methods=["POST"])
    @trace_route("LLMMonitor")
    @require_token
    def api_llm_monitor_clear():
        """清除所有记录"""
        try:
            monitor = _get_monitor()
            count = monitor.record_count
            monitor.clear()
            return jsonify({"ok": True, "cleared": count})
        except Exception as e:
            return jsonify({"ok": False, "error": _safe(e, logger)}), 500
