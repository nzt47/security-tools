# -*- coding: utf-8 -*-
"""计划任务「指令投递」（agent_prompt）持久化与校验（B1，2026-12-23）

对标 DSH Schedule 的 `agent_prompt`：到点新建一个会话并把 prompt 投进去跑一轮。
本模块只管**配置的存取与校验**（data/agent_prompt_tasks.json，运行期数据不入库）；
真正执行由 app_server 注入的 runner/prepare 完成（在 plugins/chat.py：复用工作台会话回合入口
workbench_turn_stream / run_workbench_turn）。这样 agent 层不反向 import plugins。
"""
import json
import logging
import os
import time
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

#: 运行期数据文件（data/ 不入库）。测试用 monkeypatch 替换本常量。
AGENT_PROMPT_TASKS_FILE = Path(__file__).resolve().parent.parent / "data" / "agent_prompt_tasks.json"

MAX_NAME_LEN = 80
MAX_PROMPT_LEN = 8000
ALLOWED_MODES = ("auto", "plain", "retrieval", "full", "full_stream")
ALLOWED_PERMS = ("", "read_only", "workspace", "auto", "full")
ALLOWED_TARGETS = ("new_session", "this_session")
DEFAULT_TIMEOUT_SEC = 900
MIN_TIMEOUT_SEC = 30
MAX_TIMEOUT_SEC = 7200
MIN_INTERVAL_SEC = 1
MAX_INTERVAL_SEC = 30 * 24 * 3600


def _file() -> Path:
    return Path(AGENT_PROMPT_TASKS_FILE)


