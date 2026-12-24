# -*- coding: utf-8 -*-
"""B1：计划任务「指令投递」（agent_prompt）+ B0 会话回合入口 测试（2026-12-23）"""
import json
import sys
import time
import types

import pytest


@pytest.fixture
def prompt_file(tmp_path, monkeypatch):
    from agent import agent_prompt_tasks as m
    f = tmp_path / "agent_prompt_tasks.json"
    monkeypatch.setattr(m, "AGENT_PROMPT_TASKS_FILE", f)
    return f


@pytest.fixture
def sched(tmp_path, monkeypatch):
    import agent.task_scheduler as ts
    s = ts.TaskScheduler()
    s.running = True
    monkeypatch.setattr(ts, "TASK_HISTORY_FILE", tmp_path / "task_history.jsonl")
    monkeypatch.setattr(ts, "OVERRIDES_FILE", tmp_path / "scheduler_overrides.json")
    monkeypatch.setattr(ts, "get_scheduler", lambda *a, **k: s)
    return s


class TestPersistence:
    def test_create_cron_and_list(self, prompt_file, sched):
        from agent.agent_prompt_tasks import create_agent_prompt_task, list_agent_prompt_tasks
        r = create_agent_prompt_task(
            name="每日巡检", prompt="检查一遍服务健康并汇总",
            cron={"hour": 8, "minute": 30})
        assert r["ok"] is True, r
        t = r["task"]
        assert t["cron"]["hour"] == 8 and t["cron"]["minute"] == 30
        assert t["mode"] == "auto" and t["enabled"] is True
        rows = list_agent_prompt_tasks()["tasks"]
        assert [x["name"] for x in rows] == ["每日巡检"]
        # 已同步注册到运行中的调度器
        hit = [x for x in sched.tasks if x["name"] == "每日巡检"]
        assert hit and hit[0]["type"] == "agent_prompt"

    def test_create_interval_toggle_delete(self, prompt_file, sched):
        from agent.agent_prompt_tasks import (create_agent_prompt_task,
                                             delete_agent_prompt_task, list_agent_prompt_tasks,
                                             toggle_agent_prompt_task)
        r = create_agent_prompt_task(name="间隔任务", prompt="跑一轮检查", interval_sec=120)
        assert r["ok"] is True
        tid = r["task"]["id"]
        assert toggle_agent_prompt_task(tid, False)["ok"] is True
        assert list_agent_prompt_tasks()["tasks"][0]["enabled"] is False
        assert sched.get_task(tid)["enabled"] is False
        assert delete_agent_prompt_task(tid)["deleted"] is True
        assert list_agent_prompt_tasks()["tasks"] == []
        assert sched.get_task(tid) is None
        assert delete_agent_prompt_task("nope")["deleted"] is False

    @pytest.mark.parametrize("kwargs,needle", [
        ({"name": "", "prompt": "x", "interval_sec": 60}, "名称"),
        ({"name": "a", "prompt": "  ", "interval_sec": 60}, "prompt"),
        ({"name": "a", "prompt": "x"}, "interval_sec"),
        ({"name": "a", "prompt": "x", "interval_sec": 60, "cron": {"hour": 1, "minute": 0}}, "只能给一个"),
        ({"name": "a", "prompt": "x", "cron": {"hour": 25, "minute": 0}}, "hour"),
        ({"name": "a", "prompt": "x", "interval_sec": 0}, "interval_sec"),
        ({"name": "a", "prompt": "x", "interval_sec": 60, "mode": "bogus"}, "mode"),
    ])
    def test_validation(self, prompt_file, sched, kwargs, needle):
        from agent.agent_prompt_tasks import create_agent_prompt_task
        r = create_agent_prompt_task(**kwargs)
        assert r["ok"] is False and needle in r["error"], r

    def test_duplicate_name_rejected(self, prompt_file, sched):
        from agent.agent_prompt_tasks import create_agent_prompt_task
        assert create_agent_prompt_task(name="同名", prompt="a", interval_sec=60)["ok"] is True
        r = create_agent_prompt_task(name="同名", prompt="b", interval_sec=60)
        assert r["ok"] is False and "已存在" in r["error"]

    def test_update_version_conflict_and_increment(self, prompt_file, sched):
        from agent.agent_prompt_tasks import (create_agent_prompt_task, get_agent_prompt_task,
                                              toggle_agent_prompt_task,
                                              update_agent_prompt_task)
        r = create_agent_prompt_task(name="版本任务", prompt="p", interval_sec=60)
        assert r["ok"] is True and r["task"]["version"] == 1
        tid = r["task"]["id"]
        ok = update_agent_prompt_task(tid, expected_version=1, prompt="p2")
        assert ok["ok"] is True and ok["task"]["version"] == 2
        stale = update_agent_prompt_task(tid, expected_version=1, prompt="p3")
        assert stale["ok"] is False and stale["code"] == "version_conflict"
        assert stale["current_version"] == 2
        assert get_agent_prompt_task(tid)["prompt"] == "p2"
        # 不给 expected_version 兼容旧调用；成功保存版本继续递增
        ok2 = update_agent_prompt_task(tid, prompt="p4")
        assert ok2["ok"] is True and ok2["task"]["version"] == 3
        assert toggle_agent_prompt_task(tid, False)["ok"] is True
        assert get_agent_prompt_task(tid)["version"] == 4
        bad = update_agent_prompt_task(tid, expected_version="abc", prompt="x")
        assert bad["ok"] is False and bad["code"] == "invalid_version"

    def test_register_persisted_tasks_including_disabled(self, prompt_file, sched):
        from agent.agent_prompt_tasks import (create_agent_prompt_task,
                                             register_agent_prompt_tasks)
        import agent.task_scheduler as ts
        create_agent_prompt_task(name="停用的", prompt="a", interval_sec=60, enabled=False)
        create_agent_prompt_task(name="启用的", prompt="b", interval_sec=60)
        s2 = ts.TaskScheduler()
        calls = []
        n = register_agent_prompt_tasks(
            s2, runner=lambda t, sid: calls.append((t, sid)),
            prepare=lambda t: "sess-prep")
        assert n == 2
        by_name = {t["name"]: t for t in s2.tasks}
        assert by_name["停用的"]["enabled"] is False
        assert by_name["启用的"]["enabled"] is True
        assert by_name["启用的"]["runner"] is not None
        assert by_name["启用的"]["prepare"] is not None


