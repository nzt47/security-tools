"""子代理委派默认工具子集 · 叶子契约（只依赖标准库）

【为什么单独成模块（2026-12-21 架构环修复）】
    原先 `_DEFAULT_SUBAGENT_TOOLS` / `_default_subagent_tools()` 定义在
    `agent/tools/subagent_tools.py`，而 `agent/subagent/assembly.py` 在装配未点名主线的
    分身时又从那里取 —— 工具注册链路把它逆向带成一条环：

        agent.subagent.assembly → agent.tools.subagent_tools
        → agent.subagent.container → agent.subagent.assembly

    被「架构规则校验」`no_circular_dependency`（high）判违规。挪进函数体/懒加载对本规则
    **无效**（`dependency_graph` 用 `ast.walk` 连函数体里的 import 也记边），只能依赖倒置：
    把这份**纯常量 + 环境变量解析**的默认子集下沉到本叶子（只 import 标准库 `os`，
    不 import 任何 agent 包）。

    调用方：
      · `agent/subagent/assembly.py` 直接 import 本模块（不再 import agent.tools.subagent_tools）；
      · `agent/tools/subagent_tools.py` 仍从本模块 re-export 同名符号，既有调用方/测试
        （`subagent_tools._DEFAULT_SUBAGENT_TOOLS` / `_default_subagent_tools()`）路径不变。
"""
from __future__ import annotations

import os

#: 委派默认工具子集的覆盖入口（逗号分隔工具名；空串 = 不授予任何工具）
_ENV_DEFAULT_TOOLS = "CP_SUBAGENT_DEFAULT_TOOLS"

#: 委派默认授予子代理的**只读**工具子集（最小权限）
#:
#: 为什么必须有默认值：``SubAgentToolset.build(requested, authorized_capabilities)``
#: 是「申请 ∩ 授权 − 矩阵拒绝」的三重交集（`agent/subagent/toolset.py:314-356`），
#: 两者都为空 ⇒ 裁剪集为空；而 ``DelegationExecutor`` 一旦发现子代理声称调用了裁剪集
#: 外的工具，就判**整次委派失败**（`agent/subagent/executor.py:555-562`，
#: ``E_TOOL_NOT_AUTHORIZED``）。即：不传 ``tools``/``authorized_capabilities`` 时，
#: 子代理只要报告任何工具调用，委派就整体失败 ⇒ 本工具只能做纯推理，等于不可用。
#:
#: 这里给**只读**子集：读文件 / 按名找文件 / 列目录 / 文件信息 / 内容检索（grep）。
#: 写入（``write_file``/``edit``）与 Shell（``shell_execute``）**刻意不在默认内**——
#: 子代理声称写文件或执行命令仍会让本次委派失败。放宽用 `CP_SUBAGENT_DEFAULT_TOOLS`。
_DEFAULT_SUBAGENT_TOOLS: tuple = (
    "read_file",
    "search_files",
    "list_directory",
    "get_file_info",
    "grep",
)


def _default_subagent_tools() -> tuple:
    """解析委派默认工具子集（``CP_SUBAGENT_DEFAULT_TOOLS`` 覆盖内置默认）

    未设置该环境变量 ⇒ 用 ``_DEFAULT_SUBAGENT_TOOLS``；
    设置为空串 ⇒ 返回空元组（显式选择"纯推理委派"，不授予任何工具）。
    """
    raw = os.environ.get(_ENV_DEFAULT_TOOLS)
    if raw is None:
        return _DEFAULT_SUBAGENT_TOOLS
    return tuple(item.strip() for item in raw.split(",") if item.strip())


__all__ = ["_ENV_DEFAULT_TOOLS", "_DEFAULT_SUBAGENT_TOOLS", "_default_subagent_tools"]
