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
#: 这里给**只读调查**子集：读文件 / 按名找文件 / 列目录 / 文件信息 / 内容检索（grep）。
#: 另按 Owner 2026-12-26 补充允许「独立调查代码/试验」：``write_file`` 只能写隔离调查目录
#: （工具循环设作用域，write_file 再校验）、``run_sandbox`` 是纯计算沙盒；项目文件写入与
#: Shell（``shell_execute``）/git 仍不在内。放宽用 `CP_SUBAGENT_DEFAULT_TOOLS`，
#: 但装配层/裁剪集/工具循环会按 `readonly_policy` 再收一次口（见该模块）。
_DEFAULT_SUBAGENT_TOOLS: tuple = (
    "read_file",
    "search_files",
    "list_directory",
    "get_file_info",
    "grep",
    # 【2026-12-26 Owner 补充】调查需要的独立代码/试验：write_file 只能写隔离调查目录
    # （工具循环设作用域，write_file 再校验），run_sandbox 是纯计算沙盒；项目文件/Shell 仍不在内
    "write_file",
    "run_sandbox",
)


def _default_subagent_tools() -> tuple:
    """解析委派默认工具子集（``CP_SUBAGENT_DEFAULT_TOOLS`` 覆盖内置默认）

    未设置该环境变量 ⇒ 用 ``_DEFAULT_SUBAGENT_TOOLS``；
    设置为空串 ⇒ 返回空元组（显式选择"纯推理委派"，不授予任何工具）。
    非只读工具名会被调用方（readonly_policy）剔除；本模块保持纯 stdlib，不在此读取工具台账。
    """
    raw = os.environ.get(_ENV_DEFAULT_TOOLS)
    if raw is None:
        return _DEFAULT_SUBAGENT_TOOLS
    return tuple(item.strip() for item in raw.split(",") if item.strip())


__all__ = ["_ENV_DEFAULT_TOOLS", "_DEFAULT_SUBAGENT_TOOLS", "_default_subagent_tools"]
