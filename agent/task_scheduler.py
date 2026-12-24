"""
定时任务调度器 — 统一执行引擎

支持三种任务类型:
- python_func: Python callable 任务（代码注册）
- system_command: 系统命令任务（API创建, subprocess执行）
- heartbeat: 内置心跳健康检查

启动方式:
    scheduler = get_scheduler()
    scheduler.start_daemon(check_interval=10)  # 非阻塞 daemon 线程
"""

import logging
import time
import json
import uuid
import os
import subprocess
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Any, Optional
from agent.logging_utils import log_dict
from agent.utils import proc as _proc

logger = logging.getLogger(__name__)

# SingletonManager 统一收口（保留 fallback 变量 _scheduler 向后兼容）
try:
    from agent.utils.singleton_manager import (
        register_singleton, get_singleton, reset_singleton, is_initialized,
    )
    _SINGLETON_AVAILABLE = True
except ImportError:
    _SINGLETON_AVAILABLE = False
    register_singleton = get_singleton = reset_singleton = is_initialized = None

def _trace_id():
    """生成 trace_id"""
    return uuid.uuid4().hex[:16]


def _record_rerun(task_id: str, task_name: str = "") -> None:
    """人工重跑任务 → ACR 介入埋点（§6.1 重跑=1；TASK-S2-03；best-effort）"""
    try:
        from agent.observability.acr import record_intervention
        record_intervention("rerun", task_id=str(task_id or ""),
                            actor="human", source_ref=f"scheduler:{task_id}",
                            extra={"task_name": str(task_name or "")})
    except Exception as e:  # noqa: BLE001 埋点不得影响调度执行
        logger.debug("[TaskScheduler] rerun 埋点失败: %s", e)


# 数据文件路径
DATA_DIR = Path(__file__).parent.parent / "data"
SCHEDULED_TASKS_FILE = DATA_DIR / "scheduled_tasks.json"
TASK_HISTORY_FILE = DATA_DIR / "task_history.jsonl"
HEARTBEAT_HISTORY_FILE = DATA_DIR / "heartbeat_history.json"
#: 人工在 UI 上改过的「启停 / 时刻」覆盖（按任务名索引；任务 id 每次启动重生成，不能当键）
OVERRIDES_FILE = DATA_DIR / "scheduler_overrides.json"


