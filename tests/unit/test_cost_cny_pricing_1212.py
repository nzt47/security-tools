"""DeepSeek 人民币计价（2026-12-12）：官方价目 / 高峰空闲 / 币种账单 / 修正事件。

钉住四件事：
  1. 官方人民币价目进表（含**缓存命中价**，与 USD 表的 1/10 比例近似区分开）；
  2. 高峰时段按**北京时间**判（周一至周五 9-12 / 14-18），空闲价 = 高峰一半；
  3. cost 事件带 currency + cost_cents（真实账单），USD 与 CNY **不混加**；
  4. 历史修正事件 append-only、按日幂等，不改写既有 cost 事件。
"""

from __future__ import annotations

import json

import pytest

from agent.observability import utc as U


PEAK = "2026-12-14T10:00:00+08:00"      # 周一 10:00（北京）= 高峰
OFFPEAK = "2026-12-14T20:00:00+08:00"   # 同日 20:00 = 空闲


class TestOfficialCnyPrices:
    def test_价目表与官方页一致(self):
        from agent.model_router.cost_tracker import CNY_PRICING_VERSION, cny_prices
        p = cny_prices("deepseek-flash")
        assert p["sku"] == "deepseek-flash"
        assert p["version"] == CNY_PRICING_VERSION
        assert p["peak"]["input_miss"] == pytest.approx(0.002)    # 2 元 / M
        assert p["peak"]["input_hit"] == pytest.approx(0.00004)   # 0.04 元 / M
        assert p["peak"]["output"] == pytest.approx(0.008)        # 8 元 / M
        assert p["offpeak"]["input_miss"] == pytest.approx(0.001)
        assert p["offpeak"]["output"] == pytest.approx(0.004)

    def test_旧模型名按Flash计价(self):
        from agent.model_router.cost_tracker import cny_priced_model
        assert cny_priced_model("deepseek-chat") == "deepseek-flash"
        assert cny_priced_model("deepseek/deepseek-flash") == "deepseek-flash"
        assert cny_priced_model("gpt-4") == ""      # 不在人民币价目内，不臆造

    def test_人民币价不是美元价的换算(self):
        """人民币价目按官方元价；USD 表是另一套（anchor 用），两者不互相换算。"""
        usd = U.price_usd_per_1k("deepseek-flash")
        assert usd["input"] == pytest.approx(0.00028)   # USD/M 0.28，仍保留给锚定指数
        assert U.bill_cost("deepseek-flash", tokens_in=1000, ts=PEAK)["currency"] == "CNY"


class TestPricingPeriod:
    def test_高峰窗口按北京时间(self):
        assert U.pricing_period("2026-12-14T09:00:00+08:00")["period"] == "peak"
        assert U.pricing_period("2026-12-14T11:59:00+08:00")["period"] == "peak"
        assert U.pricing_period("2026-12-14T12:00:00+08:00")["period"] == "offpeak"
        assert U.pricing_period("2026-12-14T13:59:00+08:00")["period"] == "offpeak"
        assert U.pricing_period("2026-12-14T14:00:00+08:00")["period"] == "peak"
        assert U.pricing_period("2026-12-14T18:00:00+08:00")["period"] == "offpeak"

    def test_周末全天空闲(self):
        assert U.pricing_period("2026-12-19T10:00:00+08:00")["period"] == "offpeak"

    def test_法定节假日按DSH表全天空闲(self):
        """2025–2027 中国法定节假日表（与 DSH dsh-window-cost 内置表一致）⇒ 全天空闲。"""
        for ts in ("2026-01-01T10:00:00+08:00",
                   "2026-02-17T10:00:00+08:00",   # 春节 2026-02-15..02-23
                   "2026-04-06T15:00:00+08:00",
                   "2026-05-04T10:00:00+08:00",
                   "2026-06-19T10:00:00+08:00",
                   "2026-09-25T10:00:00+08:00",
                   "2026-10-01T10:00:00+08:00"):
            p = U.pricing_period(ts)
            assert p["period"] == "offpeak", ts
            assert p["holiday"] is True, ts
        # 表覆盖 2025 与 2027 两端
        assert U.pricing_period("2025-01-28T09:00:00+08:00")["period"] == "offpeak"
        assert U.pricing_period("2027-10-07T17:59:00+08:00")["period"] == "offpeak"
        # 普通工作日仍高峰，节后第一天恢复高峰，非节假日 holiday=False
        assert U.pricing_period("2026-10-08T10:00:00+08:00")["period"] == "peak"
        assert U.pricing_period("2026-12-14T10:00:00+08:00")["holiday"] is False

    def test_UTC时间戳先换算到北京时间(self):
        # 02:00Z = 10:00 北京（周一）⇒ 高峰；10:00Z = 18:00 北京 ⇒ 空闲
        assert U.pricing_period("2026-12-14T02:00:00Z")["period"] == "peak"
        assert U.pricing_period("2026-12-14T10:00:00Z")["period"] == "offpeak"

    def test_无法解析按高峰且标注(self):
        p = U.pricing_period("not-a-time")
        assert p["period"] == "peak" and p["basis"] == "unparsed_peak"

    def test_epoch秒也认(self):
        import datetime as _dt
        ts = _dt.datetime(2026, 12, 14, 10, 0, tzinfo=_dt.timezone(_dt.timedelta(hours=8)))
        assert U.pricing_period(ts.timestamp())["period"] == "peak"


