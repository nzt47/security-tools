# -*- coding: utf-8 -*-
"""默认 LLM 解析（agent/llm_default.py）—— **实例优先，env 兜底**（Owner 2026-12-01 口径）

钉住四件事：
  1. 默认实例（enabled）赢过 .env：provider / model / base_url 取实例字段；
  2. 实例的 Key 来自 `get_raw_config()` 合并进来的 `api_key`（`.env` 的 `LLM_<实例ID>_API_KEY`），
     脱敏值不认、缺了才回落通用 `LLM_API_KEY` / `DEEPSEEK_API_KEY`；
  3. 默认实例缺失/停用 ⇒ 第一个启用实例（note 写明为什么换了），一个都没有才回 .env；
  4. 公开投影与 describe() **不含密钥**（只给 api_key_set）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import llm_default as D  # noqa: E402
from agent.network_config import NetworkConfigManager  # noqa: E402

IID = "ab286746-ba48-42cb-9c37-ef743c71ced3"


def _inst(**over):
    base = {"id": IID, "name": "deepseek-flash", "provider": "DeepSeek",
            "model": "deepseek-flash", "api_endpoint": "https://api.deepseek.com/v1",
            "enabled": True, "api_key": "sk-instance-111111"}
    base.update(over)
    return base


def _cfg(default=IID, instances=None):
    return {
        "default_llm_instance": default,
        "llm_instances": instances if instances is not None else [_inst()],
    }


ENV = {
    "LLM_PROVIDER": "openai",
    "LLM_MODEL": "gpt-4",
    "LLM_BASE_URL": "https://api.openai.com/v1",
    "LLM_API_KEY": "sk-env-generic-000000",
}


class TestResolve:
    def test_默认实例赢过env(self):
        r = D.resolve_default_llm(_cfg(), ENV)
        assert r.source == D.SOURCE_INSTANCE
        assert (r.provider, r.model, r.base_url) == ("deepseek", "deepseek-flash", "https://api.deepseek.com/v1")
        assert r.api_key == "sk-instance-111111"
        assert r.instance_id == IID and r.instance_name == "deepseek-flash"

    def test_实例Key缺了回落通用键(self):
        r = D.resolve_default_llm(_cfg(instances=[_inst(api_key="")]), ENV)
        assert r.api_key == "sk-env-generic-000000"

    def test_脱敏的实例Key不认(self):
        r = D.resolve_default_llm(_cfg(instances=[_inst(api_key="***1111")]), ENV)
        assert r.api_key == "sk-env-generic-000000"

    def test_默认实例缺失时用第一个启用实例并写明原因(self):
        r = D.resolve_default_llm(_cfg(default="not-exist"), ENV)
        assert r.source == D.SOURCE_INSTANCE and r.instance_id == IID
        assert "first_enabled" in r.note

    def test_默认实例被停用则换下一个启用实例(self):
        cfg = _cfg(instances=[
            _inst(name="off", enabled=False),
            _inst(id="good", name="good", model="deepseek-pro", api_key="sk-good-333333"),
        ])
        r = D.resolve_default_llm(cfg, ENV)
        assert r.instance_id == "good" and r.model == "deepseek-pro"
        assert r.api_key == "sk-good-333333"

    def test_没有实例时回env(self):
        r = D.resolve_default_llm({"llm_instances": []}, ENV)
        assert r.source == D.SOURCE_ENV
        assert (r.provider, r.model) == ("openai", "gpt-4")
        assert r.api_key == "sk-env-generic-000000"

    def test_实例半配时由env补缺(self):
        cfg = {"llm_instances": [{"id": "i1", "name": "半配", "provider": "DeepSeek",
                                  "enabled": True, "api_key": "sk-i1-444444"}]}
        r = D.resolve_default_llm(cfg, {"LLM_MODEL": "deepseek-chat",
                                        "LLM_BASE_URL": "https://gw/v1"})
        assert r.provider == "deepseek" and r.model == "deepseek-chat" and r.base_url == "https://gw/v1"
        assert r.api_key == "sk-i1-444444"

    def test_两者都没有时如实说无(self):
        r = D.resolve_default_llm({"llm_instances": []}, {})
        assert r.source == D.SOURCE_NONE and r.api_key == ""
        assert "无" in r.describe()

    def test_公开投影与描述不含密钥(self):
        r = D.resolve_default_llm(_cfg(), ENV)
        assert "sk-instance" not in json.dumps(r.to_public_dict(), ensure_ascii=False)
        assert "sk-instance" not in r.describe()
        assert r.to_public_dict()["api_key_set"] is True

    def test_实例Key环境变量名口径(self):
        assert D.instance_key_env(IID) == "LLM_%s_API_KEY" % IID.upper()
        assert D.instance_key_env("") == "LLM_API_KEY"


class TestEnvSnapshot:
    def test_四个字段都是字面量键(self):
        env = D.env_values({"LLM_PROVIDER": "DeepSeek", "LLM_MODEL": "m",
                            "LLM_BASE_URL": "u", "LLM_API_KEY": "k"})
        assert env == {"provider": "DeepSeek", "model": "m", "base_url": "u", "api_key": "k"}

    def test_DEEPSEEK兜底(self):
        env = D.env_values({"DEEPSEEK_BASE_URL": "u2", "DEEPSEEK_API_KEY": "k2"})
        assert env["base_url"] == "u2" and env["api_key"] == "k2"


class TestLoadConfig:
    def test_读不到或坏文件都不抛(self, tmp_path):
        assert D.load_config(tmp_path / "nope.json") == {}
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        assert D.load_config(bad) == {}

    def test_正常文件读成dict(self, tmp_path):
        path = tmp_path / "c.json"
        path.write_text(json.dumps({"llm_instances": []}), encoding="utf-8")
        assert D.load_config(path) == {"llm_instances": []}


class TestApplyToApp:
    class _App:
        def __init__(self):
            self.calls = []

        def configure_llm(self, **kwargs):
            self.calls.append(kwargs)
            return {"ok": True}

    def _manager(self, tmp_path, cfg):
        path = tmp_path / "network_config.json"
        path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return NetworkConfigManager(config_file=str(path))

    def test_有实例时以实例优先调用configure_llm(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LLM_MODEL", "gpt-4")
        monkeypatch.setenv("LLM_%s_API_KEY" % IID.upper(), "sk-instance-555555")
        mgr = self._manager(tmp_path, _cfg(instances=[_inst(api_key="")]))
        app = self._App()
        mgr.apply_to_app(app)
        assert app.calls, "应当调用 configure_llm"
        call = app.calls[0]
        assert call["model"] == "deepseek-flash"
        assert call["prefer_env"] is False
        assert call["api_key"] == "sk-instance-555555"   # 由 get_raw_config 从 .env 合并

    def test_没有实例时不传prefer_env_保持env优先(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
        monkeypatch.setenv("LLM_API_KEY", "sk-env-666666")
        cfg = _cfg(default="", instances=[])
        cfg["llm"] = {"enabled": True, "provider": "openai", "model": "gpt-4", "api_key": ""}
        mgr = self._manager(tmp_path, cfg)
        app = self._App()
        mgr.apply_to_app(app)
        if app.calls:
            assert "prefer_env" not in app.calls[0]


class TestResolveInstance:
    """2026-12-15 会话级模型选择：指定实例解析与默认口径同源，不静默换模型。"""

    def test_指定实例返回该实例的字段与密钥(self):
        pro = _inst(id="i2", name="pro", model="deepseek-v4-pro",
                    api_key="sk-pro-222222")
        cfg = _cfg(instances=[_inst(), pro])
        r = D.resolve_instance_llm("i2", cfg, ENV)
        assert r is not None and r.source == D.SOURCE_INSTANCE
        assert r.instance_id == "i2" and r.instance_name == "pro"
        assert r.model == "deepseek-v4-pro" and r.api_key == "sk-pro-222222"
        assert r.note == "session_selected"

    def test_实例不存在或停用返回None(self):
        cfg = _cfg(instances=[_inst(), _inst(id="off", name="off", enabled=False)])
        assert D.resolve_instance_llm("nope", cfg, ENV) is None
        assert D.resolve_instance_llm("off", cfg, ENV) is None
        assert D.resolve_instance_llm("", cfg, ENV) is None

    def test_脱敏密钥回落env且公开投影不含密钥(self):
        cfg = _cfg(instances=[_inst(id="i1", api_key="***1111")])
        r = D.resolve_instance_llm("i1", cfg, ENV)
        assert r is not None and r.api_key == "sk-env-generic-000000"
        assert "sk-" not in json.dumps(r.to_public_dict(), ensure_ascii=False)

    def test_半配实例由env补缺(self):
        cfg = {"llm_instances": [{"id": "i1", "name": "半配", "enabled": True,
                                  "api_key": "sk-i1-444444"}]}
        env = {"LLM_MODEL": "deepseek-chat", "LLM_BASE_URL": "https://gw/v1"}
        r = D.resolve_instance_llm("i1", cfg, env)
        assert r is not None
        assert r.model == "deepseek-chat" and r.base_url == "https://gw/v1"
        assert r.api_key == "sk-i1-444444"