def _load() -> dict:
    try:
        with open(_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            return data
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001 坏文件按空处理，不阻断创建（下一次写会覆盖）
        logger.warning("[agent_prompt_tasks] 读取任务文件失败（按空处理）: %s", e)
    return {"tasks": []}


def _save(data: dict) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _clean_text(value, limit: int) -> str:
    """去掉控制字符（保留换行/Tab）并限长。"""
    text = str(value or "")
    text = "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 32)
    return text.strip()[:limit]


def _norm_target(value) -> str:
    target = str(value or "new_session").strip().lower()
    if target not in ALLOWED_TARGETS:
        raise ValueError("target 必须是 %s 之一" % "/".join(ALLOWED_TARGETS))
    return target


def _norm_target_session_id(value) -> str:
    sid = str(value or "").strip()
    if not sid:
        return ""
    if len(sid) > 160 or any(ch in sid for ch in ("/", "\\", "..", ":", "*", "?", "<", ">", "|", "\x00")):
        raise ValueError("target_session_id 不是合法会话 ID")
    return sid


def _norm_cron(cron):
    if not isinstance(cron, dict):
        raise ValueError("cron 必须是 {hour, minute[, day_of_week]} 对象")
    try:
        hour = int(cron.get("hour"))
        minute = int(cron.get("minute"))
    except (TypeError, ValueError):
        raise ValueError("cron 的 hour/minute 必须是整数")
    if not (0 <= hour <= 23) or not (0 <= minute <= 59):
        raise ValueError("cron 的 hour 需 0-23、minute 需 0-59")
    out = {"hour": hour, "minute": minute, "day_of_week": None}
    dow = cron.get("day_of_week")
    if dow is not None:
        try:
            dow_i = int(dow)
        except (TypeError, ValueError):
            raise ValueError("cron 的 day_of_week 必须是 0-6 或 null")
        if not (0 <= dow_i <= 6):
            raise ValueError("cron 的 day_of_week 需 0-6")
        out["day_of_week"] = dow_i
    return out


def _validate_schedule(interval_sec, cron, rrule=None, timezone=""):
    """返回规范化后的 (interval_sec, cron, rrule, timezone)。三类排程只能给一个。"""
    has_cron = cron is not None
    has_interval = interval_sec is not None and str(interval_sec).strip() != ""
    has_rrule = rrule is not None and str(rrule).strip() != ""
    if sum((bool(has_cron), bool(has_interval), bool(has_rrule))) > 1:
        raise ValueError("interval_sec / cron / rrule 只能给一个")
    if not has_cron and not has_interval and not has_rrule:
        raise ValueError("必须提供 interval_sec、cron 或 rrule")
    if timezone is not None and str(timezone).strip() and not has_rrule:
        raise ValueError("timezone 只能与 rrule 搭配使用")
    if has_rrule:
        from agent.schedule_rrule import normalize_rrule, normalize_timezone
        return None, None, normalize_rrule(rrule), normalize_timezone(timezone)
    if has_cron:
        return None, _norm_cron(cron), None, ""
    try:
        sec = int(interval_sec)
    except (TypeError, ValueError):
        raise ValueError("interval_sec 必须是整数（秒）")
    if sec < MIN_INTERVAL_SEC or sec > MAX_INTERVAL_SEC:
        raise ValueError("interval_sec 需在 %d..%d 秒之间" % (MIN_INTERVAL_SEC, MAX_INTERVAL_SEC))
    return sec, None, None, ""


def _public(entry: dict) -> dict:
    out = {k: v for k, v in entry.items() if not str(k).startswith("_")}
    out["version"] = _version_of(entry)
    out.setdefault("target", "new_session")
    out.setdefault("target_session_id", "")
    return out


def _version_of(entry: dict) -> int:
    """任务版本号（乐观锁；老数据缺字段按 1 处理）。"""
    try:
        v = int(entry.get("version") or 1)
    except (TypeError, ValueError):
        v = 1
    return max(1, v)


def list_agent_prompt_tasks():
    return {"tasks": [_public(t) for t in _load().get("tasks", []) if isinstance(t, dict)]}


def _sync_add_to_scheduler(entry: dict, runner=None, prepare=None) -> bool:
    try:
        from agent.task_scheduler import get_scheduler
        sched = get_scheduler()
        if not getattr(sched, "running", False):
            return False
        sched.add_agent_prompt_task(
            name=entry["name"], prompt=entry["prompt"],
            interval_sec=entry.get("interval_sec"), cron=entry.get("cron"),
            rrule=entry.get("rrule"), timezone=entry.get("timezone", ""),
            mode=entry.get("mode", "auto"), task_id=entry.get("id", ""),
            enabled=bool(entry.get("enabled", True)),
            target=entry.get("target", "new_session"),
            target_session_id=entry.get("target_session_id", ""),
            agent=entry.get("agent", ""), line=entry.get("line", ""),
            permission_mode=entry.get("permission_mode", ""),
            timeout_sec=entry.get("timeout_sec", DEFAULT_TIMEOUT_SEC),
            runner=runner, prepare=prepare)
        return True
    except Exception as e:  # noqa: BLE001 同步失败不影响已持久化的配置
        logger.warning("[agent_prompt_tasks] 同步注册到调度器失败: %s", e)
        return False


def create_agent_prompt_task(name, prompt, *, interval_sec=None, cron=None,
                             rrule=None, timezone="",
                             mode="auto", enabled=True, agent="", line="",
                             permission_mode="", timeout_sec=None,
                             target="new_session", target_session_id="",
                             runner=None, prepare=None):
    """创建一条 agent_prompt 计划任务（到点新建会话并执行 prompt）。"""
    try:
        name = _clean_text(name, MAX_NAME_LEN)
        if not name:
            raise ValueError("任务名称不能为空")
        prompt = _clean_text(prompt, MAX_PROMPT_LEN + 1)
        if not prompt:
            raise ValueError("prompt 不能为空")
        if len(prompt) > MAX_PROMPT_LEN:
            raise ValueError("prompt 超过 %d 字符上限" % MAX_PROMPT_LEN)
        interval_sec, cron_norm, rrule_norm, tz_norm = _validate_schedule(
            interval_sec, cron, rrule=rrule, timezone=timezone)
        mode = str(mode or "auto").strip().lower()
        if mode not in ALLOWED_MODES:
            raise ValueError("mode 必须是 %s 之一" % "/".join(ALLOWED_MODES))
        permission_mode = str(permission_mode or "").strip().lower()
        if permission_mode not in ALLOWED_PERMS:
            raise ValueError("permission_mode 必须是 %s 之一（空=按默认）" % "/".join(x or "默认" for x in ALLOWED_PERMS))
        if timeout_sec is None or str(timeout_sec).strip() == "":
            timeout_sec = DEFAULT_TIMEOUT_SEC
        try:
            timeout_sec = int(timeout_sec)
        except (TypeError, ValueError):
            raise ValueError("timeout_sec 必须是整数（秒）")
        timeout_sec = max(MIN_TIMEOUT_SEC, min(timeout_sec, MAX_TIMEOUT_SEC))
        agent = _clean_text(agent, 80)
        line = _clean_text(line, 80)
        target = _norm_target(target)
        target_session_id = _norm_target_session_id(target_session_id)
        if target == "this_session" and not target_session_id:
            raise ValueError("target=this_session 需要 target_session_id（由当前会话自动带上或显式传入）")
        if target != "this_session":
            target_session_id = ""
    except ValueError as e:
        return {"ok": False, "error": str(e)}

    data = _load()
    tasks = data.setdefault("tasks", [])
    if any(str(t.get("name") or "") == name for t in tasks if isinstance(t, dict)):
        return {"ok": False, "error": "任务名称已存在: " + name}
    try:
        from agent.task_scheduler import get_scheduler
        if get_scheduler().find_task_by_name(name) is not None:
            return {"ok": False, "error": "任务名称与既有调度任务冲突: " + name}
    except Exception:  # noqa: BLE001 调度器不可用不阻断创建
        pass
    entry = {
        "id": "prompt_%d_%s" % (int(time.time() * 1000), uuid.uuid4().hex[:6]),
        "version": 1,
        "name": name,
        "prompt": prompt,
        "mode": mode,
        "agent": agent,
        "line": line,
        "permission_mode": permission_mode,
        "timeout_sec": timeout_sec,
        "enabled": bool(enabled),
        "target": target,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if target_session_id:
        entry["target_session_id"] = target_session_id
    if cron_norm is not None:
        entry["cron"] = cron_norm
    elif rrule_norm is not None:
        entry["rrule"] = rrule_norm
        if tz_norm:
            entry["timezone"] = tz_norm
    else:
        entry["interval_sec"] = interval_sec
    tasks.append(entry)
    try:
        _save(data)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "保存失败: " + type(e).__name__}
    entry_copy = dict(entry)
    _sync_add_to_scheduler(entry_copy, runner=runner, prepare=prepare)
    return {"ok": True, "task": entry_copy}


def toggle_agent_prompt_task(task_id, enabled):
    data = _load()
    for t in data.get("tasks", []):
        if isinstance(t, dict) and str(t.get("id") or "") == str(task_id):
            t["enabled"] = bool(enabled)
            t["version"] = _version_of(t) + 1
            _save(data)
            try:
                from agent.task_scheduler import get_scheduler
                sched = get_scheduler()
                if getattr(sched, "running", False):
                    # 用按名同步（同时写 scheduler_overrides.json），与 UI 的按名启停同一口径
                    _name = str(t.get("name") or "")
                    if not (_name and sched.set_task_enabled_by_name(_name, bool(enabled))):
                        sched.set_task_enabled(str(task_id), bool(enabled))
            except Exception:  # noqa: BLE001
                pass
            return {"ok": True, "id": str(task_id), "enabled": bool(enabled)}
    return {"ok": False, "error": "任务不存在"}


def delete_agent_prompt_task(task_id):
    data = _load()
    before = len(data.get("tasks", []))
    data["tasks"] = [t for t in data.get("tasks", [])
                     if not (isinstance(t, dict) and str(t.get("id") or "") == str(task_id))]
    deleted = before != len(data["tasks"])
    if deleted:
        _save(data)
        try:
            from agent.task_scheduler import get_scheduler
            sched = get_scheduler()
            if getattr(sched, "running", False):
                sched.remove_task(str(task_id))
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "deleted": deleted}


