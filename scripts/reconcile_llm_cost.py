
"""LLM 成本对账（2026-12-12）：按当前价目重算历史 cost 事件，与台账原值并列。

为什么需要它：2026-12-10 之前的事件是按「anchor=gpt-4 × 未知模型兜底价」记的
（4.2M token 记成 $41.6），价目表修好之后这些历史行不会自己变。本脚本**只读不写**，
把「台账原值 / 按现价重算（保守：全部按未命中价） / 按观测命中率折算」三列并排，
让 Owner 决定要不要把历史重算成一条修正事件。

用法：
  python scripts/reconcile_llm_cost.py                    # 全部日期
  python scripts/reconcile_llm_cost.py --date 2026-12-10
  python scripts/reconcile_llm_cost.py --json

退出码恒 0（这是对账工具，不是闸门）；读不到事件目录时打印原因。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _events_dir() -> Path:
    return Path(os.environ.get("CP_EVENTS_DIR") or (ROOT / "data" / "events"))


def _iter_cost_events(dates: set[str]):
    """遍历 cost 事件：**活动文件 events.jsonl + 按日归档分片**（两者都要）

    【2026-12-12 修】此前只 glob 按日分片（events-YYYY-MM-DD.jsonl）⇒ 线上写的是
    单文件 events.jsonl，当天与最近几天的账根本读不到（对账结果"看起来只有历史"）。
    改为走 events.iter_events()（同一套文件发现 + event_id 去重），日期从事件 ts 取。
    """
    d = _events_dir()
    if not d.is_dir():
        return
    from agent.observability.events import iter_events
    for env in iter_events(types=["cost"], directory=str(d)):
        day = str(getattr(env, "ts", "") or "")[:10]
        if dates and day not in dates:
            continue
        yield day, {"type": env.type, "ts": env.ts, "payload": dict(env.payload or {})}


def _observed_hit_ratio() -> float | None:
    """从监控落盘快照里读已上报缓存字段的记录，算观测命中率（读不到 → None）。"""
    path = ROOT / "data" / "llm_monitor_last.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, ValueError):
        return None
    records = data.get("records") if isinstance(data, dict) else None
    if not isinstance(records, list):
        return None
    hit = miss = 0
    for rec in records:
        if not isinstance(rec, dict) or not rec.get("cache_reported"):
            continue
        hit += int(rec.get("prompt_cache_hit_tokens") or 0)
        miss += int(rec.get("prompt_cache_miss_tokens") or 0)
    total = hit + miss
    return (hit / total) if total else None


def build_report(dates: set[str]) -> dict:
    from agent.observability import utc as U

    ratio = U.cached_price_ratio()
    hit_ratio = _observed_hit_ratio()
    per_day = defaultdict(lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0,
                                   "ledger_cents": 0.0, "recalc_cents": 0.0,
                                   "cached_aware_cents": 0.0,
                                   "bill_cny_cents": 0.0, "bill_usd_cents": 0.0,
                                   "models": defaultdict(int)})
    for day, ev in _iter_cost_events(dates):
        p = ev.get("payload") or {}
        ti = int(p.get("tokens_in") or 0)
        to = int(p.get("tokens_out") or 0)
        model = str(p.get("model") or "")
        row = per_day[day]
        row["calls"] += 1
        row["tokens_in"] += ti
        row["tokens_out"] += to
        row["models"][model] += 1
        row["ledger_cents"] += float(p.get("cost_normalized_cents") or 0.0)
        # 保守重算：历史事件没有命中/未命中拆分 ⇒ 全按未命中价
        calc = U.normalize_cost(model=model, tokens_in=ti, tokens_out=to)
        row["recalc_cents"] += float(calc["cost_normalized_cents"])
        if hit_ratio is not None:
            hit = int(round(ti * hit_ratio))
            calc2 = U.normalize_cost(model=model, tokens_in=ti, tokens_out=to,
                                     prompt_cache_hit_tokens=hit,
                                     prompt_cache_miss_tokens=max(ti - hit, 0))
            row["cached_aware_cents"] += float(calc2["cost_normalized_cents"])
        # 真实账单（DeepSeek 官方人民币价目，高峰/空闲按事件 ts 判；无拆分的按未命中价）
        bill = U.bill_cost(
            model, tokens_in=ti, tokens_out=to,
            cache_hit=bool(p.get("cache_hit")),
            prompt_cache_hit_tokens=int(p.get("prompt_cache_hit_tokens") or 0),
            prompt_cache_miss_tokens=int(p.get("prompt_cache_miss_tokens") or 0),
            ts=ev.get("ts"))
        if bill["currency"] == "CNY":
            row["bill_cny_cents"] += float(bill["cost_cents"])
        else:
            row["bill_usd_cents"] += float(bill["cost_cents"])
    out = {
        "events_dir": str(_events_dir()),
        "cached_price_ratio": ratio,
        "observed_hit_ratio": hit_ratio,
        "days": {},
    }
    for day, row in sorted(per_day.items()):
        out["days"][day] = {
            "calls": row["calls"],
            "tokens_in": row["tokens_in"],
            "tokens_out": row["tokens_out"],
            "models": dict(row["models"]),
            "ledger_usd": round(row["ledger_cents"] / 100.0, 4),
            "recalc_usd": round(row["recalc_cents"] / 100.0, 4),
            "cached_aware_usd": round(row["cached_aware_cents"] / 100.0, 4),
            "ledger_over_recalc": (round(row["ledger_cents"] / row["recalc_cents"], 2)
                                   if row["recalc_cents"] else None),
            # 真实账单：人民币（DeepSeek 官方价目，元）与美元（非人民币模型，美元）
            "bill_cny": round(row["bill_cny_cents"] / 100.0, 4),
            "bill_usd": round(row["bill_usd_cents"] / 100.0, 4),
        }
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按当前价目重算历史 LLM 成本（只读对账）")
    ap.add_argument("--date", action="append", default=[], help="只算某天（可重复，YYYY-MM-DD）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args(argv)

    report = build_report({d.strip() for d in args.date if d.strip()})
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0

    print("== LLM 成本对账（只读；不写事件）==")
    print("事件目录:", report["events_dir"])
    print("缓存命中计费比例:", report["cached_price_ratio"],
          "| 观测命中率:", report["observed_hit_ratio"])
    if not report["days"]:
        print("没有找到任何 cost 事件（目录为空或日期过滤掉了）。")
        return 0
    print("")
    print(f"{'日期':<12} {'调用':>5} {'输入tok':>12} {'输出tok':>9} {'台账$':>10} {'重算$':>10} {'折缓存$':>10} {'账单¥':>10} {'倍数':>7}")
    for day, row in report["days"].items():
        print(f"{day:<12} {row['calls']:>5} {row['tokens_in']:>12} {row['tokens_out']:>9} "
              f"{row['ledger_usd']:>10.4f} {row['recalc_usd']:>10.4f} "
              f"{row['cached_aware_usd']:>10.4f} {row['bill_cny']:>10.4f} "
              f"{str(row['ledger_over_recalc']):>7}")
    print("")
    print("说明：台账 = 事件流里已记账的 cost_normalized_cents（历史价目）；")
    print("      重算 = 用当前价目表 + 同批 token 重算（保守：全部按未命中价）；")
    print("      折缓存 = 再按观测命中率折算（历史事件没有 hit/miss 拆分，只能近似）。")
    print("      账单¥ = 按 DeepSeek 官方人民币价目重算的真实账单（高峰/空闲按事件 ts 判；")
    print("              法定节假日按工作日计，偏保守）；USD 模型走美元价目，不计入本列。")
    print("      历史行不会自己变；要不要补一条修正事件由 Owner 决定。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
