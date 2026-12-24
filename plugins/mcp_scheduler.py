# plugins/mcp_scheduler.py
# -*- coding: utf-8 -*-
"""云枢 MCP 与调度域插件（任务 T1.8）：MCP 服务管理 / 定时任务 / 计划调度 / 异步任务。

从 app_server.py 迁移而来，路由路径与行为 100% 不变：
  - MCP 服务：/api/mcp/services、/api/mcp/services/<string:service_id>、/api/mcp/enable
  - 定时任务：/api/scheduler/*
  - 计划调度：/api/schedules*
  - 异步任务：/api/tasks*

共享依赖约定（PLAN-1 §4）：
  - 模块顶层只 import flask / plugin_api / 标准库，绝不顶层 import app_server（循环导入红线）；
  - 共享装饰器（require_token / log_request）与全局单例（_network_config_mgr、_safety_guard）
    保留在 app_server.py，视图函数内延迟 import，调用时才执行；
  - 调度器/MCP 执行器单例（get_scheduler / get_schedule_scheduler / get_async_executor）
    按项目 SingletonManager 风格在函数内延迟取用。
"""
import functools
import logging

from flask import Blueprint, request, jsonify

from .plugin_api import Plugin, register_plugin

# 【P1-front 第三批 · 2026-10-05】统一响应信封（阶段 2 / R3）。
# 该模块顶层只依赖 flask/plugin_api/标准库；信封模块同样只依赖 stdlib + flask，
# 不触发本文件头注里那条"绝不顶层 import app_server"的循环导入红线。
from agent.api_envelope import ok as _ok

bp = Blueprint("mcp_scheduler", __name__)


# ════════════════════════════════════════════════════════════════════════════
#  共享装饰器（延迟包装）
# ----------------------------------------------------------------------------
# require_token / log_request 保留在 app_server.py；插件顶层不得 import app_server
# （循环导入红线，PLAN-1 §4），故在请求时取用真实装饰器再调用。
# 包装顺序与语义和迁移前一致：日志装饰器在内、令牌校验装饰器在外。
# ════════════════════════════════════════════════════════════════════════════

# 【2026-10-03 迁移 · 审计 M-40】原实现是每个插件各抄一份 _lazy_wrap/_require_token/_log_request
# （实测 5 份定义、64 处使用；改一处不会同步其余四处 —— 本仓已有两份掩码规则「对齐而非
# 共用」、以及一次 require_token 空装饰器 fail-open 的前科）。现统一到 plugins/plugin_api.py，
# 此处只保留**同名别名**，使全部 @_require_token / @_log_request 调用点零改动。
from .plugin_api import log_request as _log_request, require_auth as _require_token

logger = logging.getLogger(__name__)

#: 响应体里**只给固定文案**：异常原文与类名都不许进响应（py/stack-trace-exposure，
#: §8 陷阱 15 / §11.42 B）。原文只进日志；已知的配置问题在 validate 阶段已经
#: 以 errors 列表的形式返回（那是**返回值**而非异常，不受此限制）。
_INTERNAL_ERROR_MSG = "服务器内部错误，请稍后重试或查看服务端日志。"
_BAD_CONFIG_MSG = "配置无效，请检查必填字段与取值后重试。"


def _internal_error(exc: BaseException) -> str:
    """记日志 + 回固定文案（返回值里不出现异常对象的任何派生串）。"""
    logger.warning("[mcp-scheduler-api] 请求失败: %s", exc)
    return _INTERNAL_ERROR_MSG


def _bad_config(exc: BaseException) -> str:
    """同样的口径用于 ValueError：原文进日志，响应只回 400 的固定文案。"""
    logger.warning("[mcp-scheduler-api] 配置被拒: %s", exc)
    return _BAD_CONFIG_MSG


# ════════════════════════════════════════════════════════════
#  MCP 服务管理 API
# ════════════════════════════════════════════════════════════