def get_agent_prompt_task(task_id):
    """按 id 取一条 agent_prompt 任务（公共视图；不存在返回 None）。"""
    tid = str(task_id or "").strip()
    if not tid:
        return None
    for t in _load().get("tasks", []):
        if isinstance(t, dict) and str(t.get("id") or "") == tid:
            return _public(t)
    return None


def _sync_replace_in_scheduler(entry: dict, *, schedule_changed: bool = False) -> bool:
    """把编辑后的任务同步进运行中的调度器（保留 task_id；runner/prepare 用实例默认）。"""
    try:
        from agent.task_scheduler import get_scheduler
        sched = get_scheduler()
        if not getattr(sched, "running", False):
            return False
        _tid = str(entry.get("id") or "")
        _old = sched.get_task(_tid)
        _old_last_run = _old.get("last_run") if isinstance(_old, dict) else None
        sched.remove_task(_tid)
        sched.add_agent_prompt_task(
            name=entry["name"], prompt=entry["prompt"],
            interval_sec=entry.get("interval_sec"), cron=entry.get("cron"),
            rrule=entry.get("rrule"), timezone=entry.get("timezone", ""),
            mode=entry.get("mode", "auto"), task_id=_tid,
            enabled=bool(entry.get("enabled", True)),
            agent=entry.get("agent", ""), line=entry.get("line", ""),
            permission_mode=entry.get("permission_mode", ""),
            timeout_sec=entry.get("timeout_sec", DEFAULT_TIMEOUT_SEC),
            target=entry.get("target", "new_session"),
            target_session_id=entry.get("target_session_id", ""),
            # 编辑重建任务时保留原执行器（实例默认也可能已注入，但显式保留更稳：
            # 进程内若只给旧任务带过 runner/prepare，不保留会让编辑后变成 runner_not_wired）
            runner=_old.get("runner") if isinstance(_old, dict) else None,
            prepare=_old.get("prepare") if isinstance(_old, dict) else None,
            last_run=None if schedule_changed else _old_last_run)
        # 同步 UI 覆盖文件：否则重启后旧覆盖会把刚编辑的启停/时刻改回去
        try:
            _name = entry["name"]
            sched.set_task_enabled_by_name(_name, bool(entry.get("enabled", True)))
            _cron = entry.get("cron")
            if isinstance(_cron, dict):
                sched.update_task_schedule(_name, int(_cron.get("hour", 0)), int(_cron.get("minute", 0)))
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception as e:  # noqa: BLE001 同步失败不影响已保存的配置
        logger.warning("[agent_prompt_tasks] 更新后同步调度器失败: %s", e)
        return False