class TestBillCost:
    def test_账单单位是元分(self):
        b = U.bill_cost("deepseek-flash", tokens_in=1000, tokens_out=100, ts=PEAK)
        expected = (1000 / 1000 * 0.002 + 100 / 1000 * 0.008) * 100
        assert b["currency"] == "CNY"
        assert b["cost_cents"] == pytest.approx(expected)
        assert b["pricing_period"] == "peak"
        assert b["price_source"] == "deepseek_official_cny"

    def test_空闲正好是高峰一半(self):
        p = U.bill_cost("deepseek-flash", tokens_in=1000, tokens_out=100, ts=PEAK)
        o = U.bill_cost("deepseek-flash", tokens_in=1000, tokens_out=100, ts=OFFPEAK)
        assert p["cost_cents"] == pytest.approx(o["cost_cents"] * 2)

    def test_节假日高峰时段按空闲价计费(self):
        b = U.bill_cost("deepseek-flash", tokens_in=1000, tokens_out=100,
                        ts="2026-10-01T10:00:00+08:00")
        o = U.bill_cost("deepseek-flash", tokens_in=1000, tokens_out=100, ts=OFFPEAK)
        assert b["pricing_period"] == "offpeak"
        assert b["cost_cents"] == pytest.approx(o["cost_cents"])

    def test_命中按官方命中价而不是十分之一近似(self):
        b = U.bill_cost("deepseek-flash", tokens_in=10000, tokens_out=0,
                        prompt_cache_hit_tokens=9000,
                        prompt_cache_miss_tokens=1000, ts=PEAK)
        expected = (9000 / 1000 * 0.00004 + 1000 / 1000 * 0.002) * 100
        assert b["cost_cents"] == pytest.approx(expected)
        assert b["billable_input_tokens"] == 10000   # 人民币路径按真值全额，不再打 1/10 折

    def test_非人民币模型仍走美元(self):
        b = U.bill_cost("gpt-4", tokens_in=1000, tokens_out=100, ts=PEAK)
        assert b["currency"] == "USD"
        assert b["cost_cents"] == pytest.approx((0.03 + 0.006) * 100)

    def test_回滚开关关掉回落美元价目(self, monkeypatch):
        monkeypatch.setenv("CP_UTC_CNY_PRICING", "0")
        b = U.bill_cost("deepseek-flash", tokens_in=1000, tokens_out=100, ts=PEAK)
        assert b["currency"] == "USD"
        assert b["price_source"] == "model_costs_usd"


