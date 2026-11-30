#!/usr/bin/env python
"""一次把 CI 失败看完：判读 + 定性 + 给下一步命令。

它**不重复实现**任何判据，只把两块已有的工具串起来：

1. `scripts/ci_flake_rerun.py` 的判读（已知 flake / 真失败 / 被中断 / 仍在跑）；
2. `scripts/audit/daily_regression_triage.py` 的 junit 定性（唯一失败用例，绕开常被中断的 log 流）。

用法：

    python scripts/ci_triage.py                 # 最近一次 ci.yml run
    python scripts/ci_triage.py --run 46326063942
    python scripts/ci_triage.py --json

退出码：0 = 绿 / 只有已知 flake（给出重跑命令）；1 = 有真失败或判读拒绝；2 = gh 不可用。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

# 【必须】直接 `python scripts/ci_triage.py` 时，sys.path[0] 是 scripts/ 而不是仓库根，
#   跨包导入（scripts.audit.* / scripts.ci_flake_rerun）会 ModuleNotFoundError。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.audit.daily_regression_triage import (
    parse_junit_failures,
    pick_unit_artifacts,
    read_artifact_junit,
    list_artifacts,
)
from scripts.ci_flake_rerun import classify_jobs, decide, latest_run, view_run

#: 给运维看的下一步命令模板（只打印，不自动执行）
RERUN_CMD = "python scripts/ci_flake_rerun.py --run %s --execute"


def collect_failures(run: Dict[str, Any]) -> Dict[str, Any]:
    """拉该 run 的单元测试 junit 产物，汇总失败用例（拿不到就返回空 + 原因）。"""
    run_id = int(run.get("databaseId") or 0)
    if not run_id:
        return {"failures": [], "note": "没有 run id"}
    try:
        artifacts = list_artifacts(run_id)
    except Exception as exc:  # noqa: BLE001 产物是旁路，拿不到不算错
        return {"failures": [], "note": "产物列表不可用：%s" % type(exc).__name__}
    rows: List[Dict[str, Any]] = []
    used: List[str] = []
    for artifact in pick_unit_artifacts(artifacts):
        xml_text = read_artifact_junit(artifact)
        if xml_text is None:
            continue
        try:
            parsed = parse_junit_failures(xml_text)
        except Exception:  # noqa: BLE001 坏 XML 跳过
            continue
        used.append(str(artifact.get("name")))
        for failure in parsed.get("failures") or []:
            rows.append(dict(failure, artifact=str(artifact.get("name"))))
    return {"failures": rows, "artifacts": used,
            "note": "" if used else "没有可读的单元测试 junit 产物"}


def recommend(verdict: Dict[str, Any], plan: Dict[str, Any], failures: List[Dict[str, Any]],
              run_id: int) -> Dict[str, Any]:
    """纯函数：把"判读 + 定性"折成一句结论与一条下一步命令。"""
    real = verdict.get("real") or []
    flakes = verdict.get("flakes") or []
    if plan.get("action") == "none" and not real and not flakes:
        return {"verdict": "green", "text": "没有失败 job，无需处置", "command": ""}
    if real:
        names = ", ".join(str(r.get("name"))[:40] for r in real[:3])
        return {"verdict": "real", "text": "存在非已知 flake 的失败：%s ⇒ 人工判读" % names,
                "command": ""}
    if plan.get("action") == "refuse":
        return {"verdict": "refuse", "text": "判读拒绝自动重跑：%s" % plan.get("reason"),
                "command": ""}
    if failures:
        first = failures[0]
        text = "只有已知 flake；唯一失败用例 %s::%s（%s）" % (
            first.get("classname"), first.get("name"), first.get("message") or "无 message")
    elif flakes:
        text = "只有已知 flake（%s），未取到失败用例清单" % ", ".join(
            sorted({str(f.get("flake")) for f in flakes}))
    else:
        text = "只有已知 flake"
    return {"verdict": "flake", "text": text, "command": RERUN_CMD % run_id}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="CI 失败一次看完：判读 + junit 定性 + 下一步")
    parser.add_argument("--run", type=int, default=0, help="run id（默认最近一次 ci.yml）")
    parser.add_argument("--json", action="store_true", help="机读输出")
    args = parser.parse_args(argv)

    try:
        if args.run:
            run = view_run(args.run)
            run.setdefault("databaseId", args.run)
        else:
            run = latest_run()
            if not run.get("jobs") and run.get("databaseId"):
                run = dict(view_run(int(run["databaseId"])), databaseId=run["databaseId"])
    except RuntimeError as exc:
        print("gh 不可用：%s" % exc, file=sys.stderr)
        return 2

    run_id = int(run.get("databaseId") or args.run or 0)
    verdict = classify_jobs(run.get("jobs") or [], run_conclusion=run.get("conclusion"))
    plan = decide(verdict, attempt=int(run.get("attempt") or 1),
                  run_status=str(run.get("status") or ""))
    failures: List[Dict[str, Any]] = []
    if verdict.get("real") or verdict.get("flakes"):
        failures = collect_failures(run).get("failures") or []
    advice = recommend(verdict, plan, failures, run_id)

    payload = {
        "run": {k: run.get(k) for k in ("databaseId", "headSha", "status", "conclusion", "attempt")},
        "verdict": {k: verdict.get(k) for k in ("ok", "flakes", "real", "interrupted", "running")},
        "plan": plan,
        "failures": failures,
        "advice": advice,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print("== CI 失败一次看完 ==")
        print("run      : %s  %s  %s/%s  attempt=%s" % (
            run.get("databaseId"), str(run.get("headSha") or "")[:9],
            run.get("status"), run.get("conclusion"), run.get("attempt")))
        print("判读     : 通过 %s / 已知 flake %s / 真失败 %s / 中断 %s / 运行中 %s" % (
            verdict.get("ok", 0), len(verdict.get("flakes") or []), len(verdict.get("real") or []),
            len(verdict.get("interrupted") or []), len(verdict.get("running") or [])))
        print("定性     : %s" % advice["text"])
        for failure in failures[:5]:
            print("  - [%s] %s::%s  %s" % (failure.get("artifact"), failure.get("classname"),
                                           failure.get("name"), failure.get("message") or ""))
        if advice["command"]:
            print("下一步   : %s" % advice["command"])
    return 0 if advice["verdict"] in ("green", "flake") else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