def _load_overrides() -> Dict[str, Dict[str, Any]]:
    """读人工覆盖；坏文件/不存在一律当空，绝不抛。"""
    try:
        with open(OVERRIDES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 覆盖文件坏了不能影响启动
        return {}


def _save_overrides(data: Dict[str, Dict[str, Any]]) -> bool:
    """写人工覆盖（best-effort；失败只记日志，不回滚内存态）。"""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(OVERRIDES_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("[TaskScheduler] 保存调度覆盖失败: %s", e)
        return False


#: 任务「说明」——**这条定时任务到底做什么**（UI 的「说明」列）。
#:
#: 【为什么放在这一张表里】这些任务由 20 多个模块各自注册（生命周期/技能/监控/感知…），
#: 逐个加参数要改 20 处、且新任务照样可能漏；而"给用户看的解释"本来就该有一处总览。
#: 口径：
#: 1. **注册时显式传 `description=` 优先**（新任务请直接传，别只加表）；
#: 2. 表里只写"做什么 + 产物落在哪"，不写实现八卦；没有条目的任务显示「—」，不编；
#: 3. 与 `zero_token_note`（为什么零 token）分开：一个回答"做什么"，一个回答"花不花 token"。
DEFAULT_TASK_DESCRIPTIONS: Dict[str, str] = {
    "生成周报": "汇总本周运行数据（任务/告警/健康/技能使用），生成周报文件存档",
    "清理旧日志": "按保留期清理过期日志文件释放磁盘；不触碰审计链与运行期数据库",
    "维护·记忆库审查": "只读体检长期记忆与对话记忆：无响应近重复候选、agent_memory 重复、可省估算；只报不删",
    "维护·知识库巡检": "检查知识库孤儿/断链/index 漂移/过期声明，报告写 data/maintenance/knowledge",
    "维护·路由覆盖自检": "校验 route_ui_coverage 产物与工作树一致（只读，不重写报告）",
    "维护·能力清单自检": "校验 capability_manifest 与权威数据一致（只读，不重写产物）",
    "维护·技能自动分类": "纯规则给未归类技能补分类、必要时建类（无 LLM）",
    "学习·记忆抽象草稿": "把最近 7 天记忆聚类，只产技能草稿（source=learning）；不注册、不启用",
    "维护·审计全链核验": "审计链完整性三门：G2 全链 verify_chain 重算 / G3 日根 / G4 口径卫生；报告写 data/maintenance/audit",
    "维护·长期记忆归档": "把非空压缩摘要 upsert 进 data/memory/long_term.db（长期记忆的唯一写入口）",
    "维护·工作流模板补种": "补种内置只读工作流模板（tpl-*）；只补缺、不覆盖，模板默认不启用",
    "维护·健康快照": "采集健康端点五层分数与六域拓扑节点状态计数，留一行结果",
    "维护·记忆整理": "空闲时扫描对话与 agent_memory：近重复候选 + 可省 token 估算；只报告，不删除",
    "维护·空闲补跑": "每 10 分钟把「到点但系统忙」的零 token 作业补跑一次；18:00 后强制清空队列",
    "系统心跳": "每 60 秒采集进程/硬件指标写心跳文件，供看护与健康页判断服务是否还活着",
    "反馈建议执行": "执行反馈中心积累的建议（dry_run=true 时只读反馈、产报告，不改状态）",
    "周期进化": "筛技能/流程的进化候选（dry_run=true 时只列候选，不生成变异体）",
    "生命周期检查": "统计技能闲置天数 → 生命周期候选（dry_run 下不迁移状态）",
    "行为漂移检测": "统计工具/流程分布的漂移（本周 vs 基线），产出漂移报告",
    "感知周期采集": "每 5 分钟 drain 文件监听事件 + 快照 diff，推进 novelty（感知面心跳）",
    "CI 状态同步": "每 30 分钟用 gh 查最近 CI 结论，写 data/ci/status.json 供告警器判读",
    "覆盖缺口自检": "每小时扫描各声明面（工具/技能/路由/单位…），找「新增了但没人监控」的缺口",
    "日志异常基线采样": "每 30 分钟统计日志尾部 ERROR/Traceback 密度，写基线样本供 ops.logs 判异常",
    "技能冲突自动处置": "产技能冲突处置计划（规则判据，无 LLM）；原生重叠先判有/无增量，有增量自动打吸收标（可撤销）；停用仍要界面确认",
    "SLO 指标周报": "聚合 SLO 指标并写周报存档（data/slo_report*）",
    "数据保留策略归档": "按保留策略归档/清理历史数据（首跑强制 dry_run）",
}


def _schedule_text(task: Dict[str, Any]) -> str:
    """人读的排程文案：cron → '每天 09:20' / '每周一 09:00'；interval → '每 300 秒'。"""
    cron = task.get("cron")
    if isinstance(cron, dict):
        try:
            hour = int(cron.get("hour", 0))
            minute = int(cron.get("minute", 0))
        except (TypeError, ValueError):
            return "-"
        dow = cron.get("day_of_week")
        if dow is None:
            prefix = "每天"
        elif isinstance(dow, int) and 0 <= dow <= 6:
            prefix = "每周" + "一二三四五六日"[dow]
        else:
            prefix = "每周"
        return "%s %02d:%02d" % (prefix, hour, minute)
    if task.get("rrule"):
        tz = str(task.get("timezone") or "")
        return "RRULE %s%s" % (task.get("rrule"), ("（%s）" % tz) if tz else "")
    if task.get("type") == "system_command":
        try:
            return "每 %d 秒（命令）" % int(task.get("interval", 60))
        except (TypeError, ValueError):
            return "每 ? 秒（命令）"
    if "interval" in task:
        try:
            return "每 %d 秒" % int(task["interval"])
        except (TypeError, ValueError):
            return "每 ? 秒"
    return "-"


def _apply_override(task: Dict[str, Any]) -> Dict[str, Any]:
    """把 UI 上的覆盖（启停 / cron 时刻）套到新注册的任务上。

    【为什么在注册处套，而不是启动后统一改】各模块（digestion / skills_mgmt /
    subagent / knowledge …）都自己 add_cron_task，注册点分散；在 add_* 里套用
    才能保证"重启后仍然是用户改过的样子"。
    """
    name = str(task.get("name") or "")
    ov = _load_overrides().get(name) if name else None
    if not isinstance(ov, dict):
        return task
    if isinstance(ov.get("enabled"), bool):
        task["enabled"] = ov["enabled"]
    cron = task.get("cron")
    if isinstance(cron, dict):
        hour, minute = ov.get("hour"), ov.get("minute")
        if isinstance(hour, int) and 0 <= hour <= 23:
            cron["hour"] = hour
        if isinstance(minute, int) and 0 <= minute <= 59:
            cron["minute"] = minute
    return task


def _history_datetime(value: Any) -> Optional[datetime]:
    """解析 task_history 里的本地 ISO 时间串（坏值返回 None，不抛）。"""
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if t.tzinfo is not None:
        t = t.astimezone().replace(tzinfo=None)
    return t


def _last_agent_prompt_delivery_time(task_id: str) -> Optional[datetime]:
    """该任务在 task_history 里最近一次投递记录的时间（start_time/end_time 取最大）。"""
    tid = str(task_id or "").strip()
    if not tid:
        return None
    try:
        if not TASK_HISTORY_FILE.exists():
            return None
        with open(TASK_HISTORY_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:  # noqa: BLE001 读不到历史 ⇒ 视为无记录（不补投，避免误触发 LLM）
        return None
    latest: Optional[datetime] = None
    for line in lines:
        try:
            rec = json.loads(line.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        if str(rec.get("task_id") or "") != tid:
            continue
        if str(rec.get("type") or "") != "agent_prompt":
            continue
        for key in ("end_time", "start_time"):
            t = _history_datetime(rec.get(key))
            if t is not None and (latest is None or t > latest):
                latest = t
    return latest


def _most_recent_cron_due(cron: Dict[str, Any], now: datetime) -> Optional[datetime]:
    """最近一个已经到点的 cron 时刻（hour/minute[/day_of_week]；最多回溯 8 天）。"""
    if not isinstance(cron, dict):
        return None
    try:
        hour = int(cron.get("hour"))
        minute = int(cron.get("minute"))
        dow = cron.get("day_of_week")
        dow = int(dow) if dow is not None else None
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    for back in range(0, 8):
        day = (now - timedelta(days=back)).date()
        if dow is not None and day.weekday() != dow:
            continue
        cand = datetime(day.year, day.month, day.day, hour, minute)
        if cand <= now:
            return cand
    return None


def missed_agent_prompt_delivery(task_id: str, *, interval_sec=None, cron=None,
                                 rrule=None, timezone: str = "",
                                 now: Optional[datetime] = None) -> bool:
    """B3 重启补最近一次：停机期间是否错过了最近一个排程时刻。

    保守口径：
      - 没有历史投递记录 ⇒ False（新任务/从未跑过不补，按正常排程等下一次）；
      - 只补**最近一次**（多个错过也只跑一次）；
      - 最近一次投递记录（含 running 初始回执）发生在该排程时刻之前才补；
        进程在投递中途崩溃（最后一条是 running）不会把同一次排程重跑一遍。
    """
    now = now or datetime.now()
    last = _last_agent_prompt_delivery_time(task_id)
    if last is None:
        return False
    if rrule:
        try:
            from agent.schedule_rrule import missed_since
            return missed_since(str(rrule), str(timezone or ""), last, now)
        except Exception:  # noqa: BLE001 坏 rrule 不补投
            return False
    if isinstance(cron, dict):
        due = _most_recent_cron_due(cron, now)
        return bool(due is not None and due > last)
    if interval_sec is not None:
        try:
            iv = int(interval_sec)
        except (TypeError, ValueError):
            return False
        if iv <= 0:
            return False
        return (now - last).total_seconds() >= iv
    return False

# 默认配置（向后兼容常量，实际值应通过便捷函数从 Config 读取）
DEFAULT_CHECK_INTERVAL = 10    # 向后兼容别名，实际值通过 get_scheduler_check_interval() 读取
COMMAND_TIMEOUT = 300          # 向后兼容别名，实际值通过 get_scheduler_command_timeout() 读取
MAX_HISTORY_LINES = 1000       # 向后兼容别名，实际值通过 get_scheduler_max_history_lines() 读取
HEARTBEAT_INTERVAL = 60        # 向后兼容别名，实际值通过 get_scheduler_heartbeat_interval() 读取
MAX_HEARTBEAT_HISTORY = 1440   # 向后兼容别名，实际值通过 get_scheduler_max_heartbeat_history() 读取

# ── 定时命令安全闸门的回退权限系统（模块级惰性单例）────────────────────────
# Why 需要回退：生产路径下 app_server 在启动时注入 scheduler._yunshu_ref = _Yunshu
# （app_server.py:1497），DigitalLife 上经 ._permission 暴露 LifecycleManager 构造的
# PermissionSystem（与 tools/system_tools.shell_execute 同源，含其运行时状态）。
# 但 _yunshu_ref 未注入的场景（单测、脚本直连调度器、任何先于注入就 tick 的路径）
# 若因此"取不到权限对象就跳过检查"，这条路径就退化成一条**无防护的无人值守命令
# 执行通道**——正是本次要堵的洞。故此处惰性创建并缓存一个真实 PermissionSystem()
# 兜底：策略/正则仍是真实规则，只是不含生产实例的运行时计数与告警历史。
_fallback_permission_system = None  # type: Optional[Any]


def _get_fallback_permission_system():
    """惰性创建并缓存回退用 PermissionSystem（只建一次；构造失败向上抛，由调用方 fail-closed）"""
    global _fallback_permission_system
    if _fallback_permission_system is None:
        from agent.permission_system import PermissionSystem
        _fallback_permission_system = PermissionSystem()
    return _fallback_permission_system


# ── 任务执行期的"定时任务来源"上报（contextvar；供 ABAC 规则识别来源）──────────────
# Why 需要（这是本机制存在的唯一理由）：
#   data/permission_policies.json 的 scheduled-no-write / scheduled-no-edit 两条 ABAC 规则
#   靠 ABACContext.session_source == "scheduled" 触发。但改动前**没有任何生产链路**报这个
#   来源——严格模式（agent/tool_gate.py 的 CP_TOOL_GATE_STRICT）里来源只来自**进程级**环境
#   变量 CP_PERMISSION_SESSION_SOURCE（默认 "cli"），无法区分"这次调用来自定时任务"还是
#   "来自人机对话" ⇒ 两条规则永远触发不了，是纯粹的摆设。这里在**任务执行期**把来源标为
#   scheduled，让规则第一次真的有来源可判。
# Why 设置在 run_task 体内（而不是 tick/_run_loop 里）：contextvars **不跨线程继承**——
#   定时任务由 tick() 在 daemon 线程（_run_loop）里执行，在调度线程里设置对执行线程无效，
#   新线程读到的永远是空值。故设置点必须落在**真正执行任务体**的那个线程内部。
# 作用范围（**默认零行为变化**）：该来源只有开启 CP_TOOL_GATE_STRICT 后才会被 ABAC 消费；
#   未开启时闸门默认 fail-open、根本不构造 ABACContext ⇒ 本上报对工具调用毫无影响。
#   _guard_scheduled_command（正则层）的判定口径**不涉及**本来源，未被改动。
# 失败姿态：上报/还原失败一律只告警，绝不阻断、也不改变任务的执行结果。
_SCHEDULED_SESSION_SOURCE = "scheduled"


def _enter_scheduled_session_source():
    """把**当前执行线程**的会话来源标为 ``scheduled``；返回还原句柄（失败 ⇒ ``None``）

    延迟导入 ``agent.tool_gate``（与本文件其它可选依赖同款写法）：导入失败只告警不抛，
    任务照常执行——上报是增强，不是任务的前置条件。
    """
    try:
        from agent.tool_gate import set_session_source
        return set_session_source(_SCHEDULED_SESSION_SOURCE)
    except Exception as e:  # noqa: BLE001 上报失败不得影响任务执行
        logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 会话来源上报失败（不影响任务执行）: {e}'}))
        return None


def _exit_scheduled_session_source(handle) -> None:
    """还原会话来源（**任何退出路径都必须调用**；失败只告警，不掩盖任务结果）

    Why 必须还原：contextvar 是本线程的，daemon 线程会持续跑下去，若不还原，后续
    人机对话（若复用同一线程执行）会继续被当成"定时任务来源"⇒ ABAC 规则误伤正常会话。
    """
    if handle is None:
        return
    try:
        from agent.tool_gate import reset_session_source
        reset_session_source(handle)
    except Exception as e:  # noqa: BLE001 还原失败不得影响任务结果（已告警）
        logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 会话来源还原失败: {e}'}))


# ── 【TASK-06】执行**身份**上报（与上面的"来源"上报配对）──────────────────────
# 【为什么来源之外还要身份】两者答的是不同问题：
#   来源 = "从哪条链路进来的"（cli/web/api/scheduled）；
#   身份 = "**谁**在调"（human/llm/system/service_account）。
# `tool_gate` 的两条判定读的是**身份**：
#   ① "无身份 + 非交互 ⇒ 拒绝（不挂单）"；② "SA 预授权"。
# 只报来源时，定时任务的 identity 仍是空串 ⇒ ①②都拿不到依据。
# 【为什么标 `system` 而不是 `service_account`】`system` 的语义是"平台内部的
#   签名执行体"（v1.4 §10.1：治理脚本、迁移、健康检查），而本调度器**正是**
#   平台自身的后台线程，它没有外部凭据、也不该有 SA 的 scope 预授权能力。
#   标成 SA 反而会**放宽**它对 L2 工具的访问面（SA 可凭 scope 通过），方向错了。
_SCHEDULED_EXECUTION_IDENTITY = "system"


def _enter_scheduled_execution_identity():
    """把**当前执行线程**的身份标为 ``system``；返回还原句柄（失败 ⇒ ``None``）"""
    try:
        from agent.tool_gate import set_execution_identity
        return set_execution_identity(_SCHEDULED_EXECUTION_IDENTITY)
    except Exception as e:  # noqa: BLE001 上报失败不得影响任务执行
        logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 执行身份上报失败（不影响任务执行）: {e}'}))
        return None


def _exit_scheduled_execution_identity(handle) -> None:
    """还原执行身份（**任何退出路径都必须调用**；失败只告警）"""
    if handle is None:
        return
    try:
        from agent.tool_gate import reset_execution_identity
        reset_execution_identity(handle)
    except Exception as e:  # noqa: BLE001
        logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 执行身份还原失败: {e}'}))


class TaskScheduler:
    """增强型定时任务调度器"""

    def __init__(self):
        self.tasks: List[Dict[str, Any]] = []
        self.running = False
        self._thread: Optional[threading.Thread] = None
        self._heartbeat_func: Optional[Callable] = None  # 由外部注入的心跳函数
        self._yunshu_ref = None  # DigitalLife 引用，供心跳使用
        # agent_prompt 的执行器（app 层注入；见 add_agent_prompt_task）——任何创建路径都不必自带 callable
        self._agent_prompt_runner = None
        self._agent_prompt_prepare = None
        # 任务历史追加/裁剪互斥：agent_prompt 的完成记录由工作线程追加，需与调度线程串行
        self._history_lock = threading.Lock()
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 初始化完成'}))

    def add_cron_task(self, name: str, func: Callable, day_of_week: int = None,
                      hour: int = 0, minute: int = 0,
                      zero_token: Optional[bool] = None, owner: str = "",
                      zero_token_note: str = "",
                      zero_token_conditional: bool = False,
                      description: str = "") -> None:
        """添加 Python 函数 cron 任务（会套用 UI 上的覆盖：启停 / 时刻）。

        zero_token：调用链是否**不含 LLM**（True/False）；None = 未声明（UI 显示「未标注」）。
        zero_token_note：一句话说明判据（UI 悬浮展示），声明时一并写，别让下一个人重新考证。
        zero_token_conditional：True = 是否零 token **取决于运行时开关**（如 dry_run），
        此时 zero_token 表示"当前配置下的实际行为"，UI 会标「零 token（条件）」。
        description：**这条任务到底做什么**（UI「说明」列）。不传时回落到
        `DEFAULT_TASK_DESCRIPTIONS`（按任务名），两者都没有就显示「—」，不编。
        """
        task = _apply_override({
            "name": name,
            "type": "python_func",
            "func": func,
            "cron": {"day_of_week": day_of_week, "hour": hour, "minute": minute},
            "last_run": None,
            "enabled": True,
            "task_id": self._generate_task_id("py"),
            "zero_token": zero_token,
            "zero_token_note": zero_token_note,
            "zero_token_conditional": bool(zero_token_conditional),
            "owner": owner,
            "description": description,
        })
        self.tasks.append(task)
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'name.cron', 'msg': f'[TaskScheduler] 添加任务: {name} (cron)'}))

    def add_interval_task(self, name: str, func: Callable, interval_seconds: int,
                          zero_token: Optional[bool] = None, owner: str = "",
                          zero_token_note: str = "",
                          zero_token_conditional: bool = False,
                          description: str = "") -> None:
        """添加 Python 函数间隔任务（同样套用 UI 覆盖：启停）。

        zero_token / zero_token_note / zero_token_conditional 语义见 add_cron_task。
        """
        task = _apply_override({
            "name": name,
            "type": "python_func",
            "func": func,
            "interval": interval_seconds,
            "last_run": None,
            "enabled": True,
            "task_id": self._generate_task_id("py"),
            "zero_token": zero_token,
            "zero_token_note": zero_token_note,
            "zero_token_conditional": bool(zero_token_conditional),
            "owner": owner,
            "description": description,
        })
        self.tasks.append(task)
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'name.interval_seconds', 'msg': f'[TaskScheduler] 添加任务: {name} (每{interval_seconds}秒)'}))

    def add_command_task(self, name: str, command: str, interval_sec: int,
                         task_id: str = "", enabled: bool = True,
                         notify_on_complete: bool = False) -> None:
        """添加系统命令任务（由 API 创建时调用）"""
        task = {
            "name": name,
            "type": "system_command",
            "command": command,
            "interval": interval_sec,
            "last_run": None,
            "enabled": enabled,
            # 【P1】成功也外发（默认只失败发）；与 _dispatch_task_event 的判据同源。
            "notify_on_complete": bool(notify_on_complete),
            "task_id": task_id or self._generate_task_id("cmd"),
        }
        self.tasks.append(task)
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'name.interval_sec', 'msg': f'[TaskScheduler] 添加命令任务: {name} (每{interval_sec}秒)'}))

    def add_agent_prompt_task(self, name: str, prompt: str, *,
                              interval_sec: Optional[int] = None,
                              cron: Optional[Dict[str, Any]] = None,
                              rrule: Optional[str] = None,
                              timezone: str = "",
                              mode: str = "auto", task_id: str = "",
                              enabled: bool = True, agent: str = "", line: str = "",
                              permission_mode: str = "",
                              timeout_sec: int = 900,
                              description: str = "",
                              target: str = "new_session",
                              target_session_id: str = "",
                              runner: Optional[Callable] = None,
                              prepare: Optional[Callable] = None,
                              last_run: Optional[datetime] = None,
                              catch_up: bool = False) -> None:
        """添加计划任务「指令投递」（B1，agent_prompt）：到点新建会话并跑一轮。

        runner / prepare 由 app 层（plugins/chat.py）注入、只在内存里，不落盘：
        agent 层不反向 import plugins，也不把可调用对象写进配置。
        last_run：编辑已有任务时保留原 last_run（不因改提示词就重置排程）；缺省时 interval 型
        首跑等一个间隔（见下）。
        """
        task: Dict[str, Any] = {
            "name": name,
            "type": "agent_prompt",
            "prompt": prompt,
            "mode": mode or "auto",
            "last_run": None,
            "enabled": bool(enabled),
            "task_id": task_id or self._generate_task_id("prompt"),
            "zero_token": False,
            "zero_token_note": "到点会触发一次会话回合（含 LLM 调用）",
            "zero_token_conditional": False,
            "owner": "agent_prompt",
            "description": description or (
                ("计划任务指令投递：到点投进当前会话收件箱并执行："
                 if str(target or "") == "this_session"
                 else "计划任务指令投递：到点新建会话并执行：") + str(prompt)[:60]),
            "target": str(target or "new_session"),
            "target_session_id": str(target_session_id or ""),
            "agent": agent or "",
            "line": line or "",
            "permission_mode": permission_mode or "",
            "timeout_sec": int(timeout_sec or 900),
            "runner": runner or getattr(self, "_agent_prompt_runner", None),
            "prepare": prepare or getattr(self, "_agent_prompt_prepare", None),
        }
        if rrule:
            task["rrule"] = str(rrule)
            task["timezone"] = str(timezone or "")
            task["last_run"] = last_run
        elif isinstance(cron, dict):
            task["cron"] = {
                "day_of_week": cron.get("day_of_week"),
                "hour": int(cron.get("hour", 0)),
                "minute": int(cron.get("minute", 0)),
            }
            task["last_run"] = last_run
        else:
            task["interval"] = int(interval_sec or 60)
            # LLM 任务首跑不要立刻触发：注册/重启后先等一个间隔（cron 任务天然等下一次时刻）
            task["last_run"] = last_run if last_run is not None else datetime.now()
        if catch_up:
            # B3 重启补最近一次：仅内存标记（不落盘）；真正投递前清掉，只补一次
            task["_catch_up"] = True
        task = _apply_override(task)
        self.tasks.append(task)
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'agent_prompt',
                               'msg': f'[TaskScheduler] 添加智能体指令任务: {name}'}))

    def _generate_task_id(self, prefix: str = "task") -> str:
        """生成唯一任务 ID"""
        return f"{prefix}_{int(time.time() * 1000)}_{len(self.tasks)}"

    def remove_task(self, task_id: str) -> bool:
        """按 task_id 删除任务"""
        before = len(self.tasks)
        self.tasks = [t for t in self.tasks if t.get("task_id") != task_id]
        return len(self.tasks) < before

    def set_task_enabled(self, task_id: str, enabled: bool) -> bool:
        """启用/禁用任务"""
        for t in self.tasks:
            if t.get("task_id") == task_id:
                t["enabled"] = enabled
                return True
        return False

    def find_task_by_name(self, name: str) -> Optional[Dict]:
        """按任务名查找（UI 的稳定键；id 每次启动都会重生成）"""
        for t in self.tasks:
            if t.get("name") == name:
                return t
        return None

    def set_task_enabled_by_name(self, name: str, enabled: bool) -> bool:
        """按名启停，并把结果持久化到覆盖文件（重启后仍生效）。"""
        task = self.find_task_by_name(name)
        if task is None:
            return False
        task["enabled"] = bool(enabled)
        overrides = _load_overrides()
        entry = overrides.setdefault(name, {})
        if isinstance(entry, dict):
            entry["enabled"] = bool(enabled)
            _save_overrides(overrides)
        return True

    def update_task_schedule(self, name: str, hour: int, minute: int) -> bool:
        """改「每天 时:分」型任务的时刻；持久化并清掉 last_run（当日可再跑一次）。"""
        task = self.find_task_by_name(name)
        if task is None or not isinstance(task.get("cron"), dict):
            return False
        if not (isinstance(hour, int) and 0 <= hour <= 23):
            return False
        if not (isinstance(minute, int) and 0 <= minute <= 59):
            return False
        task["cron"]["hour"] = hour
        task["cron"]["minute"] = minute
        task["last_run"] = None
        overrides = _load_overrides()
        entry = overrides.setdefault(name, {})
        if isinstance(entry, dict):
            entry["hour"] = hour
            entry["minute"] = minute
            _save_overrides(overrides)
        return True

    def get_task(self, task_id: str) -> Optional[Dict]:
        """按 ID 查找任务"""
        for t in self.tasks:
            if t.get("task_id") == task_id:
                return t
        return None

    def _should_run(self, task: Dict[str, Any]) -> bool:
        """检查任务是否应该运行"""
        if not task.get("enabled", True):
            return False

        now = datetime.now()

        if task["type"] == "python_func":
            if "cron" in task:
                c = task["cron"]
                if c.get("day_of_week") is not None and now.weekday() != c["day_of_week"]:
                    return False
                if now.hour != c["hour"] or now.minute != c["minute"]:
                    return False
                if task.get("last_run"):
                    if task["last_run"].date() == now.date():
                        return False
                return True
            elif "interval" in task:
                if task.get("last_run") is None:
                    return True
                elapsed = (now - task["last_run"]).total_seconds()
                return elapsed >= task["interval"]
        elif task["type"] == "agent_prompt":
            # 与 python_func 同口径（cron 每日一次 / interval 按间隔）
            if task.get("_catch_up"):
                # 停机期间错过最近一次排程（B3 重启补最近一次）
                return True
            if "rrule" in task:
                try:
                    from agent.schedule_rrule import is_due_now, to_task_local
                    _tz = str(task.get("timezone") or "")
                    due = is_due_now(str(task.get("rrule")), _tz, now)
                    if due is None:
                        return False
                    if task.get("last_run") is not None:
                        if to_task_local(task["last_run"], _tz) >= due:
                            return False
                    return True
                except Exception:  # noqa: BLE001 坏 rrule 不触发
                    return False
            if "cron" in task:
                c = task["cron"]
                if c.get("day_of_week") is not None and now.weekday() != c["day_of_week"]:
                    return False
                if now.hour != c["hour"] or now.minute != c["minute"]:
                    return False
                if task.get("last_run"):
                    if task["last_run"].date() == now.date():
                        return False
                return True
            elif "interval" in task:
                if task.get("last_run") is None:
                    return True
                elapsed = (now - task["last_run"]).total_seconds()
                return elapsed >= task["interval"]
            return False
        elif task["type"] == "system_command":
            if task.get("last_run") is None:
                return True
            elapsed = (now - task["last_run"]).total_seconds()
            return elapsed >= task["interval"]
        elif task["type"] == "heartbeat":
            if task.get("last_run") is None:
                return True
            elapsed = (now - task["last_run"]).total_seconds()
            # 配置化：从 Config 读取心跳间隔（支持热加载）
            from agent.monitoring.observability_config import get_scheduler_heartbeat_interval
            return elapsed >= get_scheduler_heartbeat_interval()

        return False

    def _guard_scheduled_command(self, command: str) -> str:
        """定时命令执行前的安全闸门（与 tools/system_tools.shell_execute 同口径）

        system_command 任务由 API 创建、由 daemon 线程**无人值守**执行，此前直接
        ``subprocess.Popen(command, shell=True)``——没有任何权限校验，可绕过
        「危险命令会被安全系统阻止」这一承诺。本方法把交互式 shell_execute
        （agent/tools/system_tools.py:110-136）的判定口径原样搬过来，作为执行前的
        最后一道防线。

        判定顺序（与 shell_execute 完全一致）:
            1. check_text(command) 为 "critical" → 拒绝；
            2. 为 "warning" → check_action(...)，not allowed → 拒绝；
            3. 其余 → 放行；
            4. 空命令 → 拒绝；
            5. 任何异常 → fail-closed 拒绝（安全检查不可用时绝不放行）。

        权限对象取法（顺序敏感，决定既有良性命令测试是否仍能执行）:
            优先 ``getattr(self._yunshu_ref, "_permission", None)``——生产里
            app_server 启动时注入 _yunshu_ref = _Yunshu（app_server.py:1497），
            DigitalLife 上即 LifecycleManager 构造的真实权限系统（含运行时状态）；
            取不到时**回退**到模块级惰性缓存的 PermissionSystem()，而不是「跳过
            检查」——否则 _yunshu_ref 未注入的路径（单测/脚本直连/注入前 tick）
            就成了无防护通道，正是本次修复要堵的洞。

        Returns:
            str: "" = 放行；非空 = 拒绝原因（人可读，可直接写入 result["error"]）
        """
        if not command or not command.strip():
            return "命令为空"

        try:
            permission = getattr(self._yunshu_ref, "_permission", None)
            if permission is None:
                # 构造失败同样进 except → fail-closed（不把无权限对象当成放行）
                permission = _get_fallback_permission_system()
            check = permission.check_text(command)
            if check.get("level") == "critical":
                matches = [m.get("description", "") for m in check.get("matches", [])]
                return f"危险命令被安全系统阻止: {matches}"
            elif check.get("level") == "warning":
                desc = "; ".join(m.get("description", "") for m in check.get("matches", []))
                perm = permission.check_action(
                    f"system_command:warning:{desc[:100]}",
                    f"定时任务执行可能危险的命令: {desc}",
                )
                if not perm.allowed:
                    return f"权限系统拒绝: {perm.reason}"
        except Exception as e:  # noqa: BLE001 fail-closed：检查不可用 ⇒ 拒绝执行
            logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 定时命令安全检查异常，已拒绝执行: {e}'}))
            return "安全检查系统故障，拒绝执行定时命令任务"

        return ""

    def run_task(self, task: Dict[str, Any], *,
                 trigger: str = "schedule") -> Dict[str, Any]:
        """执行单个任务，返回执行结果

        **执行期会话来源上报（本次新增）**：任务体在 ``_run_task_body`` 里执行；本方法在
        **执行线程内**（``tick()`` 由 daemon 线程 ``_run_loop`` 调用，故执行线程即设置线程）
        把会话来源标为 ``scheduled``，并用 ``try/finally`` 在**任何退出路径**（成功 / 任务体
        抛异常 / 返回值中途出错）还原，杜绝污染后续人机对话的工具调用。

        作用范围：该来源只被 ``agent/tool_gate.py`` 的**严格模式**消费（``CP_TOOL_GATE_STRICT``，
        **默认关闭**）⇒ 不开严格模式时本上报对行为**零影响**；开启后，定时任务里的
        ``write_file`` / ``edit`` 会命中 ``data/permission_policies.json`` 的
        ``scheduled-no-write`` / ``scheduled-no-edit`` 两条 ABAC 规则而被拒绝。
        ``_guard_scheduled_command``（正则层）的判定口径**不涉及**本来源，未被改动。

        Args:
            trigger: 本次执行的触发来源。``"schedule"``（默认）= 调度器按周期自动触发；
                ``"manual"`` = 人工在 UI 上点"立即执行"（``execute_now``）。
                **只有 ``"schedule"`` 才上报 ``scheduled``**——那两条 ABAC 规则防的是
                **无人值守**任务乱改东西，而人工重跑时有人在场，不该被禁（否则手动重跑一个
                生成报告的任务会写不出文件）。非 ``"schedule"`` 时不上报，来源落到 ``cli``。
        """
        _source_handle = (
            _enter_scheduled_session_source() if str(trigger) == "schedule" else None
        )
        # 【TASK-06 面 1】身份与来源**同时**上报：来源对上 ABAC 的 session_source_in，
        # 身份对上闸门的"无身份 ⇒ 拒绝（不挂单）"与"SA 预授权"两条判定。
        # 与来源同一条件（只有 `schedule` 触发才是无人值守）；人工 `manual` 触发时
        # 人就在场，既不该被标成 system，也不该丢身份（保持"未声明"由上层决定）。
        _ident_handle = (
            _enter_scheduled_execution_identity()
            if str(trigger) == "schedule" else None
        )
        result = None
        # 执行线程内的本次触发来源（_run_task_body 读取；不改它的签名——测试会 patch 它）
        _prev_trigger = getattr(self, "_active_trigger", None)
        self._active_trigger = str(trigger)
        try:
            result = self._run_task_body(task)
        finally:
            _exit_scheduled_session_source(_source_handle)
            _exit_scheduled_execution_identity(_ident_handle)
            self._active_trigger = _prev_trigger
        # 【2026-10-19】任务完成/失败 → 扩展通道（消息中心里装的 webhook/SMTP…）
        # 放 finally 之后：先还原会话来源/身份，再出站，避免把"发送"算进任务执行期。
        self._dispatch_task_event(task, result)
        return result

    def _dispatch_task_event(self, task: Dict[str, Any], result: Optional[Dict[str, Any]]) -> None:
        """把任务执行结果接到扩展通道（**默认只在失败时发**）

        【为什么默认只发失败】心跳类任务每 30s 一次、零 token 作业每小时一次 ——
        成功也发会把通道变成日志倾倒口，运维第一件事就是静音它。
        需要"每次都发"的任务在自身配置里写 `notify_on_complete: true`。
        【失败为什么不发全量 error】**桥接层**负责脱敏与截断；这里只传 task_id 与
        `_tail(error, 160)`，不传 output（可能含路径/内容）。
        """
        try:
            if not isinstance(result, dict):
                return
            # 顺延不是失败：不向消息中心发 task.failed（否则每个禁用时段边界都刷告警）
            # 异步投递的初始回执（status=running）也不是失败：完成记录由工作线程另行落盘/外发
            if result.get("status") in ("skipped", "running"):
                return
            ok = result.get("status") == "success"
            if ok and not task.get("notify_on_complete"):
                return
            from agent.extensions.channel_bridge import dispatch_event
            task_id = str(task.get("task_id") or task.get("name") or "")
            dispatch_event(
                "task.completed" if ok else "task.failed",
                f"{task.get('name', '')} {result.get('status', '')}",
                severity="info" if ok else "warning",
                fields={
                    "task": task_id,
                    "duration_ms": result.get("duration_ms", 0),
                    "error": str(result.get("error") or "")[:160],
                },
                dedup_key=task_id,
            )
        except Exception as e:  # noqa: BLE001 通道故障不得影响调度主循环
            logger.warning(log_dict({
                'module_name': 'task_scheduler',
                'action': 'extension_channel_dispatch_error',
                'task': task.get('name', '') if isinstance(task, dict) else '',
                'error': f'{type(e).__name__}: {e}',
            }))

    def _llm_defer_reason(self, task: Dict[str, Any]) -> str:
        """可能调用 LLM 的任务在禁用时段/提前量不足时返回顺延原因（否则空串）。

        零 token 任务（zero_token is True）不受影响；闸门自身异常按原行为执行。
        """
        if task.get("zero_token") is True:
            return ""
        try:
            from agent.llm_idle_gate import seconds_until_blocked, should_defer_task
            if should_defer_task():
                _left = seconds_until_blocked()
                return ("距 LLM 禁用时段不足提前量"
                        + (f"（剩余 {_left} 秒）" if _left else "（已在禁用时段）")
                        + "，本轮顺延，避免任务做一半被中断")
        except Exception as _de:  # noqa: BLE001 闸门不可用 ⇒ 按原行为执行
            logger.debug("[TaskScheduler] 顺延判定失败（按原行为执行）: %s", _de)
        return ""

    def _run_task_body(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """任务体（原 ``run_task`` 实现逐字未改；执行期的会话来源由 ``run_task`` 包裹）

        agent_prompt 的触发来源由 run_task 写入 self._active_trigger；后台工作线程按同一口径上报
        （见 _agent_prompt_worker）。
        """
        start_time = datetime.now()
        result = {
            "task_id": task.get("task_id", ""),
            "name": task["name"],
            "type": task["type"],
            "start_time": start_time.isoformat(),
            "status": "running",
            "output": "",
            "error": "",
            "duration_ms": 0,
        }

        # 无论成功/失败都更新 last_run，避免失败任务每 tick 重试
        task["last_run"] = datetime.now()

        try:
            if task["type"] == "python_func":
                if "func" in task:
                    # 【2026-11-20 Owner 第三点】可能调用 LLM 的任务，在禁用时段/提前量
                    # 不足时**顺延**，不启动"做一半会被掐断"的执行。零 token 任务不受影响。
                    _defer_reason = self._llm_defer_reason(task)
                    if _defer_reason:
                        result["status"] = "skipped"
                        result["error"] = _defer_reason
                        logger.warning(log_dict({
                            'module_name': 'task_scheduler', 'action': 'llm_gate.defer',
                            'msg': f'[TaskScheduler] 任务顺延: {task["name"]}：{_defer_reason}'}))
                    else:
                        task["func"]()
                if result["status"] != "skipped":
                    result["status"] = "success"

            elif task["type"] == "system_command":
                command = task.get("command", "")
                # 安全闸门（本次修复）：与交互式 shell_execute 同口径，见
                # _guard_scheduled_command。被拒时**不执行 Popen**，只把拒绝原因写进
                # result；因而不 return——函数尾部还要统一补 end_time/duration_ms 并
                # 走 _append_history 落盘（被拒任务同样要留痕，且不破坏既有尾部逻辑）。
                _guard_error = self._guard_scheduled_command(command)
                if _guard_error:
                    result["status"] = "failed"
                    result["error"] = _guard_error
                    logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'command', 'msg': f'[TaskScheduler] 定时命令被安全闸门拒绝: {task["name"]}: {_guard_error}'}))
                else:
                    logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'command', 'msg': f'[TaskScheduler] 执行命令: {command}'}))
                    # 保留 shell=True 的取舍：命令可能含管道/重定向/内建等 shell 语法，
                    # 改 shell=False 会把整串当单个 argv[0]、破坏既有用法；本任务的目的是
                    # 补上执行前的权限闸门，而不是重写执行方式（闸门在 Popen 之前生效）。
                    proc = subprocess.Popen(
                        command, **_proc.hidden_kwargs(),
                        shell=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                    try:
                        # 配置化：从 Config 读取命令超时（支持热加载）
                        from agent.monitoring.observability_config import get_scheduler_command_timeout
                        _cmd_timeout = get_scheduler_command_timeout()
                        stdout, stderr = proc.communicate(timeout=_cmd_timeout)
                        if proc.returncode == 0:
                            result["status"] = "success"
                            result["output"] = stdout.strip()[:500]
                        else:
                            result["status"] = "failed"
                            result["error"] = stderr.strip()[:500]
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        result["status"] = "failed"
                        result["error"] = f"命令执行超时 ({_cmd_timeout}秒)"

            elif task["type"] == "agent_prompt":
                # B1：到点新建会话并跑一轮（会话回合在工作线程里执行，调度线程不被长 LLM 拖住）
                _runner = task.get("runner")
                _prepare = task.get("prepare")
                if not callable(_runner) or not callable(_prepare):
                    result["status"] = "failed"
                    result["error"] = "agent_prompt_runner_not_wired"
                    logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'agent_prompt',
                                           'msg': f'[TaskScheduler] agent_prompt 未注入执行器: {task["name"]}'}))
                elif task.get("_running"):
                    task.pop("_catch_up", None)  # 已有一次投递在跑，本轮补投不再排队
                    result["status"] = "skipped"
                    result["error"] = "上一次投递仍在执行，本轮跳过"
                else:
                    _defer_reason = self._llm_defer_reason(task)
                    if _defer_reason:
                        result["status"] = "skipped"
                        result["error"] = _defer_reason
                        logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'llm_gate.defer',
                                                 'msg': f'[TaskScheduler] 任务顺延: {task["name"]}：{_defer_reason}'}))
                    else:
                        task.pop("_catch_up", None)  # 真正开始投递（含 prepare 失败）后不再重试补投
                        try:
                            _session_id = _prepare(task)
                        except Exception as _pe:  # noqa: BLE001
                            result["status"] = "failed"
                            result["error"] = f"session_prepare_failed:{type(_pe).__name__}"
                            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'agent_prompt',
                                                   'msg': f'[TaskScheduler] 投递会话创建失败: {task["name"]}: {_pe}'}))
                        else:
                            if not _session_id:
                                result["status"] = "failed"
                                result["error"] = "session_prepare_failed:empty"
                            else:
                                task["_running"] = True
                                result["session_id"] = str(_session_id)
                                result["status"] = "running"  # 初始回执；完成记录由工作线程追加
                                # 初始回执必须先于完成记录落盘（worker 可能瞬间完成）：在这里先写，
                                # 尾部统一落盘看到 _history_recorded 就跳过。
                                result["end_time"] = datetime.now().isoformat()
                                self._append_history(result)
                                result["_history_recorded"] = True
                                try:
                                    _trigger = str(getattr(self, "_active_trigger", "schedule") or "schedule")
                                    _worker = threading.Thread(
                                        target=self._agent_prompt_worker,
                                        args=(task, str(_session_id), _trigger),
                                        daemon=True,
                                        name="agent-prompt-" + str(task.get("task_id") or ""))
                                    _worker.start()
                                except Exception as _te:  # noqa: BLE001
                                    task["_running"] = False
                                    result["status"] = "failed"
                                    result["error"] = f"worker_start_failed:{type(_te).__name__}"
                                    result.pop("_history_recorded", None)  # 尾部再补一条 failed 记录

            elif task["type"] == "heartbeat":
                if self._heartbeat_func:
                    hb_result = self._heartbeat_func(self._yunshu_ref)
                    result["status"] = hb_result.get("status", "unknown")
                    result["output"] = json.dumps(hb_result, ensure_ascii=False)
                    self._save_heartbeat(hb_result)

        except Exception as e:
            result["status"] = "failed"
            # 【C-6】只回异常类名：result 会被 /api/scheduler/execute-now 与
            # /api/schedules/history **原样** jsonify 出去，原文进响应体即
            # py/stack-trace-exposure（§11.40 J：在**返回值产生处**断 taint，
            # 而不是在每个 jsonify 上躲）。完整原因照旧写日志。
            result["error"] = f"{type(e).__name__}（详见服务日志）"
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'task', 'msg': f'[TaskScheduler] 任务执行失败: {task["name"]}: {e}'}))

        end_time = datetime.now()
        result["end_time"] = end_time.isoformat()
        result["duration_ms"] = int((end_time - start_time).total_seconds() * 1000)
        if not result.pop("_history_recorded", False):
            self._append_history(result)
        return result

    def _agent_prompt_worker(self, task: Dict[str, Any], session_id: str, trigger: str) -> None:
        """agent_prompt 的后台工作线程：跑一轮会话并追加**完成记录**（初始 running 回执已落盘）。

        与 run_task 同口径：调度触发（trigger=schedule）时在本线程内上报会话来源/身份，
        保证 ABAC 的 scheduled-* 规则对后台回合同样生效（contextvar 不跨线程）。
        """
        started = time.monotonic()
        final: Dict[str, Any] = {
            "task_id": task.get("task_id", ""),
            "name": task.get("name", ""),
            "type": "agent_prompt",
            "start_time": datetime.now().isoformat(),
            "status": "failed",
            "output": "",
            "error": "",
            "duration_ms": 0,
            "session_id": str(session_id or ""),
        }
        _src_handle = None
        _ident_handle = None
        try:
            if str(trigger) == "schedule":
                _src_handle = _enter_scheduled_session_source()
                _ident_handle = _enter_scheduled_execution_identity()
            _runner = task.get("runner")
            _res = _runner(task, session_id) if callable(_runner) else {
                "ok": False, "error": "agent_prompt_runner_not_wired"}
            if isinstance(_res, dict) and _res.get("ok"):
                final["status"] = "success"
                final["output"] = str(_res.get("answer") or "")[:500]
                if _res.get("session_id"):
                    final["session_id"] = str(_res["session_id"])
                if _res.get("rollover_to"):
                    final["rollover_to"] = str(_res["rollover_to"])
            else:
                _res = _res if isinstance(_res, dict) else {}
                final["error"] = str(_res.get("error") or "agent_prompt_failed")[:200]
                if _res.get("session_id"):
                    final["session_id"] = str(_res["session_id"])
                if _res.get("answer"):
                    final["output"] = str(_res.get("answer"))[:500]
        except Exception as e:  # noqa: BLE001
            final["error"] = f"agent_prompt_error:{type(e).__name__}"
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'agent_prompt',
                                   'msg': f'[TaskScheduler] agent_prompt 执行失败: {task.get("name", "")}: {e}'}))
        finally:
            _exit_scheduled_session_source(_src_handle)
            _exit_scheduled_execution_identity(_ident_handle)
        final["duration_ms"] = int((time.monotonic() - started) * 1000)
        final["end_time"] = datetime.now().isoformat()
        # 完成记录：只有这里才带最终状态（初始回执的 status=running 不算完成）
        try:
            self._append_history(final)
        finally:
            # 先落盘完成记录再放开 _running：否则调用方看到 _running=False 时完成记录可能还没写
            try:
                task["last_result"] = {k: final.get(k) for k in ("status", "error", "session_id")}
                task["_running"] = False
            except Exception:  # noqa: BLE001
                pass
            try:
                self._dispatch_task_event(task, final)
            except Exception:  # noqa: BLE001
                pass

    def _append_history(self, record: Dict[str, Any]) -> None:
        """追加执行记录到 JSONL"""
        try:
            TASK_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            with self._history_lock:
                with open(TASK_HISTORY_FILE, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                self._trim_history()
        except Exception as e:
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 写入历史失败: {e}'}))

    def _trim_history(self) -> None:
        """保留最近 N 条记录（N 从 Config 读取）"""
        try:
            if TASK_HISTORY_FILE.exists():
                with open(TASK_HISTORY_FILE, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                # 配置化：从 Config 读取最大行数（支持热加载）
                from agent.monitoring.observability_config import get_scheduler_max_history_lines
                _max_lines = get_scheduler_max_history_lines()
                if len(lines) > _max_lines:
                    with open(TASK_HISTORY_FILE, "w", encoding="utf-8") as f:
                        f.writelines(lines[-_max_lines:])
        except Exception as e:
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 裁剪历史失败: {e}'}))

    def get_history(self, limit: int = 100, offset: int = 0,
                    task_type: str = "", task_id: str = "") -> List[Dict[str, Any]]:
        """获取执行历史（可按任务类型 / 任务 id 过滤；B3 每任务投递记录用）"""
        try:
            if not TASK_HISTORY_FILE.exists():
                return []
            with open(TASK_HISTORY_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
            records = []
            for line in lines:
                try:
                    records.append(json.loads(line.strip()))
                except json.JSONDecodeError:
                    continue
            if task_type:
                records = [r for r in records if r.get("type") == task_type]
            if task_id:
                records = [r for r in records
                           if str(r.get("task_id") or "") == str(task_id)]
            records.reverse()
            return records[offset:offset + limit]
        except Exception as e:
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 读取历史失败: {e}'}))
            return []

    def _save_heartbeat(self, hb_data: Dict) -> None:
        """保存心跳历史"""
        try:
            HEARTBEAT_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            history = {"latest": hb_data, "history": []}
            if HEARTBEAT_HISTORY_FILE.exists():
                with open(HEARTBEAT_HISTORY_FILE, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                    history["history"] = existing.get("history", [])
            # 添加简化记录到历史数组
            simplified = {
                "timestamp": hb_data.get("timestamp"),
                "status": hb_data.get("status"),
                "cpu": hb_data.get("checks", {}).get("system", {}).get("cpu"),
                "memory": hb_data.get("checks", {}).get("system", {}).get("memory"),
                "llm_latency_ms": hb_data.get("checks", {}).get("llm", {}).get("latency_ms"),
            }
            history["history"].append(simplified)
            # 配置化：从 Config 读取心跳历史保留条数（支持热加载）
            from agent.monitoring.observability_config import get_scheduler_max_heartbeat_history
            _max_hb_history = get_scheduler_max_heartbeat_history()
            if len(history["history"]) > _max_hb_history:
                history["history"] = history["history"][-_max_hb_history:]
            with open(HEARTBEAT_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 保存心跳失败: {e}'}))

    def get_heartbeat_status(self) -> Dict:
        """获取心跳概览"""
        try:
            if HEARTBEAT_HISTORY_FILE.exists():
                with open(HEARTBEAT_HISTORY_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {"latest": {"status": "unknown"}, "history": []}

    def load_from_json(self, path: Optional[str] = None) -> int:
        """从 JSON 文件加载 API 创建的系统命令任务"""
        path = path or str(SCHEDULED_TASKS_FILE)
        count = 0
        try:
            if not os.path.exists(path):
                return 0
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for t in data.get("tasks", []):
                if not t.get("enabled", True):
                    continue
                self.add_command_task(
                    name=t["name"],
                    command=t["command"],
                    interval_sec=t.get("interval_sec", 60),
                    task_id=t.get("id", ""),
                    enabled=t.get("enabled", True),
                    notify_on_complete=t.get("notify_on_complete") is True,
                )
                count += 1
            logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'json.count', 'msg': f'[TaskScheduler] 从 JSON 加载了 {count} 个任务'}))
        except Exception as e:
            logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'json', 'msg': f'[TaskScheduler] 加载 JSON 任务失败: {e}'}))
        return count

    def start_daemon(self, check_interval: Optional[int] = None) -> None:
        """以 daemon 线程方式启动调度器（非阻塞）

        Args:
            check_interval: tick 检查间隔（秒），None 时从 Config 读取
        """
        # 配置化：从 Config 读取默认检查间隔（支持热加载）
        if check_interval is None:
            from agent.monitoring.observability_config import get_scheduler_check_interval
            check_interval = get_scheduler_check_interval()
        if self.running:
            logger.warning(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 调度器已在运行'}))
            return
        self.running = True
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(check_interval,),
            daemon=True,
            name="task-scheduler",
        )
        self._thread.start()
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'daemon.check_interval', 'msg': f'[TaskScheduler] 调度器 daemon 线程已启动 (检查间隔={check_interval}秒)'}))

    def _run_loop(self, check_interval: int) -> None:
        """调度器主循环"""
        while self.running:
            try:
                self.tick()
            except Exception as e:
                logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'tick', 'msg': f'[TaskScheduler] tick 错误: {e}'}))
            time.sleep(check_interval)
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 调度器已停止'}))

    def tick(self) -> None:
        """检查并执行到期的任务"""
        for task in self.tasks:
            if self._should_run(task):
                self.run_task(task)

    def execute_now(self, task_id: str) -> Optional[Dict[str, Any]]:
        """立即执行指定任务（手动触发）

        TASK-S2-03 §6.1：人工重跑 = 介入（``rerun`` 权重 1）——这是「重跑」在云枢的
        真实发生点（用户不经调度周期直接触发任务），埋点 best-effort 不影响执行。
        """
        task = self.get_task(task_id)
        if not task:
            return None
        _record_rerun(task_id, str(task.get("name") or ""))
        # 人工重跑 ⇒ trigger="manual"：**不**上报 scheduled 来源。
        # Why：scheduled-no-write / scheduled-no-edit 两条 ABAC 规则防的是"无人值守"任务
        # 乱改东西；而人工点"立即执行"时有人在场，若一并按 scheduled 处理，手动重跑一个
        # 生成报告的任务反而写不出文件（误伤）。
        return self.run_task(task, trigger="manual")

    def stop(self) -> None:
        """停止调度器"""
        self.running = False
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 调度器已停止'}))

    def list_tasks(self) -> List[Dict[str, Any]]:
        """列出所有任务（序列化版本，不含 func）"""
        result = []
        for t in self.tasks:
            entry = {
                "task_id": t.get("task_id", ""),
                "name": t["name"],
                "type": t["type"],
                "enabled": t.get("enabled", True),
                "last_run": t["last_run"].isoformat() if t.get("last_run") else None,
                # UI 用：零 token 三态（True/False/None=未标注）+ 判据说明 + 是否条件性
                "zero_token": t.get("zero_token"),
                "zero_token_note": t.get("zero_token_note", ""),
                "zero_token_conditional": bool(t.get("zero_token_conditional", False)),
                "owner": t.get("owner", ""),
                # 「说明」= 这条任务做什么。注册时显式声明优先；未声明的内置任务按名字回落
                # 到 DEFAULT_TASK_DESCRIPTIONS（见其注释）；都没有就空串（UI 显示「—」）。
                "description": t.get("description") or DEFAULT_TASK_DESCRIPTIONS.get(t["name"], ""),
                "schedule_text": _schedule_text(t),
            }
            if t["type"] == "system_command":
                entry["command"] = t.get("command", "")
                entry["interval_sec"] = t.get("interval", 60)
            elif t["type"] == "agent_prompt":
                # 计划任务指令投递（B1）：给 UI 排程/说明/脱敏预览，不吐完整 prompt
                if "cron" in t:
                    entry["cron"] = t["cron"]
                elif "rrule" in t:
                    entry["rrule"] = t["rrule"]
                    entry["timezone"] = t.get("timezone", "")
                elif "interval" in t:
                    entry["interval_sec"] = t["interval"]
                entry["mode"] = t.get("mode", "auto")
                entry["prompt_preview"] = str(t.get("prompt") or "")[:120]
                entry["session_id"] = (t.get("last_result") or {}).get("session_id", "")
                # 【2026-12-25 B3 续】投递目标必须随概览带出（否则 UI/验证只看到默认 new_session）
                entry["target"] = t.get("target", "new_session")
                entry["target_session_id"] = t.get("target_session_id", "")
            elif t["type"] == "python_func":
                if "cron" in t:
                    entry["cron"] = t["cron"]
                elif "interval" in t:
                    entry["interval_sec"] = t["interval"]
            elif t["type"] == "heartbeat":
                # 配置化：从 Config 读取心跳间隔（支持热加载）
                from agent.monitoring.observability_config import get_scheduler_heartbeat_interval
                entry["interval_sec"] = get_scheduler_heartbeat_interval()
            result.append(entry)
        return result


