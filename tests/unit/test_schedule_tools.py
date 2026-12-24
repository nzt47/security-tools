# -*- coding: utf-8 -*-
"""B2：计划任务模型工具（schedule_create/list/view/edit）测试（2026-12-23）"""
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agent.tools import schedule_tools as ST


@pytest.fixture
def env(tmp_path, monkeypatch):
    from agent import agent_prompt_tasks as apt
    import agent.task_scheduler as ts
    from agent.context import session_bind

    f = tmp_path / "agent_prompt_tasks.json"
    monkeypatch.setattr(apt, "AGENT_PROMPT_TASKS_FILE", f)
    s = ts.TaskScheduler()
    s.running = True
    s._agent_prompt_runner = lambda task, sid: {"ok": True, "answer": "ok"}
    s._agent_prompt_prepare = lambda task: "sess-x"
    monkeypatch.setattr(ts, "TASK_HISTORY_FILE", tmp_path / "task_history.jsonl")
    monkeypatch.setattr(ts, "OVERRIDES_FILE", tmp_path / "scheduler_overrides.json")
    monkeypatch.setattr(ts, "get_scheduler", lambda *a, **k: s)
    token = session_bind.bind("sess-main")
    try:
        yield s, f, apt
    finally:
        session_bind.reset(token)


def _create(**kw):
    payload = {"name": "巡检任务", "prompt": "检查服务健康并汇总", "interval_sec": 3600}
    payload.update(kw)
    return ST.schedule_create(**payload)


class TestScheduleCreate:
    def test_create_interval_and_view_and_list(self, env):
        sched, f, apt = env
        r = _create()
        assert r["ok"] is True, r
        t = r["task"]
        assert t["interval_sec"] == 3600 and t["schedule_text"] == "每 3600 秒"
        assert sched.get_task(t["id"]) is not None
        v = ST.schedule_view(task_id=t["id"])
        assert v["ok"] is True
        assert v["task"]["prompt"] == "检查服务健康并汇总"
        assert v["task"]["runtime"]["registered"] is True
        lst = ST.schedule_list()
        assert lst["ok"] is True and lst["count"] == 1
        assert "prompt" not in lst["tasks"][0]
        assert lst["tasks"][0]["prompt_preview"] == "检查服务健康并汇总"

    def test_create_cron_and_weekly_label(self, env):
        r = _create(interval_sec=None, hour=8, minute=30, day_of_week=0)
        assert r["ok"] is True, r
        assert r["task"]["cron"] == {"hour": 8, "minute": 30, "day_of_week": 0}
        assert r["task"]["schedule_text"] == "每周一 08:30"

    def test_no_session_fail_closed(self, env, monkeypatch):
        from agent.context import session_bind
        monkeypatch.setattr(session_bind, "current", lambda: "")
        r = _create()
        assert r["ok"] is False and r["code"] == "no_session"

    @pytest.mark.parametrize("kw,needle", [
        ({"interval_sec": None}, "必须提供"),
        ({"interval_sec": None, "hour": 8}, "hour 与 minute"),
        ({"hour": 8, "minute": 0}, "只能给一种"),
        ({"interval_sec": 0}, "interval_sec"),
        ({"mode": "bogus"}, "mode"),
    ])
    def test_schedule_validation(self, env, kw, needle):
        payload = {"name": "校验任务", "prompt": "p", "interval_sec": 3600}
        payload.update(kw)
        r = ST.schedule_create(**payload)
        assert r["ok"] is False, r
        assert needle in r["error"], r

    def test_duplicate_name_rejected(self, env):
        assert _create()["ok"] is True
        r = _create()
        assert r["ok"] is False and "已存在" in r["error"]


