#!/usr/bin/env python
"""历史 LLM 成本修正事件（2026-12-12，Owner 批准）：append-only，不改写既有事件。

背景：10 月以来的 cost 事件是按「anchor=gpt-4 × 未知模型兜底价、不折缓存」记的，
2026-12-10 台账写 $42.42，按现行 DeepSeek 官方人民币价目重算约 ¥4.24（全按未命中价，
是**上界**）；折观测命中率后更低。历史行不会自己变，也不该被改写（审计链 append-only）。

做法：按「日」聚合一次，写入**一条** type=cost.correction 的事件：

  * 幂等键 cost:correction:<date> —— 同一天重复执行不会重复记账；
  * 同时给出「台账原值（USD 指数）」与「重算账单（人民币元分）」，两栏并列、不合并；
  * **不进** cost 事件聚合（不是 EV_COST）：日成本/UTC 的历史读数保持原样，修正只在
    本条事实里可查（口径 §31：历史不自动重算，修正必须可审计、可回放）。

用法：
  python scripts/append_cost_correction.py                    # 干跑（默认），逐日打印
  python scripts/append_cost_correction.py --apply            # 真写入（幂等）
  python scripts/append_cost_correction.py --date 2026-12-10 --apply
  python scripts/append_cost_correction.py --json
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

CORRECTION_TYPE = "cost.correction"
CORRECTION_VERSION = "cny_2026-12"


def _events_dir() -> Path:
    return Path(os.environ.get("CP_EVENTS_DIR") or (ROOT / "data" / "events"))


def collect(dates: set[str]) -> dict:
    """按日聚合：台账原值（USD 指数） vs 按官方人民币价目重算的账单（元）。"""
    from agent.observability import utc as U
    from agent.observability.events import iter_events

    per_day: dict[str, dict] = defaultdict(
        lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0,
                 "ledger_cents": 0.0, "cny_cents": 0.0, "usd_cents": 0.0,
                 "models": defaultdict(int), "periods": defaultdict(int)})
    for env in iter_events(types=["cost"], directory=str(_events_dir())):
        day = str(getattr(env, "ts", "") or "")[:10]
        if dates and day not in dates:
            continue
        p = dict(env.payload or {})
        ti = int(p.get("tokens_in") or 0)
        to = int(p.get("tokens_out") or 0)
        model = str(p.get("model") or "")
        row = per_day[day]
        row["calls"] += 1
        row["tokens_in"] += ti
        row["tokens_out"] += to
        row["models"][model] += 1
        row["ledger_cents"] += float(p.get("cost_normalized_cents") or 0.0)
        bill = U.bill_cost(
            model, tokens_in=ti, tokens_out=to,
            cache_hit=bool(p.get("cache_hit")),
            prompt_cache_hit_tokens=int(p.get("prompt_cache_hit_tokens") or 0),
            prompt_cache_miss_tokens=int(p.get("prompt_cache_miss_tokens") or 0),
            ts=env.ts)
        if bill["currency"] == "CNY":
            row["cny_cents"] += float(bill["cost_cents"])
            row["periods"][str(bill.get("pricing_period") or "")] += 1
        else:
            row["usd_cents"] += float(bill["cost_cents"])
    out = {"events_dir": str(_events_dir()), "days": {}}
    for day, row in sorted(per_day.items()):
        out["days"][day] = {
            "calls": row["calls"],
            "tokens_in": row["tokens_in"],
            "tokens_out": row["tokens_out"],
            "models": dict(row["models"]),
            "pricing_periods": dict(row["periods"]),
            "ledger_usd": round(row["ledger_cents"] / 100.0, 4),
            "recalculated_cny": round(row["cny_cents"] / 100.0, 4),
            "recalculated_usd": round(row["usd_cents"] / 100.0, 4),
        }
    return out


def apply_corrections(report: dict) -> list:
    """写入 cost.correction（幂等：cost:correction:<date>）；返回写入结果摘要。"""
    from agent.observability import events as ev

    written = []
    for day, row in report["days"].items():
        payload = {
            "date": day,
            "correction_version": CORRECTION_VERSION,
            "ledger_currency": "USD",
            "ledger_cost_normalized_cents": round(row["ledger_usd"] * 100.0, 6),
            "recalculated_currency": "CNY",
            "recalculated_cost_cents": round(row["recalculated_cny"] * 100.0, 6),
            "recalculated_usd_cents": round(row["recalculated_usd"] * 100.0, 6),
            "calls": row["calls"],
            "tokens_in": row["tokens_in"],
            "tokens_out": row["tokens_out"],
            "models": row["models"],
            "pricing_periods": row.get("pricing_periods") or {},
            "method": ("deepseek_official_cny/peak-offpeak-by-event-ts/"
                       "no-hit-split=>miss-price"),
            "note": ("历史事件不改写：本条为 append-only 修正（口径 §31）；"
                     "人民币账单按官方价目重算，无命中/未命中拆分的按未命中价计（上界）"),
        }
        env = ev.emit(CORRECTION_TYPE, payload,
                      idempotency_key="cost:correction:" + str(day))
        written.append({"date": day,
                        "event_id": getattr(env, "event_id", "") if env else "",
                        "written": env is not None})
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="历史 LLM 成本修正事件（append-only）")
    ap.add_argument("--date", action="append", default=[], help="只处理某天（可重复）")
    ap.add_argument("--apply", action="store_true", help="真写入（默认干跑）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args(argv)

    report = collect({d.strip() for d in args.date if d.strip()})
    if not report["days"]:
        print("没有找到任何 cost 事件（目录为空或日期过滤掉了）。")
        return 0
    if args.apply:
        report["written"] = apply_corrections(report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0

    print("== 历史成本修正（%s；%s）==" % ("已写入" if args.apply else "干跑（未写入）",
                                          CORRECTION_VERSION))
    print("事件目录:", report["events_dir"])
    print("")
    print(f"{'日期':<12} {'调用':>5} {'输入tok':>12} {'台账美元':>10} {'重算人民币':>10}")
    for day, row in report["days"].items():
        print(f"{day:<12} {row['calls']:>5} {row['tokens_in']:>12} "
              f"{row['ledger_usd']:>10.4f} {row['recalculated_cny']:>10.4f}")
    total_ledger = sum(r["ledger_usd"] for r in report["days"].values())
    total_cny = sum(r["recalculated_cny"] for r in report["days"].values())
    print("")
    tail = " / 重算 ¥" + format(total_cny, ".2f") + "（两栏不同币种，不得相加）"
    print("合计：台账 $" + format(total_ledger, ".2f") + tail)
    if args.apply:
        ok = sum(1 for w in report.get("written", []) if w["written"])
        print("已写入 " + str(ok) + "/" + str(len(report.get("written", [])))
              + " 条 cost.correction（幂等键按日期）")
    else:
        print("干跑结束；确认后加 --apply 真写入（同一天重复执行不会重复记账）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