_scheduler: Optional[TaskScheduler] = None  # 保留作为 fallback


def _create_scheduler(config=None):
    """TaskScheduler 工厂（含预注册任务，供 SingletonManager 使用）

    Why: 原 get_scheduler 内的创建 + 预注册逻辑整体移入工厂，
    确保 SingletonManager 首次创建时行为与旧实现一致。
    """
    sched = TaskScheduler()
    # 预注册 Python 函数任务
    sched.add_cron_task(
        name="生成周报",
        func=generate_weekly_report,
        day_of_week=0,
        hour=9,
        minute=0,
        # 已核：run_weekly_report 只是聚合 + 渲染，链路无 LLM 调用
        zero_token=True,
        owner="agent/task_scheduler.py",
    )
    sched.add_cron_task(
        name="清理旧日志",
        func=cleanup_old_logs,
        day_of_week=None,
        # 2026-10-17：工作时段改为 05:00-18:00，从 02:00 挪进窗口
        hour=5,
        minute=10,
        zero_token=True,
        owner="agent/task_scheduler.py",
    )
    # 【2026-11-20】LLM 禁用时段闸门（Owner 需求）：计费高峰拒绝所有 LLM 请求。
    # 真正的拦截在 agent/llm_idle_gate.py::guard（SDK create 层，每次调用即时判定）；
    # 本任务负责「可见 + 切换点留痕」，每 10 分钟校准一次，零 token。
    try:
        from agent.llm_idle_gate import install as _install_llm_gate
        from agent.llm_idle_gate import tick as _llm_gate_tick

        _install_llm_gate()   # 幂等；早于监控钩子的那次在 app_server 启动时已完成
        sched.add_interval_task(
            name="LLM 禁用时段",
            func=_llm_gate_tick,
            interval_seconds=600,
            # 只读时钟/配置 + 切内存标志，调用链不含 LLM
            zero_token=True,
            zero_token_note="只按配置的时段与节假日表判定并写状态日志，不调用 LLM",
            owner="agent/llm_idle_gate.py",
            description=(
                "按顶栏配置的禁用时段拒绝所有 LLM 请求（默认工作日 09:00-12:00、"
                "14:00-18:00，节假日除外）；每 10 分钟校准一次并在切换点留痕。"
                "开关与时段在工作台顶栏设置。"
            ),
        )
    except Exception as e:  # noqa: BLE001 闸门注册失败不阻断主调度
        logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'llm_idle_gate',
                               'msg': f'[TaskScheduler] LLM 禁用时段任务注册失败: {e}'}))

    # 零 token 维护作业（09:00-18:00 工作时段内，只读巡检/自洽校验）。
    # 见 agent/maintenance/zero_token_jobs.py；失败只记日志，不阻断主调度。
    try:
        from agent.maintenance.zero_token_jobs import register_zero_token_jobs

        register_zero_token_jobs(sched)
    except Exception as e:  # noqa: BLE001
        logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'zero_token',
                               'msg': f'[TaskScheduler] 零 token 维护作业注册失败: {e}'}))
    return sched