class TestSchedulerAgentPrompt:
    def test_should_run_cron_and_interval(self):
        import agent.task_scheduler as ts
        from datetime import datetime, timedelta
        s = ts.TaskScheduler()
        s.add_agent_prompt_task("cron 任务", "p", cron={"hour": 9, "minute": 5})
        t = s.tasks[0]
        now = datetime.now()
        # 只在 9:05 且当天未跑过时到期
        t["last_run"] = None
        from unittest.mock import patch
        class _FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 23, 9, 5)
        with patch.object(ts, "datetime", _FakeDT):
            assert s._should_run(t) is True
            t["last_run"] = datetime(2026, 12, 23, 9, 5)
            assert s._should_run(t) is False
        s.add_agent_prompt_task("间隔任务", "p", interval_sec=120)
        t2 = s.tasks[1]
        # 注册后先等一个间隔（不立刻首跑；避免服务重启就触发 LLM）
        assert s._should_run(t2) is False
        t2["last_run"] = datetime.now() - timedelta(seconds=30)
        assert s._should_run(t2) is False
        t2["last_run"] = datetime.now() - timedelta(seconds=121)
        assert s._should_run(t2) is True

    def test_run_task_dispatches_async_and_records_final(self, tmp_path, monkeypatch):
        import agent.task_scheduler as ts
        monkeypatch.setattr(ts, "TASK_HISTORY_FILE", tmp_path / "hist.jsonl")
        s = ts.TaskScheduler()
        seen = []
        def runner(task, sid):
            seen.append(sid)
            return {"ok": True, "session_id": sid, "answer": "做完了"}
        s.add_agent_prompt_task("异步投递", "去做点什么", interval_sec=60,
                                prepare=lambda t: "sess-1", runner=runner)
        task = s.tasks[0]
        r = s.run_task(task)
        assert r["status"] == "running" and r["session_id"] == "sess-1"
        deadline = time.time() + 5
        while task.get("_running") and time.time() < deadline:
            time.sleep(0.02)
        assert task.get("_running") is False
        assert seen == ["sess-1"]
        lines = [json.loads(x) for x in (tmp_path / "hist.jsonl").read_text(encoding="utf-8").splitlines()]
        statuses = [x["status"] for x in lines]
        assert statuses[0] == "running" and statuses[-1] == "success"
        assert lines[-1]["session_id"] == "sess-1" and "做完了" in lines[-1]["output"]
        assert task["last_result"]["status"] == "success"

    def test_runner_not_wired_fails(self, tmp_path, monkeypatch):
        import agent.task_scheduler as ts
        monkeypatch.setattr(ts, "TASK_HISTORY_FILE", tmp_path / "hist.jsonl")
        s = ts.TaskScheduler()
        s.add_agent_prompt_task("没注入", "p", interval_sec=60)
        r = s.run_task(s.tasks[0])
        assert r["status"] == "failed" and "not_wired" in r["error"]

    def test_llm_idle_gate_defers(self, tmp_path, monkeypatch):
        import agent.task_scheduler as ts
        import agent.llm_idle_gate as gate
        monkeypatch.setattr(ts, "TASK_HISTORY_FILE", tmp_path / "hist.jsonl")
        monkeypatch.setattr(gate, "should_defer_task", lambda *a, **k: True)
        monkeypatch.setattr(gate, "seconds_until_blocked", lambda *a, **k: 60)
        s = ts.TaskScheduler()
        called = []
        s.add_agent_prompt_task("顺延", "p", interval_sec=60,
                                prepare=lambda t: called.append("prep") or "sess",
                                runner=lambda t, sid: {"ok": True, "answer": "x"})
        r = s.run_task(s.tasks[0])
        assert r["status"] == "skipped" and "顺延" in r["error"]
        assert called == []