def update_agent_prompt_task(task_id, **fields):
    """修改一条 agent_prompt 任务（名称/提示词/排程/mode/agent/line/permission_mode/timeout_sec/enabled）。

    与 create 同一套校验；排程可在 interval_sec 与 cron 之间切换（二者只能给一个）。
    可选 expected_version（乐观锁）：与当前版本不一致时返回 code=version_conflict
    （带 current_version），不改文件；成功保存后版本 +1。
    返回 {"ok": True, "task": ...} 或 {"ok": False, "error": ..., "code": ...}。
    """
    tid = str(task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id 不能为空", "code": "invalid_task_id"}
    expected_version = fields.pop("expected_version", None)
    allowed = {"name", "prompt", "interval_sec", "cron", "rrule", "timezone", "mode", "agent",
               "line", "permission_mode", "timeout_sec", "enabled", "target", "target_session_id"}
    unknown = sorted(set(fields) - allowed)
    if unknown:
        return {"ok": False, "error": "不支持的字段: " + ", ".join(unknown),
                "code": "invalid_field"}
    if not fields:
        return {"ok": False, "error": "没有要修改的字段", "code": "no_fields"}
    data = _load()
    tasks = data.get("tasks", [])
    entry = next((t for t in tasks if isinstance(t, dict)
                  and str(t.get("id") or "") == tid), None)
    if entry is None:
        return {"ok": False, "error": "任务不存在", "code": "task_not_found"}
    current_version = _version_of(entry)
    if expected_version is not None and str(expected_version).strip() != "":
        try:
            expected = int(expected_version)
        except (TypeError, ValueError):
            return {"ok": False, "error": "expected_version 必须是整数",
                    "code": "invalid_version"}
        if expected != current_version:
            return {
                "ok": False,
                "code": "version_conflict",
                "error": "任务已被其他操作修改（当前版本 %d），请刷新后重试" % current_version,
                "current_version": current_version,
            }
    new = dict(entry)
    new["version"] = current_version + 1
    schedule_changed = False
    try:
        if "name" in fields:
            name = _clean_text(fields["name"], MAX_NAME_LEN)
            if not name:
                raise ValueError("任务名称不能为空")
            if any(isinstance(t, dict) and str(t.get("id") or "") != tid
                   and str(t.get("name") or "") == name for t in tasks):
                raise ValueError("任务名称已存在: " + name)
            new["name"] = name
        if "prompt" in fields:
            prompt = _clean_text(fields["prompt"], MAX_PROMPT_LEN + 1)
            if not prompt:
                raise ValueError("prompt 不能为空")
            if len(prompt) > MAX_PROMPT_LEN:
                raise ValueError("prompt 超过 %d 字符上限" % MAX_PROMPT_LEN)
            new["prompt"] = prompt
        sched_keys = [k for k in ("interval_sec", "cron", "rrule") if k in fields]
        tz_given = "timezone" in fields
        if len(sched_keys) > 1:
            raise ValueError("interval_sec / cron / rrule 只能给一个")
        if tz_given and sched_keys and sched_keys[0] != "rrule" \
                and str(fields.get("timezone") or "").strip():
            raise ValueError("timezone 只能与 rrule 搭配使用")
        if "interval_sec" in fields:
            iv, _c, _r, _tz = _validate_schedule(fields["interval_sec"], None)
            new.pop("cron", None)
            new.pop("rrule", None)
            new.pop("timezone", None)
            new["interval_sec"] = iv
            schedule_changed = True
        elif "cron" in fields:
            _i, cr, _r, _tz = _validate_schedule(None, fields["cron"])
            new.pop("interval_sec", None)
            new.pop("rrule", None)
            new.pop("timezone", None)
            new["cron"] = cr
            schedule_changed = True
        elif "rrule" in fields:
            tz_in = fields["timezone"] if tz_given else (
                new.get("timezone", "") if "rrule" in new else "")
            _i, _c, rr, tz_n = _validate_schedule(None, None, rrule=fields["rrule"],
                                                  timezone=tz_in)
            new.pop("interval_sec", None)
            new.pop("cron", None)
            new["rrule"] = rr
            if tz_n:
                new["timezone"] = tz_n
            else:
                new.pop("timezone", None)
            schedule_changed = True
        elif tz_given:
            if "rrule" not in new:
                raise ValueError("timezone 只能用于 rrule 排程")
            _i, _c, rr, tz_n = _validate_schedule(None, None, rrule=new["rrule"],
                                                  timezone=fields["timezone"])
            new["rrule"] = rr
            if tz_n:
                new["timezone"] = tz_n
            else:
                new.pop("timezone", None)
            schedule_changed = True
        if "mode" in fields:
            mode = str(fields["mode"] or "").strip().lower()
            if mode not in ALLOWED_MODES:
                raise ValueError("mode 必须是 %s 之一" % "/".join(ALLOWED_MODES))
            new["mode"] = mode
        if "permission_mode" in fields:
            perm = str(fields["permission_mode"] or "").strip().lower()
            if perm not in ALLOWED_PERMS:
                raise ValueError("permission_mode 必须是 %s 之一（空=按默认）"
                                 % "/".join(x or "默认" for x in ALLOWED_PERMS))
            new["permission_mode"] = perm
        if "timeout_sec" in fields:
            try:
                _to = int(fields["timeout_sec"])
            except (TypeError, ValueError):
                raise ValueError("timeout_sec 必须是整数（秒）")
            new["timeout_sec"] = max(MIN_TIMEOUT_SEC, min(_to, MAX_TIMEOUT_SEC))
        if "agent" in fields:
            new["agent"] = _clean_text(fields["agent"], 80)
        if "line" in fields:
            new["line"] = _clean_text(fields["line"], 80)
        if "enabled" in fields:
            new["enabled"] = bool(fields["enabled"])
        if "target" in fields or "target_session_id" in fields:
            target = _norm_target(fields.get("target", new.get("target", "new_session")))
            if "target_session_id" in fields:
                tsid = _norm_target_session_id(fields.get("target_session_id"))
            else:
                tsid = _norm_target_session_id(new.get("target_session_id"))
            if target == "this_session":
                if not tsid:
                    raise ValueError("target=this_session 需要 target_session_id（由当前会话自动带上或显式传入）")
                new["target"] = "this_session"
                new["target_session_id"] = tsid
            else:
                if "target_session_id" in fields and tsid:
                    raise ValueError("target_session_id 只能与 target=this_session 搭配")
                new["target"] = "new_session"
                new.pop("target_session_id", None)
    except ValueError as e:
        return {"ok": False, "error": str(e), "code": "invalid_field"}
    tasks[tasks.index(entry)] = new
    try:
        _save(data)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "保存失败: " + type(e).__name__}
    _sync_replace_in_scheduler(new, schedule_changed=schedule_changed)
    return {"ok": True, "task": _public(new)}