@bp.route("/api/mcp/services", methods=["GET"])
@_require_token
@_log_request(show_response=False)
def api_mcp_services_get():
    """获取所有 MCP 服务（**已迁移到统一信封**）。

    【P1-front 第三批】载荷**一字未动**（仍是 `{ok, services}`），只是装进 `ok()` 的 data
    并带上 `X-Envelope: v2`。消费方只有 `pages/hub/tools/mcp.tsx` 一个文件。
    【注意】同路径还有一个 POST（新建服务），那是**另一个端点**（`api_mcp_service_add`），
    两者不是"重复注册"（运行期 url_map 实测两条规则、方法不同），故只迁 GET 这一侧。
    """
    from app_server import _network_config_mgr
    try:
        services = _network_config_mgr.get_mcp_services()
        return _ok({"ok": True, "services": services})
    except Exception as e:
        return jsonify({"ok": False, "error": _internal_error(e)}), 500


@bp.route("/api/mcp/services/<string:service_id>", methods=["GET"])
@_require_token
@_log_request(show_response=False)
def api_mcp_service_get(service_id):
    """获取单个 MCP 服务"""
    from app_server import _network_config_mgr
    try:
        service = _network_config_mgr.get_mcp_service(service_id)
        if service:
            return jsonify({"ok": True, "service": service})
        return jsonify({"ok": False, "error": "服务不存在"}), 404
    except Exception as e:
        return jsonify({"ok": False, "error": _internal_error(e)}), 500


