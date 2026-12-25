# -*- coding: utf-8 -*-
"""P2-4 P0c：子代理命名树深度 / 每树并发上限（默认 1 层 / 8 个；超限直接拒绝、不排队）"""
from __future__ import annotations

import pytest

from agent.subagent import runs


def _reg(tmp_path, monkeypatch, *, persist=False):
    monkeypatch.setenv(runs.PERSIST_ENV, "1" if persist else "0")
    monkeypatch.delenv(runs.ENABLED_ENV, raising=False)
    monkeypatch.delenv(runs.MAX_DEPTH_ENV, raising=False)
    monkeypatch.delenv(runs.MAX_ACTIVE_PER_TREE_ENV, raising=False)
    return runs.RunRegistry(root=str(tmp_path / "runs"),
                            snapshot_path=str(tmp_path / "runs.json"))


def test_default_depth_1_allows_top_level_but_rejects_nested(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    assert runs.max_depth() == 1
    top = reg.register(subagent="alpha", delegation_id="d-1", name="researcher")
    assert top.path == "lead/researcher" and top.depth == 1
    assert top.to_dict()["depth"] == 1
    with pytest.raises(runs.SubagentTreeLimitError) as ei:
        reg.register(subagent="child", delegation_id="d-2", name="checker",
                     parent_run_id=top.run_id)
    e = ei.value
    assert e.code == "subagent_tree_limit" and e.kind == "depth"
    assert e.current == 2 and e.limit == 1
    assert "深度超限" in str(e)
    # 超限不登记（不会留下半个 run）
    assert [r["path"] for r in reg.list_runs(status="all")] == ["lead/researcher"]


def test_env_can_relax_depth_to_2_and_still_blocks_3(tmp_path, monkeypatch):
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "2")
    reg = _reg(tmp_path, monkeypatch)
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "2")  # _reg 会清空该 env，重新设置
    a = reg.register(subagent="a", delegation_id="d-1", name="a")
    b = reg.register(subagent="b", delegation_id="d-2", name="b", parent_run_id=a.run_id)
    assert b.path == "lead/a/b" and b.depth == 2
    with pytest.raises(runs.SubagentTreeLimitError) as ei:
        reg.register(subagent="c", delegation_id="d-3", name="c", parent_run_id=b.run_id)
    assert ei.value.kind == "depth" and ei.value.current == 3 and ei.value.limit == 2


def test_default_max_active_8_and_env_override(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    assert runs.max_active_per_tree() == 8
    handles = [reg.register(subagent="w", delegation_id=f"d-{i}", name=f"w{i}") for i in range(8)]
    with pytest.raises(runs.SubagentTreeLimitError) as ei:
        reg.register(subagent="w", delegation_id="d-x", name="w8")
    assert ei.value.kind == "concurrency" and ei.value.current == 8 and ei.value.limit == 8
    # 结束一个 → 立刻可以再登记（计数只算 running）
    reg.finish(handles[0], "done")
    ok = reg.register(subagent="w", delegation_id="d-x", name="w8")
    assert ok.status == "running"


def test_concurrency_limit_configurable_and_only_counts_running_live(tmp_path, monkeypatch):
    monkeypatch.setenv(runs.MAX_ACTIVE_PER_TREE_ENV, "2")
    reg = _reg(tmp_path, monkeypatch)
    monkeypatch.setenv(runs.MAX_ACTIVE_PER_TREE_ENV, "2")
    a = reg.register(subagent="w", delegation_id="d-1", name="w1")
    b = reg.register(subagent="w", delegation_id="d-2", name="w2")
    reg.finish(a, "interrupted")
    # running 只剩 b → 还能再登记一个
    c = reg.register(subagent="w", delegation_id="d-3", name="w3")
    assert c.path == "lead/w3"
    with pytest.raises(runs.SubagentTreeLimitError):
        reg.register(subagent="w", delegation_id="d-4", name="w4")
    # 已结束的 b 也不计
    reg.finish(b, "done")
    reg.register(subagent="w", delegation_id="d-4", name="w4")


def test_env_parse_falls_back_and_clamps(monkeypatch):
    monkeypatch.delenv(runs.MAX_DEPTH_ENV, raising=False)
    assert runs.max_depth() == runs.DEFAULT_MAX_DEPTH
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "not-a-number")
    assert runs.max_depth() == runs.DEFAULT_MAX_DEPTH
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "99")
    assert runs.max_depth() == runs.MAX_DEPTH_LIMIT
    monkeypatch.setenv(runs.MAX_DEPTH_ENV, "0")
    assert runs.max_depth() == 1
    monkeypatch.setenv(runs.MAX_ACTIVE_PER_TREE_ENV, "-5")
    assert runs.max_active_per_tree() == 1
    monkeypatch.setenv(runs.MAX_ACTIVE_PER_TREE_ENV, "9999")
    assert runs.max_active_per_tree() == runs.MAX_ACTIVE_LIMIT


def test_precheck_uses_bound_parent_and_does_not_register(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    parent = reg.register(subagent="a", delegation_id="d-1", name="researcher")
    # 顶层预检通过（深度 1）且不产生登记
    reg.precheck("another")
    assert reg.by_path("lead/another") is None
    reg.bind_thread(parent)
    try:
        with pytest.raises(runs.SubagentTreeLimitError) as ei:
            reg.precheck("checker")
        assert ei.value.kind == "depth" and ei.value.current == 2 and ei.value.limit == 1
    finally:
        reg.bind_thread(None)


def test_persisted_interrupted_history_is_not_counted_as_active(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch, persist=True)
    a = reg.register(subagent="w", delegation_id="d-1", name="w1")
    # 进程重启：a 变只读历史 interrupted，不占并发名额
    reg2 = _reg(tmp_path, monkeypatch, persist=True)
    assert reg2.get(a.run_id).status == "interrupted"
    b = reg2.register(subagent="w", delegation_id="d-2", name="w2")
    assert b.status == "running"
