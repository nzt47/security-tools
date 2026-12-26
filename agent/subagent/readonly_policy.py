"""子代理调查边界（Owner 2026-12-26 定调）。

云枢创建的子代理做**只读调查**：默认只用 effect=read 的工具（工具后果等级来自
`data/tool_definitions/*.yaml`，经 `agent.response_workflows.resolve_tool_effect`）；
effect=read 但会挂起等人工或登记交付物的交互工具（present / ask_user_question）拒绝；
**未知 effect 一律拒绝**（fail-closed，新增工具不能静默获得子代理写权限）。

【允许的例外：独立调查代码】Owner 补充：为了调查/试验可以写一段独立代码。故：
  · `write_file` 允许被授予，但**只允许写到调查临时目录**（`investigation_scope` 设的
    scratch_root；执行时由 write_file 工具再校验，越界即拒）——不得改项目文件；
  · `run_sandbox` 允许（纯计算沙盒：无 import/open/文件/网络，不产生项目副作用），
    用于试算/验证逻辑；
  · 其余写/执行/扩展类（apply_patch / edit / shell_execute / git / run_program /
    terminal / run_sandbox 之外的程序执行 / software_install / schedule_* /
    session_send_message / ...）仍然拒绝。

【为什么要独立成模块】同一条规则要被四处共同引用，避免四条链路各抄一份而漂移：
  1. 装配层 `agent/subagent/assembly.py`（resolve_subagent_assembly / narrow_tools_for_line）：
     把一切子代理装配集收窄为调查边界内的工具；
  2. 裁剪集 `agent/subagent/toolset.py`：SubAgentToolset.evaluate 的硬拒绝（申请∩授权之后也逃不掉）；
  3. 工具循环 `agent/subagent/tool_loop.py`：容器/对端会话里真正执行工具前的硬闸门 +
     调查临时目录作用域；
  4. 入口预筛 `agent/tools/subagent_tools.py` / `agent/subagent/resume.py` /
     `agent/server_routes/routes_subagent.py`：在申请清单阶段就剔除非边界工具（预览/日志一致）。

【外部通道】外部 agent CLI 通道无法保证该边界（它用自己的工具），子代理一律拒绝它。
"""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: 只读边界允许的唯一 effect 值
READONLY_EFFECT = "read"

#: effect=read 但**不允许**给子代理的工具（与入站只读闸门同一口径）：
#:   · ask_user_question —— 会挂起等“人”回答，子代理没有交互通道；
#:   · present —— 把文件登记成交付物（本质是写，只是被归到 read）。
READONLY_DENY = frozenset({"ask_user_question", "present"})

#: Owner 2026-12-26 的“独立调查代码”例外：write_file 仅限调查临时目录；run_sandbox 为纯计算沙盒
INVESTIGATION_EXCEPTIONS = frozenset({"write_file", "run_sandbox"})

#: 工具层拒绝：稳定错误码 + 对模型/台账的固定文案
E_SUBAGENT_READONLY = "E_SUBAGENT_READONLY"
READONLY_DENIED_MESSAGE = (
    "子代理只读边界：云枢创建的子代理只做只读调查，禁止修改项目文件、执行 shell、"
    "git add/commit/push 或其它有副作用的操作（该工具已被拒绝）；"
    "独立调查代码只能写到调查临时目录（write_file）或用 run_sandbox 试算。"
)

#: 外部 agent CLI 通道无法保证只读，因而子代理一律不使用它（fail-closed）
E_SUBAGENT_READONLY_CHANNEL = "E_SUBAGENT_READONLY_CHANNEL"
READONLY_CHANNEL_BLOCKED_MESSAGE = (
    "子代理只读边界：外部 agent CLI 通道无法保证只读（禁止修改项目文件/执行 git 写操作），"
    "已拒绝本次委派；请使用内部 LLM 通道。"
)

#: write_file 在子代理调查作用域下越界时的错误码
E_SUBAGENT_SCRATCH_ONLY = "E_SUBAGENT_SCRATCH_ONLY"

#: 子代理工具执行上下文（仅工具循环在执行工具期间设置；默认 None = 主智能体，行为不变）
#: 结构：{"scratch_root": "<绝对路径>"}
_INVESTIGATION_SCOPE: ContextVar[Optional[Dict[str, str]]] = ContextVar(
    "subagent_investigation_scope", default=None)


def tool_effect(name: Any) -> str:
    """工具后果等级（read/write/execute/extend）；取不到返回空串（未知 ⇒ 拒绝）。"""
    try:
        from agent.response_workflows import resolve_tool_effect
        return str(resolve_tool_effect(str(name or "")) or "").strip().lower()
    except Exception:  # noqa: BLE001 台账不可用 ⇒ 未知 ⇒ 只读边界 fail-closed
        return ""


def is_readonly_tool(name: Any) -> bool:
    """纯只读判定：effect == read 且不在 READONLY_DENY（不含调查代码例外）。"""
    text = str(name or "").strip()
    if not text or text in READONLY_DENY:
        return False
    return tool_effect(text) == READONLY_EFFECT


def is_allowed_subagent_tool(name: Any) -> bool:
    """子代理调查边界内可授予/可执行：只读工具 + 独立调查代码例外。"""
    text = str(name or "").strip()
    if not text:
        return False
    if text in INVESTIGATION_EXCEPTIONS:
        return True
    return is_readonly_tool(text)


