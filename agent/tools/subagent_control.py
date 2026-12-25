"""`subagent_control` 工具（E2-1）—— 运行中子代理的发消息 / 打断 / 发现 / 收件箱。

设计页 `docs/plan/2026-11-26-e2-multiagent-design.md` §4.2：**单工具多动作**
（list/send/interrupt/inbox），与 `goal` 同形，避免 4 个独立工具带来的 4 倍连锁。

【语义】
  send       不打断当前轮：进 run 的 inbox，执行器下一轮开始前 drain 成 user 消息
  interrupt  协作式：置 cancel_event，执行器在每轮之间检查 ⇒ status=interrupted、保留已产出
  list/inbox 只读

【能力边界（如实说）】只有**内部 LLM 执行器**有逐轮钩子；外部 CLI 通道（子进程）没有，
对它 send/interrupt 不生效（不假装支持）。run 是进程内登记，进程重启即失效。
"""
from __future__ import annotations

import logging
import time

import agent.tools as _tools

logger = logging.getLogger(__name__)

#: 对模型暴露的动作
ACTIONS = ("list", "send", "interrupt", "inbox", "wait", "resume", "models")

#: 动作分档（list/inbox/wait 只读；send/interrupt 改变运行中任务；resume 显式冷恢复，默认关）
READ_ACTIONS = ("list", "inbox", "wait", "models")
WRITE_ACTIONS = ("send", "interrupt", "resume")


def _disabled() -> dict:
    return {"ok": False, "code": "disabled",
            "error": "运行中子代理控制已关闭（CP_SUBAGENT_CONTROL_ENABLED=0）"}


def _find(run_registry, run_id: str):
    """按 run_id 找句柄；找不到时允许用 delegation_id 兜底（探针/UI 更好用）"""
    target = str(run_id or "").strip()
    if not target:
        return None
    handle = run_registry.get(target)
    if handle is not None:
        return handle
    handle = run_registry.by_delegation(target)
    if handle is not None:
        return handle
    by_path = getattr(run_registry, "by_path", None)
    return by_path(target) if callable(by_path) else None


def run_list(status: str = "running", limit: int = 20) -> dict:
    """列出 run（默认只看正在跑的）"""
    from agent.subagent.runs import enabled, run_registry

    if not enabled():
        return _disabled()
    run_registry.prune()
    runs = run_registry.list_runs(status=status or "running", limit=limit)
    return {"ok": True, "action": "list", "count": len(runs), "runs": runs}


def run_models(dl=None) -> dict:
    """发现可用 LLM 路由（P2-5；只读）：宿主已配置的 provider 实例、可选模型、
    推理等级。投影**不含任何密钥 / base_url**；与 delegate 的 provider/model_id/
    reasoning_effort 同一份口径（llm_factory.llm_routes）。"""
    from agent.subagent.runs import enabled

    if not enabled():
        return _disabled()
    try:
        from agent.subagent.llm_factory import host_llm_config
        config = host_llm_config()
    except Exception:  # noqa: BLE001 配置不可得 ⇒ 空清单（如实报告，不编造）
        config = {}
    declared = []
    try:
        mgr = getattr(dl, "_subagent_mgr", None)
        lister = getattr(mgr, "list", None)
        if callable(lister):
            for container in lister() or []:
                model_id = str(getattr(getattr(container, "config", None), "model_id", "") or "")
                if model_id:
                    declared.append(model_id)
    except Exception:  # noqa: BLE001 声明清单拿不到不影响实例清单
        declared = []
    try:
        from agent.subagent.llm_factory import llm_routes
        view = llm_routes(config, declared_models=declared,
                          parent_llm=getattr(dl, "_llm", None))
    except Exception as exc:  # noqa: BLE001 发现失败要显式报错，不伪装成空清单
        return {"ok": False, "action": "models",
                "error": "发现可用模型失败: %s" % type(exc).__name__}
    view.update({"ok": True, "action": "models"})
    return view