class TestRruleSchedule:
    def test_create_update_rrule_and_timezone(self, prompt_file, sched):
        from agent.agent_prompt_tasks import (create_agent_prompt_task,
                                              update_agent_prompt_task)
        r = create_agent_prompt_task(
            name="RRULE任务", prompt="p",
            rrule="RRULE:FREQ=DAILY;BYHOUR=9;BYMINUTE=30", timezone="Asia/Shanghai")
        assert r["ok"] is True, r
        t = r["task"]
        assert t["rrule"] == "FREQ=DAILY;BYHOUR=9;BYMINUTE=30"
        assert t["timezone"] == "Asia/Shanghai"
        assert "interval_sec" not in t and "cron" not in t
        bad = [
            ({"name": "bad1", "prompt": "p", "interval_sec": 60,
              "rrule": "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"}, "只能给一个"),
            ({"name": "bad2", "prompt": "p",
              "cron": {"hour": 1, "minute": 0},
              "rrule": "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"}, "只能给一个"),
            ({"name": "bad3", "prompt": "p", "rrule": "FREQ=HOURLY"}, "FREQ"),
            ({"name": "bad4", "prompt": "p", "rrule": "FREQ=DAILY",
              "timezone": "Mars/Olympus"}, "timezone"),
            ({"name": "bad5", "prompt": "p", "interval_sec": 60,
              "timezone": "Asia/Shanghai"}, "timezone"),
        ]
        for kw, needle in bad:
            rr = create_agent_prompt_task(**kw)
            assert rr["ok"] is False and needle in rr["error"], rr
        tid = t["id"]
        u = update_agent_prompt_task(tid, interval_sec=120)
        assert u["ok"] and "interval_sec" in u["task"]
        assert "rrule" not in u["task"] and "timezone" not in u["task"]
        u = update_agent_prompt_task(
            tid, rrule="FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=15",
            timezone="Asia/Shanghai")
        assert u["ok"] and u["task"]["rrule"].startswith("FREQ=WEEKLY")
        assert u["task"]["timezone"] == "Asia/Shanghai"
        u = update_agent_prompt_task(tid, timezone="UTC")
        assert u["ok"] and u["task"]["timezone"] == "UTC"
        u = update_agent_prompt_task(tid, timezone="")
        assert u["ok"] and "timezone" not in u["task"]
        # 切回 cron 清掉 rrule/timezone；之后单独改 timezone 报错
        u = update_agent_prompt_task(tid, cron={"hour": 7, "minute": 5})
        assert u["ok"] and "cron" in u["task"] and "rrule" not in u["task"]
        assert "timezone" not in u["task"]
        badtz = update_agent_prompt_task(tid, timezone="Asia/Shanghai")
        assert badtz["ok"] is False and "rrule" in badtz["error"]

    def test_should_run_rrule_and_dedupe(self):
        import agent.task_scheduler as ts
        from datetime import datetime
        from unittest.mock import patch
        s = ts.TaskScheduler()
        s.add_agent_prompt_task("rrule任务", "p", rrule="FREQ=DAILY;BYHOUR=9;BYMINUTE=30")
        t = s.tasks[0]
        class FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 24, 9, 30, 15)
        with patch.object(ts, "datetime", FakeDT):
            assert s._should_run(t) is True
            t["last_run"] = datetime(2026, 12, 24, 9, 30, 16)
            assert s._should_run(t) is False
        class FakeDT2(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 24, 9, 31, 0)
        with patch.object(ts, "datetime", FakeDT2):
            t["last_run"] = datetime(2026, 12, 24, 9, 30, 16)
            assert s._should_run(t) is False

    def test_catch_up_rrule(self, prompt_file, sched):
        import agent.task_scheduler as ts
        from datetime import datetime, timedelta
        from agent.agent_prompt_tasks import (create_agent_prompt_task,
                                              register_agent_prompt_tasks,
                                              list_agent_prompt_tasks)
        create_agent_prompt_task(name="RRULE补投", prompt="p",
                                 rrule="FREQ=DAILY;BYHOUR=4;BYMINUTE=44")
        tid = list_agent_prompt_tasks()["tasks"][0]["id"]
        old = (datetime.now() - timedelta(days=10)).isoformat()
        ts.TASK_HISTORY_FILE.write_text(json.dumps({
            "task_id": tid, "type": "agent_prompt", "status": "success",
            "start_time": old,
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        s2 = ts.TaskScheduler()
        s2.running = True
        assert register_agent_prompt_tasks(s2) == 1
        assert s2.tasks[0].get("_catch_up") is True


class TestRestartCatchUp:
    def _write_hist(self, records):
        import agent.task_scheduler as ts
        ts.TASK_HISTORY_FILE.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
            encoding="utf-8")

    def test_missed_rules_cron_and_interval(self, tmp_path, monkeypatch):
        import agent.task_scheduler as ts
        from datetime import datetime, timedelta
        monkeypatch.setattr(ts, "TASK_HISTORY_FILE", tmp_path / "hist.jsonl")
        now = datetime(2026, 12, 24, 10, 0)
        cron = {"hour": 9, "minute": 0, "day_of_week": None}
        # 昨天 09:00 投递过：最近一次 due（今天 09:00）> last ⇒ 补
        self._write_hist([{"task_id": "t1", "type": "agent_prompt", "status": "success",
                           "start_time": "2026-12-23T09:00:00", "end_time": "2026-12-23T09:00:05"}])
        assert ts.missed_agent_prompt_delivery("t1", cron=cron, now=now) is True
        # 今天 09:00 已投递 ⇒ 不补
        self._write_hist([{"task_id": "t1", "type": "agent_prompt", "status": "success",
                           "start_time": "2026-12-24T09:00:00", "end_time": "2026-12-24T09:00:05"}])
        assert ts.missed_agent_prompt_delivery("t1", cron=cron, now=now) is False
        # 同一次排程中途崩溃（最后一条 running 开始于 09:00）⇒ 不重跑同一次
        self._write_hist([{"task_id": "t1", "type": "agent_prompt", "status": "running",
                           "start_time": "2026-12-24T09:00:00"}])
        assert ts.missed_agent_prompt_delivery("t1", cron=cron, now=now) is False
        # 无历史 ⇒ 不补（新任务按正常排程等下一次）
        self._write_hist([])
        assert ts.missed_agent_prompt_delivery("t1", cron=cron, now=now) is False
        # interval：距上次 61s（间隔 60）⇒ 补；30s 内 ⇒ 不补
        self._write_hist([{"task_id": "t2", "type": "agent_prompt", "status": "success",
                           "start_time": (now - timedelta(seconds=61)).isoformat()}])
        assert ts.missed_agent_prompt_delivery("t2", interval_sec=60, now=now) is True
        assert ts.missed_agent_prompt_delivery("t2", interval_sec=120, now=now) is False
        # 其它任务 / 其它类型的历史不算
        self._write_hist([
            {"task_id": "t3", "type": "agent_prompt", "status": "success",
             "start_time": "2026-12-23T09:00:00"},
            {"task_id": "t1", "type": "python_func", "status": "success",
             "start_time": "2026-12-24T09:30:00"},
        ])
        assert ts.missed_agent_prompt_delivery("t1", cron=cron, now=now) is False

    def test_register_marks_catch_up_and_runs_once(self, prompt_file, sched, tmp_path):
        import agent.task_scheduler as ts
        from datetime import datetime, timedelta
        from agent.agent_prompt_tasks import (create_agent_prompt_task,
                                              register_agent_prompt_tasks,
                                              list_agent_prompt_tasks)
        create_agent_prompt_task(name="补投任务", prompt="补一下",
                                 cron={"hour": 4, "minute": 44, "day_of_week": None})
        tid = list_agent_prompt_tasks()["tasks"][0]["id"]
        old = (datetime.now() - timedelta(days=10)).isoformat()
        ts.TASK_HISTORY_FILE.write_text(json.dumps({
            "task_id": tid, "type": "agent_prompt", "status": "success",
            "start_time": old,
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        s2 = ts.TaskScheduler()
        s2.running = True
        ran = []
        def runner(task, sid):
            ran.append(sid)
            return {"ok": True, "session_id": sid, "answer": "补投完成"}
        assert register_agent_prompt_tasks(s2, runner=runner, prepare=lambda t: "sess-catch") == 1
        task = s2.tasks[0]
        assert task.get("_catch_up") is True
        assert s2._should_run(task) is True
        res = s2.run_task(task)
        assert res["status"] == "running" and res["session_id"] == "sess-catch"
        deadline = time.time() + 5
        while task.get("_running") and time.time() < deadline:
            time.sleep(0.02)
        assert ran == ["sess-catch"]
        assert task.get("_catch_up") is None
        assert s2._should_run(task) is False
        lines = [json.loads(x) for x in ts.TASK_HISTORY_FILE.read_text(encoding="utf-8").splitlines()]
        assert lines[-1]["status"] == "success" and lines[-1]["task_id"] == tid

    def test_disabled_task_not_marked_catch_up(self, prompt_file, sched):
        import agent.task_scheduler as ts
        from datetime import datetime, timedelta
        from agent.agent_prompt_tasks import (create_agent_prompt_task,
                                              register_agent_prompt_tasks)
        r = create_agent_prompt_task(name="停用补投", prompt="p", interval_sec=60, enabled=False)
        tid = r["task"]["id"]
        ts.TASK_HISTORY_FILE.write_text(json.dumps({
            "task_id": tid, "type": "agent_prompt", "status": "success",
            "start_time": (datetime.now() - timedelta(hours=2)).isoformat(),
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        s2 = ts.TaskScheduler()
        s2.running = True
        assert register_agent_prompt_tasks(s2) == 1
        assert s2.tasks[0].get("_catch_up") is None
        assert s2._should_run(s2.tasks[0]) is False


class TestRunWorkbenchTurn:
    def test_wrapper_collects_answer(self, monkeypatch):
        from plugins import chat as C
        def fake_stream(question, session_id="", mode="plain", raw_perm="", plan_prefix=None):
            yield C._sse_event({"type": "chunk", "text": "你好"})
            yield C._sse_event({"type": "chunk", "text": "世界"})
            yield C._sse_event({"type": "done"})
        monkeypatch.setattr(C, "workbench_turn_stream", fake_stream)
        mgr = types.SimpleNamespace(set_current=lambda sid: True)
        fake = types.ModuleType("app_server")
        fake._session_mgr = mgr
        monkeypatch.setitem(sys.modules, "app_server", fake)
        res = C.run_workbench_turn("打个招呼", session_id="s1")
        assert res["ok"] is True and res["answer"] == "你好世界"
        assert res["session_id"] == "s1"

    def test_wrapper_reports_error_event(self, monkeypatch):
        from plugins import chat as C
        def fake_stream(question, session_id="", mode="plain", raw_perm="", plan_prefix=None):
            yield C._sse_event({"type": "error", "message": "boom"})
            yield C._sse_event({"type": "done"})
        monkeypatch.setattr(C, "workbench_turn_stream", fake_stream)
        mgr = types.SimpleNamespace(set_current=lambda sid: True)
        fake = types.ModuleType("app_server")
        fake._session_mgr = mgr
        monkeypatch.setitem(sys.modules, "app_server", fake)
        res = C.run_workbench_turn("x", session_id="s1")
        assert res["ok"] is False and "boom" in res["error"]

    def test_wrapper_creates_session_when_missing(self, monkeypatch):
        from plugins import chat as C
        def fake_stream(question, session_id="", mode="plain", raw_perm="", plan_prefix=None):
            yield C._sse_event({"type": "done"})
        monkeypatch.setattr(C, "workbench_turn_stream", fake_stream)
        created = {}
        def create_session(title=""):
            created["title"] = title
            return {"id": "sess-new"}
        mgr = types.SimpleNamespace(set_current=lambda sid: True, create_session=create_session)
        fake = types.ModuleType("app_server")
        fake._session_mgr = mgr
        monkeypatch.setitem(sys.modules, "app_server", fake)
        res = C.run_workbench_turn("新会话的问题", title="t")
        assert res["session_id"] == "sess-new" and created["title"]

    def test_run_agent_prompt_task_maps_result(self, monkeypatch):
        from plugins import chat as C
        monkeypatch.setattr(C, "run_workbench_turn", lambda *a, **k: {
            "ok": True, "session_id": "s9", "answer": "ok", "rollover_to": ""})
        res = C.run_agent_prompt_task({"prompt": "p", "mode": "auto"}, "s9")
        assert res["ok"] is True and res["session_id"] == "s9"

    def test_prepare_session_marks_source(self, monkeypatch):
        from plugins import chat as C
        calls = {}
        def update(sid, **kw):
            calls["meta"] = (sid, kw)
            return True
        mgr = types.SimpleNamespace(
            create_session=lambda title="", **kw: (calls.setdefault("create", (title, kw)) and {"id": "s5"}),
            update_session_metadata=update)
        fake = types.ModuleType("app_server")
        fake._session_mgr = mgr
        monkeypatch.setitem(sys.modules, "app_server", fake)
        sid = C.prepare_agent_prompt_session({"name": "巡检", "task_id": "prompt_1"})
        assert sid == "s5"
        assert calls["meta"][1]["source"] == "scheduled"
        assert calls["meta"][1]["scheduled_task_id"] == "prompt_1"


class TestSchedulerApi:
    def _client(self, monkeypatch):
        from flask import Flask
        import plugins.mcp_scheduler as m
        fake = types.ModuleType("app_server")
        fake._safety_guard = types.SimpleNamespace(check=lambda x: {"level": "safe", "matches": []})
        fake.require_token = lambda f: f
        fake.log_request = lambda *a, **k: (lambda f: f)
        monkeypatch.setitem(sys.modules, "app_server", fake)
        app = Flask("sched_api_test_update")
        app.register_blueprint(m.bp)
        return app.test_client()

    def test_create_overview_delete_agent_prompt_via_api(self, prompt_file, sched, monkeypatch):
        from flask import Flask
        import plugins.mcp_scheduler as m
        fake = types.ModuleType("app_server")
        fake._safety_guard = types.SimpleNamespace(check=lambda x: {"level": "safe", "matches": []})
        fake.require_token = lambda f: f
        fake.log_request = lambda *a, **k: (lambda f: f)
        monkeypatch.setitem(sys.modules, "app_server", fake)
        app = Flask("sched_api_test")
        app.register_blueprint(m.bp)
        client = app.test_client()
        r = client.post("/api/scheduler/create", json={
            "type": "agent_prompt", "name": "API 巡检", "prompt": "检查健康",
            "interval_sec": 300, "mode": "auto"})
        assert r.status_code == 201, r.get_data(as_text=True)
        body = r.get_json()
        tid = body["task"]["id"]
        ov = client.get("/api/scheduler/overview").get_json()
        payload = ov.get("data") or ov
        rows = [t for t in payload["tasks"] if t["name"] == "API 巡检"]
        assert rows and rows[0]["type"] == "agent_prompt"
        assert rows[0]["kind"] == "interval"
        assert "300" in rows[0]["schedule_text"]
        d = client.post("/api/scheduler/delete", json={"id": tid}).get_json()
        d = d.get("data") or d
        assert d.get("deleted") is True
        assert sched.get_task(tid) is None

    def test_create_agent_prompt_requires_prompt(self, prompt_file, sched, monkeypatch):
        from flask import Flask
        import plugins.mcp_scheduler as m
        fake = types.ModuleType("app_server")
        fake._safety_guard = types.SimpleNamespace(check=lambda x: {"level": "safe"})
        fake.require_token = lambda f: f
        fake.log_request = lambda *a, **k: (lambda f: f)
        monkeypatch.setitem(sys.modules, "app_server", fake)
        app = Flask("sched_api_test2")
        app.register_blueprint(m.bp)
        r = app.test_client().post("/api/scheduler/create", json={"type": "agent_prompt", "name": "x"})
        assert r.status_code == 400

    def test_update_detail_and_overview_fields(self, prompt_file, sched, monkeypatch):
        from agent.agent_prompt_tasks import get_agent_prompt_task
        client = self._client(monkeypatch)
        r = client.post("/api/scheduler/create", json={
            "type": "agent_prompt", "name": "UI 巡检", "prompt": "检查健康",
            "interval_sec": 300, "mode": "full"})
        assert r.status_code == 201, r.get_data(as_text=True)
        tid = r.get_json()["task"]["id"]
        # 详情接口给完整 prompt（列表只给摘要）
        d = client.get("/api/scheduler/agent-prompt/" + tid)
        assert d.status_code == 200
        payload = d.get_json()["data"]
        assert payload["task"]["prompt"] == "检查健康"
        assert payload["task"]["mode"] == "full"
        # 概览带出 mode / prompt_preview / session_id（B3 UI 字段）
        ov = client.get("/api/scheduler/overview").get_json()["data"]
        row = [t for t in ov["tasks"] if t["task_id"] == tid][0]
        assert row["mode"] == "full" and row["prompt_preview"] == "检查健康"
        assert row["session_id"] == ""
        # 更新：prompt / enabled / interval
        u = client.post("/api/scheduler/update", json={
            "id": tid, "prompt": "新的指令", "enabled": False, "interval_sec": 600})
        assert u.status_code == 200, u.get_data(as_text=True)
        body = u.get_json()
        assert body["ok"] is True and body["task"]["prompt"] == "新的指令"
        saved = get_agent_prompt_task(tid)
        assert saved["enabled"] is False and saved["interval_sec"] == 600
        assert sched.get_task(tid)["enabled"] is False
        # 编辑重建任务后执行器不丢（否则会变成 agent_prompt_runner_not_wired）
        assert sched.get_task(tid).get("runner") is not None
        assert sched.get_task(tid).get("prepare") is not None
        # 局部改 cron（interval → cron 切换，day_of_week 给 2）
        u2 = client.post("/api/scheduler/update", json={
            "id": tid, "hour": 7, "minute": 30, "day_of_week": 2})
        assert u2.status_code == 200, u2.get_data(as_text=True)
        saved = get_agent_prompt_task(tid)
        assert saved["cron"] == {"hour": 7, "minute": 30, "day_of_week": 2}
        assert "interval_sec" not in saved
        # 乐观锁：拿旧版本号再更新 → 409 version_conflict（文件不被改写）
        conflict = client.post("/api/scheduler/update", json={
            "id": tid, "expected_version": 1, "prompt": "stale"})
        assert conflict.status_code == 409, conflict.get_data(as_text=True)
        cbody = conflict.get_json()
        assert cbody.get("code") == "version_conflict" and cbody.get("current_version", 0) >= 2
        assert get_agent_prompt_task(tid)["prompt"] == "新的指令"
        # 未知任务 / 互斥排程 / 缺 id
        assert client.post("/api/scheduler/update", json={"id": "nope", "prompt": "x"}).status_code == 404
        assert client.post("/api/scheduler/update", json={"id": tid}).status_code == 400
        assert client.post("/api/scheduler/update", json={
            "id": tid, "interval_sec": 60, "hour": 1, "minute": 2}).status_code == 400
        assert client.post("/api/scheduler/update", json={"prompt": "x"}).status_code == 400
        assert client.get("/api/scheduler/agent-prompt/nope").status_code == 404
        client.post("/api/scheduler/delete", json={"id": tid})

    def test_configure_agent_prompt_syncs_persisted_file(self, prompt_file, sched, monkeypatch):
        from agent.agent_prompt_tasks import get_agent_prompt_task
        client = self._client(monkeypatch)
        r = client.post("/api/scheduler/create", json={
            "type": "agent_prompt", "name": "同步任务", "prompt": "p",
            "hour": 9, "minute": 5})
        assert r.status_code == 201, r.get_data(as_text=True)
        tid = r.get_json()["task"]["id"]
        # 按名启停：既改运行态，也写回 data/agent_prompt_tasks.json
        c = client.post("/api/scheduler/configure", json={"name": "同步任务", "enabled": False})
        assert c.status_code == 200, c.get_data(as_text=True)
        assert get_agent_prompt_task(tid)["enabled"] is False
        assert sched.get_task(tid)["enabled"] is False
        # 按名改时刻：持久化文件与运行态一致
        c2 = client.post("/api/scheduler/configure", json={
            "name": "同步任务", "hour": 8, "minute": 15})
        assert c2.status_code == 200, c2.get_data(as_text=True)
        saved = get_agent_prompt_task(tid)
        assert saved["cron"] == {"hour": 8, "minute": 15, "day_of_week": None}
        rt = sched.get_task(tid)
        assert rt["cron"]["hour"] == 8 and rt["cron"]["minute"] == 15

    def test_overview_carries_target_fields(self, prompt_file, sched, monkeypatch):
        client = self._client(monkeypatch)
        r = client.post("/api/scheduler/create", json={
            "type": "agent_prompt", "name": "目标会话任务", "prompt": "p",
            "interval_sec": 300, "target": "this_session", "target_session_id": "sess-A"})
        assert r.status_code == 201, r.get_data(as_text=True)
        tid = r.get_json()["task"]["id"]
        ov = client.get("/api/scheduler/overview").get_json()["data"]
        row = [t for t in ov["tasks"] if t["task_id"] == tid][0]
        assert row["target"] == "this_session" and row["target_session_id"] == "sess-A"
        u = client.post("/api/scheduler/update", json={"id": tid, "target": "new_session"})
        assert u.status_code == 200, u.get_data(as_text=True)
        ov2 = client.get("/api/scheduler/overview").get_json()["data"]
        row2 = [t for t in ov2["tasks"] if t["task_id"] == tid][0]
        assert row2["target"] == "new_session" and row2["target_session_id"] == ""
        client.post("/api/scheduler/delete", json={"id": tid})

    def test_history_filters_by_type_and_task_id(self, prompt_file, sched, monkeypatch):
        import agent.task_scheduler as ts
        ts.TASK_HISTORY_FILE.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
            {"task_id": "p1", "name": "A", "type": "agent_prompt", "status": "running"},
            {"task_id": "p2", "name": "B", "type": "agent_prompt", "status": "success"},
            {"task_id": "p1", "name": "A", "type": "agent_prompt", "status": "success"},
            {"task_id": "p1", "name": "A", "type": "python_func", "status": "success"},
        ]) + "\n", encoding="utf-8")
        client = self._client(monkeypatch)
        body = client.get("/api/scheduler/history?type=agent_prompt&task_id=p1&limit=10").get_json()
        rows = body["history"]
        assert [r["status"] for r in rows] == ["success", "running"]
        assert all(r["task_id"] == "p1" and r["type"] == "agent_prompt" for r in rows)
        # 不过滤 task_id 时其他任务也照旧可见
        all_rows = client.get("/api/scheduler/history?type=agent_prompt&limit=10").get_json()["history"]
        assert [r["task_id"] for r in all_rows] == ["p1", "p2", "p1"]

    def test_agent_prompt_rrule_api(self, prompt_file, sched, monkeypatch):
        from agent.agent_prompt_tasks import get_agent_prompt_task
        client = self._client(monkeypatch)
        r = client.post("/api/scheduler/create", json={
            "type": "agent_prompt", "name": "RRULE API", "prompt": "p",
            "rrule": "FREQ=DAILY;BYHOUR=9;BYMINUTE=30", "timezone": "Asia/Shanghai"})
        assert r.status_code == 201, r.get_data(as_text=True)
        tid = r.get_json()["task"]["id"]
        ov = client.get("/api/scheduler/overview").get_json()["data"]
        row = [t for t in ov["tasks"] if t["task_id"] == tid][0]
        assert row["kind"] == "rrule"
        assert row["rrule"].startswith("FREQ=DAILY") and row["timezone"] == "Asia/Shanghai"
        u = client.post("/api/scheduler/update", json={
            "id": tid, "rrule": "FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=0", "timezone": "UTC"})
        assert u.status_code == 200, u.get_data(as_text=True)
        assert get_agent_prompt_task(tid)["timezone"] == "UTC"
        u2 = client.post("/api/scheduler/update", json={"id": tid, "interval_sec": 600})
        assert u2.status_code == 200, u2.get_data(as_text=True)
        saved = get_agent_prompt_task(tid)
        assert "interval_sec" in saved and "rrule" not in saved and "timezone" not in saved
        client.post("/api/scheduler/delete", json={"id": tid})


class TestThisSessionTarget:
    """B3（2026-12-25）：target=this_session 投递回当前会话收件箱；new_session 仍是默认。"""

    def test_default_target_and_explicit_this_session(self, prompt_file, sched):
        from agent.agent_prompt_tasks import create_agent_prompt_task
        a = create_agent_prompt_task(name="默认目标", prompt="跑", interval_sec=60)
        assert a["ok"] and a["task"]["target"] == "new_session"
        assert a["task"].get("target_session_id", "") == ""
        b = create_agent_prompt_task(name="投递当前会话", prompt="继续", interval_sec=60,
                                     target="this_session", target_session_id="sess-abc")
        assert b["ok"], b
        assert b["task"]["target"] == "this_session" and b["task"]["target_session_id"] == "sess-abc"
        reg = sched.get_task(b["task"]["id"])
        assert reg and reg["target"] == "this_session" and reg["target_session_id"] == "sess-abc"

    def test_this_session_requires_session_id(self, prompt_file, sched):
        from agent.agent_prompt_tasks import create_agent_prompt_task
        r = create_agent_prompt_task(name="缺目标", prompt="x", interval_sec=60,
                                     target="this_session")
        assert r["ok"] is False and "target_session_id" in r["error"]
        r2 = create_agent_prompt_task(name="坏目标", prompt="x", interval_sec=60, target="bogus")
        assert r2["ok"] is False and "target" in r2["error"]
        r3 = create_agent_prompt_task(name="坏会话", prompt="x", interval_sec=60,
                                      target="this_session", target_session_id="../x")
        assert r3["ok"] is False and "target_session_id" in r3["error"]

    def test_update_switches_target(self, prompt_file, sched):
        from agent.agent_prompt_tasks import (create_agent_prompt_task, get_agent_prompt_task,
                                             update_agent_prompt_task)
        r = create_agent_prompt_task(name="切换目标", prompt="x", interval_sec=60,
                                     target="this_session", target_session_id="sess-A")
        tid = r["task"]["id"]
        u = update_agent_prompt_task(tid, target="new_session")
        assert u["ok"] and u["task"]["target"] == "new_session"
        assert u["task"].get("target_session_id", "") == ""
        assert sched.get_task(tid).get("target_session_id", "") == ""
        u2 = update_agent_prompt_task(tid, target="this_session", target_session_id="sess-B")
        assert u2["ok"] and u2["task"]["target_session_id"] == "sess-B"
        assert get_agent_prompt_task(tid)["target"] == "this_session"

    def test_prepare_this_session_returns_existing_session(self, monkeypatch):
        from plugins import chat as C
        seen = []
        mgr = types.SimpleNamespace(get_session=lambda sid: (seen.append(sid) or {"id": sid}))
        fake = types.ModuleType("app_server")
        fake._session_mgr = mgr
        monkeypatch.setitem(sys.modules, "app_server", fake)
        sid = C.prepare_agent_prompt_session({"name": "投", "task_id": "t1",
                                              "target": "this_session",
                                              "target_session_id": "sess-X"})
        assert sid == "sess-X" and seen == ["sess-X"]
        mgr2 = types.SimpleNamespace(get_session=lambda sid: None)
        fake._session_mgr = mgr2
        with pytest.raises(RuntimeError):
            C.prepare_agent_prompt_session({"name": "投", "target": "this_session",
                                            "target_session_id": "sess-missing"})

    def test_run_agent_prompt_task_delegates_this_session(self, monkeypatch):
        from plugins import chat as C
        called = {}
        monkeypatch.setattr(C, "_deliver_this_session", lambda task, sid: (called.update(task=task, sid=sid) or {"ok": True, "session_id": sid, "answer": "ok"}))
        res = C.run_agent_prompt_task({"prompt": "p", "target": "this_session",
                                       "target_session_id": "sess-Y"}, "sess-Y")
        assert res["ok"] is True and called["sid"] == "sess-Y"
        # new_session 默认仍走 run_workbench_turn（不碰收件箱）
        monkeypatch.setattr(C, "run_workbench_turn", lambda *a, **k: {"ok": True, "session_id": "s9", "answer": "ok"})
        res2 = C.run_agent_prompt_task({"prompt": "p"}, "s9")
        assert res2["ok"] is True and res2["session_id"] == "s9"

    def test_run_session_inbox_item_maps_workbench_result(self, monkeypatch):
        from plugins import chat as C
        monkeypatch.setattr(C, "run_workbench_turn", lambda *a, **k: {
            "ok": True, "session_id": k.get("session_id"), "answer": "inbox-ok", "rollover_to": ""})
        res = C._run_session_inbox_item({"prompt": "p", "session_id": "s-inbox",
                                         "mode": "auto", "raw_perm": "", "timeout_sec": 60})
        assert res["ok"] is True and res["answer"] == "inbox-ok" and res["session_id"] == "s-inbox"
