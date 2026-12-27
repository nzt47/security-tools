# -*- coding: utf-8 -*-
"""规划工具注册：ToolRegistry.register 兼容装饰器用法 + 5 个规划工具全部注册（2026-12-27 实伤）。"""
from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from planning.executor import ToolRegistry  # noqa: E402
from agent.tools.core_tools import register_planning_tools  # noqa: E402


def test_register_兼容装饰器用法():
    reg = ToolRegistry()

    @reg.register("demo_tool", "演示工具描述")
    def _demo(**kwargs):
        return {'ok': True}

    assert callable(_demo)
    assert reg.get('demo_tool') is _demo
    assert reg.has('demo_tool')
    assert _demo() == {'ok': True}


def test_register_直调保持原行为与_schema():
    reg = ToolRegistry()

    def _fn(**kwargs):
        return {}

    ret = reg.register('direct_tool', _fn, {'type': 'object'})
    assert ret is None
    assert reg.get('direct_tool') is _fn
    assert reg.get_schema('direct_tool') == {'type': 'object'}


def test_register_planning_tools_注册全部五个可调用工具():
    reg = ToolRegistry()
    dl = types.SimpleNamespace(_planning_tools=reg)
    register_planning_tools(dl)
    names = set(reg.list_tools())
    assert names == {'check_health', 'get_status', 'search_memory',
                     'get_sensor_summary', 'llm_chat'}
    assert all(callable(reg.get(n)) for n in names)


def test_register_planning_tools_未初始化时安全跳过():
    dl = types.SimpleNamespace()
    register_planning_tools(dl)  # 不应抛异常