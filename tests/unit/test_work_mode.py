"""工作模式（自动）状态模块单元测试（2026-12-27 Owner QuickNote #149）。"""
from __future__ import annotations

import pytest

from agent.context import plan_mode as PM
from agent.context import work_mode as W


@pytest.fixture(autouse=True)
def _root(tmp_path):
    W.set_root(str(tmp_path / "work_mode"))
    PM.set_root(str(tmp_path / "plan_mode"))
    yield
    W.set_root(None)
    PM.set_root(None)


SID = "wm-test-1"


def _todos(*statuses):
    return [{"content": "t%d" % i, "status": s} for i, s in enumerate(statuses)]


class TestDefaultAndToggle:
    def test_默认关_manual(self):
        st = W.get_state(SID)
        assert st["mode"] == "manual"
        assert W.is_auto(SID) is False
        assert W.system_directive(SID) == ""

    def test_开启自动后状态与指令(self):
        st = W.set_mode(SID, "auto")
        assert st["mode"] == "auto" and st["round"] == 0 and st["stop_reason"] == ""
        assert W.is_auto(SID) is True
        assert "[工作模式：自动]" in W.system_directive(SID)
        assert "todo_write" in W.system_directive(SID)

    def test_关闭后回到_manual_记停止原因(self):
        W.set_mode(SID, "auto")
        st = W.set_mode(SID, "manual")
        assert st["mode"] == "manual" and st["stop_reason"] == "toggled_off"
        assert W.is_auto(SID) is False

    def test_非法_mode_抛错(self):
        with pytest.raises(W.WorkModeError) as ei:
            W.set_mode(SID, "turbo")
        assert ei.value.code == "invalid_mode"

    def test_空会话_抛错(self):
        with pytest.raises(W.WorkModeError):
            W.get_state("")

    def test_坏状态文件按默认态(self, tmp_path):
        W.set_root(str(tmp_path / "wm-bad"))
        import os
        p = os.path.join(W.get_root(), W.session_key(SID) + ".json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write("{ 坏 JSON")
        assert W.get_state(SID)["mode"] == "manual"

    def test_delete_work_mode_清理状态(self):
        W.set_mode(SID, "auto")
        assert W.delete_work_mode(SID) is True
        assert W.get_state(SID)["mode"] == "manual"


class TestPlanModeExclusion:
    def test_计划模式开启时拒绝开启自动(self):
        PM.enter(SID)
        with pytest.raises(W.WorkModeError) as ei:
            W.set_mode(SID, "auto")
        assert ei.value.code == "plan_mode_active"
        assert W.is_auto(SID) is False

    def test_退出计划模式后可开启自动(self):
        PM.enter(SID)
        PM.exit(SID)
        assert W.set_mode(SID, "auto")["mode"] == "auto"


class TestDriver:
    def test_非自动模式不产生事件(self):
        assert W.after_turn(SID, "t1", todos=_todos("pending")) is None

    def test_有未完成待办则续跑(self):
        W.set_mode(SID, "auto")
        p = W.after_turn(SID, "t1", todos=_todos("completed", "in_progress", "pending"))
        assert p["auto_continue"] is True
        assert p["round"] == 1 and p["todo_total"] == 3 and p["todo_remaining"] == 2
        assert "自动模式" in p["next_prompt"] and "第 2/32 轮" in p["next_prompt"]
        assert p["stop_reason"] == ""

    def test_全部完成则停止_tasks_completed(self):
        W.set_mode(SID, "auto")
        p = W.after_turn(SID, "t1", todos=_todos("completed", "completed"))
        assert p["auto_continue"] is False
        assert p["stop_reason"] == "tasks_completed"
        assert W.get_state(SID)["stop_reason"] == "tasks_completed"

    def test_没有待办计划则停止_no_plan(self):
        W.set_mode(SID, "auto")
        p = W.after_turn(SID, "t1", todos=[])
        assert p["auto_continue"] is False and p["stop_reason"] == "no_plan"

    def test_同_turn_id_幂等不重复计数(self):
        W.set_mode(SID, "auto")
        W.after_turn(SID, "t1", todos=_todos("pending"))
        p = W.after_turn(SID, "t1", todos=_todos("pending"))
        assert p["round"] == 1
        p2 = W.after_turn(SID, "t2", todos=_todos("pending"))
        assert p2["round"] == 2

    def test_目标驱动已接管时不重复续跑(self):
        W.set_mode(SID, "auto")
        p = W.after_turn(SID, "t1", goal_auto_continue=True, todos=_todos("pending"))
        assert p["auto_continue"] is False
        assert "next_prompt" not in p

    def test_到轮次上限不再续跑(self, monkeypatch):
        monkeypatch.setattr(W, "MAX_AUTO_ROUNDS", 2)
        W.set_mode(SID, "auto")
        p1 = W.after_turn(SID, "t1", todos=_todos("pending"))
        assert p1["auto_continue"] is True and p1["round"] == 1
        p2 = W.after_turn(SID, "t2", todos=_todos("pending"))
        assert p2["auto_continue"] is False and p2["stop_reason"] == "max_rounds"
        assert p2["round"] == 2

    def test_追加新任务后重新续跑(self):
        W.set_mode(SID, "auto")
        W.after_turn(SID, "t1", todos=_todos("completed"))
        assert W.get_state(SID)["stop_reason"] == "tasks_completed"
        # 用户又加了新任务 ⇒ 清单里出现未完成项 ⇒ 继续自动推进
        p = W.after_turn(SID, "t2", todos=_todos("completed", "pending"))
        assert p["auto_continue"] is True and p["stop_reason"] == ""

    def test_关闭自动后不再产生事件(self):
        W.set_mode(SID, "auto")
        W.set_mode(SID, "manual")
        assert W.after_turn(SID, "t1", todos=_todos("pending")) is None
