"""消息中心 · 平台来源（A 档四类）单测

锁死：
  1. 四类来源只读既有落盘，产出候选行（kind/severity/key 稳定）；
  2. 关闭的来源不读、且它的旧告警走 keep（不能把"关掉"当"已恢复"）；
  3. 读不到（源不可用）也走 keep，不编假告警；
  4. min_severity 生效（默认 warning ⇒ info 不进铃铛）；
  5. 开关配置落 data/alarms_sources.json，坏文件回落缺省。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from agent.alarms import sources as src


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(src, "CONFIG_PATH", str(tmp_path / "sources.json"))
    monkeypatch.setattr(src, "NOTIFY_LOG", str(tmp_path / "notifications.jsonl"))
    monkeypatch.setattr(src, "ASYNC_TASKS", str(tmp_path / "async_tasks.jsonl"))
    monkeypatch.setattr(src, "ZERO_TOKEN", str(tmp_path / "zero_token.json"))
    monkeypatch.setattr(src, "P5_DAILY", str(tmp_path / "shadow_daily.json"))
    monkeypatch.setattr(src, "APPROVAL_RECORDS", str(tmp_path / "approvals.jsonl"))
    monkeypatch.setattr(src, "FEEDBACK_DB", str(tmp_path / "feedback.db"))
    monkeypatch.setattr(src, "SUBAGENT_RUNS", str(tmp_path / "subagent_runs.json"))
    return tmp_path


def _write(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_来源清单与缺省配置(env):
    names = [s["id"] for s in src.describe()]
    assert names == ["notify", "background", "zero_token", "p5",
                    "approval", "feedback", "subagent", "compression"]
    assert all(s["enabled"] for s in src.describe())
    assert all(s["min_severity"] == "warning" for s in src.describe())


def test_notify_只收_warn_error_且去重稳定(env):
    _write(src.NOTIFY_LOG, [
        {"level": "info", "title": "普通", "message": "看看就好"},
        {"level": "warn", "title": "任务超时", "message": "第 2 轮超时", "tool": "delegate"},
        {"level": "error", "title": "任务失败", "message": "E_X"},
        {"level": "error", "title": "任务失败", "message": "E_X"},  # 同一条重复出现
    ])
    rows = src.notify_rows()
    assert len(rows) == 2, "info 不进铃铛；完全相同的两条折叠成一条"
    by_title = {r["title"]: r for r in rows}
    assert by_title["[自主运行] 任务超时"]["severity"] == "warning"
    assert by_title["[自主运行] 任务失败"]["severity"] == "critical"
    keys = [r["key"] for r in rows]
    assert all(k.startswith("ops.notify.") for k in keys)


def test_关闭的来源不读且旧告警走_keep(env):
    _write(src.NOTIFY_LOG, [{"level": "error", "title": "炸了", "message": "E"}])
    src.save_config({"notify": {"enabled": False}})
    rows, unusable = src.read_rows()
    assert rows == [] and "notify" in unusable
    # 其它来源在本 fixture 里也没有落盘（= 不可用）⇒ 它们的旧告警同样 keep；
    # 关键判据是"关掉/不可用来源的键被保留，且不误伤非平台来源的键"
    kept = src.keep_keys(unusable, ["ops.notify.abcdef123456", "ops.p5.2026-12-01", "rule.x"])
    assert "ops.notify.abcdef123456" in kept and "rule.x" not in kept


def test_源不可用不编告警(env, monkeypatch):
    def boom():
        raise OSError("磁盘炸了")

    monkeypatch.setitem(src._READERS, "notify", boom)
    rows, unusable = src.read_rows()
    assert "notify" in unusable
    assert all(r["kind"] != "notify" for r in rows)


def test_最小严重度过滤(env):
    _write(src.NOTIFY_LOG, [{"level": "warn", "title": "w", "message": "m"}])
    src.save_config({"notify": {"min_severity": "critical"}})
    rows, _ = src.read_rows()
    assert all(r["kind"] != "notify" for r in rows), "warning 低于 critical 上限 ⇒ 不上报"


def test_后台任务只看失败且同_id最新胜(env):
    _write(src.ASYNC_TASKS, [
        {"task_id": "t1", "status": "running", "name": "跑着"},
        {"task_id": "t1", "status": "failed", "name": "跑着", "error": "E_TIMEOUT"},
        {"task_id": "t2", "status": "done", "name": "完成"},
    ])
    rows = src.background_rows()
    assert [r["key"] for r in rows] == ["ops.background.t1"]
    assert rows[0]["severity"] == "warning" and "E_TIMEOUT" in rows[0]["detail"]


def test_零token待处理为空不出告警(env):
    with open(src.ZERO_TOKEN, "w", encoding="utf-8") as handle:
        json.dump({"date": "2026-12-02", "keys": []}, handle)
    assert src.zero_token_rows() == []
    with open(src.ZERO_TOKEN, "w", encoding="utf-8") as handle:
        json.dump({"date": "2026-12-02", "keys": ["a", "b"]}, handle)
    rows = src.zero_token_rows()
    assert len(rows) == 1 and rows[0]["severity"] == "warning"


def test_P5_有差异的日期才报(env):
    with open(src.P5_DAILY, "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "days": {
            "2026-11-30": {"compared": {"s1": 3}, "diff": {}},
            "2026-12-01": {"compared": {"s1": 3}, "diff": {"s1": {"count": 2}}},
        }}, handle)
    rows = src.p5_rows()
    assert [r["key"] for r in rows] == ["ops.p5.2026-12-01"]
    assert rows[0]["severity"] == "critical"


def test_配置坏文件回落缺省(env):
    with open(src.CONFIG_PATH, "w", encoding="utf-8") as handle:
        handle.write("{not json")
    cfg = src.load_config()
    assert set(cfg) == set(src.SOURCE_IDS)
    assert all(cfg[k]["enabled"] for k in cfg)


# ════════════════════════════════════════════════════════════
#  B 档四类（2026-12-03）：审批只提醒 / 反馈待处理 / 子代理失败 / 压缩失败
# ════════════════════════════════════════════════════════════


def _approval(state, when, *, origin="", object_type="tool_call"):
    payload = {"origin": origin} if origin else {}
    return {"record_id": "appr-x", "object_type": object_type, "state": state,
            "created_at": when.strftime("%Y-%m-%dT%H:%M:%S"), "payload": payload}


def test_审批只提醒_24h内且排除对话内(env):
    now = datetime.now()
    _write(src.APPROVAL_RECORDS, [
        _approval("pending_review", now - timedelta(hours=1)),
        _approval("pending_review", now - timedelta(hours=2), origin="inline_chat"),
        _approval("pending_review", now - timedelta(days=3)),
        _approval("approved", now - timedelta(minutes=5)),
    ])
    rows = src.approval_rows()
    assert len(rows) == 1, "聚合一条；过期的 / 对话内弹过的 / 已裁决的都不算待办"
    row = rows[0]
    assert row["key"] == "ops.approval.pending" and row["kind"] == "approval"
    assert "1 条待办" in row["title"] and "只提醒" in row["detail"]


def test_审批台账缺失不编告警(env):
    assert src.approval_rows() == []


def test_审批提醒跟随_APPROVAL_RECORDS_PATH(tmp_path, monkeypatch):
    """消息中心与审批收件箱必须是**同一个文件**（2026-12-12 幽灵待办实伤）。

    实伤：.env 把 APPROVAL_RECORDS_PATH 指到 agent/data/...，服务端（含收件箱）
    读写那一份；而本模块写死 data/... ⇒ 消息中心报 1 条待审批、收件箱永远看不到。
    """
    monkeypatch.setattr(src, "CONFIG_PATH", str(tmp_path / "sources.json"))
    default_file = tmp_path / "default.jsonl"
    monkeypatch.setattr(src, "APPROVAL_RECORDS", str(default_file))
    # 让"是否被显式覆盖"的判定看到这两个是同一个默认值 ⇒ 走 env 解析分支
    monkeypatch.setattr(src, "_DEFAULT_APPROVAL_RECORDS", str(default_file))
    _write(default_file, [_approval("pending_review", datetime.now() - timedelta(hours=1))])

    other = tmp_path / "agent_data.jsonl"
    monkeypatch.setenv("APPROVAL_RECORDS_PATH", str(other))
    assert src.approval_rows() == [], "env 指向的文件里没有待办 ⇒ 不许报默认文件里的单"

    _write(other, [_approval("pending_review", datetime.now() - timedelta(hours=2))])
    rows = src.approval_rows()
    assert len(rows) == 1 and "1 条待办" in rows[0]["title"]
    assert rows[0]["source"].endswith("agent_data.jsonl"), "来源要写真实读面"


def _make_feedback_db(path, rows):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE feedback (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " feedback_id TEXT, feedback_type TEXT, comment TEXT,"
                " status TEXT, created_at REAL)")
    con.executemany("INSERT INTO feedback (feedback_id, feedback_type, comment, status,"
                    " created_at) VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_反馈只看pending且逐条成行(env):
    _make_feedback_db(src.FEEDBACK_DB, [
        ("f-1", "suggestion", "建议一", "pending", 3.0),
        ("f-2", "dislike", "不满意", "pending", 2.0),
        ("f-3", "suggestion", "已处理", "resolved", 1.0),
    ])
    rows = src.feedback_rows()
    assert [r["key"] for r in rows] == ["ops.feedback.f-1", "ops.feedback.f-2"]
    assert all(r["kind"] == "feedback" and r["severity"] == "warning" for r in rows)
    assert rows[0]["detail"] == "建议一"


def test_反馈库不存在不是源故障(env):
    assert src.feedback_rows() == [], "还没人提过反馈 = 空，不是 keep"


def test_子代理只看近期failed(env):
    now = datetime.now(timezone.utc)
    with open(src.SUBAGENT_RUNS, "w", encoding="utf-8") as handle:
        json.dump({"runs": [
            {"run_id": "r-boom", "subagent": "sub-1", "status": "failed",
             "started_at": now.isoformat(), "reason": "E_TOOL"},
            {"run_id": "r-done", "status": "done", "started_at": now.isoformat()},
            {"run_id": "r-old", "status": "failed",
             "started_at": (now - timedelta(hours=10)).isoformat()},
        ]}, handle)
    rows = src.subagent_rows()
    assert [r["key"] for r in rows] == ["ops.subagent.r-boom"]
    assert "E_TOOL" in rows[0]["detail"]


def test_压缩失败按会话只报最新一条(env):
    from agent.context import compaction_log

    compaction_log.reset()
    try:
        compaction_log.record("s1", ok=False, reason="empty_summary", messages=5)
        compaction_log.record("s1", ok=False, reason="error", messages=6)
        compaction_log.record("s2", ok=True)
        rows = src.compression_rows()
        assert [r["key"] for r in rows] == ["ops.compression.s1"]
        assert "执行异常" in rows[0]["detail"], "报的是该会话最新一次失败原因"
        assert "事件型" in rows[0]["detail"], "进程重启即空，不许说成已恢复"
    finally:
        compaction_log.reset()


def test_配置只认已知来源与合法严重度(env):
    cfg = src.save_config({"notify": {"enabled": False, "min_severity": "bogus"},
                           "unknown": {"enabled": False}})
    assert cfg["notify"]["enabled"] is False
    assert cfg["notify"]["min_severity"] == "warning"
    assert "unknown" not in cfg
