#!/usr/bin/env python
"""已知 CI flake 一键处置（判读 + 取消 / 重跑）。

两种已定性的 flake（口径见 docs/handoff/口径.md §9）：

  A. 单元测试分片挂起 —— job 名以「单元测试」开头，卡在「运行单元测试」这一步
     （xdist 抖动；2026-11-29 实测挂了约 45 分钟后被人工取消）。
     处置：取消整条 run，然后**全量重跑**（分片之间共享同一条 concurrency 组，
     只重跑失败 job 解决不了"挂住的 run 还占着组"）。

  B. 失败基线回归被 OOM 杀 —— job「失败基线回归（只允许收缩）」跑到约 79% 被内核
     杀掉（日志无摘要）。处置：**只重跑失败 job**（--failed），不必全量。

判据之外一律按**真失败**处理：出现任何其它 job 红 ⇒ 拒绝自动重跑（--force 才绕过）。
同一 run 已重跑 ≥ MAX_RERUN_ATTEMPTS 次 ⇒ 也拒绝（"重跑到绿"不能变成常态）。

用法（默认只判读、不执行）：

    python scripts/ci_flake_rerun.py                      # 判读最近一次 ci.yml run
    python scripts/ci_flake_rerun.py --run 46265185749    # 判读指定 run
    python scripts/ci_flake_rerun.py --execute            # 按判读执行（cancel / rerun）
    python scripts/ci_flake_rerun.py --json               # 机读输出（给看板/脚本用）

退出码：0 = 无需处置或处置已完成；1 = 真失败（拒绝重跑）；2 = 用法/环境错误。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

#: 判读的目标 workflow 文件（判读以 ci.yml 为准，见口径 §9）
WORKFLOW_FILE = "ci.yml"

#: 分片 job 名前缀（如「单元测试 (Python 3.12 / Shard 4 / windows-latest)」）
SHARD_JOB_PREFIX = "单元测试"
#: 基线 job 名前缀（「失败基线回归（只允许收缩）」）
BASELINE_JOB_PREFIX = "失败基线回归"
#: 分片挂起时**卡住的那一步**的名字
UNIT_TEST_STEP = "运行单元测试"

#: 同一 run 允许的最大 attempt（GitHub 从 1 开始；≥ 此值不再自动重跑）
MAX_RERUN_ATTEMPTS = 3
#: 「运行单元测试」一直在跑超过这么多分钟 ⇒ 视为挂起（实测人工判据约 45 分钟）
STUCK_MINUTES = 40
#: 取消后等待 run 收敛的上限（秒）与轮询间隔（秒）
CANCEL_WAIT_SECONDS = 600
POLL_SECONDS = 15

FLAKE_SHARD_HANG = "shard_hang"
FLAKE_BASELINE_OOM = "baseline_oom"

#: gh run view 要取的字段（jobs 里带 steps，才能判断"卡在哪一步"）
_RUN_FIELDS = "jobs,status,conclusion,attempt,headSha,workflowName,displayTitle,createdAt"


# ── 纯函数（无 IO；单测直接打这里）─────────────────────────────
def _parse_ts(value: Any) -> Optional[datetime]:
    """GitHub 的 ISO 时间戳（...Z）→ aware datetime；解析不了回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _age_minutes(value: Any, *, now: Optional[datetime] = None) -> Optional[float]:
    ts = _parse_ts(value)
    if ts is None:
        return None
    ref = now or datetime.now(timezone.utc)
    return (ref - ts).total_seconds() / 60.0


def _failed_steps(job: Dict[str, Any]) -> List[Dict[str, Any]]:
    """该 job 里**没有成功**的步骤（跳过 skipped / 尚未跑到的 None）。"""
    out = []
    for step in job.get("steps") or []:
        concl = step.get("conclusion")
        if concl in ("success", "skipped", None):
            continue
        out.append(step)
    return out