@bp.route("/api/mcp/services", methods=["POST"])
@_require_token
@_log_request()
def api_mcp_service_add():
    """添加 MCP 服务"""
    from app_server import _network_config_mgr
    try:
        data = request.get_json() or {}
        service = data.get("service", {})
        
        # 验证配置
        errors = _network_config_mgr.validate_mcp_service(service)
        if errors:
            return jsonify({"ok": False, "errors": errors}), 400
        
        result = _network_config_mgr.add_mcp_service(service)
        return jsonify({"ok": True, "service": result})
    except ValueError as e:
        return jsonify({"ok": False, "error": _bad_config(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": _internal_error(e)}), 500


@bp.route("/api/mcp/services/<string:service_id>", methods=["PUT"])
@_require_token
@_log_request()
def api_mcp_service_update(service_id):
    """更新 MCP 服务"""
    from app_server import _network_config_mgr
    try:
        data = request.get_json() or {}
        updates = data.get("updates", {})
        
        result = _network_config_mgr.update_mcp_service(service_id, updates)
        if result:
            return jsonify({"ok": True, "service": result})
        return jsonify({"ok": False, "error": "服务不存在"}), 404
    except ValueError as e:
        return jsonify({"ok": False, "error": _bad_config(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": _internal_error(e)}), 500


@bp.route("/api/mcp/services/<string:service_id>", methods=["DELETE"])
@_require_token
@_log_request()
def api_mcp_service_delete(service_id):
    """删除 MCP 服务"""
    from app_server import _network_config_mgr
    try:
        success = _network_config_mgr.delete_mcp_service(service_id)
        if success:
            return jsonify({"ok": True})
        return jsonify({"ok": False, "error": "服务不存在"}), 404
    except Exception as e:
        return jsonify({"ok": False, "error": _internal_error(e)}), 500


@bp.route("/api/mcp/enable", methods=["POST"])
@_require_token
@_log_request()
def api_mcp_enable():
    """启用/禁用 MCP 服务"""
    from app_server import _network_config_mgr
    try:
        data = request.get_json() or {}
        enabled = data.get("enabled", False)
        
        config = _network_config_mgr.get_raw_config()
        config['mcp']['enabled'] = enabled
        _network_config_mgr.update(config)
        
        return jsonify({"ok": True, "enabled": enabled})
    except Exception as e:
        return jsonify({"ok": False, "error": _internal_error(e)}), 500


# ════════════════════════════════════════════════════════════
#  定时任务接口
# ════════════════════════════════════════════════════════════

@bp.route("/api/scheduler/tasks")
@_log_request(show_response=False)
def api_scheduler_list():
    """列出所有定时任务"""
    from agent.system_tools import list_scheduled_tasks
    return jsonify(list_scheduled_tasks())


@bp.route("/api/scheduler/overview")
@_log_request(show_response=False)
def api_scheduler_overview():
    """调度器全量任务（含内存里的 cron/interval python 任务）。

    【为什么新增】`/api/scheduler/tasks` 只读文件登记的 system_command 任务，
    真正跑 cron 的 python 任务（周报、日志清理、零 token 维护…）从来不在列表里，
    「定时任务」页因此长期空白。本接口把 TaskScheduler 的**运行态**如实吐出来，
    供 UI 展示与启停/改时刻。
    """
    from agent.task_scheduler import get_scheduler

    scheduler = get_scheduler()
    tasks = []
    for item in scheduler.list_tasks():
        cron = item.get("cron") if isinstance(item.get("cron"), dict) else None
        if cron:
            _kind = "cron"
        elif item.get("type") == "agent_prompt" and item.get("rrule"):
            _kind = "rrule"
        elif "interval_sec" in item:
            _kind = "interval"
        else:
            _kind = "command"
        row = {
            "name": item.get("name", ""),
            "task_id": item.get("task_id", ""),
            "type": item.get("type", ""),
            "enabled": bool(item.get("enabled", True)),
            "last_run": item.get("last_run"),
            "schedule_text": item.get("schedule_text", "-"),
            "kind": _kind,
            "hour": (cron or {}).get("hour"),
            "minute": (cron or {}).get("minute"),
            "day_of_week": (cron or {}).get("day_of_week"),
            # 零 token 三态 + 判据 + 是否条件性（UI 四态徽章直接用；缺了会把「条件」读成「永远零」）
            "zero_token": item.get("zero_token"),
            "zero_token_note": item.get("zero_token_note", ""),
            "zero_token_conditional": bool(item.get("zero_token_conditional", False)),
            "owner": item.get("owner", ""),
            # 「说明」= 这条任务做什么（后端注册时声明，或按名字回落）；**白名单里漏字段
            # 等于前端永远拿不到** —— 2026-11-13 第一次上线就是这么丢的。
            "description": item.get("description", ""),
            "editable_time": bool(cron),
        }
        if item.get("type") == "agent_prompt":
            # 计划任务「指令投递」（B3 UI）：给界面展示与编辑预填用的附加字段；
            # 完整 prompt 不在总览里吐（列表只给摘要，编辑时按 id 取详情）。
            row["mode"] = item.get("mode", "auto")
            row["prompt_preview"] = item.get("prompt_preview", "")
            row["session_id"] = item.get("session_id", "")
            row["target"] = item.get("target", "new_session")
            row["target_session_id"] = item.get("target_session_id", "")
            row["rrule"] = item.get("rrule", "")
            row["timezone"] = item.get("timezone", "")
        tasks.append(row)
    return _ok({"tasks": tasks, "count": len(tasks)})


@bp.route("/api/scheduler/configure", methods=["POST"])
@_require_token
@_log_request()
def api_scheduler_configure():
    """改任务：启停（enabled）与每日时刻（hour/minute）。

    以**任务名**为键（id 每次启动重生成）；改动即时生效并落
    `data/scheduler_overrides.json`，重启后仍按用户改过的样子注册。
    """
    from agent.task_scheduler import get_scheduler

    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "缺少 name"}), 400

    scheduler = get_scheduler()
    task = scheduler.find_task_by_name(name)
    if task is None:
        return jsonify({"ok": False, "error": "任务不存在: " + name}), 404

    # 计划任务（指令投递）的启停/时刻要同步 data/agent_prompt_tasks.json：
    # 只写 scheduler_overrides 会让文件里的 enabled/时刻与界面长期分叉，
    # 重启注册与模型侧 schedule_list 都会读到旧值。
    if task.get("type") == "agent_prompt":
        from agent.agent_prompt_tasks import update_agent_prompt_task
        fields = {}
        changed = {}
        if "enabled" in data:
            fields["enabled"] = data.get("enabled") is not False
            changed["enabled"] = True
        if "hour" in data or "minute" in data:
            try:
                hour = int(data.get("hour"))
                minute = int(data.get("minute"))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "hour/minute 必须是整数"}), 400
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                return jsonify({"ok": False, "error": "hour 需 0-23、minute 需 0-59"}), 400
            base = task.get("cron") if isinstance(task.get("cron"), dict) else {}
            fields["cron"] = {"hour": hour, "minute": minute,
                              "day_of_week": base.get("day_of_week")}
            changed["schedule"] = True
        if not fields:
            return jsonify({"ok": False, "error": "没有可改的字段（enabled / hour+minute）"}), 400
        res = update_agent_prompt_task(str(task.get("task_id") or ""), **fields)
        if not res.get("ok"):
            return jsonify(res), 400
        updated = res.get("task") or {}
        cron_norm = updated.get("cron") if isinstance(updated.get("cron"), dict) else {}
        return _ok({
            "ok": True,
            "changed": changed,
            "task": {
                "name": updated.get("name", name),
                "enabled": bool(updated.get("enabled", True)),
                "hour": cron_norm.get("hour"),
                "minute": cron_norm.get("minute"),
            },
        })

    changed = {}
    if "enabled" in data:
        changed["enabled"] = scheduler.set_task_enabled_by_name(name, bool(data["enabled"]))

    if "hour" in data or "minute" in data:
        try:
            hour = int(data.get("hour"))
            minute = int(data.get("minute"))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "hour/minute 必须是整数"}), 400
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return jsonify({"ok": False, "error": "hour 需 0-23、minute 需 0-59"}), 400
        changed["schedule"] = scheduler.update_task_schedule(name, hour, minute)

    if not changed:
        return jsonify({"ok": False, "error": "没有可改的字段（enabled / hour+minute）"}), 400

    task = scheduler.find_task_by_name(name) or {}
    cron = task.get("cron") if isinstance(task.get("cron"), dict) else {}
    return _ok({
        "ok": all(changed.values()),
        "changed": changed,
        "task": {
            "name": name,
            "enabled": bool(task.get("enabled", True)),
            "hour": cron.get("hour"),
            "minute": cron.get("minute"),
        },
    })


