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

import pytest

from agent.alarms import sources as src


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(src, "CONFIG_PATH", str(tmp_path / "sources.json"))
    monkeypatch.setattr(src, "NOTIFY_LOG", str(tmp_path / "notifications.jsonl"))
    monkeypatch.setattr(src, "ASYNC_TASKS", str(tmp_path / "async_tasks.jsonl"))
    monkeypatch.setattr(src, "ZERO_TOKEN", str(tmp_path / "zero_token.json"))
    monkeypatch.setattr(src, "P5_DAILY", str(tmp_path / "shadow_daily.json"))
    return tmp_path


def _write(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_来源清单与缺省配置(env):
    names = [s["id"] for s in src.describe()]
    assert names == ["notify", "background", "zero_token", "p5"]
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


def test_配置只认已知来源与合法严重度(env):
    cfg = src.save_config({"notify": {"enabled": False, "min_severity": "bogus"},
                           "unknown": {"enabled": False}})
    assert cfg["notify"]["enabled"] is False
    assert cfg["notify"]["min_severity"] == "warning"
    assert "unknown" not in cfg
