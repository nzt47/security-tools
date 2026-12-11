"""成本口径修复（2026-12-12）：DeepSeek 价目 + usage 真值 + 缓存拆分。

背景：sess_20261210_200110_ded0546f 用 4.2M 累计输入，面板显示 0.62（USD，占位价、不折缓存），
事件台账却按 gpt-4 锚价 + 无缓存折记成 41.6（USD）。三条链路三套口径。
本文件钉住修复后的口径：
  1. deepseek 家族在 MODEL_COSTS 里有真实价（不再落"未知模型兜底" 0.01/0.02 = $10/M）；
  2. normalize_cost 支持 usage 的命中/未命中拆分（命中按 1/10 价），布尔口径不变；
  3. 台账 payload 带拆分字段与 tokens_source；
  4. /api/llm-monitor/stats 优先用 usage 真值（token 与费用同源），无 usage 才回落估算。
"""

from __future__ import annotations

import threading

import pytest

from agent.observability import utc as U
from agent.observability.events import EventStore


def _store(tmp_path):
    return EventStore(str(tmp_path / "events" / "events.jsonl"))


def _interaction(**kw):
    from agent.llm_monitor import LLMInteraction
    base = dict(
        session_id="s1", source="tool_calling", model="deepseek-flash", provider="deepseek",
        system_prompt="", messages=[], tools=[], round=1,
        response_text="", response_full="", tool_calls=[], reasoning="",
        request_tokens=1000, response_tokens=0, total_tokens=1000,
        duration_ms=100.0, error="", retries=0, shadow_overhead_ms=0.0,
    )
    base.update(kw)
    return LLMInteraction(**base)


class TestDeepSeekPrice:
    def test_价格表含_deepseek_真实价(self):
        """缺项会落到兜底 $10/M —— 这就是 4.2M token 被记成 $41.6 的根因。"""
        costs = U.model_costs()
        assert "deepseek-flash" in costs
        price = U.price_usd_per_1k("deepseek-flash")
        assert price["input"] == pytest.approx(0.00028)
        assert price["output"] == pytest.approx(0.00042)
        # 兜底价是 0.01/0.02（= $10/$20 每 M），比真实价高 35 倍以上
        assert price["input"] < U.DEFAULT_MODEL_PRICE_USD_PER_1K["input"] / 10

    def test_未知模型仍走兜底(self):
        """兜底行为保留（新模型先按兜底计价，再靠 CP_UTC_PRICES 覆盖）。"""
        assert U.price_usd_per_1k("no-such-model") == U.DEFAULT_MODEL_PRICE_USD_PER_1K


class TestCacheSplit:
    def test_命中按比例价未命中按全价(self):
        calc = U.normalize_cost(
            model="deepseek-flash", tokens_in=10000, tokens_out=500,
            prompt_cache_hit_tokens=9000, prompt_cache_miss_tokens=1000)
        # billable_in = 1000 + round(9000 * 0.1) = 1900
        assert calc["billable_tokens_in"] == 1900
        assert calc["billable_tokens_out"] == 500
        assert calc["cached_price_ratio"] == pytest.approx(0.1)
        assert calc["cost_raw_cents"] == pytest.approx(
            (1900 / 1000) * 0.00028 * 100 + (500 / 1000) * 0.00042 * 100, rel=1e-9)
        # 归一成本（锚价 × 系数）必须与自身价逐分一致
        assert calc["cost_normalized_cents"] == pytest.approx(calc["cost_raw_cents"], rel=1e-6)

    def test_只给布尔命中时口径不变(self):
        """历史事件（无拆分）走老口径：cache_hit=True ⇒ 计费 token 归零。"""
        calc = U.normalize_cost(model="gpt-4", tokens_in=1000, tokens_out=500, cache_hit=True)
        assert calc["billable_tokens_in"] == 0
        assert calc["billable_tokens_out"] == 0
        assert calc["cost_normalized_cents"] == 0.0

    def test_缓存比例可覆盖且非法回落(self, monkeypatch):
        monkeypatch.setenv("CP_UTC_CACHED_PRICE_RATIO", "0.5")
        assert U.cached_price_ratio() == pytest.approx(0.5)
        calc = U.normalize_cost(model="deepseek-flash", tokens_in=100, tokens_out=0,
                                prompt_cache_hit_tokens=100, prompt_cache_miss_tokens=0)
        assert calc["billable_tokens_in"] == 50
        monkeypatch.setenv("CP_UTC_CACHED_PRICE_RATIO", "not-a-number")
        assert U.cached_price_ratio() == pytest.approx(U.DEFAULT_CACHED_PRICE_RATIO)
        monkeypatch.setenv("CP_UTC_CACHED_PRICE_RATIO", "5")
        assert U.cached_price_ratio() == pytest.approx(U.DEFAULT_CACHED_PRICE_RATIO)