class TestScheduleEdit:
    def test_pause_resume_and_prompt_edit(self, env):
        sched, f, apt = env
        tid = _create()["task"]["id"]
        r = ST.schedule_edit(task_id=tid, enabled=False)
        assert r["ok"] is True and r["task"]["enabled"] is False
        assert sched.get_task(tid)["enabled"] is False
        assert ST.schedule_list(status="disabled")["count"] == 1
        assert ST.schedule_list(status="enabled")["count"] == 0
        r = ST.schedule_edit(task_id=tid, enabled=True, prompt="新的指令")
        assert r["ok"] is True and r["task"]["prompt"] == "新的指令"
        assert sched.get_task(tid)["enabled"] is True

    def test_expected_version_conflict(self, env):
        tid = _create()["task"]["id"]
        assert ST.schedule_view(task_id=tid)["task"]["version"] == 1
        r = ST.schedule_edit(task_id=tid, expected_version=1, prompt="p2")
        assert r["ok"] is True and r["task"]["version"] == 2
        stale = ST.schedule_edit(task_id=tid, expected_version=1, prompt="p3")
        assert stale["ok"] is False and stale["code"] == "version_conflict"
        assert stale.get("current_version") == 2
        # 不带版本仍兼容旧调用
        r2 = ST.schedule_edit(task_id=tid, prompt="p4")
        assert r2["ok"] is True and r2["task"]["version"] == 3

    def test_schedule_switch_interval_to_cron_and_partial_edit(self, env):
        sched, f, apt = env
        tid = _create()["task"]["id"]
        r = ST.schedule_edit(task_id=tid, hour=9, minute=15)
        assert r["ok"] is True, r
        t = sched.get_task(tid)
        assert "interval" not in t and t["cron"]["hour"] == 9 and t["cron"]["minute"] == 15
        # 只改 hour：沿用原 minute
        r = ST.schedule_edit(task_id=tid, hour=10)
        assert r["ok"] is True, r
        assert r["task"]["cron"]["hour"] == 10 and r["task"]["cron"]["minute"] == 15
        # 再切回 interval
        r = ST.schedule_edit(task_id=tid, interval_sec=600)
        assert r["ok"] is True, r
        t = sched.get_task(tid)
        assert t["interval"] == 600 and "cron" not in t

    def test_edit_errors(self, env):
        assert ST.schedule_edit(task_id="nope", enabled=False)["code"] == "task_not_found"
        tid = _create()["task"]["id"]
        assert ST.schedule_edit(task_id=tid)["code"] == "no_fields"
        assert ST.schedule_edit(task_id=tid, interval_sec=60, hour=1, minute=0)["code"] == "invalid_schedule"
        r = ST.schedule_edit(task_id=tid, name="新名称")
        assert r["ok"] is True and r["task"]["name"] == "新名称"

    def test_prompt_edit_keeps_last_run(self, env):
        sched, f, apt = env
        tid = _create()["task"]["id"]
        old = datetime.now() - timedelta(seconds=120)
        sched.get_task(tid)["last_run"] = old
        r = ST.schedule_edit(task_id=tid, prompt="只改提示词")
        assert r["ok"] is True
        assert sched.get_task(tid)["last_run"] == old
        assert sched.get_task(tid)["task_id"] == tid

    def test_no_session_fail_closed(self, env, monkeypatch):
        from agent.context import session_bind
        tid = _create()["task"]["id"]
        monkeypatch.setattr(session_bind, "current", lambda: "")
        r = ST.schedule_edit(task_id=tid, enabled=False)
        assert r["ok"] is False and r["code"] == "no_session"


class TestModuleUpdate:
    def test_update_validation_and_not_found(self, env):
        sched, f, apt = env
        assert apt.update_agent_prompt_task("nope", prompt="x")["code"] == "task_not_found"
        tid = _create()["task"]["id"]
        assert apt.update_agent_prompt_task(tid, bogus=1)["code"] == "invalid_field"
        assert apt.update_agent_prompt_task(tid)["code"] == "no_fields"
        assert apt.update_agent_prompt_task(tid, interval_sec=60, cron={"hour": 1, "minute": 0})["code"] == "invalid_field"
        assert apt.update_agent_prompt_task(tid, name=" ")["code"] == "invalid_field"

    def test_update_get(self, env):
        sched, f, apt = env
        tid = _create()["task"]["id"]
        r = apt.update_agent_prompt_task(tid, timeout_sec=120, mode="plain")
        assert r["ok"] is True
        assert apt.get_agent_prompt_task(tid)["timeout_sec"] == 120
        assert apt.get_agent_prompt_task(tid)["mode"] == "plain"
        assert apt.get_agent_prompt_task("nope") is None