@bp.route("/api/scheduler/create", methods=["POST"])
@_require_token
@_log_request()
def api_scheduler_create():
    """创建定时任务

    type=system_command（默认，白名单命令）或 type=agent_prompt（B1 计划任务指令投递：
    到点新建会话并执行 prompt；见 agent/agent_prompt_tasks.py）。
    """
    from app_server import _safety_guard
    from agent.system_tools import create_scheduled_task
    data = request.get_json() or {}
    task_type = str(data.get("type") or "system_command").strip().lower()
    name = str(data.get("name") or "").strip()
    if task_type == "agent_prompt":
        from agent.agent_prompt_tasks import create_agent_prompt_task
        from plugins.chat import prepare_agent_prompt_session, run_agent_prompt_task
        prompt = str(data.get("prompt") or "")
        if not name or not prompt.strip():
            return jsonify({"ok": False, "error": "缺少 name 或 prompt"}), 400
        cron = data.get("cron") if isinstance(data.get("cron"), dict) else None
        if cron is None and ("hour" in data or "minute" in data):
            try:
                cron = {"hour": int(data.get("hour")), "minute": int(data.get("minute"))}
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "hour/minute 必须是整数"}), 400
            if data.get("day_of_week") is not None:
                try:
                    cron["day_of_week"] = int(data.get("day_of_week"))
                except (TypeError, ValueError):
                    return jsonify({"ok": False, "error": "day_of_week 必须是 0-6 或 null"}), 400
        result = create_agent_prompt_task(
            name=name, prompt=prompt,
            interval_sec=data.get("interval_sec"), cron=cron,
            rrule=data.get("rrule"), timezone=str(data.get("timezone") or ""),
            mode=str(data.get("mode") or "auto"),
            enabled=data.get("enabled", True) is not False,
            target=str(data.get("target") or "new_session"),
            target_session_id=str(data.get("target_session_id") or ""),
            agent=str(data.get("agent") or ""),
            line=str(data.get("line") or ""),
            permission_mode=str(data.get("permission_mode") or ""),
            timeout_sec=data.get("timeout_sec"),
            runner=run_agent_prompt_task,
            prepare=prepare_agent_prompt_session)
        if not result.get("ok"):
            return jsonify(result), 400
        return jsonify(result), 201
    command = data.get("command", "")
    interval_sec = data.get("interval_sec", 60)
    notify_on_complete = data.get("notify_on_complete") is True
    if not name or not command:
        return jsonify({"ok": False, "error": "缺少 name 或 command"}), 400
    # 安全检查
    safety = _safety_guard.check(command)
    if safety["level"] == "critical":
        return jsonify({"ok": False, "blocked": True, "safety": safety}), 403
    result = create_scheduled_task(name, command, interval_sec,
                                   notify_on_complete=notify_on_complete)
    return jsonify(result)


