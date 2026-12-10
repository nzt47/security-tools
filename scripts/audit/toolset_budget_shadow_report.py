#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P0 toolset-budget-shadow-gate 放行判据报告：**能不能把 SHADOW 置 0？**

两个数据源（同一份判据，不造第二套口径）：

1. `data/monitoring/toolset_budget_shadow.jsonl` —— 2026-12-10 起的落盘台账
   （`agent/capregistry/pruning.py::record_shadow_observation`，一行一轮，
   字段与 `shadow_verdict` 同口径）。**这是唯一能真正"累计一周"的源**：
   另一份 `context_stats` 是纯内存、进程重启即清空。
2. 历史 stderr（`logs/deploy_spawn_*.err.log`）—— 台账上线前的唯一留存，
   只有 INFO 的 would_drop 与 WARNING 的反例，**没有 used_tools** ⇒
   这些轮次的 verdict 记为 unknown，不冒充 safe（宁可少算，不伪造放行）。

用法::

    python scripts/audit/toolset_budget_shadow_report.py                # 台账，30 天窗口
    python scripts/audit/toolset_budget_shadow_report.py --from-logs    # 台账前：扫历史日志
    python scripts/audit/toolset_budget_shadow_report.py --json         # 机器可读
    python scripts/audit/toolset_budget_shadow_report.py --soft         # 永远退出 0

退出码：0 = 已达放行条件；1 = 未达（有反例 / 样本不足）；2 = 参数错误。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:  # 允许从任意目录直接运行
    sys.path.insert(0, ROOT)

#: 历史日志里的两种 shadow INFO 行
_RE_INFO_TOOLS = re.compile(
    r"\[SchemaPruner\] token 预算 shadow（只看不裁）：(\d+) 个工具，预算 (\d+)，"
    r"若启用会裁 (\d+) 个 \[(.*?)\]；估算 (\d+) tok")
_RE_INFO_LINES = re.compile(
    r"\[lines\] token 预算 shadow（只看不裁）：预算 (\d+)，"
    r"若启用会裁 (\d+) 个 \[(.*?)\]；估算 (\d+) tok")
#: 反例告警（plugins.chat.stream）
_RE_WARN = re.compile(
    r"预算 shadow \*\*反例\*\*：本轮用了会被裁的工具 \[(.*?)\]"
    r"（预算 (\d+)，would_drop=\[(.*?)\]）")
_RE_LOG_NAME = re.compile(r"deploy_spawn_(\d{8})_(\d{6})\.err\.log$")


def _names(raw: str) -> List[str]:
    out = []
    for piece in (raw or "").split(","):
        name = piece.strip().strip("'\"")
        if name:
            out.append(name)
    return out


def _empty() -> Dict[str, Any]:
    return {"observations": [], "warnings": [], "unknown": 0}


def current_budget() -> int:
    """当前生效的 schema 预算（导入期常量 ⇒ 读运行期配置，取不到返回 0）

    【为什么判定必须按"当前预算"】2026-12-10 预算从 7000 提到 12000。台账里的历史行
    仍带 7000 与那时的 would_drop；若把它们和提预算后的行混在一个窗口里判，出口条件
    「≥14 轮 would_drop 恒空」**永远不可能达成**（历史行不会消失）——那正是本仓反复踩的
    "判据本身不可达"。故：判定只看**与当前预算相同**的行，其余如实报为"排除"。
    """
    # 【必须走 settings resolver，不能读 pruning 的模块常量】该键是 A 级且**已解锁**：
    # .env 那行被注释成 #[unlocked]…=7000，真值在覆盖层（12000）；pruning 的常量是
    # **导入期**读 os.environ 的，CLI 进程里根本没有那个变量 ⇒ 会读成 0 并退回"窗口众数"，
    # 恰好又选中历史值 7000（本脚本第一版就这么错了，读数与线上相反）。
    try:
        from agent.settings.resolver import resolve

        resolved = resolve("CP_TOOLSET_SCHEMA_TOKEN_BUDGET")
        if resolved is not None:
            return int(resolved.value or 0)
    except Exception:  # noqa: BLE001 解析器不可用 ⇒ 退回模块常量/调用方兜底
        pass
    try:
        from agent.capregistry.pruning import default_token_budget

        return int(default_token_budget())
    except Exception:  # noqa: BLE001 取不到就当"未指定"，由调用方退回窗口众数
        return 0