class TestEventCurrency:
    def _record(self, tmp_path, **kw):
        from agent.observability.events import EventStore
        store = EventStore(str(tmp_path / "events" / "events.jsonl"))
        kw.setdefault("model", "deepseek-flash")
        kw.setdefault("source", "chat")
        kw.setdefault("interaction_id", "i-cny")
        return U.record_cost(store=store, **kw)

    def test_事件带币种与真实账单(self, tmp_path):
        env = self._record(tmp_path, tokens_in=15097, tokens_out=180,
                           prompt_cache_hit_tokens=0,
                           prompt_cache_miss_tokens=15097, ts=PEAK)
        p = env.payload
        assert p["currency"] == "CNY"
        assert p["pricing_period"] == "peak"
        assert p["cost_cents"] == pytest.approx((15097 / 1000 * 0.002
                                                 + 180 / 1000 * 0.008) * 100)
        assert p["pricing_version"] == "deepseek_cny_2026-12"
        # 归一化指数（USD 锚定）保持原口径，不被人民币账单改写
        assert p["cost_normalized_cents"] > 0

    def test_历史事件无币种字段时按旧USD口径计入(self, tmp_path):
        """2026-12-12 之前的事件没有 currency/cost_cents ⇒ 不计账单，只计 legacy_cost_calls。

        旧金额是「anchor=gpt-4 × 兜底价」的估值（实测虚高 ~36 倍），当真实账单会把日成本
        算大几十倍；记 0 又会让历史日显示「没花钱」。两者都不行 ⇒ 不进币种桶、如实报条数；
        真实金额在 cost.correction 事件里。归一化指数照旧累计，历史趋势不断档。
        """
        d = tmp_path / "events"
        d.mkdir(parents=True, exist_ok=True)
        legacy = {"event_id": "e-old", "ts": "2026-12-11T10:00:00+08:00",
                  "type": "cost", "actor": "auto", "correlation_id": "c-old",
                  "payload": {"model": "deepseek-flash", "tokens_in": 1000,
                              "tokens_out": 100, "cost_raw_cents": 12.5,
                              "cost_normalized_cents": 30.0}}
        (d / "events-2026-12-11.jsonl").write_text(
            json.dumps(legacy, ensure_ascii=False) + chr(10), encoding="utf-8")
        row = U.utc_daily("2026-12-11", directory=str(d))
        # 旧口径金额是「虚高的估值」，不能当真实账单 ⇒ 不计入任何币种桶，只记数
        assert row["cost_cents_by_currency"] == {}
        assert row["cost_currency"] == ""
        assert row["cost_cents"] == pytest.approx(0.0)
        assert row["cost_legacy_calls"] == 1
        # 归一化指数（USD 锚定）仍照旧累计，历史趋势不断档
        assert row["cost_normalized_cents"] == pytest.approx(30.0)

    def test_日聚合按币种分桶(self, tmp_path):
        self._record(tmp_path, tokens_in=1000, tokens_out=100, ts=PEAK)
        row = U.utc_daily("2026-12-14", directory=str(tmp_path / "events"))
        assert row["cost_cents_by_currency"].get("CNY", 0) > 0
        assert row["cost_currency"] == "CNY"
        assert row["cost_cents"] == pytest.approx(row["cost_cents_by_currency"]["CNY"])


class TestCorrectionEvent:
    def _load_script(self):
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parents[2] / "scripts" / "append_cost_correction.py"
        spec = importlib.util.spec_from_file_location("append_cost_correction", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_按日幂等且不改写历史(self, tmp_path, monkeypatch):
        from agent.observability import events as ev
        from agent.observability.events import EventStore

        store_path = tmp_path / "events" / "events.jsonl"
        store_path.parent.mkdir(parents=True, exist_ok=True)
        cost_env = {
            "event_id": "e-cost-1", "ts": PEAK, "type": "cost", "actor": "auto",
            "correlation_id": "c1",
            "payload": {"model": "deepseek-flash", "tokens_in": 1000,
                        "tokens_out": 100, "cost_normalized_cents": 500.0},
        }
        store_path.write_text(json.dumps(cost_env, ensure_ascii=False) + "\n",
                              encoding="utf-8")
        # 2026-12-15：EventStore 构造时默认会跨日归档（PEAK 是 12-14，今天是 12-15 ⇒
        # events.jsonl 立刻被移进 events-2026-12-14.jsonl，本用例读活动文件就会 404）。
        # 本用例只测修正事件的幂等/append-only，用 archive=False 隔离归档时机。
        store = EventStore(str(store_path), archive=False)
        monkeypatch.setattr(ev, "get_event_store", lambda: store)
        mod = self._load_script()
        monkeypatch.setattr(mod, "_events_dir", lambda: store_path.parent)

        mod.main([])                # 干跑：不写
        rows = [json.loads(l) for l in store_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert not [r for r in rows if r.get("type") == "cost.correction"]

        mod.main(["--apply"])       # 第一次写
        mod.main(["--apply"])       # 第二次：幂等
        rows = [json.loads(l) for l in store_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        corrections = [r for r in rows if r.get("type") == "cost.correction"]
        assert len(corrections) == 1
        payload = corrections[0]["payload"]
        assert payload["ledger_currency"] == "USD"
        assert payload["recalculated_currency"] == "CNY"
        assert payload["recalculated_cost_cents"] == pytest.approx(0.28)  # 1000 输入 + 100 输出
        # 历史 cost 事件原样保留（append-only）
        assert [r for r in rows if r.get("type") == "cost"][0]["payload"]["cost_normalized_cents"] == 500.0
