"""检查点回退（2027-01-01 P1）：checkpoint.restore + POST /api/changes/restore。"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent.context import checkpoint


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for key in (checkpoint.CHECKPOINT_ENABLED_ENV, checkpoint.MAX_FILES_ENV,
                checkpoint.MAX_FILE_BYTES_ENV, checkpoint.DEBOUNCE_ENV):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(checkpoint, "checkpoint_dir", lambda: tmp_path / "checkpoints")
    checkpoint.reset_state()
    yield
    checkpoint.reset_state()


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "ci@example.com")
    _git(root, "config", "user.name", "ci")
    (root / "a.txt").write_text("a1\na2\n", encoding="utf-8")
    (root / "keep.txt").write_text("keep\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    monkeypatch.setattr(checkpoint, "workspace_root", lambda: root)
    return root


def _snap(repo, session_id="s-1"):
    (repo / "a.txt").write_text("snap-a\n", encoding="utf-8")
    (repo / "c.txt").write_text("new file\n", encoding="utf-8")
    return checkpoint.snapshot(root=repo, trigger_tool="pytest", session_id=session_id)


def test_restore_只还原捕获文件_不删之后新建的(repo, tmp_path):
    m = _snap(repo)
    (repo / "a.txt").write_text("later-a\n", encoding="utf-8")
    (repo / "d.txt").write_text("created later\n", encoding="utf-8")
    res = checkpoint.restore(m["id"], session_id="s-1", dry_run=False)
    assert res["ok"] is True
    assert "a.txt" in res["rewritten"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "snap-a\n"
    assert (repo / "c.txt").read_text(encoding="utf-8") == "new file\n"
    # 检查点之后新建的文件不会被删除（检查点不保存基线，无法安全推断）
    assert (repo / "d.txt").read_text(encoding="utf-8") == "created later\n"
    # 覆盖前备份当前内容
    backups = list((tmp_path / "checkpoints" / m["id"] / "pre_restore").rglob("a.txt"))
    assert backups and backups[0].read_text(encoding="utf-8") == "later-a\n"


def test_restore_dry_run_默认只报告不写(repo):
    m = _snap(repo)
    (repo / "a.txt").write_text("later-a\n", encoding="utf-8")
    res = checkpoint.restore(m["id"], session_id="s-1")
    assert res["ok"] is True and res["dry_run"] is True
    assert res["rewritten"] == ["a.txt"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "later-a\n"


def test_restore_会话不匹配拒绝_confirm_workspace_可放行(repo):
    m = _snap(repo, session_id="other")
    res = checkpoint.restore(m["id"], session_id="s-1", dry_run=False)
    assert res["ok"] is False and res["code"] == "not_in_session"
    (repo / "a.txt").write_text("later-a\n", encoding="utf-8")
    res2 = checkpoint.restore(m["id"], session_id="s-1", dry_run=False, confirm_workspace=True)
    assert res2["ok"] is True and res2["rewritten"] == ["a.txt"]


def test_restore_无会话归属的老快照需显式确认(repo):
    m = _snap(repo, session_id="")
    res = checkpoint.restore(m["id"], session_id="s-1")
    assert res["ok"] is False and res["code"] == "workspace_scope_confirm_required"
    ok = checkpoint.restore(m["id"], session_id="s-1", dry_run=True, confirm_workspace=True)
    assert ok["ok"] is True


def test_restore_跳过二进制与未捕获(repo, monkeypatch):
    (repo / "bin.dat").write_bytes(b"\x00\x01\x02")
    (repo / "big.txt").write_text("x" * 5000, encoding="utf-8")
    monkeypatch.setenv(checkpoint.MAX_FILE_BYTES_ENV, "4096")
    (repo / "a.txt").write_text("snap-a\n", encoding="utf-8")
    m = checkpoint.snapshot(root=repo, trigger_tool="pytest", session_id="s-1")
    res = checkpoint.restore(m["id"], session_id="s-1", dry_run=False)
    reasons = {x["path"]: x["reason"] for x in res["skipped"]}
    assert reasons.get("bin.dat") == "binary"
    assert reasons.get("big.txt") == "not_captured"
    assert res["rewritten"] == [] or "a.txt" not in res["rewritten"]


def test_restore_捕获内容哈希不符跳过且不覆盖(repo, tmp_path):
    m = _snap(repo)
    (repo / "a.txt").write_text("later-a\n", encoding="utf-8")
    cap = tmp_path / "checkpoints" / m["id"] / "files" / "a.txt"
    cap.write_text("tampered\n", encoding="utf-8")
    res = checkpoint.restore(m["id"], session_id="s-1", dry_run=False)
    assert {"path": "a.txt", "reason": "capture_hash_mismatch"} in res["skipped"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "later-a\n"


def test_restore_拒绝越界路径(repo, tmp_path):
    m = _snap(repo)
    man = tmp_path / "checkpoints" / m["id"] / "manifest.json"
    doc = json.loads(man.read_text(encoding="utf-8"))
    doc["changed"].append({"path": "../evil.txt", "status": "?", "captured": True,
                           "binary": False, "sha256_16": ""})
    man.write_text(json.dumps(doc), encoding="utf-8")
    res = checkpoint.restore(m["id"], session_id="s-1", dry_run=False)
    assert any(x["reason"] == "unsafe_path" for x in res["skipped"])
    assert not (tmp_path / "evil.txt").exists()


def test_restore_工作区不一致拒绝(repo, tmp_path, monkeypatch):
    m = _snap(repo)
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(checkpoint, "workspace_root", lambda: other)
    res = checkpoint.restore(m["id"], session_id="s-1", dry_run=False)
    assert res["ok"] is False and res["code"] == "workspace_mismatch"


@pytest.fixture()
def client(monkeypatch):
    from flask import Flask
    import agent.server_auth as server_auth
    from agent.server_routes.routes_changes import register_routes

    monkeypatch.setattr(server_auth, "authorize_request", lambda: (True, "tester", "test"))
    app = Flask("changes_restore_routes")
    app.config.update(TESTING=True)
    register_routes(app)
    return app.test_client()


def test_route_restore_必填与未知_404(client):
    assert client.post("/api/changes/restore", json={}).status_code == 400
    r = client.post("/api/changes/restore", json={"session_id": "s-1", "checkpoint": "20260101T000000Z-deadbeef"})
    assert r.status_code == 404 and r.get_json()["code"] == "unknown_checkpoint"


def test_route_restore_成功与越权(client, repo):
    m = _snap(repo)
    (repo / "a.txt").write_text("later-a\n", encoding="utf-8")
    r = client.post("/api/changes/restore", json={"session_id": "s-1", "checkpoint": m["id"], "dry_run": False})
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] is True and data["rewritten"] == ["a.txt"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "snap-a\n"


def test_route_restore_他人检查点_403(client, repo):
    m = _snap(repo, session_id="other")
    r = client.post("/api/changes/restore", json={"session_id": "s-1", "checkpoint": m["id"], "dry_run": False})
    assert r.status_code == 403 and r.get_json()["code"] == "not_in_session"
