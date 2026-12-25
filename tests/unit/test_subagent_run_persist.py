# -*- coding: utf-8 -*-
"""P2-4 P0a：子代理运行记录落盘 + 启动读回只读历史（默认关闭；running→interrupted，不自动恢复）"""
from __future__ import annotations

import os

import pytest

from agent.subagent import runs
from agent.tools import subagent_control as sc


def _reg(tmp_path, monkeypatch, enabled=True):
    monkeypatch.setenv(runs.PERSIST_ENV, "1" if enabled else "0")
    monkeypatch.delenv(runs.ENABLED_ENV, raising=False)
    return runs.RunRegistry(root=str(tmp_path / "runs"),
                            snapshot_path=str(tmp_path / "runs.json"))


def test_meta_written_and_running_becomes_interrupted_after_restart(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1")
    meta = reg._meta_path(h.run_id)
    assert os.path.isfile(meta)
    h.rounds = 3
    h.last_output = "部分结果"
    # 模拟进程崩溃：running 的 meta 没走 finish；新进程读回
    reg2 = _reg(tmp_path, monkeypatch)
    rows = reg2.list_runs(status="all")
    row = next(r for r in rows if r["run_id"] == h.run_id)
    assert row["status"] == "interrupted" and row["persisted"] is True
    assert "不自动恢复" in row["reason"]
    assert reg2.get(h.run_id).persisted is True
    assert reg2.list_runs(status="running") == []


def test_finished_status_persists_and_reloads(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="beta", delegation_id="d-2")
    h.set_output("最终摘要")
    reg.finish(h, "done", "ok")
    reg2 = _reg(tmp_path, monkeypatch)
    row = next(r for r in reg2.list_runs(status="all") if r["run_id"] == h.run_id)
    assert row["status"] == "done" and row["last_output"] == "最终摘要"
    assert row["persisted"] is True


def test_persist_default_off_keeps_old_behavior(tmp_path, monkeypatch):
    monkeypatch.delenv(runs.PERSIST_ENV, raising=False)
    reg = runs.RunRegistry(root=str(tmp_path / "runs"), snapshot_path=str(tmp_path / "runs.json"))
    h = reg.register(subagent="alpha", delegation_id="d-1")
    assert not os.path.exists(reg._meta_path(h.run_id))
    reg2 = runs.RunRegistry(root=str(tmp_path / "runs"), snapshot_path=str(tmp_path / "runs.json"))
    assert reg2.list_runs(status="all") == []


def test_persisted_history_is_read_only_for_control(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1")
    reg2 = _reg(tmp_path, monkeypatch)
    monkeypatch.setattr(runs, "run_registry", reg2)
    send = sc.run_send(h.run_id, "x")
    interrupt = sc.run_interrupt(h.run_id, "y")
    assert send["ok"] is False and send["code"] == "run_not_live"
    assert interrupt["ok"] is False and interrupt["code"] == "run_not_live"
    wait = sc.run_wait(h.run_id, 0)
    assert wait["ok"] is True and wait["status"] == "interrupted" and wait["finished"] is True
    listed = sc.run_list(status="all")
    assert listed["count"] == 1 and listed["runs"][0]["persisted"] is True


def test_corrupt_meta_is_skipped(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1")
    with open(reg._meta_path(h.run_id), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    reg2 = _reg(tmp_path, monkeypatch)
    assert reg2.list_runs(status="all") == []


def test_prune_keeps_persisted_history_longer(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1")
    reg.finish(h, "done")
    # 本进程 live 记录仍按 900s 清内存；meta 不删 → 重启后历史仍可读
    h.started_at = h.started_at - (runs.FINISHED_TTL_SECONDS + 100)
    assert reg.prune() == 1
    assert reg.get(h.run_id) is None
    assert os.path.exists(reg._meta_path(h.run_id))
    reg2 = _reg(tmp_path, monkeypatch)
    row = next(r for r in reg2.list_runs(status="all") if r["run_id"] == h.run_id)
    assert row["status"] == "done" and row["persisted"] is True
    # 读回的历史超过 7 天 → prune 删内存 + meta
    target = reg2.get(h.run_id)
    # 过期是「now - started_at > TTL」：只减到正好 TTL 会卡在边界（浮点舍入下可能不成立），
    # 多减 100 秒才代表「已过期」——与上面 live 记录的造法口径一致。
    target.started_at = target.started_at - (runs.PERSIST_TTL_SECONDS + 100)
    assert reg2.prune() == 1
    assert reg2.get(h.run_id) is None
    assert not os.path.exists(reg2._meta_path(h.run_id))


def test_naming_tree_paths_and_reload(tmp_path, monkeypatch):
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "2")  # P0c：默认深度 1；本用例验证命名树需要 2 层
    reg = _reg(tmp_path, monkeypatch)
    a = reg.register(subagent="alpha", delegation_id="d-1", name="researcher")
    assert a.name == "researcher" and a.path == "lead/researcher"
    b = reg.register(subagent="alpha", delegation_id="d-2", name="researcher")
    assert b.path == "lead/researcher-2", b.path
    c = reg.register(subagent="child", delegation_id="d-3", name="checker",
                     parent_run_id=a.run_id)
    assert c.path == "lead/researcher/checker" and c.parent_run_id == a.run_id
    reg2 = _reg(tmp_path, monkeypatch)
    row = next(r for r in reg2.list_runs(status="all") if r["run_id"] == a.run_id)
    assert row["name"] == "researcher" and row["path"] == "lead/researcher"
    assert reg2.by_path("lead/researcher/checker").run_id == c.run_id


def test_current_thread_parent_gives_child_path(tmp_path, monkeypatch):
    monkeypatch.setenv(runs.PERSIST_ENV, "0")
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "2")  # P0c：默认深度 1；子代理再委派需显式放宽
    reg = runs.RunRegistry(root=str(tmp_path / "runs"), snapshot_path=str(tmp_path / "runs.json"))
    parent = reg.register(subagent="alpha", delegation_id="d-1", name="researcher")
    reg.bind_thread(parent)
    try:
        child = reg.register(subagent="child", delegation_id="d-2", name="checker")
    finally:
        reg.bind_thread(None)
    assert child.path == "lead/researcher/checker" and child.parent_run_id == parent.run_id


def test_control_resolves_run_by_path(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1", name="researcher")
    monkeypatch.setattr(runs, "run_registry", reg)
    out = sc.run_send("lead/researcher", "继续")
    assert out["ok"] is True and out["run_id"] == h.run_id


def test_prune_ttl_days_is_configurable(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    h = reg.register(subagent="alpha", delegation_id="d-1")
    reg.finish(h, "done")
    reg2 = _reg(tmp_path, monkeypatch)
    monkeypatch.setenv(runs.PERSIST_TTL_DAYS_ENV, "1")
    target = reg2.get(h.run_id)
    target.started_at = target.started_at - 2 * 24 * 3600
    assert reg2.prune() == 1
    assert reg2.get(h.run_id) is None
    assert not os.path.exists(reg2._meta_path(h.run_id))


def test_prune_caps_persisted_history_per_tree(tmp_path, monkeypatch):
    monkeypatch.setenv(runs.PERSIST_MAX_PER_TREE_ENV, "2")
    reg = _reg(tmp_path, monkeypatch)
    handles = []
    for i in range(4):
        h = reg.register(subagent="alpha", delegation_id="d-%d" % i, name="worker-%d" % i)
        h.started_at = h.started_at - (i + 1) * 10  # finish 落盘的 meta 带这个时间
        reg.finish(h, "done")
        handles.append(h)
    # 条数上限只作用于「持久化历史」（启动读回）：重启后 prune 才淘汰超出部分
    reg2 = _reg(tmp_path, monkeypatch)
    assert reg2.prune() == 2
    kept = {r["run_id"] for r in reg2.list_runs(status="all")}
    assert kept == {handles[0].run_id, handles[1].run_id}
    for h in handles[2:]:
        assert not os.path.exists(reg2._meta_path(h.run_id))


def test_persist_limit_env_parsing_clamps_and_falls_back(monkeypatch):
    monkeypatch.delenv(runs.PERSIST_TTL_DAYS_ENV, raising=False)
    monkeypatch.delenv(runs.PERSIST_MAX_PER_TREE_ENV, raising=False)
    assert runs.persist_ttl_seconds() == runs.PERSIST_TTL_SECONDS
    assert runs.persist_max_per_tree() == runs.DEFAULT_PERSIST_MAX_PER_TREE
    monkeypatch.setenv(runs.PERSIST_TTL_DAYS_ENV, "abc")
    monkeypatch.setenv(runs.PERSIST_MAX_PER_TREE_ENV, "abc")
    assert runs.persist_ttl_seconds() == runs.PERSIST_TTL_SECONDS
    assert runs.persist_max_per_tree() == runs.DEFAULT_PERSIST_MAX_PER_TREE
    monkeypatch.setenv(runs.PERSIST_TTL_DAYS_ENV, "0")
    monkeypatch.setenv(runs.PERSIST_MAX_PER_TREE_ENV, "99999")
    assert runs.persist_ttl_seconds() == 24 * 3600
    assert runs.persist_max_per_tree() == runs.PERSIST_MAX_PER_TREE_LIMIT
