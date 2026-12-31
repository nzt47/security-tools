"""计划模式模型工具（P2 2027-01-01）：`enter_plan_mode` / `exit_plan_mode`。

复用 `agent.context.plan_mode` 的会话级状态机（与 `/api/plan-mode/*` 同一事实源）：
模型可以自己请求进入/退出计划模式；进入时按既有口径同步关闭 Auto work mode
（计划模式要求批准后才执行，自动模式无需等待确认，安全边界取严）。
只在主会话可用：`session_bind.current()` 取不到 ⇒ fail-closed（不回退到全局状态）。
"""
from __future__ import annotations

from typing import Any

from agent import tools as _tools
from agent.context import plan_mode, session_bind, work_mode


def _session_id() -> str:
    try:
        return str(session_bind.current() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _flatten(state: dict) -> dict:
    return {
        "ok": True,
        "session_id": state.get("session_id", ""),
        "plan_mode": bool(state.get("plan_mode")),
        "status": state.get("status", "idle"),
        "version": int(state.get("version") or 0),
        "plan": state.get("plan", ""),
        "feedback": state.get("feedback", []),
    }


def _error(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "error": message}


def register_all(dl: Any = None) -> None:  # noqa: ARG001
    @_tools.register(
        "enter_plan_mode",
        "进入计划模式（会话级）：先给出书面计划等待用户批准，批准前不执行改动。进入时会同时关闭自动工作模式（两者互斥）。Enter plan mode for this session",
        schema={"type": "object", "properties": {}},
    )
    def _enter_plan_mode(**kwargs):
        sid = _session_id()
        if not sid:
            return _error("no_session", "计划模式只能在主会话中切换（拿不到会话绑定）")
        try:
            state = plan_mode.enter(sid)
        except plan_mode.PlanModeError as exc:
            return _error(exc.code, exc.message)
        except Exception:  # noqa: BLE001
            return _error("enter_failed", "进入计划模式失败（详见服务日志）")
        note = ""
        try:
            if work_mode.is_auto(sid):
                work_mode.set_mode(sid, "manual", reason="plan_mode")
                note = "已同时关闭自动工作模式（与计划模式互斥）"
        except Exception:  # noqa: BLE001 联动失败不阻断进入计划模式
            pass
        out = _flatten(state)
        if note:
            out["note"] = note
        return out

    @_tools.register(
        "exit_plan_mode",
        "退出计划模式（会话级）：保留已写计划与版本历史；未批准的计划不会自动批准。Exit plan mode for this session",
        schema={"type": "object", "properties": {}},
    )
    def _exit_plan_mode(**kwargs):
        sid = _session_id()
        if not sid:
            return _error("no_session", "计划模式只能在主会话中切换（拿不到会话绑定）")
        try:
            state = plan_mode.exit(sid)
        except plan_mode.PlanModeError as exc:
            return _error(exc.code, exc.message)
        except Exception:  # noqa: BLE001
            return _error("exit_failed", "退出计划模式失败（详见服务日志）")
        return _flatten(state)


__all__ = ["register_all"]