def _cleanup_scheduler(sched):
    """清理钩子：停止调度器线程（仅测试重置时调用）"""
    if sched is not None and sched.running:
        sched.stop()


def get_scheduler() -> TaskScheduler:
    """获取调度器实例（单例）"""
    if _SINGLETON_AVAILABLE:
        return get_singleton("task_scheduler")
    global _scheduler
    if _scheduler is None:
        _scheduler = _create_scheduler()
    return _scheduler


def reset_scheduler():
    """重置调度器单例（仅用于测试）

    Why(不易): 必须同时清空 SingletonManager 缓存与 fallback 变量。
    判定依据用 reset_singleton 是否可用，而非 _SINGLETON_AVAILABLE 的当前值——
    否则该标志被测试 monkeypatch 为 False 时跳过 reset_singleton，
    残留的 manager 缓存会让后续（顺序 shuffle 后）的并发测试拿到旧实例
    （created==0，而非预期的 1）。
    """
    global _scheduler
    if reset_singleton is not None:
        reset_singleton("task_scheduler")
    _scheduler = None


# ── 预定义任务函数 ──

def generate_weekly_report():
    """生成周报"""
    logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 生成周报任务'}))
    try:
        from agent.weekly_report_generator import run_weekly_report
        report, files = run_weekly_report(
            output_dir=str(DATA_DIR / "reports"),
            save_formats=["json", "html", "text"],
        )
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'len.files', 'msg': f'[TaskScheduler] 周报生成完成: {len(files)} 个文件'}))
    except Exception as e:
        logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 周报生成失败: {e}'}))


