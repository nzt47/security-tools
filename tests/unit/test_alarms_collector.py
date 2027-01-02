# -*- coding: utf-8 -*-
"""报警器采集（agent/alarms/collector.py）行为测试。

【钉住的口径】
1. **无数据不报警**：探针 score=None（没测到）不产生告警 —— 与 L5 一致；
2. **只有确实降级才报警**：分数 < 0.8 才报，< 0.5 升级为 critical；
3. **单位看板只报 warn/error**：never（无数据）/ off（已关闭）不报，避免把"设计如此"变噪音；
4. **数据源不可用 ≠ 已恢复**：该源读不到时，旧告警保持 firing（keep），不被误判恢复；
5. **恢复自动收口**：条件消失 → resolved。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.alarms import collector
from agent.alarms.collector import (
    AUDIT_TAIL_WINDOW,
    HEALTH_CRITICAL_SCORE,
    HEALTH_DEGRADE_SCORE,
    collect_once,
    health_candidates,
    unit_candidates,
    audit_candidate,
)
from agent.alarms.store import STATE_FIRING, STATE_RESOLVED, AlarmStore


@pytest.fixture(autouse=True)
def _isolate_platform_sources(monkeypatch):
    """平台来源读的是**真实运行期文件**（反馈库里就有 pending 真数据）。

    本文件测的是 health/units/audit/rules 等源的行为；不隔离的话 reconcile 会把
    真反馈当成「上一轮的告警」，raise / resolved 计数全部对不上（2026-12-03 实伤）。
    """
    from agent.alarms import sources as platform_sources
    monkeypatch.setattr(platform_sources, "read_rows", lambda cfg=None: ([], []))


@pytest.fixture
def store(tmp_path: Path) -> AlarmStore:
    return AlarmStore(tmp_path / "state.json", tmp_path / "events.jsonl")


@pytest.fixture(autouse=True)
def _hermetic_optional_sources(monkeypatch):
    """默认源不许读真实运行期文件（本文件只测「一轮采集」的编排逻辑）。

    【2026-11-12 实证】CI 状态文件被周期任务刷新后，"真实的" ci.failed 候选混进了
    `collect_once(sources={health,units,audit})`，把 raised 从 2 顶成 3 —— 这类用例
    必须自带边界：**注入的 sources 之外，其余默认源一律置空**。
    真实读者的行为由 test_alarms_global_coverage.py 单独覆盖。
    """
    monkeypatch.setattr(collector, "read_ci_status", lambda: None)
    monkeypatch.setattr(collector, "read_scheduler_failures", lambda: None)
    monkeypatch.setattr(collector, "read_rule_states", lambda: None)
    monkeypatch.setattr(collector, "read_health_alert_rules", lambda: None)
    monkeypatch.setattr(collector, "read_audit_verification", lambda: {"ok": True})
    monkeypatch.setattr(collector, "read_health_point", lambda: None)
    monkeypatch.setattr(collector, "read_units", lambda: None)
    # 出站通道投递（2026-11-13）同样是"默认源"：本机真实台账里就有失败记录时，
    # 它会把 raised 顶高。编排逻辑用例只测注入的源。
    monkeypatch.setattr(collector, "read_channel_health", lambda: None)
    # 依赖探测（2026-11-13）同理：默认源在本机会真的去连端点
    monkeypatch.setattr(collector, "read_dependency_probe", lambda: None)
    # 告警外发（2026-11-12）也是"默认源"：不 patch 的话会去读**生产**的
    # data/alarms/events.jsonl 并推进游标（测试污染生产台账）
    from agent.alarms import notify as alarm_notify
    monkeypatch.setattr(alarm_notify, "dispatch_pending",
                        lambda **kw: {"status": "disabled"})


def _point(**layers):
    return {"probe_details": {k: {"score": v[0], "detail": v[1]} for k, v in layers.items()}}


class TestHealthCandidates:
    def test_无数据不报警(self):
        assert health_candidates(_point(l3_llm_tool=(None, "无调用"), l4_business=(None, "无请求"))) == []
        assert health_candidates(_point(l5_semantic=(None, "近 7 天没有 like/dislike"))) == []

    def test_阈值以上不报警(self):
        assert health_candidates(_point(l1=(HEALTH_DEGRADE_SCORE, "ok"))) == []
        assert health_candidates(_point(l1=(1.0, "ok"))) == []

    def test_低于阈值报警且分级(self):
        rows = health_candidates(_point(l1_process=(0.7, "mem 90%"), l4_business=(0.2, "5xx 12%")))
        by = {r["key"]: r for r in rows}
        assert by["health.l1_process"]["severity"] == "warning"
        assert by["health.l4_business"]["severity"] == "critical"
        assert by["health.l4_business"]["key"] == "health.l4_business"
        assert "L4 业务" in by["health.l4_business"]["title"]
        assert by["health.l1_process"]["detail"] == "mem 90%"

    def test_临界值按严格小于判定(self):
        # 0.8 本身不算降级；0.799 算（不做四舍五入）
        assert health_candidates(_point(l2_dependency=(0.8, ""))) == []
        assert health_candidates(_point(l2_dependency=(0.799, "")))
        # critical 也按严格小于：0.5 还是 warning
        assert (health_candidates(_point(l2_dependency=(HEALTH_CRITICAL_SCORE, "")))[0]["severity"]
                == "warning")

    def test_空载荷与坏形状不抛(self):
        assert health_candidates(None) == []
        assert health_candidates({}) == []
        assert health_candidates({"probe_details": {"l1": "not-a-dict"}}) == []


class TestHealthRuleCandidates:
    def test_只把_firing_的健康度规则投影为候选(self):
        rows = collector.health_rule_candidates([
            {"name": "YunshuHealthScoreCritical", "state": "firing", "severity": "critical",
             "condition": "health.overall_score < 30", "value": 12.5, "threshold": 30,
             "message": "系统健康度严重异常", "labels": {"severity": "critical"}},
            {"name": "YunshuStabilityDegraded", "state": "inactive"},
            {"name": "YunshuOther", "state": "firing"},
        ])
        assert len(rows) == 1
        row = rows[0]
        assert row["key"] == "healthrule.YunshuHealthScoreCritical"
        assert row["severity"] == "critical"
        assert "健康度告警触发" in row["title"] and "12.5" in row["detail"]
        assert "系统健康度严重异常" in row["detail"]

    def test_读取失败返回_None_不伪造恢复(self, monkeypatch):
        import agent.utils.singleton_manager as sm
        monkeypatch.setattr(sm, "is_initialized", lambda name: False)
        assert collector.read_health_alert_rules() is None
        assert collector.health_rule_candidates(None) == []


class TestUnitCandidates:
    def test_只报_warn_与_error(self):
        payload = {"units": [
            {"id": "skills", "name": "技能", "status": "warn", "summary": "0 次执行"},
            {"id": "tools", "name": "工具", "status": "error", "issues": ["探针超时", "x"]},
            {"id": "wf", "name": "工作流", "status": "never"},
            {"id": "sched", "name": "调度", "status": "off"},
            {"id": "mem", "name": "记忆", "status": "ok"},
        ]}
        rows = unit_candidates(payload)
        assert [r["key"] for r in rows] == ["unit.skills", "unit.tools"]
        assert rows[0]["severity"] == "warning"
        assert rows[1]["severity"] == "critical"
        assert rows[1]["detail"].startswith("探针超时")

    def test_空与缺字段安全(self):
        assert unit_candidates(None) == []
        assert unit_candidates({"units": [{"id": "x"}]}) == []


class TestAuditCandidate:
    def test_通过时不报(self):
        assert audit_candidate({"ok": True}) == []
        assert audit_candidate(None) == []

    def test_不一致时报_critical(self):
        rows = audit_candidate({"ok": False, "detail": "seq 12 处哈希不符"})
        assert rows and rows[0]["key"] == "audit.chain"
        assert rows[0]["severity"] == "critical"
        assert "哈希不符" in rows[0]["detail"]


class TestCollectOnce:
    def test_一轮上报与下一轮恢复(self, store):
        first = collect_once(store, sources={
            "health": lambda: _point(l3_llm_tool=(0.3, "err 40%")),
            "units": lambda: {"units": [{"id": "skills", "name": "技能", "status": "warn"}]},
            "audit": lambda: {"ok": True},
        })
        assert first["raised"] == 2 and first["resolved"] == 0
        keys = {a["key"]: a["state"] for a in store.list()}
        assert keys == {"health.l3_llm_tool": STATE_FIRING, "unit.skills": STATE_FIRING}

        second = collect_once(store, sources={
            "health": lambda: _point(l3_llm_tool=(0.99, "ok")),
            "units": lambda: {"units": []},
            "audit": lambda: {"ok": True},
        })
        assert second["resolved"] == 2
        assert all(a["state"] == STATE_RESOLVED for a in store.list())

    def test_数据源不可用时不误判恢复(self, store):
        collect_once(store, sources={
            "health": lambda: _point(l3_llm_tool=(0.3, "err")),
            "units": lambda: {"units": []},
            "audit": lambda: {"ok": True},
        })
        # 健康历史读不到（None）⇒ 该源本轮跳过：旧告警保持 firing，不被标恢复
        stats = collect_once(store, sources={
            "health": lambda: None,
            "units": lambda: {"units": []},
            "audit": lambda: {"ok": True},
        })
        assert stats["checked"]["health"] is False
        assert stats["resolved"] == 0
        assert stats["kept"] == ["health.l3_llm_tool"]
        assert store.list()[0]["state"] == STATE_FIRING

    def test_单源抛异常不影响其它源(self, store):
        def boom():
            raise RuntimeError("probe down")

        stats = collect_once(store, sources={
            "health": boom,
            "units": lambda: {"units": [{"id": "skills", "name": "技能", "status": "warn"}]},
            "audit": lambda: {"ok": True},
        })
        assert stats["checked"]["health"] is False
        assert stats["raised"] == 1
        assert store.list()[0]["key"] == "unit.skills"

    def test_默认台账可注入(self, store, monkeypatch):
        monkeypatch.setattr(collector, "get_store", lambda: store)
        collect_once(sources={"health": lambda: _point(l4_business=(0.1, "5xx")),
                              "units": lambda: {"units": []},
                              "audit": lambda: {"ok": True}})
        assert store.count() == 1


class TestWarmup:
    """冷启动窗口：重启后首轮不采单位看板（避免"首次探测超时"变成 3 条 critical）。

    【现场依据】2026-11-11 04:51 部署重启后 2 秒内出现 3 条 critical「探测超时」
    （unit.skills.usage / unit.tools.registry / unit.ingestion.drafts），21 秒后自愈。
    """

    def test_窗口内跳过单位看板(self, store, monkeypatch):
        import time as _time
        monkeypatch.setattr(collector, "_started_at", _time.monotonic())
        seen = {"units": 0}
        monkeypatch.setattr(collector, "read_health_point", lambda: {"probe_details": {}})
        monkeypatch.setattr(collector, "read_audit_verification", lambda: {"ok": True})
        monkeypatch.setattr(collector, "read_units",
                            lambda: seen.__setitem__("units", seen["units"] + 1) or {"units": []})
        # 2026-11-11：新增的调度/CI 事件源读**本机运行时文件**，判据必须与机器状态无关
        monkeypatch.setattr(collector, "read_scheduler_failures", lambda: [])
        monkeypatch.setattr(collector, "read_ci_status", lambda: None)

        stats = collect_once(store)          # sources=None ⇒ 真实采集路径

        assert stats["warmup"] is True
        assert seen["units"] == 0, "冷启动窗口内不该读单位看板"
        assert stats["checked"].get("units") in (None, False)

    def test_窗口结束后恢复采集(self, store, monkeypatch):
        import time as _time
        monkeypatch.setattr(collector, "_started_at", _time.monotonic() - collector.WARMUP_SEC - 1)
        monkeypatch.setattr(collector, "read_health_point", lambda: {"probe_details": {}})
        monkeypatch.setattr(collector, "read_audit_verification", lambda: {"ok": True})
        monkeypatch.setattr(collector, "read_units",
                            lambda: {"units": [{"id": "skills", "name": "技能", "status": "warn"}]})
        # 同上：调度/CI 两个新源与"这一台机器"无关，钉成空以保持断言确定
        monkeypatch.setattr(collector, "read_scheduler_failures", lambda: [])
        monkeypatch.setattr(collector, "read_ci_status", lambda: None)

        stats = collect_once(store)

        assert stats["warmup"] is False
        assert stats["raised"] == 1
        assert store.list()[0]["key"] == "unit.skills"

    def test_注入_sources_时不受窗口影响(self, store, monkeypatch):
        """单测注入的 sources 代表"稳态"，不该被启动时刻影响。"""
        import time as _time
        monkeypatch.setattr(collector, "_started_at", _time.monotonic())
        stats = collect_once(store, sources={
            "health": lambda: {"probe_details": {}},
            "units": lambda: {"units": [{"id": "tools", "name": "工具", "status": "warn"}]},
            "audit": lambda: {"ok": True},
        })
        assert stats["warmup"] is False
        assert stats["raised"] == 1


class TestConfig:
    def test_阈值与窗口是模块常量(self):
        assert HEALTH_DEGRADE_SCORE == 0.8
        assert HEALTH_CRITICAL_SCORE == 0.5
        assert AUDIT_TAIL_WINDOW > 0

    def test_开关默认开_可关(self, monkeypatch):
        monkeypatch.delenv(collector.ENV_FLAG, raising=False)
        assert collector.enabled() is True
        monkeypatch.setenv(collector.ENV_FLAG, "0")
        assert collector.enabled() is False
        assert collector.start_collector() is None, "关掉时不该起线程"

class TestUnitProbeTimeout:
    """探针超时 = **无法判定**，不是故障（2026-11-11，Owner 授权「分析后决定」）。

    【现场依据】13:39:58 台账记了 2 条 critical（unit.runtime.audit / unit.memory.longterm，
    detail=探测超时），60 秒后自愈；实测这两个探针常态 1.5–7.6ms —— 那一刻是进程被别的活占住
    （两个相邻探针连续超时 ⇒ 单次 ≥4s 停顿）。04:51 冷启动那 3 条同族。判据：
      ① 超时不产生报警（否则每次重启/卡顿都给 Owner 刷假 critical）；
      ② 超时也不判恢复（旧告警保持 firing —— 与"数据源不可用"同一条 keep 语义）；
      ③ 真错误（非超时）照旧报警，且仍是 critical。
    """

    _TIMEOUT_UNIT = {
        "id": "runtime.audit", "name": "审计链", "status": "error",
        "summary": "探测超时", "issues": ["探测超时：超过 2.0s 未返回"],
    }

    def test_探针超时不产生候选(self):
        assert collector.unit_candidates({"units": [self._TIMEOUT_UNIT]}) == []
        assert collector.unit_timeout_keys({"units": [self._TIMEOUT_UNIT]}) == ["unit.runtime.audit"]

    def test_真错误仍然报警且是_critical(self):
        rows = collector.unit_candidates({"units": [{
            "id": "tools.registry", "name": "工具登记", "status": "error",
            "summary": "RuntimeError: boom", "issues": ["RuntimeError: boom"],
        }]})
        assert rows and rows[0]["severity"] == "critical"
        assert rows[0]["key"] == "unit.tools.registry"

    def test_超时保留旧告警而不判恢复(self, store):
        # 先让这条告警处于 firing
        collect_once(store, sources={
            "health": lambda: {"probe_details": {}},
            "units": lambda: {"units": [{"id": "runtime.audit", "name": "审计链",
                                         "status": "error", "summary": "审计库不可读"}]},
            "audit": lambda: {"ok": True},
        })
        assert store.list()[0]["state"] == STATE_FIRING

        # 下一轮该单位**探针超时**（无法判定）：既不上报新告警，也不把它标恢复
        stats = collect_once(store, sources={
            "health": lambda: {"probe_details": {}},
            "units": lambda: {"units": [self._TIMEOUT_UNIT]},
            "audit": lambda: {"ok": True},
        })
        assert stats["resolved"] == 0
        assert "unit.runtime.audit" in stats["kept"]
        assert store.list()[0]["state"] == STATE_FIRING

    def test_超时后恢复正常则照常恢复(self, store):
        collect_once(store, sources={
            "health": lambda: {"probe_details": {}},
            "units": lambda: {"units": [{"id": "runtime.audit", "name": "审计链",
                                         "status": "error", "summary": "审计库不可读"}]},
            "audit": lambda: {"ok": True},
        })
        stats = collect_once(store, sources={
            "health": lambda: {"probe_details": {}},
            "units": lambda: {"units": [{"id": "runtime.audit", "name": "审计链",
                                         "status": "ok", "summary": "83,892 条"}]},
            "audit": lambda: {"ok": True},
        })
        assert stats["resolved"] == 1
        assert store.list()[0]["state"] == STATE_RESOLVED

class TestRuleNoDataKeep:
    """2026-11-13：规则掉成 no_data/unsupported/warming/error 时**不许**判恢复。

    依据：no_data 只代表"这一轮没算出值"（指标不存在 / 未自增 / 外部 Prometheus 没配），
    不代表指标回落到阈值内。此前只有"整源不可用"才 keep ⇒ 单条规则变 no_data 会被
    reconcile 当成"条件消失"而 resolve，用户看到绿色「已恢复」却没人查根因。
    """

    def test_规则状态到key的映射(self):
        states = [
            {"alert": "A", "state": "no_data"},
            {"alert": "B", "state": "unsupported"},
            {"alert": "C", "state": "warming"},
            {"alert": "D", "state": "error"},
            {"alert": "E", "state": "firing"},
            {"alert": "F", "state": "ok"},
        ]
        assert collector.rule_keep_keys(states) == ["rule.A", "rule.B", "rule.C", "rule.D"]

    def test_规则变_no_data_时保留旧告警(self, store):
        # 上一轮：规则 firing
        store.raise_alarm("rule.HighLatency", kind="rule", severity="warning", title="延迟高")
        # 这一轮：规则变成 no_data（算不出），求值结果里没有 firing
        states = [{"alert": "HighLatency", "state": "no_data"}]
        collect_once(store=store, sources={"rules": lambda: states})

        rows = store.list()
        assert [r["state"] for r in rows] == [STATE_FIRING], "no_data 不许把告警判成已恢复"
        assert store.list(state=STATE_RESOLVED) == []

    def test_规则恢复_ok_时照常判恢复(self, store):
        store.raise_alarm("rule.HighLatency", kind="rule", severity="warning", title="延迟高")
        states = [{"alert": "HighLatency", "state": "ok"}]
        collect_once(store=store, sources={"rules": lambda: states})

        assert store.list(state=STATE_FIRING) == []
        assert len(store.list(state=STATE_RESOLVED)) == 1