def is_scoped_memory_tool(name: Any) -> bool:
    """该工具是否属于私人记忆域（scoped 档下与主线/其他子代理隔离，可放行）。"""
    text = str(name or "").strip()
    if not text:
        return False
    try:
        from agent.security.actor_matrix import OP_VIEW_MEMORY, OP_WRITE_MEMORY
        from agent.subagent.operation_rules import all_tool_operation_rules as _all_tool_operation_rules
        return _all_tool_operation_rules().get(text) in (OP_VIEW_MEMORY, OP_WRITE_MEMORY)
    except Exception:  # noqa: BLE001 规则表不可用 ⇒ 不额外放行（fail-closed）
        return False


def deny_reason(name: Any) -> str:
    """返回拒绝原因；空串 = 调查边界允许。

    判定：名称非空、在例外清单（write_file/run_sandbox）或 effect=read 且不在拒绝集；
    未知/空/异常一律拒绝（fail-closed）。
    """
    text = str(name or "").strip()
    if not text:
        return "工具名为空（子代理调查边界 fail-closed）"
    if is_allowed_subagent_tool(text):
        return ""
    if text in READONLY_DENY:
        return "工具 %s 不属于只读调查（effect=read 但会等待人工/登记交付物）" % text
    effect = tool_effect(text)
    return "工具 %s 的 effect=%s（子代理调查边界只允许只读工具与独立调查代码例外）" % (
        text, effect or "未知")


def filter_allowed_tools(names: Iterable[Any],
                         dropped: Optional[List[str]] = None,
                         *, scoped_memory: bool = False) -> Tuple[str, ...]:
    """按调查边界筛工具名（保序去重）；被剔除的写入 `dropped`（可选，供回显/日志）。"""
    out: List[str] = []
    seen = set()
    for raw in (names or ()):
        text = str(raw or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        if is_allowed_subagent_tool(text) or (scoped_memory and is_scoped_memory_tool(text)):
            out.append(text)
        elif dropped is not None:
            dropped.append(text)
    return tuple(out)


def filter_tool_defs(tool_defs: Any,
                     dropped: Optional[List[str]] = None) -> List[Any]:
    """按调查边界筛 OpenAI 风格工具定义列表（tool_loop 下发前用）。"""
    out: List[Any] = []
    for item in (tool_defs or ()):
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = str(fn.get("name") or item.get("name") or "").strip()
        if name and is_allowed_subagent_tool(name):
            out.append(item)
        elif dropped is not None and name:
            dropped.append(name)
    return out


@contextmanager
def investigation_scope(scratch_root: str = ""):
    """进入子代理工具执行作用域（设置调查临时目录）。

    工具循环在真正执行每个工具前进入；主智能体从不进入，行为不变。
    """
    root = os.path.abspath(str(scratch_root)) if str(scratch_root or "").strip() else ""
    token = _INVESTIGATION_SCOPE.set({"scratch_root": root})
    try:
        yield root
    finally:
        _INVESTIGATION_SCOPE.reset(token)


def scratch_root() -> str:
    """当前子代理执行作用域的调查临时目录；主智能体上下文返回空串。"""
    scope = _INVESTIGATION_SCOPE.get() or {}
    return str(scope.get("scratch_root") or "")


def scratch_write_denied(path: Any) -> str:
    """write_file 执行前的检查：子代理作用域下只允许写到调查临时目录。

    主智能体上下文（无作用域）⇒ 返回空串（不改变既有行为）。
    """
    scope = _INVESTIGATION_SCOPE.get()
    if scope is None:
        return ""
    root = str(scope.get("scratch_root") or "")
    if not root:
        return "子代理只读边界：未配置调查临时目录，禁止写文件"
    raw = str(path or "").strip()
    if not raw:
        return "子代理只读边界：write_file 缺少 path"
    try:
        target = os.path.realpath(os.path.abspath(raw))
        root_real = os.path.realpath(root)
        if os.path.commonpath([target, root_real]) == root_real:
            return ""
    except (OSError, ValueError):
        pass
    msg = ("子代理只读边界：write_file 只能写到调查临时目录（%s），"
           "禁止写项目文件或其他路径；独立调查代码请写在该目录内") % root
    return msg


def new_scratch_dir() -> str:
    """创建一个调查临时目录（系统临时目录下；不放进仓库，不产生项目文件）。"""
    return tempfile.mkdtemp(prefix="cp-subagent-scratch-")


__all__ = [
    "E_SUBAGENT_READONLY",
    "E_SUBAGENT_READONLY_CHANNEL",
    "E_SUBAGENT_SCRATCH_ONLY",
    "INVESTIGATION_EXCEPTIONS",
    "READONLY_DENIED_MESSAGE",
    "READONLY_CHANNEL_BLOCKED_MESSAGE",
    "READONLY_DENY",
    "READONLY_EFFECT",
    "deny_reason",
    "filter_allowed_tools",
    "filter_tool_defs",
    "investigation_scope",
    "is_allowed_subagent_tool",
    "is_readonly_tool",
    "is_scoped_memory_tool",
    "new_scratch_dir",
    "scratch_root",
    "scratch_write_denied",
    "tool_effect",
]
