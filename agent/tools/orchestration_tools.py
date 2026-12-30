"""run_orchestration_script 工具（E4-1 第一期）：脚本编排的模型侧入口。

【为什么是**一个**工具】脚本 + 工具白名单 + 五道上限本来就是"一次 run 的五个参数"；
拆成多个工具会让工具索引 / 能力清单 / BM25 半饱和点 / 路由 τ 连着改多次。
schema 用属性表达，错误码由运行时回稳定 code（见 agent/orchestration/runtime.py）。

【默认关】真正判定在 agent/orchestration/runtime.py（唯一事实源）：开关
CP_ORCH_SCRIPT_ENABLED=0 ⇒ 回 disabled 且**不 spawn、不建 run_dir**；受限权限预设
一律拒绝。工具层只做参数归一化，不写第二份阈值判断（否则改一处必漂移）。
"""
from __future__ import annotations

from typing import Any, Dict, List

from agent import tools as _tools

#: 【为什么 description 必须**字面量**写在 register 调用里】守门测试
#: tests/unit/test_tool_definitions_yaml.py 用 AST 抽取 @register 的字面量参数与 YAML
#: 逐字对拍；写成模块常量会被抽成空串（那时"两边都不一致"反而更难发现）。

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "script": {
            "type": "string",
            "description": "脚本本体（JavaScript；可用 await tools.<工具名>(参数) 或 await tools.call(名, 参数) / await Promise.all([...]) 并行 / await spawn(tasks) / console.log / sleep(ms)）",
        },
        "line": {
            "type": "string",
            "description": "按哪条主线的装配集算白名单（缺省=全局激活主线；"
                           "都没有时用只读默认集）",
        },
        "allow_tools": {
            "type": "array",
            "items": {"type": "string"},
            "description": "额外放行的工具名（可显式加入主线之外的写/网络等工具；仍受模型可见、L0–L2、非治理平面约束；编排自身/终端/子代理派生/程序执行面/schedule_*/ext_* 永不放行）",
        },
        "allow_spawn": {
            "type": "boolean",
            "description": "是否允许脚本调 spawn（fan_out；仍过全部闸门）",
        },
        "timeout_seconds": {
            "type": "integer",
            "description": "本次墙钟上限（秒；只能小于服务端上限，缺省 120）",
        },
        "max_calls": {
            "type": "integer",
            "description": "本次工具调用次数上限（只能小于服务端上限，缺省 50）",
        },
        "run_in_background": {
            "type": "boolean",
            "description": "是否后台运行（默认 false）：true 时提交异步任务并立即返回 task_id；用 get_task_status / get_task_result / cancel_task / list_async_tasks 查询；脚本内会话状态保持当前会话",
        },
    },
    "required": ["script"],
}


def _normalize_tools(raw: Any) -> List[str]:
    """allow_tools 归一化：接受数组或逗号分隔字符串（模型常把数组写成字符串）"""
    if raw is None:
        return []
    if isinstance(raw, str):
        items: Any = raw.replace("，", ",").split(",")
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []
    out: List[str] = []
    for item in items:
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def register_all(*_args, **_kwargs) -> int:
    """注册 run_orchestration_script（与其它 *_tools.register_all 同形；返回个数）"""

    @_tools.register(
        "run_orchestration_script",
        "脚本编排（E4-1）：把一段 JavaScript 当程序跑，一次 run 内批量调用主线工具（含写/网络，L0–L2）、派子代理，变量保留。调工具用 await tools.<工具名>(参数)（本次可用名先 await tools.list()）或 await tools.call(名, 参数)；写/网络等不在主线里的工具用 allow_tools 显式列出；await Promise.all([...]) 可并行（在飞上限 CP_ORCH_MAX_PARALLEL，默认 4）；spawn(tasks) 派子代理；还有 console.log/sleep/state.get/set/clear。脚本跑在独立 node 子进程的 vm 沙箱里（无 require/process、无网络），工具由宿主执行并过全部闸门；白名单 = （主线装配集 ∪ allow_tools）∩ 模型可见工具，仅 effect∈{read,write,execute}、确认级 L0–L2、非治理平面；shell/沙箱/terminal/编排自身/子代理派生/程序执行面/schedule_*/ext_* 永不放行；L1/L2 由本次 run 的审批整 run 一次性授权。需要 CP_ORCH_SCRIPT_ENABLED=1 且权限预设 full-access。run_in_background=true 走异步任务（get_task_status/get_task_result 查结果）。Run a JavaScript orchestration script in an isolated node subprocess",
        schema=SCHEMA,
    )
    def _run_orchestration_script(**kwargs) -> Dict[str, Any]:
        from agent.orchestration import runtime

        # 会话 id 只用于**结果面按会话过滤**（agent/context/session_bind.py 是唯一来源；
        # 取不到就留空，绝不臆造一个共享键）
        try:
            from agent.context import session_bind as _session_bind

            session_id = _session_bind.current()
        except Exception:  # noqa: BLE001 绑定不可用不影响本次 run
            session_id = ""
        if bool(kwargs.get("run_in_background")):
            # 【2026-12-25 P2】后台化：复用既有 AsyncExecutor（get_task_status / get_task_result /
            #   cancel_task / list_async_tasks 同族），不新造第二套任务表。
            try:
                from agent.async_executor import get_async_executor
                from agent.tool_gate import current_session_source as _cur_src
                from agent.tool_gate import current_execution_identity as _cur_ident
            except Exception as _ie:  # noqa: BLE001
                return {"ok": False, "code": "async_unavailable",
                        "error": "后台执行器不可用：%s" % type(_ie).__name__}
            try:
                _src = str(_cur_src() or "").strip() or "api"
                _ident = str(_cur_ident() or "").strip().lower() or "llm"
            except Exception:  # noqa: BLE001
                _src, _ident = "api", "llm"
            _params = {k: v for k, v in kwargs.items()
                       if k not in ("run_in_background", "session_source", "identity")}
            if session_id:
                _params["_session_id"] = session_id  # 工作线程不继承 contextvars，显式带给同一会话
            _to = kwargs.get("timeout_seconds")
            try:
                _timeout = int(_to) + 60 if _to is not None else None
            except (TypeError, ValueError):
                _timeout = None
            try:
                _sub = get_async_executor().submit(
                    name="脚本编排", tool_name="run_orchestration_script", params=_params,
                    timeout=_timeout, session_source=_src, identity=_ident)
            except Exception as _se:  # noqa: BLE001
                return {"ok": False, "code": "async_submit_failed",
                        "error": "后台提交失败：%s" % type(_se).__name__}
            if not isinstance(_sub, dict) or not _sub.get("ok"):
                return _sub if isinstance(_sub, dict) else {"ok": False, "error": "后台提交失败"}
            return {"ok": True, "background": True, "task_id": _sub.get("task_id", ""),
                    "status": _sub.get("status", "pending"),
                    "hint": "用 get_task_status / get_task_result / cancel_task / list_async_tasks 查询"}
        if kwargs.get("_session_id"):
            session_id = str(kwargs.get("_session_id") or "")
        return runtime.run(
            str(kwargs.get("script") or ""),
            line=str(kwargs.get("line") or ""),
            allow_tools=_normalize_tools(kwargs.get("allow_tools")),
            allow_spawn=bool(kwargs.get("allow_spawn")),
            timeout_sec=kwargs.get("timeout_seconds"),
            max_calls=kwargs.get("max_calls"),
            session_id=session_id,
        )

    return 1


__all__ = ["SCHEMA", "register_all"]