@bp.route("/api/scheduler/agent-prompt/<task_id>")
@_require_token
@_log_request(show_response=False)
def api_scheduler_agent_prompt_detail(task_id):
    """计划任务（agent_prompt）单条完整配置：UI 编辑弹窗预填（含完整 prompt）。

    列表（/api/scheduler/overview）只给 prompt_preview；需要完整 prompt 的只有编辑，
    故单独按 id 取且要求令牌。
    """
    from agent.agent_prompt_tasks import get_agent_prompt_task
    task = get_agent_prompt_task(task_id)
    if task is None:
        return jsonify({"ok": False, "error": "任务不存在", "code": "task_not_found"}), 404
    return _ok({"task": task})


@bp.route("/api/scheduler/update", methods=["POST"])
@_require_token
@_log_request()
def api_scheduler_update():
    """修改计划任务（agent_prompt）：按 id 局部/整体更新（同 create 的校验）。

    支持 name/prompt/interval_sec 或 cron（或 hour/minute[/day_of_week] 局部改）或
    rrule(+timezone)/ mode/agent/line/permission_mode/timeout_sec/enabled；
    interval / cron / rrule 三类排程可互切（时区只随 rrule）。
    返回 {"ok": true, "task": ...}；任务不存在 404，校验失败 400。
    """
    from agent.agent_prompt_tasks import (get_agent_prompt_task,
                                         update_agent_prompt_task)
    data = request.get_json(silent=True) or {}
    task_id = str(data.get("id") or data.get("task_id") or "").strip()
    if not task_id:
        return jsonify({"ok": False, "error": "缺少 id", "code": "invalid_task_id"}), 400
    existing = get_agent_prompt_task(task_id)
    if existing is None:
        return jsonify({"ok": False, "error": "任务不存在", "code": "task_not_found"}), 404

    fields = {}
    for key in ("name", "prompt", "mode", "agent", "line", "permission_mode",
                "timeout_sec", "rrule", "timezone", "target", "target_session_id"):
        if data.get(key) is not None:
            fields[key] = data[key]
    if data.get("expected_version") is not None:
        fields["expected_version"] = data.get("expected_version")
    if "enabled" in data:
        fields["enabled"] = data.get("enabled") is not False

    iv = data.get("interval_sec")
    has_iv = iv is not None and str(iv).strip() != ""
    cron = data.get("cron") if isinstance(data.get("cron"), dict) else None
    cron_any = cron is not None or any(
        data.get(k) is not None for k in ("hour", "minute", "day_of_week"))
    rrule_present = data.get("rrule") is not None
    if has_iv and cron_any:
        return jsonify({"ok": False, "error": "interval_sec 与 cron 只能给一个",
                        "code": "invalid_field"}), 400
    if has_iv and rrule_present:
        return jsonify({"ok": False, "error": "interval_sec 与 rrule 只能给一个",
                        "code": "invalid_field"}), 400
    if cron_any and rrule_present:
        return jsonify({"ok": False, "error": "cron 与 rrule 只能给一个",
                        "code": "invalid_field"}), 400
    if has_iv:
        fields["interval_sec"] = iv
    elif rrule_present:
        fields["rrule"] = data.get("rrule")
    elif cron is not None:
        fields["cron"] = cron
    elif cron_any:
        base = existing.get("cron") if isinstance(existing.get("cron"), dict) else {}
        hour = data.get("hour") if data.get("hour") is not None else base.get("hour")
        minute = data.get("minute") if data.get("minute") is not None else base.get("minute")
        if "day_of_week" in data:
            dow = data.get("day_of_week")
        else:
            dow = base.get("day_of_week")
        if hour is None or minute is None:
            return jsonify({"ok": False, "error": "修改 cron 需提供 hour+minute（或切换为 interval_sec）",
                            "code": "invalid_field"}), 400
        fields["cron"] = {"hour": hour, "minute": minute, "day_of_week": dow}

    if not fields:
        return jsonify({"ok": False, "error": "没有要修改的字段",
                        "code": "no_fields"}), 400
    res = update_agent_prompt_task(task_id, **fields)
    if not res.get("ok"):
        code = res.get("code")
        status = 404 if code == "task_not_found" else (409 if code == "version_conflict" else 400)
        return jsonify(res), status
    return jsonify({"ok": True, "task": res.get("task")})


