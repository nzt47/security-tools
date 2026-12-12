"""观测摘要引擎（2026-12-12）：规则 / 抑制 / 空态。

判据三件事：
  1. 有变化才输出（无变化 ⇒ items 空；币种不同不可比）；
  2. 抑制：同一 key 在 suppress_hours 内只出一次，过窗后再出；
  3. 每条都带 basis（来源/窗口/基准），供「依据」展开与事后回放。
"""
from __future__ import annotations

import json

import pytest

from agent.monitoring import insights as I


def _cfg(tmp_path, rules):
    p = tmp_path / "cfg.yaml"
    lines = ["version: 1", "rules:"]
    for rid, data in rules.items():
        lines.append("  %s:" % rid)
        for k, v in data.items():
            if isinstance(v, bool):
                v = "true" if v else "false"
            lines.append("    %s: %s" % (k, v))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _run(tmp_path, rules, metrics, leaf="governance/board", now=1_000_000.0):
    return I.build(leaf, now=now, metrics=metrics,
                   config_path=_cfg(tmp_path, rules),
                   state_path=tmp_path / "state.json",
                   log_path=tmp_path / "log.jsonl")


COST_RULE = {"enabled": True, "leaf": "governance/board", "level": "info",
             "threshold_pct": 30, "suppress_hours": 12}


def test_成本变化超阈值才报(tmp_path):
    m = {"today_cents": 130.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    out = _run(tmp_path, {"cost_daily_change": COST_RULE}, m)
    assert len(out["items"]) == 1
    item = out["items"][0]
    assert item["kind"] == "fact" and "30%" in item["text"]
    assert item["basis"]["currency"] == "CNY"

    m2 = dict(m, today_cents=110.0)          # +10% < 阈值
    out2 = _run(tmp_path, {"cost_daily_change": COST_RULE}, m2, now=2_000_000.0)
    assert out2["items"] == []


def test_币种不同不可比(tmp_path):
    m = {"today_cents": 999.0, "today_currency": "CNY",
         "yesterday_cents": 1.0, "yesterday_currency": "USD"}
    assert _run(tmp_path, {"cost_daily_change": COST_RULE}, m)["items"] == []


def test_抑制窗口内只出一次_过窗再出(tmp_path):
    rules = {"cost_daily_change": dict(COST_RULE, suppress_hours=6)}
    m = {"today_cents": 200.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    first = _run(tmp_path, rules, m, now=1_000_000.0)
    assert len(first["items"]) == 1
    again = _run(tmp_path, rules, m, now=1_000_000.0 + 3600)
    assert again["items"] == []
    later = _run(tmp_path, rules, m, now=1_000_000.0 + 7 * 3600)
    assert len(later["items"]) == 1


def test_空叶子不输出(tmp_path):
    rules = {"cost_daily_change": dict(COST_RULE, leaf="panorama/health")}
    m = {"today_cents": 200.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    assert _run(tmp_path, rules, m, leaf="governance/board")["items"] == []


def test_CI连续失败与反例(tmp_path):
    rules = {
        "ci_consecutive_red": {"enabled": True, "leaf": "panorama/health",
                               "level": "critical", "suppress_hours": 1},
        "shadow_counterexample": {"enabled": True, "leaf": "governance/board",
                                  "level": "warn", "suppress_hours": 6},
    }
    m = {"latest_conclusion": "failure", "consecutive_failures": 3,
         "latest_at": "2026-12-12T10:00:00Z", "latest_url": "https://x/y",
         "counterexample": 2, "observations": 10, "ready": False}
    health = _run(tmp_path, rules, m, leaf="panorama/health")
    assert health["items"][0]["level"] == "critical"
    assert "连续 3 次" in health["items"][0]["text"]
    board = _run(tmp_path, rules, m, leaf="governance/board")
    assert board["items"][0]["kind"] == "counterexample"


def test_输出带snapshot与回放日志(tmp_path):
    rules = {"cost_daily_change": COST_RULE}
    m = {"today_cents": 200.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    out = _run(tmp_path, rules, m)
    assert len(out["snapshot_id"]) == 12
    rows = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert rows and rows[0]["id"] == "cost_daily_change" and rows[0]["leaf"] == "governance/board"
