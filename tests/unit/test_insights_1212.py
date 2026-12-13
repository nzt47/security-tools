"""观测摘要引擎（2026-12-12）：规则 / 抑制 / 空态 / 历史。

判据四件事：
  1. 有变化才输出（无变化 ⇒ items 空；币种不同不可比）；
  2. 抑制：同一 key 在 suppress_hours 内只出一次，过窗后再出；
  3. 每条都带 basis（来源/窗口/基准），供「依据」展开与事后回放；
  4. **历史入口只读**：history() 不读写抑制状态 ⇒ 点开历史不消费下一次提示。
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


class TestHistory:
    """最近 N 小时的历史（只读回放日志）"""

    @staticmethod
    def _log(tmp_path, rows):
        p = tmp_path / "log.jsonl"
        with p.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        return p

    def test_按窗口与叶子过滤_新的在前(self, tmp_path):
        now = 1_000_000.0
        p = self._log(tmp_path, [
            {"ts": now - 60, "leaf": "governance/board", "id": "a", "level": "info", "text": "新"},
            {"ts": now - 7200, "leaf": "governance/board", "id": "b", "level": "warn", "text": "旧"},
            {"ts": now - 30, "leaf": "panorama/health", "id": "c", "level": "info", "text": "别的叶子"},
            {"ts": now - 90 * 3600, "leaf": "governance/board", "id": "d", "level": "info", "text": "过窗"},
        ])
        out = I.history("governance/board", hours=24, now=now, log_path=p)
        assert [r["id"] for r in out["items"]] == ["a", "b"]
        assert out["total"] == 2

        every = I.history("", hours=24, now=now, log_path=p)
        assert [r["id"] for r in every["items"]] == ["c", "a", "b"], "不限叶子时按时间新旧排"

    def test_limit_与_truncated(self, tmp_path):
        now = 1_000_000.0
        rows = [{"ts": now - i, "leaf": "governance/board", "id": "x%d" % i,
                 "level": "info", "text": "t"} for i in range(10)]
        p = self._log(tmp_path, rows)
        out = I.history("governance/board", hours=24, limit=3, now=now, log_path=p)
        assert out["total"] == 10 and len(out["items"]) == 3 and out["truncated"] is True

    def test_坏行与缺文件都不抛(self, tmp_path):
        p = tmp_path / "log.jsonl"
        p.write_text("{not json}\n\n" + json.dumps({"ts": 1_000_000.0, "id": "ok", "text": "x"}) + "\n",
                     encoding="utf-8")
        out = I.history("", hours=24, now=1_000_001.0, log_path=p)
        assert [r["id"] for r in out["items"]] == ["ok"]
        missing = I.history("", hours=24, now=1_000_001.0, log_path=tmp_path / "nope.jsonl")
        assert missing["items"] == [] and missing["total"] == 0

    def test_历史不消费抑制状态(self, tmp_path):
        """关键判据：读过历史后，同一条仍能被 build() 正常弹出。"""
        now = 1_000_000.0
        rules = {"cost_legacy_calls": {"enabled": True, "leaf": "governance/board",
                                       "level": "info", "suppress_hours": 24}}
        state = tmp_path / "state.json"
        log = tmp_path / "log.jsonl"
        m = {"legacy_calls": 2}
        first = I.build("governance/board", now=now, metrics=m,
                        config_path=_cfg(tmp_path, rules), state_path=state, log_path=log)
        assert len(first["items"]) == 1

        hist = I.history("governance/board", hours=24, now=now + 60, log_path=log)
        assert len(hist["items"]) == 1 and state.exists(), "历史只读，不改抑制状态"

        # 早于窗口时仍被抑制 ⇒ 说明 history 没把状态顶掉
        again = I.build("governance/board", now=now + 120, metrics=m,
                        config_path=_cfg(tmp_path, rules), state_path=state, log_path=log)
        assert again["items"] == []


class TestHistoryRoute:
    """GET /api/cp/insights/history：参数夹紧 + 原样返回引擎读数"""

    @staticmethod
    def _client():
        from flask import Flask
        from agent.server_routes import routes_ui_panels as R
        app = Flask(__name__)
        R.register_routes(app, None)
        app.config["TESTING"] = True
        return app.test_client()

    def test_参数夹紧并返回引擎读数(self, monkeypatch):
        from agent.monitoring import insights as I
        seen = {}

        def fake(leaf, hours, limit):
            seen.update(leaf=leaf, hours=hours, limit=limit)
            return {"ok": True, "leaf": leaf, "hours": hours, "total": 1,
                    "items": [{"id": "x", "text": "t"}]}

        monkeypatch.setattr(I, "history", fake)
        resp = self._client().get(
            "/api/cp/insights/history?leaf=governance/board&hours=999&limit=9999")
        assert resp.status_code == 200
        assert resp.get_json()["items"][0]["id"] == "x"
        assert seen == {"leaf": "governance/board", "hours": 168.0, "limit": 500}

    def test_非法参数回落默认值(self, monkeypatch):
        from agent.monitoring import insights as I
        seen = {}

        def fake(leaf, hours, limit):
            seen.update(leaf=leaf, hours=hours, limit=limit)
            return {"ok": True, "items": []}

        monkeypatch.setattr(I, "history", fake)
        resp = self._client().get("/api/cp/insights/history?hours=abc&limit=xyz")
        assert resp.status_code == 200
        assert seen == {"leaf": "", "hours": 24.0, "limit": 100}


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
# ── 归属：叶子的哪个 TAB（2026-12-13）────────────────────────────

def test_每条带面板与页签与app内深链(tmp_path):
    """摘要必须说清"是哪个叶子的哪个 TAB"，并给出 app 内深链（不是只有一句话）。"""
    rules = {"cost_daily_change": dict(COST_RULE, tab="roi")}
    m = {"today_cents": 200.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    item = _run(tmp_path, rules, m)["items"][0]
    assert item["panel"] == "governance/board"
    assert item["tab"] == "roi"
    assert item["link"] == "#/workbench?panel=governance%2Fboard&tab=roi"


def test_CI深链指向告警页签且外部地址另存(tmp_path):
    """CI 的读数在健康页「告警」页签；GitHub 那次 run 只能当 external（点进去是外部站）。"""
    rules = {"ci_consecutive_red": {"enabled": True, "leaf": "panorama/health",
                                    "tab": "alerts", "level": "critical", "suppress_hours": 1}}
    m = {"consecutive_failures": 3, "latest_at": "2026-12-13T05:00:00Z",
         "latest_url": "https://github.com/x/y/actions/runs/1"}
    item = _run(tmp_path, rules, m, leaf="panorama/health")["items"][0]
    assert item["tab"] == "alerts"
    assert item["link"] == "#/workbench?panel=panorama%2Fhealth&tab=alerts"
    assert item["external"] == "https://github.com/x/y/actions/runs/1"


def test_没配页签时深链只到叶子(tmp_path):
    rules = {"cost_daily_change": COST_RULE}          # 没有 tab
    m = {"today_cents": 200.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    item = _run(tmp_path, rules, m)["items"][0]
    assert item["tab"] == ""
    assert item["link"] == "#/workbench?panel=governance%2Fboard"


def test_回放日志也带页签(tmp_path):
    """历史入口回看时同样要能说清是哪个 TAB（否则 24h 后又是一句无归属的话）。"""
    rules = {"cost_daily_change": dict(COST_RULE, tab="roi")}
    m = {"today_cents": 200.0, "today_currency": "CNY",
         "yesterday_cents": 100.0, "yesterday_currency": "CNY"}
    _run(tmp_path, rules, m)
    rows = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert rows[0]["panel"] == "governance/board"
    assert rows[0]["tab"] == "roi"
    assert rows[0]["link"].endswith("tab=roi")

def test_已置0时不再提示可放行(tmp_path):
    """闸门已置 0（正式裁剪）⇒ "可按 §29 置 SHADOW=0" 就成了催办一件已完成的事。

    台账会一直满足 ready（历史行不会消失），所以判据必须读**当前开关**；
    读不到开关（None）时保持旧行为（宁可多提醒一次）。
    """
    rules = {"shadow_ready": {"enabled": True, "leaf": "governance/board",
                              "level": "info", "suppress_hours": 1}}
    # 三种情形各用独立目录：抑制状态按 rule id 落在 tmp 里，共用目录会让第三个断言
    # 被前一次的抑制窗口吃掉（本用例第一版就是这么红的）。
    dirs = []
    for name in ("armed", "enforced", "unknown"):
        d = tmp_path / name
        d.mkdir()
        dirs.append(d)
    armed, enforced, unknown = dirs
    out = _run(armed, rules, {"observations": 20, "counterexample": 0,
                              "ready": True, "shadow_enabled": True})
    assert len(out["items"]) == 1
    assert "置 SHADOW=0" in out["items"][0]["text"]
    # 已置 0：不再输出（提示的是"可以开"，而它已经开了）
    assert _run(enforced, rules, {"observations": 20, "counterexample": 0,
                                  "ready": True, "shadow_enabled": False})["items"] == []
    # 读不到开关：保持旧行为（仍然提醒一次）
    assert len(_run(unknown, rules, {"observations": 20, "counterexample": 0,
                                     "ready": True, "shadow_enabled": None})["items"]) == 1