class TestLedgerPayload:
    def test_台账写入拆分字段与来源(self, tmp_path):
        store = _store(tmp_path)
        env = U.record_cost(
            model="deepseek-flash", provider="deepseek", source="tool_calling",
            tokens_in=10000, tokens_out=500, cache_hit=False,
            prompt_cache_hit_tokens=9000, prompt_cache_miss_tokens=1000,
            interaction_id="i-1", store=store, extra={"tokens_source": "usage"})
        p = env.payload
        assert p["prompt_cache_hit_tokens"] == 9000
        assert p["prompt_cache_miss_tokens"] == 1000
        assert p["cached_price_ratio"] == pytest.approx(0.1)
        assert p["tokens_source"] == "usage"
        assert p["billable_tokens_in"] == 1900
        # 不再是 $10/M 量级：1.9k 计费 token 约 0.05 美分
        assert p["cost_normalized_cents"] < 1.0


class TestStatsPreferUsage:
    def _monitor(self, records):
        from agent.llm_monitor import LLMMonitor
        m = LLMMonitor.__new__(LLMMonitor)      # 跳过 __init__ 的落盘回填
        m._records = list(records)
        m._max = 200
        m._lock = threading.Lock()
        return m

    def test_有usage时token与费用同源(self):
        recs = [
            _interaction(usage_available=True, usage_prompt_tokens=20000,
                         usage_completion_tokens=200, prompt_cache_hit_tokens=19600,
                         prompt_cache_miss_tokens=400, usage_cost_usd=0.001),
            _interaction(usage_available=True, usage_prompt_tokens=10000,
                         usage_completion_tokens=100, prompt_cache_hit_tokens=9900,
                         prompt_cache_miss_tokens=100, usage_cost_usd=0.0005),
        ]
        st = self._monitor(recs).get_stats("s1")
        assert st["total_tokens"] == 30300          # 20000+200 + 10000+100
        # 费用按**实际模型价目**逐条重算（deepseek-flash 0.00028/0.00042 每 1k + 命中 1/10 价）：
        #   r1: 400 + 1960 = 2360 计费输入 + 200 输出；r2: 100 + 990 = 1090 + 100
        #   = (2.36*0.00028 + 0.2*0.00042 + 1.09*0.00028 + 0.1*0.00042) / 1000 * 100 美分
        assert st["estimated_cost_usd"] == pytest.approx(0.001092, rel=1e-3)
        assert st["cost_basis"] == "usage"
        assert st["cost_currency"] == "USD"

    def test_无usage时回落估算并标注(self):
        recs = [_interaction(request_tokens=1000, response_tokens=100)]
        st = self._monitor(recs).get_stats("s1")
        assert st["total_tokens"] == 1100
        assert st["cost_basis"] == "estimate"
        assert st["estimated_cost_usd"] == pytest.approx(1000 * 0.15 / 1e6 + 100 * 0.60 / 1e6)

    def test_空会话的键集一致(self):
        st = self._monitor([]).get_stats("s1")
        assert st["cost_basis"] == "none"
        assert st["cost_currency"] == "USD"
        assert st["estimated_cost_usd"] == 0.0
