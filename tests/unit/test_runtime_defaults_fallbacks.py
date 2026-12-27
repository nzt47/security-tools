# -*- coding: utf-8 -*-
"""ADR-007 运行时默认文件缺失时的内置默认/回落。"""


def test_system_prompt_falls_back_to_builtin(monkeypatch, tmp_path):
    from agent import system_prompt_manager as spm
    monkeypatch.setattr(spm, "SYSTEM_PROMPT_FILE", str(tmp_path / "missing.txt"))
    assert spm.get_template() == spm.DEFAULT_TEMPLATE


def test_tools_config_missing_means_yaml_defaults(monkeypatch, tmp_path):
    import agent.tools as T
    monkeypatch.setattr(T, "TOOLS_CONFIG_PATH", str(tmp_path / "missing.json"))
    T._TOOL_STATES_CACHE["key"] = None
    T._TOOL_STATES_CACHE["data"] = {}
    assert T.runtime_tool_states() == {}