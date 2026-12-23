"""共享任务板模型工具（A1，2026-12-23）：team_task_create / list / get / update。

设计稿：docs/plan/2026-12-23-P1-组织调度补齐方案.md §A。

【边界】
1. 仅主会话可用：session_bind.current() 取不到 ⇒ ok=False（fail-closed）；子代理默认只读工具集不含这些工具。
2. 写入仍只走 TaskBoard（append-only + 乐观锁）；不直接写文件、不覆盖委派派生任务。
3. 手动任务 task_id=manual-<12hex>、source=agent_tool；依赖 claim 前必须全部 done。
4. 写范围只做路径提示（相对工作区、拒绝绝对路径与 ..），不做锁；失败返回结构化错误码。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from agent import tools as _tools

logger = logging.getLogger(__name__)

TOOL_NAMES = ("team_task_create", "team_task_list", "team_task_get", "team_task_update")

_VIEW_FIELDS = ("task_id", "status", "goal", "detail", "owner", "version",
                "depends_on", "write_scopes", "source", "subagent",
                "created_at", "updated_at", "lease_until", "board_action", "note")


def _resolve_actor() -> str:
    try:
        from agent.context import session_bind
        return str(session_bind.current() or "").strip()
    except Exception:  # noqa: BLE001 绑定不可用 ⇒ 调用方 no_session
        return ""


def _board():
    from agent.subagent.task_board import TaskBoard
    return TaskBoard()


def _view(row: Any) -> Dict[str, Any]:
    src = row if isinstance(row, dict) else {}
    out = {k: src.get(k) for k in _VIEW_FIELDS if k in src}
    out["title"] = src.get("goal") or ""
    return out


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "code": code, "error": message}
    out.update(extra)
    return out


def _board_error(exc: Exception) -> Dict[str, Any]:
    code = str(getattr(exc, "code", "") or "board_error")
    msg = str(getattr(exc, "message", "") or "任务板操作失败")
    return _err(code, msg)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _limit(value: Any, default: int = 50, hi: int = 200) -> int:
    n = _as_int(value, default)
    return max(1, min(n, hi))


@_tools.register(
    "team_task_create",
    "在共享任务板上创建手动任务（append-only；仅主会话）：title（≤120）、detail（≤4000）、可选 depends_on（已存在 task_id，claim 前需全部 done）、write_scopes（相对工作区路径提示）、owner。返回新 task_id（manual-<12hex>）。Create a manual task on the shared team task board.",
    schema={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "任务标题（必填，≤120 字符）"},
            "detail": {"type": "string", "description": "任务详情（可选，≤4000 字符）"},
            "depends_on": {"type": "array", "items": {"type": "string"},
                           "description": "依赖的已存在任务 id 列表（claim 前需全部 done）"},
            "write_scopes": {"type": "array", "items": {"type": "string"},
                             "description": "写范围提示（相对工作区路径/目录前缀，仅提示）"},
            "owner": {"type": "string", "description": "可选：初始认领者"},
        },
        "required": ["title"],
    },
)
def team_task_create(**kwargs: Any) -> Dict[str, Any]:
    actor = _resolve_actor()
    if not actor:
        return _err("no_session", "拿不到当前会话（仅主会话可写共享任务板）")
    try:
        rec = _board().create_task(
            title=str(kwargs.get("title") or ""),
            detail=str(kwargs.get("detail") or ""),
            depends_on=kwargs.get("depends_on"),
            write_scopes=kwargs.get("write_scopes"),
            owner=str(kwargs.get("owner") or ""),
            actor=actor,
        )
        return {"ok": True, "task": _view(rec)}
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ == "BoardError" or hasattr(exc, "code"):
            return _board_error(exc)
        logger.warning("[team_task_create] 失败: %s", type(exc).__name__)
        return _err("board_unavailable", "任务板操作失败（详见服务日志）")


@_tools.register(
    "team_task_list",
    "列出共享任务板当前任务（全量折叠读；只读）：可按 status 过滤、按 owner 或 unowned 过滤，limit 1..200（默认 50）。返回 tasks/count/total/counts。List shared team tasks (read-only).",
    schema={
        "type": "object",
        "properties": {
            "status": {"type": "string", "description": "可选：pending/running/done/failed/superseded"},
            "owner": {"type": "string", "description": "可选：按 owner 精确过滤"},
            "unowned": {"type": "boolean", "description": "可选：只返回未认领（true）或已认领（false）"},
            "limit": {"type": "integer", "description": "返回条数（1..200，默认 50）"},
        },
        "required": [],
    },
)
def team_task_list(**kwargs: Any) -> Dict[str, Any]:
    try:
        want_owner = str(kwargs.get("owner") or "").strip()
        unowned = kwargs.get("unowned")
        limit = _limit(kwargs.get("limit"))
        fetch = 200 if (want_owner or unowned is not None) else limit
        data = _board().board(status=str(kwargs.get("status") or ""), limit=fetch)
        rows: List[Dict[str, Any]] = list(data.get("records") or [])
        if want_owner:
            rows = [r for r in rows if str(r.get("owner") or "").strip() == want_owner]
        if unowned is not None:
            rows = [r for r in rows if (not str(r.get("owner") or "").strip()) == bool(unowned)]
        rows = rows[:limit]
        return {
            "ok": True,
            "tasks": [_view(r) for r in rows],
            "count": len(rows),
            "total": data.get("total"),
            "counts": data.get("counts"),
            "limit": limit,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("[team_task_list] 失败: %s", type(exc).__name__)
        return _err("board_unavailable", "读取任务板失败（详见服务日志）")


@_tools.register(
    "team_task_get",
    "读取共享任务板单个任务的当前态（只读）：task_id 必填；返回 status/owner/version/depends_on/write_scopes/detail 等。Get one shared team task (read-only).",
    schema={
        "type": "object",
        "properties": {"task_id": {"type": "string", "description": "任务 id"}},
        "required": ["task_id"],
    },
)
def team_task_get(**kwargs: Any) -> Dict[str, Any]:
    tid = str(kwargs.get("task_id") or "").strip()
    if not tid:
        return _err("invalid_task_id", "task_id 不能为空")
    try:
        row = _board().latest(tid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[team_task_get] 失败: %s", type(exc).__name__)
        return _err("board_unavailable", "读取任务板失败（详见服务日志）")
    if row is None:
        return _err("task_not_found", "看板上没有这个任务", task_id=tid)
    return {"ok": True, "task": _view(row)}


@_tools.register(
    "team_task_update",
    "更新共享任务板任务（append-only；仅主会话）：action=claim/release/handoff/ack/complete/reopen；可带 owner/to/note/expected_version（版本不符返回 stale_revision）；claim 要求依赖任务全部 done。Update a shared team task (append-only, optimistic lock).",
    schema={
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "任务 id"},
            "action": {"type": "string",
                       "enum": ["claim", "release", "handoff", "ack", "complete", "reopen"],
                       "description": "看板动作"},
            "owner": {"type": "string", "description": "认领者/动作执行者（缺省=当前会话）"},
            "to": {"type": "string", "description": "handoff 目标"},
            "note": {"type": "string", "description": "备注/原因"},
            "expected_version": {"type": "integer", "description": "可选：乐观锁期望版本"},
            "lease_seconds": {"type": "integer", "description": "认领/交接租约秒数（默认 1800）"},
        },
        "required": ["task_id", "action"],
    },
)
def team_task_update(**kwargs: Any) -> Dict[str, Any]:
    actor = _resolve_actor()
    if not actor:
        return _err("no_session", "拿不到当前会话（仅主会话可写共享任务板）")
    tid = str(kwargs.get("task_id") or "").strip()
    action = str(kwargs.get("action") or "").strip().lower()
    if not tid:
        return _err("invalid_task_id", "task_id 不能为空")
    if action not in ("claim", "release", "handoff", "ack", "complete", "reopen"):
        return _err("invalid_action", "未知看板动作：%s" % action)
    owner = str(kwargs.get("owner") or "").strip() or actor
    note = str(kwargs.get("note") or "")
    lease = _as_int(kwargs.get("lease_seconds"), 0)
    try:
        board = _board()
        latest = board.latest(tid)
        if latest is None:
            return _err("task_not_found", "看板上没有这个任务", task_id=tid)
        expected = kwargs.get("expected_version")
        if expected is not None and _as_int(expected, -1) != _as_int(latest.get("version"), 0):
            return _err("stale_revision", "任务版本已变化，请重新读取", task_id=tid,
                        expected_version=expected,
                        current_version=_as_int(latest.get("version"), 0))
        if action == "claim":
            rec = board.claim(tid, owner, note=note,
                              **(({"lease_seconds": lease}) if lease > 0 else {}))
        elif action == "release":
            rec = board.release(tid, owner=owner, note=note)
        elif action == "handoff":
            rec = board.handoff(tid, str(kwargs.get("to") or ""), owner=owner, note=note,
                                **(({"lease_seconds": lease}) if lease > 0 else {}))
        elif action == "ack":
            rec = board.ack(tid, owner=owner, note=note)
        elif action == "complete":
            rec = board.complete(tid, owner=owner, note=note)
        else:
            rec = board.reopen(tid, owner=owner, note=note)
        return {"ok": True, "task": _view(rec)}
    except Exception as exc:  # noqa: BLE001
        if hasattr(exc, "code"):
            return _board_error(exc)
        logger.warning("[team_task_update] 失败: %s", type(exc).__name__)
        return _err("board_unavailable", "任务板操作失败（详见服务日志）")


def register_all(dl: Any = None) -> None:  # noqa: ARG001
    for name in TOOL_NAMES:
        if name not in _tools._registry:
            logger.error("[team_task_tools] 工具 %s 未在注册表（导入期注册失败？）", name)
    logger.info("[team_task_tools] 工具 %s 已就绪（默认停用：YAML enabled=false）", ", ".join(TOOL_NAMES))