def run_send(run_id: str, message: str, source: str = "tool") -> dict:
    """给运行中的子代理追加一条指令（下一轮生效）"""
    from agent.subagent.runs import enabled, run_registry

    if not enabled():
        return _disabled()
    body = str(message or "").strip()
    if not body:
        return {"ok": False, "action": "send", "error": "message 不能为空"}
    handle = _find(run_registry, run_id)
    if handle is None:
        return {"ok": False, "action": "send", "code": "run_not_found",
                "error": "没有这个 run（可能已结束；先 action=list 看正在跑的）"}
    if getattr(handle, "persisted", False):
        return {"ok": False, "action": "send", "code": "run_not_live",
                "error": "这是上次进程留下的只读历史 run（未运行，不能追加指令）"}
    row = run_registry.append_inbox(handle.run_id, body, source=source)
    if row is None:
        return {"ok": False, "action": "send", "code": "inbox_write_failed",
                "error": "追加指令写入失败"}
    return {"ok": True, "action": "send", "run_id": handle.run_id,
            "status": handle.status, "queued": row}


def run_interrupt(run_id: str, reason: str = "") -> dict:
    """协作式打断（置位，执行器下一轮之间结束）"""
    from agent.subagent.runs import enabled, run_registry

    if not enabled():
        return _disabled()
    handle = _find(run_registry, run_id)
    if handle is None:
        return {"ok": False, "action": "interrupt", "code": "run_not_found",
                "error": "没有这个 run（可能已结束）"}
    if getattr(handle, "persisted", False):
        return {"ok": False, "action": "interrupt", "code": "run_not_live",
                "error": "这是上次进程留下的只读历史 run（未运行，不能打断）"}
    if handle.status != "running":
        return {"ok": True, "action": "interrupt", "run_id": handle.run_id,
                "status": handle.status, "already_finished": True}
    handle.reason = str(reason or "运行中被中断")
    handle.cancel_event.set()
    return {"ok": True, "action": "interrupt", "run_id": handle.run_id,
            "status": handle.status, "cancelled": True, "reason": handle.reason}


def run_inbox(run_id: str = "", limit: int = 10) -> dict:
    """读收件箱（不消费）；不指定 run_id 时汇总最近的运行中 run"""
    from agent.subagent.runs import enabled, run_registry

    if not enabled():
        return _disabled()
    try:
        limit = max(1, min(int(limit or 10), 100))
    except (TypeError, ValueError):
        limit = 10
    if run_id:
        handle = _find(run_registry, run_id)
        if handle is None:
            return {"ok": False, "action": "inbox", "code": "run_not_found",
                    "error": "没有这个 run"}
        rows = run_registry.inbox(handle.run_id, limit=limit)
        return {"ok": True, "action": "inbox", "run_id": handle.run_id,
                "count": len(rows), "inbox": rows}
    rows = []
    for item in run_registry.list_runs(status="all", limit=10):
        rows.extend(run_registry.inbox(item["run_id"], limit=limit))
    rows = rows[-limit:]
    return {"ok": True, "action": "inbox", "count": len(rows), "inbox": rows}


def run_wait(run_id: str = "", timeout_seconds: float = 30) -> dict:
    """等待某个运行中的 run 结束（2026-12-25 P2，DSH wait_agent 等价的最小版）

    只轮询进程内 RunHandle.status（0.2s 间隔），不硬杀、不消耗 run；最多等 300s；
    超时返回 status=running + timed_out=true（调用方决定是否继续等/打断）。"""
    from agent.subagent.runs import enabled, run_registry

    if not enabled():
        return _disabled()
    handle = _find(run_registry, run_id)
    if handle is None:
        return {"ok": False, "action": "wait", "code": "run_not_found",
                "error": "没有这个 run（可能已结束；先 action=list 看正在跑的）"}
    try:
        timeout = float(timeout_seconds if timeout_seconds is not None else 30)
    except (TypeError, ValueError):
        timeout = 30.0
    timeout = max(0.0, min(timeout, 300.0))
    deadline = time.monotonic() + timeout
    while handle.status == "running" and time.monotonic() < deadline:
        time.sleep(0.2)
    timed_out = handle.status == "running"
    row = handle.to_dict()
    row.update({"ok": True, "action": "wait", "run_id": handle.run_id,
                "status": handle.status, "finished": not timed_out,
                "timed_out": timed_out})
    return row


def run_resume(run_id: str = "", replay: str = "summary",
               timeout_seconds=None, dl=None) -> dict:
    """显式冷恢复一条历史/已结束的 run（P2-4 P1；默认关 CP_SUBAGENT_RESUME_ENABLED）。

    新 run 的 delegation_id/RunHandle 由执行器登记；旧 run 只读不动。只恢复八要素摘要
    （replay=transcript 时加脱敏 transcript），不继承旧授权/凭据/审批。"""
    from agent.subagent.resume import resume_run

    result = resume_run(str(run_id or ""), replay=replay,
                        timeout_seconds=timeout_seconds, dl=dl, source="tool")
    if isinstance(result, dict):
        result.setdefault("action", "resume")
        return result
    return {"ok": False, "action": "resume", "error": "冷恢复返回了意外结果"}


