# -*- coding: utf-8 -*-
"""默认 LLM 解析（agent/llm_default.py）—— **实例优先，env 兜底**（Owner 2026-12-01 口径）

钉住四件事：
  1. 默认实例（enabled）赢过 .env：provider / model / base_url 取实例字段；
  2. 实例的 Key 取 `LLM_<实例ID>_API_KEY`，缺了才回落 `LLM_API_KEY` / `DEEPSEEK_API_KEY`；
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


def _cfg(default=IID, instances=None):
    return {
        "default_llm_instance": default,
        "llm_instances": instances if instances is not None else [
            {"id": IID, "name": "deepseek-flash", "provider": "DeepSeek",
             "model": "deepseek-flash", "api_endpoint": "https://api.deepseek.com/v1",
             "enabled": True},
        ],
    }


ENV = {
    "LLM_PROVIDER": "openai",
    "LLM_MODEL": "gpt-4",
    "LLM_BASE_URL": "https://api.openai.com/v1",
    "LLM_API_KEY": "sk-env-generic-000000",
    "LLM_%s_API_KEY" % IID.upper(): "sk-instance-111111",
}


class TestResolve:
    def test_默认实例赢过env(self):
        r = D.resolve_default_llm(_cfg(), ENV)
        assert r.source == D.SOURCE_INSTANCE
        assert (r.provider, r.model, r.base_url) == ("deepseek", "deepseek-flash", "https://api.deepseek.com/v1")
        assert r.api_key == "sk-instance-111111"
        assert r.instance_id == IID and r.instance_name == "deepseek-flash"
        assert D.instance_key_env(IID) == "LLM_%s_API_KEY" % IID.upper()

    def test_实例Key缺了回落通用键(self):
        env = {k: v for k, v in ENV.items() if not k.endswith("_API_KEY") or k == "LLM_API_KEY"}
        env["LLM_API_KEY"] = "sk-generic-222222"
        r = D.resolve_default_llm(_cfg(), env)
        assert r.api_key == "sk-generic-222222"

    def test_默认实例缺失时用第一个启用实例并写明原因(self):
        cfg = _cfg(default="not-exist")
        r = D.resolve_default_llm(cfg, ENV)
        assert r.source == D.SOURCE_INSTANCE and r.instance_id == IID
        assert "first_enabled" in r.note

    def test_默认实例被停用则换下一个启用实例(self):
        cfg = _cfg(instances=[
            {"id": IID, "name": "off", "provider": "x", "model": "m", "enabled": False},
            {"id": "good", "name": "good", "provider": "DeepSeek", "model": "deepseek-pro",
             "api_endpoint": "https://api.deepseek.com/v1", "enabled": True},
        ])
        r = D.resolve_default_llm(cfg, {**ENV, "LLM_GOOD_API_KEY": "sk-good-333333"})
        assert r.instance_id == "good" and r.model == "deepseek-pro"
        assert r.api_key == "sk-good-333333"

    def test_没有实例时回env(self):
        r = D.resolve_default_llm({"llm_instances": []}, ENV)
        assert r.source == D.SOURCE_ENV
        assert (r.provider, r.model) == ("openai", "gpt-4")
        assert r.api_key == "sk-env-generic-000000"

    def test_实例半配时由env补缺(self):
        cfg = {"llm_instances": [{"id": "i1", "name": "半配", "provider": "DeepSeek", "enabled": True}]}
        env = {"LLM_MODEL": "deepseek-chat", "LLM_BASE_URL": "https://gw/v1",
               "LLM_I1_API_KEY": "sk-i1-444444"}
        r = D.resolve_default_llm(cfg, env)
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
        mgr = self._manager(tmp_path, _cfg())
        app = self._App()
        mgr.apply_to_app(app)
        assert app.calls, "应当调用 configure_llm"
        call = app.calls[0]
        assert call["model"] == "deepseek-flash"
        assert call["prefer_env"] is False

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
