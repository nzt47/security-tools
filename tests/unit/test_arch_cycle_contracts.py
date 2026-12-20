"""架构环契约：入站只读闸门 / 分身默认工具子集与工具层解耦（2026-12-21）

【防的是什么】`架构规则校验` 的 `no_circular_dependency` 曾因两条环每次 push 都红：

    agent.tools → agent.inbound.readonly → agent.tools
    agent.subagent.assembly → agent.tools.subagent_tools
      → agent.subagent.container → agent.subagent.assembly

【为什么用 AST 单测钉住】`dependency_graph._parse_imports` 用 `ast.walk` 遍历**整棵树**
（含函数体、字面量 `importlib.import_module('x.y')` / `__import__('x.y')`），且
`no_circular_dependency` 用**全部**边、从不筛 `is_dynamic` —— 「挪进函数体 / 延迟加载」
对这条规则无效（见 `agent/observability/arch_rules.py` 的 S11-09 订正）。

【正确修法（arch_rules 给的）】依赖倒置：把共享符号下沉到无依赖的叶子契约模块。
  · `agent/inbound/readonly_guard.py`：只读状态/判定（不 import agent.tools）；
    `agent.tools.call()` 只 import 它，`agent.inbound.readonly` 单向 import tools。
  · `agent/subagent/default_tools.py`：默认只读工具子集（纯 stdlib）；
    `assembly` 与 `subagent_tools` 都只 import 它。

这些断言是**快测**；真实树的完整判定另有 `test_arch_stage_contract.py::
TestRealTreeNoCircularDependency`（`--runslow`）与 CI 架构规则校验 job。
"""
from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _import_targets(path: Path):
    """静态列出该 .py 的全部 import 目标（与 dependency_graph 同口径：含函数体与字面量动态 import）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                yield node.module
        elif isinstance(node, ast.Call):
            func = node.func
            name = ""
            if isinstance(func, ast.Attribute):
                name = func.attr
            elif isinstance(func, ast.Name):
                name = func.id
            if name in ("import_module", "__import__") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    yield arg.value


def _matches(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


class TestInboundReadonlyContract:
    def test_tools_layer_does_not_import_upper_readonly_module(self):
        """`agent.tools` 只能 import 叶子 readonly_guard，不得回头 import 会 import 它的 readonly。"""
        offenders = []
        for py in sorted((REPO / "agent" / "tools").rglob("*.py")):
            for module in _import_targets(py):
                if _matches(module, "agent.inbound.readonly"):
                    offenders.append(f"{py.relative_to(REPO).as_posix()} -> {module}")
        assert offenders == [], (
            "agent.tools → agent.inbound.readonly 会闭合 "
            "agent.tools → readonly → agent.tools（no_circular_dependency）：" + "; ".join(offenders))

    def test_readonly_guard_leaf_does_not_import_agent_tools(self):
        """叶子 readonly_guard 若 import agent.tools，`tools.call()` 的边会立刻成环。"""
        leaf = REPO / "agent" / "inbound" / "readonly_guard.py"
        offenders = [m for m in _import_targets(leaf) if _matches(m, "agent.tools")]
        assert offenders == [], f"readonly_guard 叶子不得 import agent.tools，实际: {offenders}"


class TestSubagentDefaultToolsContract:
    def test_subagent_package_does_not_import_tools_subagent_tools(self):
        """`agent.subagent` 不得 import `agent.tools.subagent_tools`（它 → container → assembly）。"""
        offenders = []
        for py in sorted((REPO / "agent" / "subagent").rglob("*.py")):
            for module in _import_targets(py):
                if _matches(module, "agent.tools.subagent_tools"):
                    offenders.append(f"{py.relative_to(REPO).as_posix()} -> {module}")
        assert offenders == [], (
            "assembly → tools.subagent_tools → container → assembly 会成环（no_circular_dependency）："
            + "; ".join(offenders))

    def test_default_tools_leaf_is_pure(self):
        leaf = REPO / "agent" / "subagent" / "default_tools.py"
        offenders = [
            m for m in _import_targets(leaf)
            if m == "agent" or m.startswith("agent.")
        ]
        assert offenders == [], f"default_tools 叶子不得依赖 agent 包，实际: {offenders}"