def cleanup_old_logs():
    """清理旧日志"""
    logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 清理旧日志任务'}))
    try:
        import shutil
        log_dir = DATA_DIR / "blackbox"
        if log_dir.exists():
            cutoff_date = datetime.now().timestamp() - (30 * 24 * 60 * 60)
            for file in log_dir.glob("blackbox_*.jsonl"):
                if file.stat().st_mtime < cutoff_date:
                    file.unlink()
                    logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'file.name', 'msg': f'[TaskScheduler] 删除旧日志: {file.name}'}))
        logger.info(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': '[TaskScheduler] 日志清理完成'}))
    except Exception as e:
        logger.error(log_dict({'module_name': 'task_scheduler', 'action': 'log', 'msg': f'[TaskScheduler] 日志清理失败: {e}'}))


# ── 心跳检测函数 ──

def _check_error(exc: Exception, label: str) -> Dict[str, Any]:
    """心跳检查项失败的统一形状：**只给类名**，异常原文只进日志（C-6）。

    checks[<label>]["error"] 会经 /api/heartbeat 装进 ok() 的 data 进响应体，
    故这里不得出现 str(exc)（py/stack-trace-exposure）。
    """
    logger.warning("[heartbeat] %s 检查失败: %s", label, exc)
    return {"status": "error", "error": "%s（详见服务日志）" % type(exc).__name__}


def perform_heartbeat_check(yunshu_instance=None) -> Dict[str, Any]:
    """执行全维度心跳健康检查"""
    timestamp = datetime.now().isoformat()
    checks = {}
    all_ok = True

    # 1. 系统资源检查
    try:
        if yunshu_instance and hasattr(yunshu_instance, 'body'):
            readings = yunshu_instance.body.collect_quick()
            cpu = memory = disk = None
            for r in readings:
                d = r.to_dict()
                name = d.get("sensor_name", "")
                if name == "cpu_usage":
                    cpu = d.get("value")
                elif name == "memory_usage":
                    memory = d.get("value")
            checks["system"] = {
                "status": "ok" if (cpu is None or cpu < 90) and (memory is None or memory < 90) else "warn",
                "cpu": cpu, "memory": memory,
            }
        else:
            import psutil
            cpu = psutil.cpu_percent(interval=1)
            memory = psutil.virtual_memory().percent
            disk = psutil.disk_usage("/").percent
            checks["system"] = {
                "status": "ok" if cpu < 90 and memory < 90 and disk < 95 else "warn",
                "cpu": cpu, "memory": memory, "disk": disk,
            }
    except Exception as e:
        checks["system"] = _check_error(e, "system")
        all_ok = False

    # 2. LLM 连通性
    try:
        if yunshu_instance and hasattr(yunshu_instance, '_llm') and yunshu_instance._llm:
            llm = yunshu_instance._llm
            checks["llm"] = {
                "status": "ok",
                "provider": getattr(llm, 'provider', 'unknown'),
                "model": getattr(llm, 'model', 'unknown'),
                "latency_ms": 0,
            }
        else:
            checks["llm"] = {"status": "not_configured", "message": "LLM 未配置"}
    except Exception as e:
        checks["llm"] = _check_error(e, "llm")
        all_ok = False

    # 3. 记忆系统
    try:
        if yunshu_instance and hasattr(yunshu_instance, '_memory'):
            memory_mgr = yunshu_instance._memory
            checks["memory"] = {
                "status": "ok",
                "message": "MemoryManager 正常运行",
            }
        else:
            checks["memory"] = {"status": "not_available", "message": "记忆系统不可用"}
    except Exception as e:
        checks["memory"] = _check_error(e, "memory")
        all_ok = False

    # 4. 调度器状态
    try:
        if _SINGLETON_AVAILABLE and is_initialized("task_scheduler"):
            sched = get_singleton("task_scheduler")
        else:
            sched = _scheduler
        if sched and sched.running:
            checks["scheduler"] = {
                "status": "ok",
                "running": True,
                "tasks": len(sched.tasks),
            }
        else:
            checks["scheduler"] = {"status": "stopped", "running": False, "tasks": 0}
            all_ok = False
    except Exception as e:
        checks["scheduler"] = _check_error(e, "scheduler")
        all_ok = False

    # 5. 关键线程
    try:
        main_threads = ["task-scheduler"]
        alive = []
        for t in threading.enumerate():
            if t.name in main_threads:
                alive.append(t.name)
        checks["threads"] = {
            "status": "ok" if len(alive) == len(main_threads) else "warn",
            "total": threading.active_count(),
            "alive": alive,
        }
    except Exception as e:
        checks["threads"] = _check_error(e, "threads")
        all_ok = False

    overall_status = "healthy" if all_ok else "degraded"
    for c in checks.values():
        if c.get("status") == "error":
            overall_status = "unhealthy"
            break

    return {
        "timestamp": timestamp,
        "status": overall_status,
        "checks": checks,
    }


# 注册单例工厂（置于文件末尾，确保预注册任务函数已定义）
if _SINGLETON_AVAILABLE:
    register_singleton("task_scheduler", _create_scheduler, cleanup_fn=_cleanup_scheduler)