def classify_jobs(
    jobs: Iterable[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    run_conclusion: Optional[str] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """把一次 run 的 job 列表分成 已知 flake / 真失败 / 被中断 / 仍在跑 四组。

    关键口径（2026-11-30 定）：**整条 run 被取消**时，在飞 job 的结论都是
    「cancelled」——那是"被中断"，不是"失败"。把它们算成真失败，会让
    "挂起 → 取消 → 全量重跑"这条规定动作永远被自己拦住（实测 46250028124：
    取消后 17 个 job 全被误判成真失败）。因此：只有 failure / timed_out
    才算失败；cancelled 仅在**整条 run 未被取消**时才当失败。

    Returns:
        {"flakes": [...], "real": [...], "interrupted": [...], "running": [...], "ok": n}
        每条记录含 name / conclusion / flake / reason。
    """
    flakes: List[Dict[str, Any]] = []
    real: List[Dict[str, Any]] = []
    interrupted: List[Dict[str, Any]] = []
    running: List[Dict[str, Any]] = []
    run_cancelled = str(run_conclusion or "") == "cancelled"
    ok = 0
    for job in jobs or []:
        name = str(job.get("name") or "")
        status = str(job.get("status") or "")
        concl = job.get("conclusion")
        record = {"name": name, "status": status, "conclusion": concl}
        if status and status != "completed":
            # 还在跑：只有"分片卡在运行单元测试且超时"才当作挂起
            unit_step = next(
                (s for s in (job.get("steps") or []) if str(s.get("name")) == UNIT_TEST_STEP),
                None,
            )
            if (
                name.startswith(SHARD_JOB_PREFIX)
                and unit_step is not None
                and str(unit_step.get("status") or "") == "in_progress"
                and (_age_minutes(unit_step.get("startedAt"), now=now) or 0.0) >= STUCK_MINUTES
            ):
                flakes.append(dict(record, flake=FLAKE_SHARD_HANG,
                                   reason="分片卡在「%s」超过 %d 分钟" % (UNIT_TEST_STEP, STUCK_MINUTES)))
            else:
                running.append(record)
            continue
        if concl in ("success", "skipped"):
            ok += 1
            continue
        # 分片挂在单元测试上（失败或被取消）⇒ 已知 flake A
        if name.startswith(SHARD_JOB_PREFIX) and any(
            str(s.get("name")) == UNIT_TEST_STEP for s in _failed_steps(job)
        ):
            flakes.append(dict(record, flake=FLAKE_SHARD_HANG,
                               reason="分片单元测试失败/取消（%s）" % (concl or "unknown",)))
            continue
        # 基线 job 失败/被杀 ⇒ 已知 flake B（整条 run 被取消时不算：那是中断）
        if name.startswith(BASELINE_JOB_PREFIX) and concl != "cancelled":
            flakes.append(dict(record, flake=FLAKE_BASELINE_OOM,
                               reason="失败基线回归失败/被杀（常见成因：跑约 79% 被 OOM 杀）"))
            continue
        if concl == "cancelled" and run_cancelled:
            interrupted.append(dict(record, flake=None, reason="整条 run 被取消，本 job 随之中断"))
            continue
        real.append(dict(record, flake=None, reason="非已知 flake（%s）" % (concl or "unknown",)))
    return {"flakes": flakes, "real": real, "interrupted": interrupted,
            "running": running, "ok": ok}


def decide(
    verdict: Dict[str, List[Dict[str, Any]]],
    *,
    attempt: int = 1,
    force: bool = False,
    run_status: Optional[str] = "completed",
) -> Dict[str, Any]:
    """按判读结果给出动作：none / cancel_then_rerun_all / rerun_failed / refuse。

    · 有真失败 ⇒ refuse（--force 才继续，且仍然只按 flake 的 scope 重跑）
    · 有分片挂起（含"还在跑但卡住"）⇒ cancel_then_rerun_all（口径：取消 + 全量重跑）
    · 只有基线 OOM ⇒ rerun_failed（单 job 重跑）
    · 都没有 ⇒ none
    """
    flakes = verdict.get("flakes") or []
    real = verdict.get("real") or []
    if not flakes:
        if real:
            return {"action": "none", "scope": None,
                    "reason": "存在 %d 个非已知 flake 的失败 ⇒ 按真失败处理，不自动重跑" % len(real)}
        return {"action": "none", "scope": None, "reason": "没有失败 job，无需处置"}
    if real and not force:
        return {"action": "refuse", "scope": None,
                "reason": "同时存在 %d 个非已知 flake 的失败 ⇒ 先人工判读（--force 可强制）" % len(real)}
    if int(attempt or 1) >= MAX_RERUN_ATTEMPTS and not force:
        return {"action": "refuse", "scope": None,
                "reason": "本 run 已 attempt=%s（≥ %d）⇒ 不再自动重跑，请人工判读"
                          % (attempt, MAX_RERUN_ATTEMPTS)}
    stuck = (
        str(run_status or "") in ("in_progress", "queued")
        and any(f.get("status") not in (None, "completed") for f in flakes)
    )
    if stuck:
        return {"action": "cancel_then_rerun_all", "scope": "all",
                "reason": "分片挂起：先取消整条 run，再全量重跑"}
    if any(f.get("flake") == FLAKE_SHARD_HANG for f in flakes):
        return {"action": "rerun_all", "scope": "all",
                "reason": "已知 flake（分片挂起，run 已收敛）⇒ 全量重跑"}
    return {"action": "rerun_failed", "scope": "failed",
            "reason": "只有已知 flake（%s）⇒ 只重跑失败 job" % ", ".join(sorted({f["flake"] for f in flakes}))}


# ── gh 侧（薄封装；测试用 monkeypatch 替身）─────────────────────
def _gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _gh_json(*args: str) -> Dict[str, Any]:
    proc = _gh(*args)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gh 调用失败").strip()[:400])
    return json.loads(proc.stdout or "{}")


def latest_run() -> Dict[str, Any]:
    """最近一次 ci.yml run（push / schedule 都算）。"""
    data = _gh_json("run", "list", "--workflow", WORKFLOW_FILE, "--limit", "1",
                    "--json", "databaseId,headSha,displayTitle,status,conclusion,createdAt,attempt")
    rows = data if isinstance(data, list) else []
    if not rows:
        raise RuntimeError("没有找到 %s 的 run" % WORKFLOW_FILE)
    return rows[0]


def view_run(run_id: int) -> Dict[str, Any]:
    return _gh_json("run", "view", str(run_id), "--json", _RUN_FIELDS)


def merge_run_summary(summary: Dict[str, Any], detail: Dict[str, Any]) -> Dict[str, Any]:
    """run list 的摘要（**没有 jobs/steps**）+ run view 的详情 → 一份完整的 run。

    为什么要有这一步：`gh run list` 只回摘要，直接拿它做判读会得到"0 个 job、无需处置"
    的假绿（2026-11-30 实测踩到）。详情优先，摘要只补详情缺的字段。
    """
    merged = dict(detail or {})
    for key, value in (summary or {}).items():
        if merged.get(key) in (None, "", [], {}):
            merged[key] = value
    return merged


def _wait_completed(run_id: int, *, timeout_seconds: int = CANCEL_WAIT_SECONDS) -> str:
    """轮询到 run 不再 in_progress/queued；返回最终 status（超时回 'timeout'）。"""
    import time

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        status = str(_gh_json("run", "view", str(run_id), "--json", "status").get("status") or "")
        if status not in ("in_progress", "queued"):
            return status
        time.sleep(POLL_SECONDS)
    return "timeout"


def _print_report(run: Dict[str, Any], verdict: Dict[str, Any], plan: Dict[str, Any]) -> None:
    print("== CI flake 判读 ==")
    print("run            : %s  attempt=%s  status=%s  conclusion=%s"
          % (run.get("databaseId") or run.get("id") or "-", run.get("attempt"),
             run.get("status"), run.get("conclusion")))
    print("commit         : %s  %s" % (str(run.get("headSha") or "")[:9], run.get("displayTitle") or ""))
    print("通过/失败/中断/运行中 : %d / %d / %d / %d" % (
        verdict.get("ok", 0), len(verdict.get("real") or []),
        len(verdict.get("interrupted") or []), len(verdict.get("running") or [])))
    for row in verdict.get("flakes") or []:
        print("  [已知 flake] %-52s %s" % (row["name"][:52], row.get("reason")))
    for row in verdict.get("real") or []:
        print("  [真失败]     %-52s %s" % (row["name"][:52], row.get("reason")))
    for row in verdict.get("interrupted") or []:
        print("  [被中断]     %-52s %s" % (row["name"][:52], row.get("reason")))
    for row in verdict.get("running") or []:
        print("  [仍在跑]     %-52s %s" % (row["name"][:52], row.get("status")))
    print("决定           : %s（scope=%s）—— %s"
          % (plan.get("action"), plan.get("scope"), plan.get("reason")))


def main(argv: Optional[List[str]] = None) -> int:
    # 【2026-12-08 实伤】判读文案里有「⇒」等非 GBK 字符：Windows 控制台默认 cp936，
    # _print_report 在 **执行重跑之前** 就抛 UnicodeEncodeError ⇒ 文档里那条
    # `--execute` 一键处置**从未真正执行**（exit 1，run_attempt 仍为 1）。
    # 统一把 stdout 钉成 utf-8（errors=replace 保证再遇到生僻字符也不炸）。
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 老环境/被替换的流：保持原样
            pass
    parser = argparse.ArgumentParser(description="已知 CI flake 一键处置（判读 + 取消/重跑）")
    parser.add_argument("--run", type=int, default=0, help="run id（默认取最近一次 %s）" % WORKFLOW_FILE)
    parser.add_argument("--execute", action="store_true", help="真的执行（默认只判读）")
    parser.add_argument("--force", action="store_true", help="无视真失败 / attempt 上限（慎用）")
    parser.add_argument("--json", action="store_true", help="机读输出")
    args = parser.parse_args(argv)

    try:
        if args.run:
            run = view_run(args.run)
            run.setdefault("databaseId", args.run)
        else:
            run = latest_run()
            # run list 只回摘要（没有 jobs/steps）⇒ 再取一次详情，否则判读永远是"0 个 job"
            if not run.get("jobs") and run.get("databaseId"):
                run = merge_run_summary(run, view_run(int(run["databaseId"])))
    except RuntimeError as exc:
        print("gh 不可用：%s" % exc, file=sys.stderr)
        return 2

    verdict = classify_jobs(run.get("jobs") or [], run_conclusion=run.get("conclusion"))
    plan = decide(verdict, attempt=int(run.get("attempt") or 1), force=args.force,
                  run_status=str(run.get("status") or ""))
    if args.json:
        print(json.dumps({"run": {k: run.get(k) for k in
                                  ("databaseId", "headSha", "status", "conclusion", "attempt", "displayTitle")},
                          "verdict": verdict, "plan": plan}, ensure_ascii=False, indent=2))
    else:
        _print_report(run, verdict, plan)

    if plan["action"] == "refuse":
        return 1
    if not args.execute or plan["action"] == "none":
        return 0

    run_id = int(run.get("databaseId") or args.run)
    try:
        if plan["action"] == "cancel_then_rerun_all":
            proc = _gh("run", "cancel", str(run_id))
            if proc.returncode != 0:
                print("取消失败：%s" % (proc.stderr or "").strip()[:300], file=sys.stderr)
                return 2
            final = _wait_completed(run_id)
            print("已取消，run 状态：%s" % final)
            if final == "timeout":
                print("等待收敛超时：稍后重跑 gh run rerun %d 即可" % run_id, file=sys.stderr)
                return 2
            proc = _gh("run", "rerun", str(run_id))
        elif plan["action"] == "rerun_all":
            proc = _gh("run", "rerun", str(run_id))
        else:
            proc = _gh("run", "rerun", str(run_id), "--failed")
        if proc.returncode != 0:
            print("重跑失败：%s" % (proc.stderr or "").strip()[:300], file=sys.stderr)
            return 2
    except RuntimeError as exc:
        print("gh 调用失败：%s" % exc, file=sys.stderr)
        return 2
    print("已提交%s重跑：run %s" % ("全量" if plan["scope"] == "all" else "失败 job ", run_id))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
