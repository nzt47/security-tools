# -*- coding: utf-8 -*-
"""诊断/可观测的配置摘要读取：Config().get() 实例调用（2027-01-02 修复）。"""
from agent.server_routes import routes_logging as R


def test_config_status_reads_config_without_binding_error():
    out = R._get_config_status()
    assert "error" not in out
    assert isinstance(out.get("version"), str)
    assert "modules" in out and "performance" in out
    assert isinstance(out.get("timestamp"), float)