def register_agent_prompt_tasks(scheduler, runner=None, prepare=None) -> int:
    """启动时把持久化的 agent_prompt 任务注册进调度器（含已停用的，便于 UI 启停）。"""
    count = 0
    for t in _load().get("tasks", []):
        if not isinstance(t, dict) or not t.get("name") or not t.get("prompt"):
            continue
        try:
            from agent.task_scheduler import missed_agent_prompt_delivery
            catch_up = bool(t.get("enabled", True)) and missed_agent_prompt_delivery(
                str(t.get("id") or ""), interval_sec=t.get("interval_sec"),
                cron=t.get("cron"), rrule=t.get("rrule"), timezone=t.get("timezone", ""))
        except Exception:  # noqa: BLE001 判定失败 ⇒ 不补投（按正常排程）
            catch_up = False
        if catch_up:
            logger.info("[agent_prompt_tasks] 启动补投最近一次: %s（停机期间错过排程）",
                        t.get("name"))
        try:
            scheduler.add_agent_prompt_task(
                name=str(t.get("name")), prompt=str(t.get("prompt")),
                interval_sec=t.get("interval_sec"), cron=t.get("cron"),
                rrule=t.get("rrule"), timezone=t.get("timezone", ""),
                mode=str(t.get("mode") or "auto"), task_id=str(t.get("id") or ""),
                enabled=bool(t.get("enabled", True)),
                target=_norm_target(t.get("target", "new_session")),
                target_session_id=t.get("target_session_id", ""),
                agent=str(t.get("agent") or ""), line=str(t.get("line") or ""),
                permission_mode=str(t.get("permission_mode") or ""),
                timeout_sec=t.get("timeout_sec") or DEFAULT_TIMEOUT_SEC,
                catch_up=catch_up,
                runner=runner, prepare=prepare)
            count += 1
        except Exception as e:  # noqa: BLE001 单条坏配置不阻断其它任务加载
            logger.warning("[agent_prompt_tasks] 注册任务失败（%s）: %s", t.get("name"), e)
    return count


__all__ = [
    "AGENT_PROMPT_TASKS_FILE", "list_agent_prompt_tasks", "create_agent_prompt_task",
    "toggle_agent_prompt_task", "delete_agent_prompt_task", "register_agent_prompt_tasks",
    "get_agent_prompt_task", "update_agent_prompt_task",
]
