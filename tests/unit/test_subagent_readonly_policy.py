"""子代理调查边界（Owner 2026-12-26）—— readonly_policy 单元测试

覆盖：
  · 只读工具放行；写/执行/扩展与交互工具拒绝；未知 effect fail-closed；
  · 独立调查代码例外（write_file 隔离目录 / run_sandbox）；
  · write_file 的执行作用域（调查临时目录）与越界拒绝；
  · scoped 私人记忆域识别（与主线/其他子代理隔离）。
"""
from __future__ import annotations

import os
import shutil

import pytest

from agent.subagent import readonly_policy as pol


@pytest.mark.parametrize("name", ("read_file", "grep", "search_files", "list_directory",
                                  "get_file_info", "web_search", "kb_search"))
def test_read_tools_allowed(name):
    assert pol.is_readonly_tool(name) is True
    assert pol.is_allowed_subagent_tool(name) is True
    assert pol.deny_reason(name) == ""


@pytest.mark.parametrize("name", ("edit", "apply_patch", "shell_execute", "git",
                                  "terminal", "run_program", "schedule_create",
                                  "software_install", "generate_tool"))
def test_write_execute_extend_denied(name):
    assert pol.is_readonly_tool(name) is False
    assert pol.is_allowed_subagent_tool(name) is False
    assert pol.deny_reason(name)


@pytest.mark.parametrize("name", ("write_file", "run_sandbox"))
def test_investigation_exceptions_allowed(name):
    assert pol.is_allowed_subagent_tool(name) is True
    assert pol.deny_reason(name) == ""


@pytest.mark.parametrize("name", ("present", "ask_user_question"))
def test_interactive_read_tools_denied(name):
    assert pol.is_readonly_tool(name) is False
    assert pol.is_allowed_subagent_tool(name) is False
    assert "不属于只读调查" in pol.deny_reason(name)


def test_unknown_effect_fail_closed():
    assert pol.is_readonly_tool("totally_unknown_tool") is False
    assert pol.is_allowed_subagent_tool("totally_unknown_tool") is False
    assert "未知" in pol.deny_reason("totally_unknown_tool")


def test_filter_allowed_tools_drops_and_reports():
    dropped = []
    kept = pol.filter_allowed_tools(
        ["read_file", "shell_execute", "write_file", "git", "read_file"], dropped)
    assert kept == ("read_file", "write_file")
    assert dropped == ["shell_execute", "git"]


def test_filter_tool_defs_drops_out_of_boundary_defs():
    defs = [{"type": "function", "function": {"name": "read_file"}},
            {"type": "function", "function": {"name": "shell_execute"}},
            {"name": "write_file"}]
    dropped = []
    out = pol.filter_tool_defs(defs, dropped)
    assert out[0]["function"]["name"] == "read_file"
    assert out[1]["name"] == "write_file"
    assert dropped == ["shell_execute"]


def test_scoped_memory_helper():
    assert pol.is_scoped_memory_tool("memory.write") is True
    assert pol.is_scoped_memory_tool("search_memory") is True
    assert pol.is_scoped_memory_tool("shell_execute") is False


def test_new_scratch_dir_is_a_temp_directory():
    path = pol.new_scratch_dir()
    try:
        assert os.path.isdir(path)
        assert "cp-subagent-scratch-" in os.path.basename(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_scratch_write_guard_without_scope_is_noop(tmp_path):
    # 主智能体上下文（无作用域）⇒ 不改变既有 write_file 行为
    assert pol.scratch_root() == ""
    assert pol.scratch_write_denied(str(tmp_path / "a.py")) == ""


def test_scratch_write_guard_only_allows_inside_root(tmp_path):
    root = tmp_path / "scratch"
    root.mkdir()
    with pol.investigation_scope(str(root)):
        assert pol.scratch_root() == os.path.abspath(str(root))
        assert pol.scratch_write_denied(str(root / "a.py")) == ""
        assert pol.scratch_write_denied(str(root / "sub" / "b.py")) == ""
        assert pol.scratch_write_denied(str(tmp_path / "outside.py"))
        assert pol.scratch_write_denied(str(root / ".." / "escape.py"))
        assert pol.scratch_write_denied("C:/Windows/win.ini")
    # 出作用域后恢复主智能体语义
    assert pol.scratch_write_denied(str(root / "a.py")) == ""


def test_scratch_write_guard_empty_root_denies():
    with pol.investigation_scope(""):
        assert pol.scratch_write_denied("any.py")


def test_write_file_handler_blocks_outside_scratch_before_permission(tmp_path, monkeypatch):
    """真实工具注册处理器：子代理作用域下越界写在触达权限系统前就被拒"""
    from agent import tools as _tools
    from agent.tools import file_tools_reg

    class _Perm:
        def check_action(self, *args, **kwargs):  # pragma: no cover - 不应被调用
            raise AssertionError("越界写不应走到权限检查")

        def check_text(self, content):  # pragma: no cover - 不应被调用
            raise AssertionError("越界写不应走到内容检查")

    class _Dl:
        _permission = _Perm()

    captured = {}

    def _capture_register(name, *args, **kwargs):
        def _deco(fn):
            captured[name] = fn
            return fn
        return _deco

    # 只截获注册函数，不写全局注册表（避免污染同进程后续用例）
    monkeypatch.setattr(_tools, "register", _capture_register)
    file_tools_reg.register_all(_Dl())
    handler = captured["write_file"]
    root = tmp_path / "scratch"
    root.mkdir()
    with pol.investigation_scope(str(root)):
        result = handler(path=str(tmp_path / "outside.txt"), content="x = 1")
    assert result["ok"] is False
    assert result["error_code"] == "E_SUBAGENT_SCRATCH_ONLY"
    assert "调查临时目录" in result["error"]
