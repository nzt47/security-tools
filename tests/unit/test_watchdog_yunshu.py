# -*- coding: utf-8 -*-
"""scripts/watchdog_yunshu.py 的 HEAD 留痕辅助（部署漂移可见）。"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_read_repo_head_matches_git():
    from scripts.watchdog_yunshu import read_repo_head

    head = read_repo_head(str(REPO_ROOT))
    assert head is None or re.fullmatch(r"[0-9a-fA-F]{7,64}", head), head
    if head is not None:
        real = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        if real:
            assert head == real


def test_read_repo_head_bad_path_is_none():
    from scripts.watchdog_yunshu import read_repo_head

    assert read_repo_head(str(REPO_ROOT / "definitely-not-a-repo")) is None


def _state(tmp_path, *, pid=4242, age=5.0, by="service_run"):
    p = tmp_path / "backend_spawn_state.json"
    p.write_text(json.dumps({"pid": pid, "ts": time.time() - age, "by": by}), encoding="utf-8")
    return str(p)


def _unhealthy(monkeypatch, wd):
    monkeypatch.setattr(wd, "probe_health", lambda *a, **k: (False, "connection refused", None))
    monkeypatch.setattr(wd, "_listening_pids", lambda port=wd.DEFAULT_PORT: [])


def test_recent_spawn_defers_restart(tmp_path, monkeypatch):
    """【2026-12-22】启动窗口保护：另一个拉起方刚拉起的后端（进程在、未就绪）不能当僵实例杀掉。"""
    from scripts import watchdog_yunshu as wd

    monkeypatch.setattr(wd, "DEFAULT_SPAWN_STATE_PATH", _state(tmp_path))
    monkeypatch.setattr(wd, "_pid_alive", lambda pid: True)
    _unhealthy(monkeypatch, wd)
    spawned, killed = [], []
    monkeypatch.setattr(wd, "spawn_backend", lambda **kw: spawned.append(kw) or 9999)
    monkeypatch.setattr(wd, "kill_stale", lambda pid, **kw: killed.append(pid) or True)
    rec = wd.check_once(log_path=str(tmp_path / "wd.jsonl"), consecutive_failures=1,
                        fail_threshold=1, dry_run=True)
    assert rec["action"] == "defer_booting"
    assert rec["reason"] == "recent_spawn_waiting_ready"
    assert rec["recent_spawn"]["pid"] == 4242
    assert spawned == [] and killed == [], "宽限期内不得再拉起也不得杀"


def test_stale_or_dead_marker_still_restarts(tmp_path, monkeypatch):
    from scripts import watchdog_yunshu as wd

    _unhealthy(monkeypatch, wd)
    spawned = []
    monkeypatch.setattr(wd, "spawn_backend", lambda **kw: spawned.append(kw) or 9999)
    monkeypatch.setattr(wd, "kill_stale", lambda pid, **kw: True)
    # 标记过期（超过宽限）⇒ 照旧重启
    monkeypatch.setattr(wd, "DEFAULT_SPAWN_STATE_PATH",
                        _state(tmp_path, age=wd.SPAWN_GRACE_SEC + 10))
    monkeypatch.setattr(wd, "_pid_alive", lambda pid: True)
    rec = wd.check_once(log_path=str(tmp_path / "wd.jsonl"), consecutive_failures=1,
                        fail_threshold=1, dry_run=True)
    assert rec["action"] == "restart" and spawned
    # 标记在宽限期内但进程已死 ⇒ 不 defer，照旧重启
    spawned.clear()
    monkeypatch.setattr(wd, "DEFAULT_SPAWN_STATE_PATH", _state(tmp_path, pid=7777, age=5))
    monkeypatch.setattr(wd, "_pid_alive", lambda pid: False)
    rec2 = wd.check_once(log_path=str(tmp_path / "wd.jsonl"), consecutive_failures=1,
                         fail_threshold=1, dry_run=True)
    assert rec2["action"] == "restart" and spawned


def test_spawn_backend_writes_shared_marker(tmp_path, monkeypatch):
    from scripts import watchdog_yunshu as wd

    marker = tmp_path / "logs" / "backend_spawn_state.json"
    monkeypatch.setattr(wd, "DEFAULT_SPAWN_STATE_PATH", str(marker))
    monkeypatch.setattr(wd, "REPO_ROOT", str(tmp_path))

    class _P:
        pid = 5555

    monkeypatch.setattr(wd.subprocess, "Popen", lambda *a, **k: _P())
    assert wd.spawn_backend() == 5555
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["pid"] == 5555 and data["by"] == "watchdog"