@bp.route("/api/scheduler/delete", methods=["POST"])
@_require_token
@_log_request()
def api_scheduler_delete():
    """删除定时任务"""
    from agent.system_tools import delete_scheduled_task
    data = request.get_json() or {}
    task_id = data.get("id", "")
    return jsonify(delete_scheduled_task(task_id))


@bp.route("/api/scheduler/toggle", methods=["POST"])
@_require_token
@_log_request()
def api_scheduler_toggle():
    """启用/禁用定时任务"""
    from agent.system_tools import toggle_scheduled_task
    data = request.get_json() or {}
    task_id = data.get("id", "")
    enabled = data.get("enabled", True)
    return jsonify(toggle_scheduled_task(task_id, enabled))


@bp.route("/api/scheduler/execute-now", methods=["POST"])
@_require_token
@_log_request()
def api_scheduler_execute_now():
    """立即执行指定任务"""
    from agent.task_scheduler import get_scheduler
    data = request.get_json() or {}
    task_id = data.get("id", "")
    if not task_id:
        return jsonify({"ok": False, "error": "缺少任务ID"}), 400
    scheduler = get_scheduler()
    result = scheduler.execute_now(task_id)
    if result is None:
        return jsonify({"ok": False, "error": "任务不存在"}), 404
    return jsonify({"ok": True, "result": result})


@bp.route("/api/scheduler/history")
@_log_request(show_response=False)
def api_scheduler_history():
    """获取任务执行历史"""
    from agent.task_scheduler import get_scheduler
    limit = request.args.get("limit", 100, type=int)
    offset = request.args.get("offset", 0, type=int)
    task_type = request.args.get("type", "", type=str)
    task_id = request.args.get("task_id", "", type=str)
    scheduler = get_scheduler()
    history = scheduler.get_history(limit=limit, offset=offset, task_type=task_type,
                                    task_id=task_id)
    return jsonify({"history": history, "limit": limit, "offset": offset,
                    "task_id": task_id})


# ════════════════════════════════════════════════════════════
#  定时调度 API
# ════════════════════════════════════════════════════════════
# 调度器单例（SingletonManager 风格）：函数内延迟取用 get_schedule_scheduler()，
# 与 app_server 模块级 _sched 指向同一实例（后台线程由 app_server 启动时拉起）。

@bp.route("/api/schedules", methods=["GET"])
@_log_request(show_response=False)
def api_schedules_list():
    """获取所有定时任务（**已迁移到统一信封**）。

    【P1-front 第三批】载荷**一字未动**（仍是 `{ok, tasks, total}`），只是装进 `ok()` 的 data。
    消费方只有 `pages/hub/engine/scheduler.tsx`。同路径的 POST（创建任务）是另一个端点，只迁 GET。
    """
    from agent.scheduling import get_schedule_scheduler
    return _ok(get_schedule_scheduler().get_tasks())


