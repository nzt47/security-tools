"""覆盖层启动应用（needs_restart 的生效路径）——守护 2026-12-02 的 NameError 回归

【为什么单列一条】bootstrap 在启动时对 needs_restart 键补写 os.environ 的分支曾经
漏了 import os ⇒ 整个 apply_overrides 抛 NameError、被 app_server 的 try/except 吞掉 ⇒
**93 个解锁项在重启后一个都没生效**（真机表现为"端口探活单位变 never"）。
"""
from __future__ import annotations

import os

import pytest

from agent.settings import bootstrap
from agent.settings.overrides import OverrideStore
from agent.settings.registry import all_specs


def _pick_spec():
    for spec in all_specs():
        if (spec.risk in ("A", "B") and getattr(spec, "env_name", "")
                and getattr(spec, "type", "") == "str"
                and getattr(spec, "needs_restart", False)):
            return spec
    pytest.skip("注册表里没有 A/B 级 + str + needs_restart 且带 env 名的开关")


def test_启动时把覆盖值写回环境变量(tmp_path, monkeypatch):
    spec = _pick_spec()
    store = OverrideStore(tmp_path / "overrides.json")
    store.set(spec.key, "启动测试值")
    monkeypatch.setattr(bootstrap, "get_override_store", lambda: store)
    monkeypatch.delenv(spec.env_name, raising=False)
    bootstrap.reset_bootstrap_state()

    result = bootstrap.apply_overrides()

    applied_keys = [x.get("key") for x in result.get("applied") or [] if x.get("applied")]
    assert spec.key in applied_keys, result
    assert os.environ.get(spec.env_name) == "启动测试值", "needs_restart 键必须在启动时落回 env"


def test_没有覆盖层时零影响(tmp_path, monkeypatch):
    store = OverrideStore(tmp_path / "missing.json")
    monkeypatch.setattr(bootstrap, "get_override_store", lambda: store)
    bootstrap.reset_bootstrap_state()
    result = bootstrap.apply_overrides()
    assert result.get("existed") is False and result.get("applied") == []
