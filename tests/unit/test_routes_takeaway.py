"""带走包路由（routes_takeaway）契约单测（2026-12-05 内容目录表）。

钉住三件事（都是"看代码看不出来、错起来不报错"的形态）：

1. 认证：/api/takeaway/catalog 与 build 都必须 @require_token（无令牌 401，
   且**不执行**业务代码 —— 目录读面很贵，不能被匿名打到）；
2. 目录 envelope：{ok, items, profiles, complete}；?refresh=1 必须透传到 catalog_payload；
3. 构建参数：items / exclude 从 body 透传到 start_build（不是只认旧的 5 个布尔开关），
   非法选择翻成稳定 code + 状态码（409/400），**文案不取 str(e)**。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.server_routes import routes_takeaway  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    """注册带走包路由的 test_client（认证由 authorize_request 打桩）"""
    app = Flask(__name__)
    routes_takeaway.register_routes(app)
    monkeypatch.setattr("agent.server_auth.authorize_request",
                        lambda: (True, "tester", "test"))
    return app.test_client()


def test_目录读面必须带令牌(monkeypatch):
    app = Flask(__name__)
    routes_takeaway.register_routes(app)
    monkeypatch.setattr("agent.server_auth.authorize_request",
                        lambda: (False, None, "test"))
    called = []
    monkeypatch.setattr(routes_takeaway._cat, "catalog_payload",
                        lambda *a, **k: called.append(1) or {"items": []})
    resp = app.test_client().get("/api/takeaway/catalog")
    assert resp.status_code == 401
    assert not called, "无令牌时不许执行目录读面"


def test_目录_envelope_与_refresh_透传(client, monkeypatch):
    seen = {}

    def fake_payload(root, **kwargs):
        seen["root"] = root
        seen["kwargs"] = kwargs
        return {"items": [{"id": "code_backend", "bytes": 1}], "profiles": {},
                "complete": True, "measuring": False, "required": ["code_backend"]}

    monkeypatch.setattr(routes_takeaway._cat, "catalog_payload", fake_payload)
    resp = client.get("/api/takeaway/catalog?refresh=1")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True and body["items"][0]["id"] == "code_backend"
    assert body["complete"] is True
    assert seen["kwargs"].get("refresh") is True, "?refresh=1 必须透传（强制重量）"


def test_目录带新增提醒_alerts_含_data_顶层与依赖死活(client, monkeypatch):
    """Owner 2026-12-09：新增提醒要做到界面里 —— 后端必须给出机读判据，前端不自己编。"""
    monkeypatch.setattr(routes_takeaway._cat, "catalog_payload", lambda *a, **k: {
        "items": [], "profiles": {}, "complete": True, "measuring": False,
        "data_top_level": {"ok": False, "new_count": 2,
                           "unclassified": ["newdir_a", "newdir_b"],
                           "hint": "加条目或进 DATA_NEVER"},
    })
    monkeypatch.setattr(routes_takeaway, "offline_packs", lambda *a, **k: [{
        "name": "repo", "stale": True, "gap": ["newpkg"], "built_at": "2026-12-06T20:32:00",
    }])
    body = client.get("/api/takeaway/catalog").get_json()
    alerts = body["alerts"]
    assert alerts["data_top_level"]["new_count"] == 2
    assert alerts["data_top_level"]["unclassified"] == ["newdir_a", "newdir_b"]
    assert alerts["dependencies"]["stale"] is True
    assert alerts["dependencies"]["missing"] == ["newpkg"]
    assert alerts["dependencies"]["pack"] == "repo"


def test_没有离线包时依赖死活是_None_不假装新鲜(client, monkeypatch):
    monkeypatch.setattr(routes_takeaway._cat, "catalog_payload", lambda *a, **k: {
        "items": [], "profiles": {}, "complete": True, "measuring": False,
        "data_top_level": {"ok": True, "new_count": 0, "unclassified": []},
    })
    monkeypatch.setattr(routes_takeaway, "offline_packs", lambda *a, **k: [])
    alerts = client.get("/api/takeaway/catalog").get_json()["alerts"]
    assert alerts["data_top_level"]["new_count"] == 0
    assert alerts["dependencies"]["stale"] is None, "没有已构建离线包 ≠ 新鲜"
    assert alerts["dependencies"]["pack"] is None


def test_构建把_items_与_exclude_透传(client, monkeypatch):
    seen = {}

    def fake_start(profile, *, options=None, environ=None, spawn=None, python_exe=None):
        seen["profile"] = profile
        seen["options"] = options
        return {"status": "running", "profile": profile, "pid": 1}

    monkeypatch.setattr(routes_takeaway, "start_build", fake_start)
    resp = client.post("/api/takeaway/clone/build",
                       json={"items": {"env": False}, "exclude": ["lifetrace"]})
    assert resp.status_code == 202
    assert seen["profile"] == "clone"
    assert seen["options"]["items"] == {"env": False}
    assert seen["options"]["exclude"] == ["lifetrace"]
    # 旧字段仍然兼容（老前端/老脚本）
    client.post("/api/takeaway/full/build", json={"with_audit": False, "include_env": True})
    assert seen["options"]["with_audit"] is False
    assert seen["options"]["include_env"] is True


def test_必选项被排除翻成_409_稳定码(client, monkeypatch):
    from agent.subagent import takeaway_catalog as C

    def boom(*a, **k):
        raise C.SelectionError("必须项不能排除", code="E_TAKEAWAY_REQUIRED")

    monkeypatch.setattr(routes_takeaway, "start_build", boom)
    resp = client.post("/api/takeaway/full/build", json={"exclude": ["code_backend"]})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["ok"] is False and body["code"] == "E_TAKEAWAY_REQUIRED"
    assert body["error"] and "必须项" in body["error"]
    assert "必须项不能排除" not in body["error"], "文案不许回异常原文（口径：_TEXT 常量表）"


def test_未知条目翻成_400(client, monkeypatch):
    from agent.subagent import takeaway_catalog as C

    def boom(*a, **k):
        raise C.SelectionError("未知条目", code="E_TAKEAWAY_BAD_ITEM")

    monkeypatch.setattr(routes_takeaway, "start_build", boom)
    resp = client.post("/api/takeaway/full/build", json={"items": {"nope": True}})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "E_TAKEAWAY_BAD_ITEM"


def test_目录带可选资源_离线包与分身(client, monkeypatch):
    monkeypatch.setattr(routes_takeaway._cat, "catalog_payload",
                        lambda *a, **k: {"items": [], "profiles": {}})
    monkeypatch.setattr(routes_takeaway, "offline_packs",
                        lambda: [{"name": "alice", "bytes": 1}])
    body = client.get("/api/takeaway/catalog").get_json()
    assert body["resources"]["offline_packs"][0]["name"] == "alice"
    # 单测注册时没有 state.Yunshu ⇒ 分身列表为空（不是报错）
    assert body["resources"]["bundles"] == []


def test_构建把离线包透传(client, monkeypatch):
    seen = {}

    def fake_start(profile, *, options=None, **kwargs):
        seen.update(options or {})
        return {"status": "running"}

    monkeypatch.setattr(routes_takeaway, "start_build", fake_start)
    resp = client.post("/api/takeaway/full/build",
                       json={"offline_pack": "alice",
                             "items": {"offline_wheelhouse": True}})
    assert resp.status_code == 202
    assert seen["offline_pack"] == "alice"


def test_HTTP_不接受任意离线包路径(client, monkeypatch):
    """HTTP 只认 offline_pack 名字；offline_pack_dir 只给 CLI/内部（防任意目录读取）"""
    seen = {}
    monkeypatch.setattr(routes_takeaway, "start_build",
                        lambda p, *, options=None, **k: seen.update(options or {}) or {"status": "running"})
    resp = client.post("/api/takeaway/full/build",
                       json={"offline_pack_dir": "C:/Windows", "offline_pack": "alice"})
    assert resp.status_code == 202
    assert "offline_pack_dir" not in seen
    assert seen.get("offline_pack") == "alice"


def test_构建按分身导出_bundle(client, monkeypatch):
    import agent.server_routes.routes_subagent as sub_routes

    seen = {}
    monkeypatch.setattr(sub_routes, "export_bundle_for",
                        lambda yunshu, name: {"identity": {"name": name}})

    def fake_start(profile, *, options=None, **kwargs):
        seen.update(options or {})
        return {"status": "running"}

    monkeypatch.setattr(routes_takeaway, "start_build", fake_start)
    resp = client.post("/api/takeaway/clone/build", json={"bundle": "alice"})
    assert resp.status_code == 202
    assert seen["bundle"] == "alice"
    assert __import__("json").loads(seen["bundle_text"])["identity"]["name"] == "alice"


def test_bundle_密钥闸翻成_409_且不回原文(client, monkeypatch):
    import agent.server_routes.routes_subagent as sub_routes
    from agent.subagent.credentials import ManifestSecretLeak

    def boom(yunshu, name):
        raise ManifestSecretLeak(["api_key"])

    monkeypatch.setattr(sub_routes, "export_bundle_for", boom)
    resp = client.post("/api/takeaway/clone/build", json={"bundle": "alice"})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "E_TAKEAWAY_SECRET_LEAK"
    assert "api_key" not in body["error"], "文案不许回异常原文"


def test_离线依赖缺包翻成_400(client, monkeypatch):
    from agent.subagent.takeaway_build import E_TAKEAWAY_OFFLINE_REQUIRED, TakeawayBuildError

    def boom(*a, **k):
        raise TakeawayBuildError("缺离线包", code=E_TAKEAWAY_OFFLINE_REQUIRED)

    monkeypatch.setattr(routes_takeaway, "start_build", boom)
    resp = client.post("/api/takeaway/full/build",
                       json={"items": {"offline_wheelhouse": True}})
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["code"] == E_TAKEAWAY_OFFLINE_REQUIRED
    assert "离线包" in body["error"]


def test_五条路由都挂了_require_token():
    from agent.server_auth import REQUIRES_TOKEN_ATTR

    app = Flask(__name__)
    routes_takeaway.register_routes(app)
    views = {rule.rule: app.view_functions[rule.endpoint] for rule in app.url_map.iter_rules()}
    expected = {
        "/api/takeaway/profiles", "/api/takeaway/catalog",
        "/api/takeaway/<profile>/status", "/api/takeaway/<profile>/build",
        "/api/takeaway/<profile>/cancel", "/api/takeaway/<profile>/download",
        "/api/takeaway/backup/run",
    }
    assert expected <= set(views)
    for path in expected:
        assert getattr(views[path], REQUIRES_TOKEN_ATTR, False) is True, path


# ── 手动备份（POST /api/takeaway/backup/run，2026-12-06） ─────────
def _backup_module():
    from agent.subagent import takeaway_backup as B
    return B


def test_手动备份_202_并带_running(client, monkeypatch):
    B = _backup_module()
    seen = {}

    def fake_start(**kwargs):
        seen.update(kwargs)
        return {"status": "running", "profile": "full",
                "started_at": "2026-12-06T22:00:00+08:00"}

    monkeypatch.setattr(B, "start_async", fake_start)
    resp = client.post("/api/takeaway/backup/run", json={})
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["ok"] is True and body["status"] == "running"
    assert body["started_at"] == "2026-12-06T22:00:00+08:00"
    assert seen == {}, "路由不传配置覆盖：执行层只认 env/开关中心"


def test_手动备份已在跑翻成_409_稳定码(client, monkeypatch):
    B = _backup_module()

    def boom(**kwargs):
        raise B.BackupError("已有备份在跑（等它结束，状态条会显示进度）",
                            code=B.E_BACKUP_RUNNING)

    monkeypatch.setattr(B, "start_async", boom)
    resp = client.post("/api/takeaway/backup/run", json={})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["ok"] is False and body["code"] == "E_BACKUP_RUNNING"
    assert body["error"] == routes_takeaway._TEXT["E_BACKUP_RUNNING"]


def test_手动备份配置非法与加密_400(client, monkeypatch):
    B = _backup_module()
    for code, status in ((B.E_BACKUP_BAD_CONFIG, 400),
                         (B.E_BACKUP_ENCRYPT_UNSUPPORTED, 400)):
        def boom(**kwargs):
            raise B.BackupError("内部原文：CP_TAKEAWAY_BACKUP_AT=25:99", code=code)
        monkeypatch.setattr(B, "start_async", boom)
        resp = client.post("/api/takeaway/backup/run", json={})
        assert resp.status_code == status
        body = resp.get_json()
        assert body["code"] == code
        assert "内部原文" not in body["error"], "文案不许回异常原文（_TEXT 常量表）"


def test_手动备份意外异常_500_不回原文(client, monkeypatch):
    B = _backup_module()

    def boom(**kwargs):
        raise RuntimeError("secret path C:/Windows")

    monkeypatch.setattr(B, "start_async", boom)
    resp = client.post("/api/takeaway/backup/run", json={})
    assert resp.status_code == 500
    body = resp.get_json()
    assert body["code"] == "E_BACKUP_START_FAILED"
    assert "secret path" not in body["error"]

def test_新增处理_只透传_names_并返回明细(client, monkeypatch):
    seen = {}

    def fake_apply(root, names=None, **kwargs):
        seen["root"] = root
        seen["names"] = names
        return {"applied": ["tmp_x"], "data_never": ["tmp_x"], "baseline": [],
                "needs_owner": [], "changed": ["agent/subagent/takeaway_catalog.py"],
                "commit_required": True, "verify": {"ok": True, "new_count": 0}}

    monkeypatch.setattr(routes_takeaway._cat, "apply_new_top_level", fake_apply)
    resp = client.post("/api/takeaway/new/apply", json={"names": ["tmp_x"]})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True and body["data_never"] == ["tmp_x"]
    assert body["commit_required"] is True
    assert seen["names"] == ["tmp_x"]


def test_新增处理_规则判不了回_409_稳定码(client, monkeypatch):
    def fake_apply(root, names=None, **kwargs):
        raise routes_takeaway._cat.SelectionError("needs owner", code="E_TAKEAWAY_NEEDS_OWNER")

    monkeypatch.setattr(routes_takeaway._cat, "apply_new_top_level", fake_apply)
    resp = client.post("/api/takeaway/new/apply", json={"names": ["biz"]})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "E_TAKEAWAY_NEEDS_OWNER"
    assert "needs owner" not in resp.get_json().get("error", ""), "不许回异常原文"


def test_新增处理_构建中拒绝且不执行(client, monkeypatch):
    called = []
    monkeypatch.setattr(routes_takeaway, "read_status",
                        lambda prof: {"status": "running"})
    monkeypatch.setattr(routes_takeaway._cat, "apply_new_top_level",
                        lambda *a, **k: called.append(1))
    resp = client.post("/api/takeaway/new/apply", json={"names": ["tmp_x"]})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "E_TAKEAWAY_RUNNING"
    assert not called

def test_一键到底_起任务返回_202_并透传_profiles(client, monkeypatch):
    seen = {}

    def fake_start(root, profiles=None, skip_offline=False):
        seen["profiles"] = profiles
        seen["skip"] = skip_offline
        return {"status": "running", "stage": "starting", "pid": 4321,
                "profiles": profiles or ["full", "clone"]}

    monkeypatch.setattr(routes_takeaway, "start_autopilot", fake_start)
    resp = client.post("/api/takeaway/new/autopilot",
                       json={"profiles": ["full"], "skip_offline": True})
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["ok"] is True and body["pid"] == 4321
    assert seen == {"profiles": ["full"], "skip": True}


def test_一键到底_规则判不了回_409(client, monkeypatch):
    def boom(*a, **k):
        raise routes_takeaway._cat.SelectionError("needs owner", code="E_TAKEAWAY_NEEDS_OWNER")

    monkeypatch.setattr(routes_takeaway, "start_autopilot", boom)
    resp = client.post("/api/takeaway/new/autopilot", json={})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "E_TAKEAWAY_NEEDS_OWNER"
    assert "needs owner" not in resp.get_json().get("error", "")


def test_一键到底_状态读面(client, monkeypatch):
    monkeypatch.setattr(routes_takeaway, "read_autopilot", lambda root: {
        "status": "running", "stage": "build_full", "pid": 1, "detail": "重建 full 包",
        "log_tail": "[autopilot] build_full：重建 full 包",
    })
    resp = client.get("/api/takeaway/new/autopilot/status")
    assert resp.status_code == 200
    assert resp.get_json()["stage"] == "build_full"


def test_人工处置_透传_name_decision(client, monkeypatch):
    seen = {}

    def fake(root, name, decision):
        seen.update({"name": name, "decision": decision})
        return {"baseline": ["code_x"], "data_never": []}

    monkeypatch.setattr(routes_takeaway._cat, "decide_new_top_level", fake)
    resp = client.post("/api/takeaway/new/decide",
                       json={"name": "code_x", "decision": "baseline"})
    assert resp.status_code == 200
    assert seen == {"name": "code_x", "decision": "baseline"}


def test_人工处置_非法决策_400(client):
    resp = client.post("/api/takeaway/new/decide",
                       json={"name": "code_x", "decision": "whatever"})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "E_TAKEAWAY_BAD_ITEM"


def test_一键到底_done_时重载_DATA_NEVER(client, monkeypatch):
    called = []
    monkeypatch.setattr(routes_takeaway, "read_autopilot", lambda root: {
        "status": "done", "stage": "done", "data_never": ["tmp_x"],
    })
    monkeypatch.setattr(routes_takeaway._cat, "reload_data_never",
                        lambda: called.append(1) or ())
    resp = client.get("/api/takeaway/new/autopilot/status")
    assert resp.status_code == 200
    assert called == [1]

