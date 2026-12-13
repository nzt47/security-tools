# -*- coding: utf-8 -*-
"""报警采集 × 计划内停机（2026-12-13，Owner 点头）。

【钉住的口径】
1. 窗口内「数据没更新」类读数标「计划内停机」而不是异常（标题带前缀、critical 降 warning）；
2. **只标陈旧类**：真故障（健康分掉到 0.3）在窗口内照样 critical —— 计划内停机不是"别报警"；
3. 窗口外（无标记/已过期）一个字都不改；
4. 不吞候选：标了也仍然是一条告警（吞掉会让人以为"什么都没有"）。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agent.alarms import collector
from agent.alarms.collector import annotate_planned_downtime, collect_once
from agent.alarms.store import AlarmStore

def _marker(hours: float = 6.0) -> dict:
    """窗口标记**在调用期**取时钟。

    【为什么不能写成模块级常量（2026-12-13 CI shard6 实红）】
    `MARKER = {... datetime.now() ...}` 是导入期取值，被
    `test_date_shift_blindspots_guard::test_no_import_time_clock_constants` 判为
    「import_time_clock」盲区：跨零点时这个常量会与产品侧运行期取的时钟分叉。
    """
    return {"until": (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds"),
            "reason": "夜间主动关机"}

UNITS = {"units": [
    {"id": "coverage_gaps", "name": "覆盖缺口自检", "status": "error",
     "summary": "自检已停摆：最近一次在 610 分钟前（阈值 3 个周期）", "issues": []},
    {"id": "ok_unit", "name": "正常单位", "status": "ok", "summary": "", "issues": []},
]}
HEALTH = {"probe_details": {"L1": {"score": 0.30, "detail": "CPU 打满"}}}


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    """默认源一律置空：本文件只测「标注」这一层，不许读真实运行期文件。"""
    from agent.alarms import sources as platform_sources
    from agent.alarms import notify as alarm_notify

    monkeypatch.setattr(platform_sources, "read_rows", lambda cfg=None: ([], []))
    for name in ("read_ci_status", "read_scheduler_failures", "read_rule_states",
                 "read_channel_health", "read_dependency_probe", "read_units"):
        monkeypatch.setattr(collector, name, lambda: None)
    monkeypatch.setattr(collector, "read_audit_verification", lambda: {"ok": True})
    monkeypatch.setattr(collector, "read_health_point", lambda: None)
    monkeypatch.setattr(alarm_notify, "dispatch_pending", lambda **kw: {"status": "disabled"})


@pytest.fixture
def store(tmp_path: Path) -> AlarmStore:
    return AlarmStore(tmp_path / "state.json", tmp_path / "events.jsonl")


def _only(store: AlarmStore, prefix: str) -> dict:
    """store.list() 返回的是 dict 行（不是 Alarm 对象）。"""
    rows = [a for a in store.list(limit=100) if str(a.get("key") or "").startswith(prefix)]
    assert len(rows) == 1, rows
    return rows[0]


def test_窗口内陈旧读数标计划内停机(monkeypatch, store):
    monkeypatch.setattr(collector.downtime, "active_window", lambda now=None: _marker())
    out = collect_once(store, sources={"units": lambda: UNITS})
    alarm = _only(store, "unit.coverage_gaps")
    assert alarm["title"].startswith("【计划内停机】")
    assert alarm["severity"] == "warning"          # 原本 error ⇒ critical，被降级
    assert "计划内停机" in alarm["detail"] and "夜间主动关机" in alarm["detail"]
    assert out["planned_downtime"] == ["unit.coverage_gaps"]


def test_窗口外一个字都不改(monkeypatch, store):
    monkeypatch.setattr(collector.downtime, "active_window", lambda now=None: None)
    out = collect_once(store, sources={"units": lambda: UNITS})
    alarm = _only(store, "unit.coverage_gaps")
    assert not alarm["title"].startswith("【计划内停机】")
    assert alarm["severity"] == "critical"
    assert out["planned_downtime"] == []


def test_真故障在窗口内照样critical(monkeypatch, store):
    """计划内停机只解释"数据没更新"，不解释"CPU 打满"。"""
    monkeypatch.setattr(collector.downtime, "active_window", lambda now=None: _marker())
    collect_once(store, sources={"health": lambda: HEALTH})
    alarm = _only(store, "health.L1")
    assert alarm["severity"] == "critical"
    assert not alarm["title"].startswith("【计划内停机】")


def test_标注不吞候选(monkeypatch, store):
    """标了也还是告警：静默吞掉等于把"计划内停机"变成"看起来一切正常"。"""
    monkeypatch.setattr(collector.downtime, "active_window", lambda now=None: _marker())
    collect_once(store, sources={"units": lambda: UNITS})
    assert _only(store, "unit.coverage_gaps")["state"] == "firing"


def test_annotate_只认结构化stale标记():
    cands = {
        "unit.b": {"key": "unit.b", "title": "B 异常（error）", "detail": "自检已停摆：10 分钟前",
                   "severity": "critical", "stale": True},
        "unit.a": {"key": "unit.a", "title": "A 异常（warn）", "detail": "CI 状态已过期",
                   "severity": "warning", "stale": True},
        "health.x": {"key": "health.x", "title": "内存降级（70 分）", "detail": "", "severity": "warning"},
    }
    tagged = annotate_planned_downtime(cands, _marker())
    assert tagged == ["unit.a", "unit.b"]
    assert cands["health.x"]["title"] == "内存降级（70 分）"      # 没打 stale 就不动
    assert cands["unit.a"]["severity"] == "warning"


def test_正文里出现关键字也不算陈旧(monkeypatch, store):
    """回归：2026-12-13 真机把 ci.总构建校验 标成了计划内停机 ——
    那条告警的 detail 里带着 commit 标题，而标题正文恰好有「数据没更新」四个字。
    判据必须是结构化标记，不是字面匹配。
    """
    monkeypatch.setattr(collector.downtime, "active_window", lambda now=None: _marker())
    payload = {"runs": [
        {"workflow": "总构建校验", "conclusion": "failure", "created_at": "2026-12-13T04:00:00Z",
         "branch": "master", "title": "feat: 「数据没更新」标成计划内停机", "url": "https://x/y"},
    ]}
    collect_once(store, sources={"ci": lambda: payload})
    alarm = _only(store, "ci.")
    assert not alarm["title"].startswith("【计划内停机】")
    assert "没更新" in alarm["detail"]          # 正文确实带这四个字，但不算陈旧


def test_unit_candidates_给停摆单位打stale():
    from agent.alarms.collector import unit_candidates
    rows = unit_candidates({"units": [
        {"id": "stall", "name": "覆盖缺口自检", "status": "warn",
         "summary": "自检已停摆：最近一次在 610 分钟前", "issues": []},
        {"id": "broken", "name": "检索", "status": "error",
         "summary": "向量库连接失败", "issues": ["连接被拒绝"]},
    ]})
    by_id = {r["key"]: r for r in rows}
    assert by_id["unit.stall"].get("stale") is True
    assert "stale" not in by_id["unit.broken"]      # 真坏了：不打陈旧标记


def test_没有标记就不标注():
    cands = {"unit.a": {"key": "unit.a", "title": "A 异常（error）", "detail": "自检已停摆",
                        "severity": "critical", "stale": True}}
    assert annotate_planned_downtime(cands, None) == []
    assert cands["unit.a"]["title"] == "A 异常（error）"
