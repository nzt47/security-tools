"""开关中心 · 解锁 A/B 级（.env 行注释 + 覆盖层接手）单测

锁死：
  1. 只有 A/B 级 + 被 .env 锁定 可解锁（C 级 / 动态族 / 已可改 一律拒绝，且带原因）；
  2. 解锁 = 值先写覆盖层 → 注释 .env 行 → **生效值不变**；原值保留在注释里；
  3. lock_back 恢复 .env 行 + 删覆盖层，回到解锁前；
  4. 复核不过（值变了）⇒ 自动回滚，不留半解锁态；
  5. 仓库根 .env 在测试进程里被 fail-closed 拒绝（由 EnvConfigManager 守卫）。
"""
from __future__ import annotations

import io
import os

import pytest

from agent.env_config_manager import EnvConfigManager
from agent.settings import unlock as unlock_mod
from agent.settings.overrides import OverrideStore
from agent.settings.registry import all_specs
from agent.settings.resolver import resolve
from agent.settings.service import RISK_A, RISK_B


def _pick_spec():
    """挑一个真实的 A/B 级、有 env 名的开关（不写死键名，注册表变了也能测）"""
    for spec in all_specs():
        if spec.risk in (RISK_A, RISK_B) and getattr(spec, "env_name", ""):
            return spec
    pytest.skip("注册表里没有 A/B 级且带 env 名的开关")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    spec = _pick_spec()
    env_file = tmp_path / ".env"
    env_file.write_text("# 测试用 .env\n%s=on\nOTHER=1\n" % spec.env_name, encoding="utf-8")
    manager = EnvConfigManager(env_file_path=str(env_file))
    store = OverrideStore(tmp_path / "overrides.json")
    monkeypatch.setattr(unlock_mod, "get_env_config_manager", lambda: manager)
    monkeypatch.setattr(unlock_mod, "get_override_store", lambda: store)
    monkeypatch.setenv(spec.env_name, "on")
    return spec, env_file, store


def test_plan_给出原因与可解锁判据(env):
    spec, _, _ = env
    p = unlock_mod.plan(spec.key)
    assert p["ok"] is True
    assert p["locked_kind"] == "env_locked"
    assert p["unlockable"] is True
    assert spec.env_name in p["unlock_hint"]


def test_解锁后值不变_原值留在注释里(env):
    spec, env_file, store = env
    before = unlock_mod._resolve(spec.key)
    assert before is not None and not before.editable

    result = unlock_mod.unlock(spec.key, actor="tester", note="单测")
    assert result["ok"] is True, result
    assert result["value_unchanged"] is True
    assert result["editable"] is True

    after = unlock_mod._resolve(spec.key)
    assert after is not None and after.editable
    assert after.source == "ui_override", "生效来源应是覆盖层（UI 覆盖）"
    assert after.value == before.value, "解锁不得改变生效值"

    # 【关键】注释 .env 行会弹掉 os.environ ⇒ 解锁必须把值落回运行态，
    # 否则"直接读 env 的消费者"会丢配置（2026-12-02 实测踩到）
    assert os.environ.get(spec.env_name) == "on"
    assert store.env_applied(spec.env_name) is True

    text = env_file.read_text(encoding="utf-8")
    assert EnvConfigManager.UNLOCK_COMMENT_PREFIX + spec.env_name + "=on" in text
    assert "\nOTHER=1" in text, "其它行必须原样保留"
    assert store.get(spec.key) is not None


def test_重新锁定回到解锁前(env):
    spec, env_file, store = env
    unlock_mod.unlock(spec.key, actor="tester")
    back = unlock_mod.lock_back(spec.key)
    assert back["ok"] is True and back["restored_env_line"] is True
    text = env_file.read_text(encoding="utf-8")
    assert ("\n%s=on" % spec.env_name) in text
    assert EnvConfigManager.UNLOCK_COMMENT_PREFIX not in text
    assert store.get(spec.key) is None
    after = unlock_mod._resolve(spec.key)
    assert after is not None and after.editable is False


def test_unlocked_keys_只认带前缀的注释行(tmp_path):
    """「重新锁定」按钮的判据：.env 里被 comment_out 注释掉的那些行"""
    p = tmp_path / ".env"
    p.write_text("# 普通注释\n#[unlocked] CP_A=1\nPLAIN=2\n#[unlocked] CP_B=x\n", encoding="utf-8")
    assert unlock_mod.unlocked_keys(str(p)) == {"CP_A", "CP_B"}
    assert unlock_mod.unlocked_keys(str(tmp_path / "missing.env")) == set()


def test_不可解锁的键被拒(env, monkeypatch):
    spec, _, _ = env
    monkeypatch.setattr(unlock_mod, "resolve", lambda key, **kw: _fake(spec, unlockable=False))
    out = unlock_mod.unlock(spec.key)
    assert out["ok"] is False and out["code"] == "not_unlockable"


def test_已可改的键再点解锁要说清是_已可改(env, monkeypatch):
    """真机踩到：已解锁的 A 级键再点解锁回的是 "C 级永久只读"（误导）"""
    spec, _, _ = env
    monkeypatch.setattr(unlock_mod, "resolve", lambda key, **kw: _fake(spec, unlockable=False, editable=True))
    out = unlock_mod.unlock(spec.key)
    assert out["ok"] is False and out["code"] == "already_editable"


def test_值变了就自动回滚(env, monkeypatch):
    spec, env_file, store = env
    real_resolve = resolve
    calls = {"n": 0}

    def flaky(key, **kw):
        calls["n"] += 1
        if calls["n"] >= 2:   # 解锁里的复核那次返回不同的值
            return _fake(spec, unlockable=False, value="DIFFERENT")
        return real_resolve(key, **kw)

    monkeypatch.setattr(unlock_mod, "resolve", flaky)
    out = unlock_mod.unlock(spec.key)
    assert out["ok"] is False and out["code"] == "value_changed"
    text = env_file.read_text(encoding="utf-8")
    assert EnvConfigManager.UNLOCK_COMMENT_PREFIX not in text, "回滚必须把 .env 行恢复"
    assert store.get(spec.key) is None, "回滚必须删掉覆盖层"


def _fake(spec, *, unlockable=True, value="on", editable=False):
    """最小 ResolvedSetting 替身（只实现 unlock 模块用到的几个方法）"""
    class _R:
        def __init__(self):
            self.spec = spec
            self.value = value
            self.editable = editable
            self.env_locked = not editable
            self.source = "env"

        def unlockable(self):
            return unlockable

        def unlock_hint(self):
            return "提示"

        def locked_kind(self):
            return "env_locked"

    return _R()