@bp.route("/api/schedules", methods=["POST"])
@_require_token
@_log_request()
def api_schedules_create():
    """创建定时任务"""
    from agent.scheduling import get_schedule_scheduler, Scheduler as _SchedCls
    _sched = get_schedule_scheduler()
    data = request.get_json() or {}
    name = data.get("name", "")
    action = data.get("action", "")
    params = data.get("params", {})
    interval_minutes = data.get("interval_minutes", 0)
    cron_expr = data.get("cron_expr", "")
    enabled = data.get("enabled", True)

    if not name.strip():
        return jsonify({"ok": False, "error": "任务名称不能为空"}), 400
    if interval_minutes <= 0 and not cron_expr.strip():
        return jsonify({"ok": False, "error": "必须提供 interval_minutes 或 cron_expr"}), 400
    if cron_expr.strip() and not _SchedCls.validate_cron_expr(cron_expr):
        return jsonify({"ok": False, "error": f"无效的 cron 表达式: {cron_expr}"}), 400
    # 【2026-11-22 P1】与工具 schedule_task 同一诚实度：action 分支未实现时
    # 不许“创建成功、实际空跑”。UI 的 action 输入因此会在提交时收到明确 400。
    if str(action or "").strip():
        from agent.scheduling import action_execution_enabled
        if not action_execution_enabled():
            return jsonify({
                "ok": False,
                "error_code": "NOT_IMPLEMENTED",
                "implemented": False,
                "error": ("调度引擎的 action 分支尚未实现：任务会按时触发但不会执行任何动作。"
                          "请改用系统命令调度（/api/scheduler/create），或等 action 接线。"),
            }), 400
    result = _sched.add_task(
        name=name, action=action, params=params,
        interval_minutes=interval_minutes, cron_expr=cron_expr, enabled=enabled,
    )
    if result.get("ok"):
        return jsonify(result), 201
    return jsonify(result), 400


@bp.route("/api/schedules/<task_id>", methods=["DELETE"])
@_require_token
@_log_request()
def api_schedules_delete(task_id):
    """删除定时任务"""
    from agent.scheduling import get_schedule_scheduler
    result = get_schedule_scheduler().remove_task(task_id)
    if result.get("ok"):
        return jsonify(result)
    return jsonify(result), 404


@bp.route("/api/schedules/<task_id>/pause", methods=["POST"])
@_require_token
@_log_request()
def api_schedules_pause(task_id):
    """暂停定时任务"""
    from agent.scheduling import get_schedule_scheduler
    result = get_schedule_scheduler().pause_task(task_id)
    if result.get("ok"):
        return jsonify(result)
    return jsonify(result), 404


@bp.route("/api/schedules/<task_id>/resume", methods=["POST"])
@_require_token
@_log_request()
def api_schedules_resume(task_id):
    """恢复定时任务"""
    from agent.scheduling import get_schedule_scheduler
    result = get_schedule_scheduler().resume_task(task_id)
    if result.get("ok"):
        return jsonify(result)
    return jsonify(result), 404


@bp.route("/api/schedules/history", methods=["GET"])
@_log_request(show_response=False)
def api_schedules_history():
    """获取执行历史"""
    from agent.scheduling import get_schedule_scheduler
    limit = request.args.get("limit", 100, type=int)
    offset = request.args.get("offset", 0, type=int)
    return jsonify(get_schedule_scheduler().get_history(limit=limit, offset=offset))


# ════════════════════════════════════════════════════════════
#  异步任务管理 API
# ════════════════════════════════════════════════════════════

@bp.route("/api/tasks", methods=["GET"])
@_log_request(show_response=False)
def api_tasks_list():
    """列出所有异步任务"""
    from agent.async_executor import get_async_executor
    executor = get_async_executor()
    return jsonify(executor.list_tasks())


@bp.route("/api/tasks/<task_id>", methods=["GET"])
@_log_request(show_response=False)
def api_task_status(task_id):
    """获取单个异步任务状态"""
    from agent.async_executor import get_async_executor
    executor = get_async_executor()
    return jsonify(executor.get_status(task_id))


@bp.route("/api/tasks/<task_id>/cancel", methods=["POST"])
@_require_token
@_log_request()
def api_task_cancel(task_id):
    """取消异步任务"""
    from agent.async_executor import get_async_executor
    executor = get_async_executor()
    result = executor.cancel(task_id)
    if result.get("ok"):
        return jsonify(result)
    return jsonify(result), 400


PLUGIN = register_plugin(Plugin(
    name="mcp_scheduler",
    version="1.0.0",
    description="MCP 服务与任务调度",
    blueprint=bp,
))