def _read_ledger(days: int, path: Optional[str] = None) -> Dict[str, Any]:
    from agent.capregistry.pruning import read_shadow_observations

    cutoff = time.time() - days * 86400
    bundle = _empty()
    for rec in read_shadow_observations(path=path):
        try:
            ts = float(rec.get("ts") or 0)
        except Exception:  # noqa: BLE001 坏时间戳按"窗口外"
            ts = 0
        if ts < cutoff:
            continue
        verdict = str(rec.get("verdict") or "")
        row = {
            "at": rec.get("at") or "",
            "ts": ts,
            "budget": int(rec.get("budget") or 0),
            "tool_count": int(rec.get("tool_count") or 0),
            "used_tokens": int(rec.get("used_tokens") or 0),
            "would_drop": list(rec.get("would_drop") or []),
            "used_dropped": list(rec.get("used_dropped") or []),
            "verdict": verdict or "unknown",
            "source": rec.get("source") or "",
        }
        if verdict == "counterexample":
            bundle["warnings"].append(row)
        elif verdict == "safe":
            bundle["observations"].append(row)
        else:
            bundle["unknown"] += 1
            bundle["observations"].append(row)
    return bundle


def _read_logs(days: int, logs_dir: str, max_files: int) -> Dict[str, Any]:
    cutoff = time.time() - days * 86400
    bundle = _empty()
    try:
        names = [n for n in os.listdir(logs_dir) if _RE_LOG_NAME.search(n)]
    except OSError:
        return bundle
    # 文件名带部署时刻 ⇒ 先按名字倒序（新→旧），过期文件整批跳过
    names.sort(reverse=True)
    for name in names[:max_files]:
        m = _RE_LOG_NAME.search(name)
        if not m:
            continue
        try:
            stamp = time.mktime(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))
        except Exception:  # noqa: BLE001 名字坏了就跳过
            continue
        if stamp < cutoff:
            continue
        path = os.path.join(logs_dir, name)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if "shadow" not in line and "反例" not in line:
                        continue
                    w = _RE_WARN.search(line)
                    if w:
                        bundle["warnings"].append({
                            "at": m.group(1), "ts": stamp,
                            "budget": int(w.group(2)),
                            "would_drop": _names(w.group(3)),
                            "used_dropped": _names(w.group(1)),
                            "verdict": "counterexample", "source": name,
                        })
                        continue
                    hit = _RE_INFO_TOOLS.search(line) or _RE_INFO_LINES.search(line)
                    if not hit:
                        continue
                    groups = hit.groups()
                    if len(groups) == 5:
                        tool_count, budget, _n, drop, used = (
                            int(groups[0]), int(groups[1]), groups[2], groups[3], int(groups[4]))
                    else:
                        tool_count, budget, _n, drop, used = (
                            0, int(groups[0]), groups[1], groups[2], int(groups[3]))
                    bundle["observations"].append({
                        "at": m.group(1), "ts": stamp, "budget": budget,
                        "tool_count": tool_count, "used_tokens": used,
                        "would_drop": _names(drop), "used_dropped": [],
                        "verdict": "unknown", "source": name,
                    })
                    bundle["unknown"] += 1
        except OSError:
            continue
    return bundle


def build_report(days: int, *, from_logs: bool = False, logs_dir: str = "logs",
                 max_files: int = 400, min_observations: int = 14,
                 ledger_path: Optional[str] = None,
                 budget: Optional[int] = None) -> Dict[str, Any]:
    bundle = (_read_logs(days, logs_dir, max_files) if from_logs
              else _read_ledger(days, ledger_path))
    raw_obs, raw_warns = bundle["observations"], bundle["warnings"]

    # ── 判定预算：显式 > 运行期配置 > 窗口众数（三级都标出来源，不猜）──
    target = int(budget or 0)
    budget_source = "arg"
    if target <= 0:
        target = current_budget()
        budget_source = "live"
    if target <= 0:
        seen = Counter(int(r["budget"]) for r in raw_obs + raw_warns if int(r["budget"]) > 0)
        target = seen.most_common(1)[0][0] if seen else 0
        budget_source = "window" if target else "none"

    obs = [r for r in raw_obs if int(r["budget"]) == target]
    warns = [r for r in raw_warns if int(r["budget"]) == target]
    other_budgets = Counter(str(r["budget"]) for r in raw_obs + raw_warns
                            if int(r["budget"]) != target)
    excluded = (len(raw_obs) - len(obs)) + (len(raw_warns) - len(warns))
    drop_freq: Counter = Counter()
    drop_used: Counter = Counter()
    budgets: Counter = Counter()
    for row in obs:
        budgets[str(row["budget"])] += 1
        for name in row["would_drop"]:
            drop_freq[name] += 1
    for row in warns:
        for name in row["would_drop"]:
            drop_freq[name] += 1
        for name in row["used_dropped"]:
            drop_used[name] += 1
    blockers = sorted(drop_used)
    total = len(obs) + len(warns)
    safe = sum(1 for r in obs if r["verdict"] == "safe")
    # ready 需同时满足：无任何反例、观测达到下限、且**全部**观测都是 safe（unknown 不算 safe）
    ready = bool(not warns and total >= min_observations and safe == total)
    if blockers:
        reason = ("有结构性反例：%s 既在 would_drop 里、也在同一轮被真调用过 —— "
                  "预算不动就永远挡住 SHADOW=0（按口径应走选项②：保护或提预算）"
                  % "、".join(blockers))
    elif total < min_observations:
        reason = "样本不足（%d/%d 轮）" % (total, min_observations)
    elif safe < total:
        reason = "有 %d 轮 verdict 未知（历史日志没有 used_tools），不能记成 safe" % (total - safe)
    else:
        reason = "窗口内 %d 轮全 safe、无反例（判定预算 %s）⇒ 可达放行条件" % (total, target)
    if excluded:
        reason += ("；另有 %d 轮属历史预算 %s，**不参与判定**"
                   % (excluded, "/".join(sorted(other_budgets)) or "?"))
    return {
        "window_days": days,
        "source": "logs" if from_logs else "ledger",
        "target_budget": target,
        "budget_source": budget_source,
        "excluded_observations": excluded,
        "excluded_budgets": dict(other_budgets),
        "observations": total,
        "safe": safe,
        "counterexample": len(warns),
        "unknown": total - safe - len(warns),
        "days_with_data": len({str(r.get("at") or "")[:10] for r in obs + warns if r.get("at")}),
        "budgets": dict(budgets),
        "would_drop_freq": [
            {"tool": name, "turns_in_would_drop": n, "turns_actually_used": drop_used.get(name, 0)}
            for name, n in drop_freq.most_common()
        ],
        "structural_blockers": blockers,
        "first_at": (obs + warns)[0]["at"] if (obs + warns) else "",
        "last_at": (obs + warns)[-1]["at"] if (obs + warns) else "",
        "ready": ready,
        "reason": reason,
    }