def run_action(action: str, **kwargs) -> dict:
    """执行一个 subagent_control 动作（纯函数；异常收口为 ok=False）"""
    act = str(action or "").strip().lower()
    if act not in ACTIONS:
        return {"ok": False, "error": "未知动作：%s（可用：%s）" % (action, "/".join(ACTIONS))}
    dl = kwargs.pop("dl", None)
    try:
        if act == "list":
            return run_list(status=str(kwargs.get("status") or "running"),
                            limit=kwargs.get("limit") or 20)
        if act == "models":
            return run_models(dl=dl)
        if act == "send":
            return run_send(str(kwargs.get("run_id") or ""),
                            str(kwargs.get("message") or ""))
        if act == "interrupt":
            return run_interrupt(str(kwargs.get("run_id") or ""),
                                 str(kwargs.get("reason") or ""))
        if act == "wait":
            return run_wait(str(kwargs.get("run_id") or ""),
                            kwargs.get("timeout_seconds", 30))
        if act == "resume":
            return run_resume(str(kwargs.get("run_id") or ""),
                              replay=str(kwargs.get("replay") or "summary"),
                              timeout_seconds=kwargs.get("timeout_seconds"), dl=dl)
        return run_inbox(str(kwargs.get("run_id") or ""), limit=kwargs.get("limit") or 10)
    except Exception as exc:  # noqa: BLE001 工具链路绝不外抛
        logger.error("[subagent_control] 动作 %s 异常: %s", act, exc, exc_info=True)
        return {"ok": False, "action": act, "error": "运行中控制异常: %s" % exc}




#: 工具入参 schema（YAML 与注册**同一份**，避免两处漂移）
TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(ACTIONS),
            "description": "list/send/interrupt/inbox/wait/resume/models",
        },
        "run_id": {
            "type": "string",
            "description": "目标 run（send/interrupt/inbox/wait/resume 必填；可用 delegation_id 或 path 兜底）",
        },
        "message": {
            "type": "string",
            "description": "send 必填：追加指令（下一轮生效，≤4000 字）",
        },
        "reason": {"type": "string", "description": "interrupt 可选：打断原因"},
        "status": {
            "type": "string",
            "description": "list 可选：running（默认）| all | done | interrupted | failed",
        },
        "limit": {"type": "integer", "description": "列表/收件箱条数（默认 20/10）"},
        "timeout_seconds": {"type": "integer", "description": "wait 可选：最多等待秒数（默认 30，上限 300；超时返回 status=running/timed_out=true）；resume 可选：覆盖原委派超时秒数"},
        "replay": {"type": "string", "enum": ["summary", "transcript"], "description": "resume 可选：恢复上下文档（summary 默认=仅旧结果摘要；transcript=再加脱敏 transcript 最近 N 条）"},
    },
    "required": ["action"],
}


def register_all(dl=None):
    """注册 `subagent_control` 工具（签名必须能接生命周期管理器传的 self）"""

    @_tools.register(
        "subagent_control",
        (
             "查看/控制运行中的子代理：list 列出正在跑的 run（名/轮次/耗时/输出）；send 追加指令（不进断当前轮，下一轮生效）；interrupt 协作式打断（每轮之间结束，保留已产出）；inbox 读收件箱。wait 等 run 结束（timeout_seconds，不硬杀）；resume 冷恢复已结束/中断的 run（默认关 CP_SUBAGENT_RESUME_ENABLED=1；不继承旧权限/凭据；replay=summary|transcript）；run_id 可用 delegation_id。仅内部 LLM 执行器响应 send/interrupt。Inspect and steer running subagent delegations"
    ),
        schema=TOOL_SCHEMA,
    )
    def _control_tool(**kwargs):
        action = str(kwargs.pop("action", "") or "")
        return run_action(action, dl=dl, **kwargs)


__all__ = ["ACTIONS", "register_all", "run_action",
           "run_list", "run_models", "run_send", "run_interrupt", "run_inbox",
           "run_wait", "run_resume"]
