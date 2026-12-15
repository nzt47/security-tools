# -*- coding: utf-8 -*-
"""会话级模型 / 推理等级选择（GET/PUT /api/sessions/<id>/llm）单测（2026-12-15）。

钉住：
  1. GET 回可选项（不含任何密钥）、会话当前选择与生效值；
  2. PUT instance_id / reasoning_effort 部分更新落 session meta，下一次请求现读；
  3. 非法值（实例不存在 / 已停用 / 推理等级非法）如实报 404/400，不静默落盘；
  4. 清空（null）回到跟随默认。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.session_manager import SessionManager  # noqa: E402


class _FakeNcm:
    def get_raw_config(self):
        return {
            "default_llm_instance": "i1",
            "llm_instances": [
                {"id": "i1", "name": "deepseek-flash", "provider": "DeepSeek",
                 "model": "deepseek-flash", "api_endpoint": "https://api.deepseek.com/v1",
                 "enabled": True, "api_key": "sk-secret-flash"},
                {"id": "i2", "name": "deepseek-pro", "provider": "deepseek",
                 "model": "deepseek-v4-pro", "api_endpoint": "https://api.deepseek.com/v1",
                 "enabled": True, "api_key": "sk-secret-pro"},
                {"id": "off", "name": "停用实例", "provider": "deepseek",
                 "model": "x", "enabled": False, "api_key": "sk-secret-off"},
            ],
        }


@pytest.fixture()
def client(tmp_path, monkeypatch):
    mgr = SessionManager(str(tmp_path / "sessions"))
    sid = mgr.create_session(title="s1")["id"]
    fake = types.ModuleType("app_server")
    fake.require_token = lambda f: f
    fake.log_request = lambda *a, **k: (lambda f: f)
    fake._session_mgr = mgr
    fake._network_config_mgr = _FakeNcm()
    fake.logger = types.SimpleNamespace(
        info=lambda *a, **k: None, warning=lambda *a, **k: None,
        error=lambda *a, **k: None, debug=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "app_server", fake)
    monkeypatch.delenv("FLASK_API_TOKEN", raising=False)
    import plugins.chat as chat_mod
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(chat_mod.bp)
    app.config.update(TESTING=True)
    return app.test_client(), mgr, sid


def test_GET_默认跟随默认实例且不含密钥(client):
    cli, _mgr, sid = client
    resp = cli.get(f"/api/sessions/{sid}/llm")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["instance_id"] is None and body["reasoning_effort"] is None
    assert body["effective"]["instance_id"] == "i1"
    assert body["effective"]["model"] == "deepseek-flash"
    assert body["default_instance_id"] == "i1"
    ids = {i["id"] for i in body["instances"]}
    assert ids == {"i1", "i2", "off"}
    assert "sk-secret" not in resp.get_data(as_text=True)


def test_PUT_切换实例与推理等级并落meta(client):
    cli, mgr, sid = client
    resp = cli.put(f"/api/sessions/{sid}/llm", json={"instance_id": "i2", "reasoning_effort": "max"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["instance_id"] == "i2"
    assert body["reasoning_effort"] == "max"
    assert body["effective"]["instance_id"] == "i2"
    assert body["effective"]["model"] == "deepseek-v4-pro"
    meta = mgr.get_session_metadata(sid)
    assert meta["llm_instance_id"] == "i2"
    assert meta["reasoning_effort"] == "max"


def test_PUT_部分更新只改一个字段并支持清空回默认(client):
    cli, mgr, sid = client
    cli.put(f"/api/sessions/{sid}/llm", json={"instance_id": "i2"})
    resp = cli.put(f"/api/sessions/{sid}/llm", json={"reasoning_effort": "low"})
    body = resp.get_json()
    assert body["instance_id"] == "i2" and body["reasoning_effort"] == "low"
    resp2 = cli.put(f"/api/sessions/{sid}/llm", json={"instance_id": None, "reasoning_effort": None})
    body2 = resp2.get_json()
    assert body2["instance_id"] is None and body2["reasoning_effort"] is None
    assert body2["effective"]["instance_id"] == "i1"
    meta = mgr.get_session_metadata(sid)
    assert meta.get("llm_instance_id") is None and meta.get("reasoning_effort") is None


def test_PUT_非法实例_404_停用实例_400_非法推理_400(client):
    cli, mgr, sid = client
    assert cli.put(f"/api/sessions/{sid}/llm", json={"instance_id": "nope"}).status_code == 404
    assert cli.put(f"/api/sessions/{sid}/llm", json={"instance_id": "off"}).status_code == 400
    assert cli.put(f"/api/sessions/{sid}/llm", json={"reasoning_effort": "ultra"}).status_code == 400
    meta = mgr.get_session_metadata(sid)
    assert "llm_instance_id" not in meta and "reasoning_effort" not in meta


def test_GET_会话不存在_404(client):
    cli, _mgr, _sid = client
    assert cli.get("/api/sessions/nope/llm").status_code == 404
    assert cli.put("/api/sessions/nope/llm", json={"instance_id": "i1"}).status_code == 404