def _print_human(report: Dict[str, Any]) -> None:
    print("== 工具 schema token 预算 shadow 放行判据 ==")
    print("数据源          : %s（窗口 %d 天）" % (report["source"], report["window_days"]))
    print("观测轮次        : %d（safe %d / 反例 %d / 未知 %d）"
          % (report["observations"], report["safe"], report["counterexample"], report["unknown"]))
    print("有数据的部署日  : %d" % report["days_with_data"])
    print("判定预算        : %s（来源 %s）"
          % (report.get("target_budget", 0), report.get("budget_source", "")))
    if report.get("excluded_observations"):
        print("排除（历史预算）: %d 轮 %s —— 判定只认当前预算，否则出口条件永远达不到"
              % (report["excluded_observations"], report["excluded_budgets"]))
    if report["budgets"]:
        print("预算分布        : %s" % report["budgets"])
    if report["would_drop_freq"]:
        print("would_drop 频次 :")
        for row in report["would_drop_freq"][:12]:
            flag = "  ← 真被调用过" if row["turns_actually_used"] else ""
            print("  %-24s %3d 轮%s" % (row["tool"], row["turns_in_would_drop"], flag))
    if report["structural_blockers"]:
        print("结构性反例工具  : %s" % "、".join(report["structural_blockers"]))
    print("结论            : %s" % ("可放行" if report["ready"] else "不可放行"))
    print("原因            : %s" % report["reason"])
    if not report["ready"]:
        print("下一步          : ① 若 blockers 非空 → 走选项②（ALWAYS_KEEP 保护 / 提预算）再复评；")
        print("                  ② 若无 blockers → 继续累积（台账已落盘，重启不再清零）。")


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="工具 schema token 预算 shadow 放行判据报告（P0 toolset-budget-shadow-gate）")
    parser.add_argument("--days", type=int, default=30, help="窗口天数（1-180，默认 30）")
    parser.add_argument("--from-logs", action="store_true", help="扫历史 stderr 日志（台账上线前）")
    parser.add_argument("--logs-dir", default="logs", help="日志目录（默认 logs）")
    parser.add_argument("--max-files", type=int, default=400, help="最多扫多少个日志文件")
    parser.add_argument("--min-observations", type=int, default=14, help="放行所需最少观测轮次")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    parser.add_argument("--ledger", default=None, help="台账路径（默认 data/monitoring/toolset_budget_shadow.jsonl）")
    parser.add_argument("--budget", type=int, default=0,
                        help="判定用的预算（默认读运行期配置；历史预算的行不参与判定）")
    parser.add_argument("--soft", action="store_true", help="未达条件也退出 0")
    args = parser.parse_args(argv)
    if args.days < 1 or args.days > 180:
        print("--days 只支持 1-180", file=sys.stderr)
        return 2
    try:
        report = build_report(args.days, from_logs=args.from_logs,
                              logs_dir=args.logs_dir, max_files=args.max_files,
                              min_observations=args.min_observations,
                              ledger_path=args.ledger, budget=args.budget)
    except Exception as exc:  # noqa: BLE001 脚本失败只报一句，不搬 traceback
        print("读取报告失败：%s" % type(exc).__name__, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)
    if report["ready"] or args.soft:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