class TestScheduleRrule:
    def test_create_and_edit_rrule_timezone(self, env):
        r = _create(name="RRULE任务", interval_sec=None,
                    rrule="FREQ=DAILY;BYHOUR=9;BYMINUTE=30", timezone="Asia/Shanghai")
        assert r["ok"] is True, r
        t = r["task"]
        assert t["rrule"] == "FREQ=DAILY;BYHOUR=9;BYMINUTE=30" and t["timezone"] == "Asia/Shanghai"
        assert t["schedule_text"].startswith("RRULE FREQ=DAILY")
        v = ST.schedule_view(task_id=t["id"])
        assert v["task"]["rrule"].startswith("FREQ=DAILY") and v["task"]["timezone"] == "Asia/Shanghai"
        tid = t["id"]
        e = ST.schedule_edit(task_id=tid, interval_sec=120)
        assert e["ok"] is True and "rrule" not in e["task"] and "timezone" not in e["task"]
        e = ST.schedule_edit(task_id=tid, rrule="FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=0",
                             timezone="UTC")
        assert e["ok"] is True and e["task"]["timezone"] == "UTC"
        e = ST.schedule_edit(task_id=tid, timezone="Asia/Shanghai")
        assert e["ok"] is True and e["task"]["timezone"] == "Asia/Shanghai"
        e = ST.schedule_edit(task_id=tid, hour=7, minute=5)
        assert e["ok"] is True and "cron" in e["task"] and "rrule" not in e["task"]

    def test_rrule_validation(self, env):
        r = _create(name="互斥", interval_sec=60, rrule="FREQ=DAILY;BYHOUR=9;BYMINUTE=0")
        assert r["ok"] is False and "只能给一种" in r["error"]
        r = _create(name="坏FREQ", interval_sec=None, rrule="FREQ=HOURLY")
        assert r["ok"] is False and "FREQ" in r["error"]
        r = _create(name="坏时区", interval_sec=None, rrule="FREQ=DAILY", timezone="Nope/Zone")
        assert r["ok"] is False and "timezone" in r["error"]
        r = _create(name="时区无rrule", interval_sec=60, timezone="Asia/Shanghai")
        assert r["ok"] is False and "timezone" in r["error"]


class TestDeclarations:
    def test_yaml_defaults_and_metadata(self):
        root = Path(__file__).resolve().parents[2]
        import yaml
        expect = {
            "schedule_create": ("act", "write", "internal"),
            "schedule_edit": ("act", "write", "internal"),
            "schedule_list": ("perceive", "read", "public"),
            "schedule_view": ("perceive", "read", "public"),
        }
        for name, (plane, effect, perm) in expect.items():
            doc = yaml.safe_load((root / "data" / "tool_definitions" / (name + ".yaml")).read_text(encoding="utf-8"))
            assert doc["name"] == name
            assert doc["category"] == "schedule"
            assert doc["enabled"] is False
            assert doc["llm_callable"] is True
            assert doc["plane"] == plane and doc["effect"] == effect
            assert doc["permission_level"] == perm

    def test_routed_and_handlers(self):
        # 【不易】不断言全局 _registry 的成员关系：全量单进程跑时别的用例会重置注册表，
        #   import 期注册过的模块不会二次执行 ⇒ 顺序相关的假红（CI 51367673158 实测）。
        #   注册/清单口径由 test_tool_definitions_yaml + sync 门禁覆盖；这里只看路由分类与可调用函数。
        for name in ST.TOOL_NAMES:
            assert callable(getattr(ST, name, None)), name
        from agent.tool_router import TOOL_CATEGORIES
        assert set(ST.TOOL_NAMES) <= set(TOOL_CATEGORIES["schedule"]["tools"])


class TestThisSessionTools:
    """B3（2026-12-25）：模型工具 target=this_session 自动带上当前会话。"""

    def test_create_this_session_uses_current_session(self, env):
        sched, f, apt = env
        r = _create(target="this_session")
        assert r["ok"] is True, r
        t = r["task"]
        assert t["target"] == "this_session" and t["target_session_id"] == "sess-main"
        assert sched.get_task(t["id"])["target_session_id"] == "sess-main"
        v = ST.schedule_view(task_id=t["id"])
        assert v["task"]["target"] == "this_session" and v["task"]["target_session_id"] == "sess-main"

    def test_edit_switches_target_back_and_forth(self, env):
        sched, f, apt = env
        t = _create(target="this_session")["task"]
        e = ST.schedule_edit(task_id=t["id"], target="new_session")
        assert e["ok"] is True, e
        assert e["task"]["target"] == "new_session" and e["task"]["target_session_id"] == ""
        e2 = ST.schedule_edit(task_id=t["id"], target="this_session")
        assert e2["ok"] is True and e2["task"]["target_session_id"] == "sess-main"

    def test_invalid_target_rejected(self, env):
        r = _create(target="bogus")
        assert r["ok"] is False and r["code"] == "invalid_target"
        t = _create()["task"]
        e = ST.schedule_edit(task_id=t["id"], target="bogus")
        assert e["ok"] is False and e["code"] == "invalid_target"
