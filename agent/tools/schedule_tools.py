# -*- coding: utf-8 -*-
"""计划任务模型工具（B2，2026-12-23）：schedule_create / schedule_list / schedule_view / schedule_edit。

对标 DSH Schedule 的模型工具（create/list/view/edit）。底层是 B1 的 agent_prompt 计划任务
（agent/agent_prompt_tasks.py）：到点新建会话并执行 prompt。

【边界】
1. 写工具（create/edit）只在主会话可用：session_bind.current() 拿不到 ⇒ ok=False（fail-closed）；
2. 时间规则支持 interval_sec / cron / rrule(+timezone)；target 支持 new_session（默认，每次新建会话）
   与 this_session（投递回当前会话的收件箱，会话空闲后执行）。校验交给 agent_prompt_tasks；
3. 删除计划任务不开放给模型（破坏性动作留给界面/人工）；模型可以 enabled=false 暂停；
4. 默认停用（YAML enabled:false），操作者启用后才进模型可见集。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from agent import tools as _tools

logger = logging.getLogger(__name__)

TOOL_NAMES = ("schedule_create", "schedule_list", "schedule_view", "schedule_edit")
_DOW = "一二三四五六日"


def _resolve_actor() -> str:
    try:
        from agent.context import session_bind
        return str(session_bind.current() or "").strip()
    except Exception:  # noqa: BLE001 绑定不可用 ⇒ 调用方 no_session
        return ""


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "code": code, "error": message}
    out.update(extra)
    return out


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value if value is not None else "").strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def _limit(value: Any, default: int = 50, hi: int = 200) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, hi))


def _schedule_text(task: Dict[str, Any]) -> str:
    cron = task.get("cron")
    if isinstance(cron, dict):
        try:
            hour = int(cron.get("hour", 0))
            minute = int(cron.get("minute", 0))
            dow = cron.get("day_of_week")
            if dow is None:
                prefix = "每天"
            else:
                dow_i = int(dow)
                prefix = ("每周" + _DOW[dow_i]) if 0 <= dow_i <= 6 else "每周"
            return "%s %02d:%02d" % (prefix, hour, minute)
        except (TypeError, ValueError):
            return "-"
    if "interval_sec" in task:
        try:
            return "每 %d 秒" % int(task["interval_sec"])
        except (TypeError, ValueError):
            return "-"
    if task.get("rrule"):
        tz = str(task.get("timezone") or "")
        return "RRULE %s%s" % (task.get("rrule"), ("（%s）" % tz) if tz else "")
    return "-"


def _create_schedule_fields(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """create：interval_sec / hour+minute(+day_of_week) / rrule 三选一。"""
    iv = kwargs.get("interval_sec")
    has_iv = iv is not None and str(iv).strip() != ""
    cron_any = any(kwargs.get(k) is not None for k in ("hour", "minute", "day_of_week"))
    rr = kwargs.get("rrule")
    has_rr = rr is not None and str(rr).strip() != ""
    if int(has_iv) + int(cron_any) + int(has_rr) > 1:
        return _err("invalid_schedule", "interval_sec / hour+minute / rrule 只能给一种")
    if has_iv:
        if kwargs.get("timezone") is not None and str(kwargs.get("timezone") or "").strip():
            return _err("invalid_schedule", "timezone 只能与 rrule 搭配使用")
        return {"ok": True, "interval_sec": iv, "cron": None, "rrule": None, "timezone": ""}
    if has_rr:
        return {"ok": True, "interval_sec": None, "cron": None,
                "rrule": rr, "timezone": str(kwargs.get("timezone") or "")}
    if not cron_any:
        return _err("invalid_schedule", "必须提供 interval_sec、hour+minute（每日）或 rrule")
    if kwargs.get("hour") is None or kwargs.get("minute") is None:
        return _err("invalid_schedule", "cron 需要同时提供 hour 与 minute")
    if kwargs.get("timezone") is not None and str(kwargs.get("timezone") or "").strip():
        return _err("invalid_schedule", "timezone 只能与 rrule 搭配使用")
    return {"ok": True, "interval_sec": None, "rrule": None, "timezone": "",
            "cron": {"hour": kwargs.get("hour"), "minute": kwargs.get("minute"),
                     "day_of_week": kwargs.get("day_of_week")}}


def _edit_schedule_fields(existing: Dict[str, Any], kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """edit：缺省沿用原排程；改 cron 时未提供的 hour/minute/day_of_week 沿用原值；rrule(+timezone) 可切换。"""
    has_any = any(kwargs.get(k) is not None for k in
                  ("interval_sec", "hour", "minute", "day_of_week", "rrule", "timezone"))
    if not has_any:
        return {"ok": True, "fields": {}}
    iv = kwargs.get("interval_sec")
    has_iv = iv is not None and str(iv).strip() != ""
    cron_any = any(kwargs.get(k) is not None for k in ("hour", "minute", "day_of_week"))
    rrule_present = kwargs.get("rrule") is not None
    tz_present = kwargs.get("timezone") is not None
    if int(has_iv) + int(cron_any) + int(rrule_present) > 1:
        return _err("invalid_schedule", "interval_sec / hour+minute / rrule 只能给一种")
    if has_iv:
        if tz_present and str(kwargs.get("timezone") or "").strip():
            return _err("invalid_schedule", "timezone 只能与 rrule 搭配使用")
        return {"ok": True, "fields": {"interval_sec": iv}}
    if rrule_present:
        out = {"rrule": kwargs.get("rrule")}
        if tz_present:
            out["timezone"] = kwargs.get("timezone") or ""
        return {"ok": True, "fields": out}
    if not cron_any:
        if tz_present:
            return {"ok": True, "fields": {"timezone": kwargs.get("timezone") or ""}}
        return {"ok": True, "fields": {}}
    if tz_present and str(kwargs.get("timezone") or "").strip():
        return _err("invalid_schedule", "timezone 只能与 rrule 搭配使用")
    base = existing.get("cron") if isinstance(existing.get("cron"), dict) else {}
    hour = kwargs.get("hour") if kwargs.get("hour") is not None else base.get("hour")
    minute = kwargs.get("minute") if kwargs.get("minute") is not None else base.get("minute")
    dow = kwargs.get("day_of_week") if kwargs.get("day_of_week") is not None else base.get("day_of_week")
    if hour is None or minute is None:
        return _err("invalid_schedule", "修改 cron 需提供 hour+minute（或切换为 interval_sec）")
    return {"ok": True, "fields": {"cron": {"hour": hour, "minute": minute, "day_of_week": dow}}}


def _audit(action: str, actor: str, subject: str, payload: Dict[str, Any], status: str = "ok") -> None:
    try:
        from agent.audit.facade import audit as _audit
        _audit.record(action, actor=actor, subject=subject, payload=payload, status=status)
    except Exception:  # noqa: BLE001 审计失败不影响工具结果
        pass


def _audit_payload(task: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "name": str(task.get("name") or ""),
        "mode": str(task.get("mode") or "auto"),
        "enabled": bool(task.get("enabled", True)),
        "prompt_len": len(str(task.get("prompt") or "")),
        "target": str(task.get("target") or "new_session"),
    }
    if task.get("target_session_id"):
        out["target_session_id"] = str(task.get("target_session_id"))
    if isinstance(task.get("cron"), dict):
        out["cron"] = dict(task["cron"])
    if "interval_sec" in task:
        out["interval_sec"] = task.get("interval_sec")
    if task.get("rrule"):
        out["rrule"] = task.get("rrule")
        out["timezone"] = task.get("timezone", "")
    return out


def _runtime_state(task_id: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {"registered": False}
    try:
        from agent.task_scheduler import get_scheduler
        sched = get_scheduler()
        task = sched.get_task(str(task_id))
        if isinstance(task, dict):
            out["registered"] = True
            out["enabled"] = bool(task.get("enabled", True))
            last_run = task.get("last_run")
            out["last_run"] = last_run.isoformat() if hasattr(last_run, "isoformat") else (
                str(last_run) if last_run else None)
            out["last_result"] = task.get("last_result") or {}
            out["running"] = bool(task.get("_running"))
    except Exception:  # noqa: BLE001 调度器不可用时只返回持久化配置
        pass
    return out


@_tools.register(
    "schedule_create",
    "创建计划任务（指令投递）：name（必填）、prompt（必填，≤8000）。target 可选 new_session（默认，到点新建会话并执行）或 this_session（投递回**当前会话**的收件箱，等该会话空闲后执行；不会新建会话）。排程三选一：interval_sec（每隔 N 秒）、hour+minute（每日；可选 day_of_week 0=周一..6=周日）或 rrule（RFC5545 子集，FREQ=DAILY/WEEKLY/MONTHLY/YEARLY，可配 BYHOUR/BYMINUTE/BYDAY 等；可选 timezone IANA 时区名）；可选 mode（auto/plain/retrieval/full/full_stream）、agent、line、permission_mode、timeout_sec、enabled。仅主会话可调用。Create a scheduled agent-prompt task.",
    schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "任务名称（必填，≤80 字符）"},
            "prompt": {"type": "string", "description": "到点投递到新会话的指令（必填，≤8000 字符）"},
            "target": {"type": "string", "enum": ["new_session", "this_session"], "description": "可选：投递目标（默认 new_session=每次新建会话；this_session=投递回当前会话收件箱，空闲后执行）"},
            "interval_sec": {"type": "integer", "description": "每隔多少秒执行一次（1..2592000）；与 hour/minute、rrule 三选一"},
            "hour": {"type": "integer", "description": "每天几点（0-23）；需与 minute 同时提供"},
            "minute": {"type": "integer", "description": "每小时的分钟（0-59）"},
            "day_of_week": {"type": "integer", "description": "可选：每周几（0=周一..6=周日）；缺省=每天"},
            "rrule": {"type": "string", "description": "可选：RFC5545 RRULE 子集（如 FREQ=DAILY;BYHOUR=9;BYMINUTE=30 或 FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=0）；FREQ 仅 DAILY/WEEKLY/MONTHLY/YEARLY；与 interval_sec/hour/minute 互斥"},
            "timezone": {"type": "string", "description": "可选：IANA 时区名（如 Asia/Shanghai），仅 rrule 可用；缺省=服务器本地时区"},
            "mode": {"type": "string", "description": "可选：auto/plain/retrieval/full/full_stream（默认 auto）"},
            "agent": {"type": "string", "description": "可选：投递会话绑定的分身名（缺省=母体）"},
            "line": {"type": "string", "description": "可选：投递会话绑定的主线 id（缺省=全局）"},
            "permission_mode": {"type": "string", "description": "可选：read_only/workspace/auto/full（缺省按默认）"},
            "timeout_sec": {"type": "integer", "description": "可选：单次回合上限秒数（30..7200，默认 900）"},
            "enabled": {"type": "boolean", "description": "可选：创建后是否启用（默认 true）"},
        },
        "required": ["name", "prompt"],
    },
)
def schedule_create(**kwargs: Any) -> Dict[str, Any]:
    actor = _resolve_actor()
    if not actor:
        return _err("no_session", "拿不到当前会话（仅主会话可创建计划任务）")
    name = str(kwargs.get("name") or "").strip()
    prompt = str(kwargs.get("prompt") or "")
    if not name:
        return _err("invalid_name", "name 不能为空")
    if not prompt.strip():
        return _err("invalid_prompt", "prompt 不能为空")
    plan = _create_schedule_fields(kwargs)
    if not plan.get("ok"):
        return _err(str(plan.get("code") or "invalid_schedule"), str(plan.get("error") or "排程无效"))
    target = str(kwargs.get("target") or "new_session").strip().lower()
    if target not in ("new_session", "this_session"):
        return _err("invalid_target", "target 必须是 new_session 或 this_session")
    target_session_id = actor if target == "this_session" else ""
    try:
        from agent.agent_prompt_tasks import create_agent_prompt_task
        res = create_agent_prompt_task(
            name=name, prompt=prompt,
            interval_sec=plan.get("interval_sec"), cron=plan.get("cron"),
            rrule=plan.get("rrule"), timezone=str(plan.get("timezone") or ""),
            mode=str(kwargs.get("mode") or "auto"),
            enabled=_as_bool(kwargs.get("enabled"), True),
            target=target, target_session_id=target_session_id,
            agent=str(kwargs.get("agent") or ""),
            line=str(kwargs.get("line") or ""),
            permission_mode=str(kwargs.get("permission_mode") or ""),
            timeout_sec=kwargs.get("timeout_sec"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[schedule_create] 失败: %s", type(exc).__name__)
        return _err("schedule_unavailable", "创建计划任务失败（详见服务日志）")
    if not res.get("ok"):
        return _err("invalid_field", str(res.get("error") or "创建失败"))
    task = res.get("task") or {}
    _audit("schedule.create", actor, str(task.get("id") or ""), _audit_payload(task))
    out = dict(task)
    out["schedule_text"] = _schedule_text(task)
    return {"ok": True, "task": out}


@_tools.register(
    "schedule_list",
    "列出计划任务（指令投递；只读）：可按 status（all/enabled/disabled）过滤、limit 1..200（默认 50）。返回 tasks/count/total/limit（prompt 给预览，全文用 schedule_view）。List scheduled agent-prompt tasks (read-only).",
    schema={
        "type": "object",
        "properties": {
            "status": {"type": "string", "description": "可选：all/enabled/disabled（默认 all）"},
            "limit": {"type": "integer", "description": "返回条数（1..200，默认 50）"},
        },
        "required": [],
    },
)
def schedule_list(**kwargs: Any) -> Dict[str, Any]:
    status = str(kwargs.get("status") or "").strip().lower()
    if status and status not in ("all", "enabled", "disabled"):
        return _err("invalid_status", "status 只能是 all/enabled/disabled")
    limit = _limit(kwargs.get("limit"))
    try:
        from agent.agent_prompt_tasks import list_agent_prompt_tasks
        rows = list(list_agent_prompt_tasks().get("tasks") or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("[schedule_list] 失败: %s", type(exc).__name__)
        return _err("schedule_unavailable", "读取计划任务失败（详见服务日志）")
    if status == "enabled":
        rows = [t for t in rows if t.get("enabled", True)]
    elif status == "disabled":
        rows = [t for t in rows if not t.get("enabled", True)]
    total = len(rows)
    out = []
    for t in rows[:limit]:
        item = dict(t)
        item["prompt_preview"] = str(item.pop("prompt", "") or "")[:120]
        item["schedule_text"] = _schedule_text(t)
        out.append(item)
    return {"ok": True, "tasks": out, "count": len(out), "total": total, "limit": limit}


@_tools.register(
    "schedule_view",
    "查看单条计划任务（只读）：task_id 必填；返回完整 prompt、排程、enabled、mode 等配置与运行时状态（last_run/last_result/running，若已注册进调度器）。View one scheduled agent-prompt task (read-only).",
    schema={
        "type": "object",
        "properties": {"task_id": {"type": "string", "description": "计划任务 id"}},
        "required": ["task_id"],
    },
)
def schedule_view(**kwargs: Any) -> Dict[str, Any]:
    tid = str(kwargs.get("task_id") or "").strip()
    if not tid:
        return _err("invalid_task_id", "task_id 不能为空")
    try:
        from agent.agent_prompt_tasks import get_agent_prompt_task
        task = get_agent_prompt_task(tid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[schedule_view] 失败: %s", type(exc).__name__)
        return _err("schedule_unavailable", "读取计划任务失败（详见服务日志）")
    if task is None:
        return _err("task_not_found", "没有这个计划任务", task_id=tid)
    out = dict(task)
    out["schedule_text"] = _schedule_text(task)
    out["runtime"] = _runtime_state(tid)
    return {"ok": True, "task": out}


@_tools.register(
    "schedule_edit",
    "修改计划任务（指令投递；仅主会话）：task_id 必填；可改 enabled（暂停/恢复）、name、prompt、target（new_session=每次新建会话 / this_session=投递回当前会话收件箱）、排程（interval_sec 或 hour/minute[/day_of_week] 或 rrule[+timezone]，三类可互切；改 cron 可只给要改的字段）、mode、agent、line、permission_mode、timeout_sec。至少给一个要改的字段。Edit a scheduled agent-prompt task.",
    schema={
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "计划任务 id"},
            "enabled": {"type": "boolean", "description": "暂停（false）/恢复（true）"},
            "name": {"type": "string", "description": "新名称（≤80）"},
            "prompt": {"type": "string", "description": "新指令（≤8000）"},
            "target": {"type": "string", "enum": ["new_session", "this_session"], "description": "投递目标：new_session（每次新建会话）/ this_session（投递回当前会话收件箱）"},
            "interval_sec": {"type": "integer", "description": "改为间隔秒数（与 cron、rrule 互斥）"},
            "hour": {"type": "integer", "description": "每天几点（0-23）；可单独改（沿用原 minute）"},
            "minute": {"type": "integer", "description": "每分钟（0-59）"},
            "day_of_week": {"type": "integer", "description": "每周几（0=周一..6=周日）"},
            "rrule": {"type": "string", "description": "改为 RFC5545 RRULE 子集（FREQ=DAILY/WEEKLY/MONTHLY/YEARLY 等，与 interval_sec/hour/minute 互斥）"},
            "timezone": {"type": "string", "description": "IANA 时区名（如 Asia/Shanghai），仅 rrule 可用；修改 rrule 时可一起改，或单独改 rrule 任务的时区"},
            "mode": {"type": "string", "description": "auto/plain/retrieval/full/full_stream"},
            "agent": {"type": "string", "description": "投递会话绑定的分身名"},
            "line": {"type": "string", "description": "投递会话绑定的主线 id"},
            "permission_mode": {"type": "string", "description": "read_only/workspace/auto/full"},
            "timeout_sec": {"type": "integer", "description": "单次回合上限秒数（30..7200）"},
            "expected_version": {"type": "integer", "description": "可选：乐观锁版本号（schedule_view 返回的 version）；与当前不一致时返回 version_conflict"},
        },
        "required": ["task_id"],
    },
)
def schedule_edit(**kwargs: Any) -> Dict[str, Any]:
    actor = _resolve_actor()
    if not actor:
        return _err("no_session", "拿不到当前会话（仅主会话可修改计划任务）")
    tid = str(kwargs.get("task_id") or "").strip()
    if not tid:
        return _err("invalid_task_id", "task_id 不能为空")
    fields: Dict[str, Any] = {}
    for key in ("name", "prompt", "mode", "agent", "line", "permission_mode", "timeout_sec"):
        if kwargs.get(key) is not None:
            fields[key] = kwargs[key]
    if kwargs.get("expected_version") is not None:
        fields["expected_version"] = kwargs.get("expected_version")
    if kwargs.get("enabled") is not None:
        fields["enabled"] = _as_bool(kwargs.get("enabled"), False)
    if kwargs.get("target") is not None:
        target = str(kwargs.get("target") or "").strip().lower()
        if target not in ("new_session", "this_session"):
            return _err("invalid_target", "target 必须是 new_session 或 this_session")
        fields["target"] = target
        fields["target_session_id"] = actor if target == "this_session" else ""
    if any(kwargs.get(k) is not None for k in
           ("interval_sec", "hour", "minute", "day_of_week", "rrule", "timezone")):
        try:
            from agent.agent_prompt_tasks import get_agent_prompt_task
            existing = get_agent_prompt_task(tid)
        except Exception:  # noqa: BLE001
            existing = None
        if existing is None:
            return _err("task_not_found", "没有这个计划任务", task_id=tid)
        plan = _edit_schedule_fields(existing, kwargs)
        if not plan.get("ok"):
            return _err(str(plan.get("code") or "invalid_schedule"), str(plan.get("error") or "排程无效"))
        fields.update(plan.get("fields") or {})
    if not fields:
        return _err("no_fields", "没有要修改的字段（至少给 enabled/name/prompt/排程 之一）")
    try:
        from agent.agent_prompt_tasks import update_agent_prompt_task
        res = update_agent_prompt_task(tid, **fields)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[schedule_edit] 失败: %s", type(exc).__name__)
        return _err("schedule_unavailable", "修改计划任务失败（详见服务日志）")
    if not res.get("ok"):
        code = str(res.get("code") or "invalid_field")
        out = _err(code, str(res.get("error") or "修改失败"), task_id=tid)
        if res.get("current_version") is not None:
            out["current_version"] = res.get("current_version")
        return out
    task = res.get("task") or {}
    _audit("schedule.edit", actor, tid, _audit_payload(task))
    out = dict(task)
    out["schedule_text"] = _schedule_text(task)
    out["runtime"] = _runtime_state(tid)
    return {"ok": True, "task": out}


def register_all(dl: Any = None) -> None:  # noqa: ARG001
    for name in TOOL_NAMES:
        if name not in _tools._registry:
            logger.error("[schedule_tools] 工具 %s 未在注册表（导入期注册失败？）", name)
    logger.info("[schedule_tools] 工具 %s 已就绪（默认停用：YAML enabled=false）", ", ".join(TOOL_NAMES))
