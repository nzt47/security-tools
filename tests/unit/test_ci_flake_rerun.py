"""`scripts/ci_flake_rerun.py` —— 已知 CI flake 判读（2026-11-30）

【为什么钉它】口径 §9 规定了两种已知 flake 的处置动作（分片挂起 ⇒ 取消 + 全量重跑；
基线 OOM ⇒ 单 job 重跑）。这两条以前只写在文档里、靠人记；脚本化之后，判据错一次
就会把"真失败"自动重跑掉（等于放水）。所以这里把判据逐条钉死：

① 只有「单元测试分片」「失败基线回归」两类 job 允许自动重跑，其它任何红都算真失败；
② 整条 run 被取消时，在飞 job 的 cancelled 是"中断"不是"失败"（否则自我拦截）；
③ attempt 达上限后不再自动重跑（防"重跑到绿"常态化）。

用例直接打纯函数（classify_jobs / decide），不碰 gh、不连网。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scripts.ci_flake_rerun import (
    FLAKE_BASELINE_OOM,
    FLAKE_SHARD_HANG,
    MAX_RERUN_ATTEMPTS,
    STUCK_MINUTES,
    classify_jobs,
    decide,
    merge_run_summary,
)


def _step(name, status="completed", conclusion="success", started_at=None):
    return {"name": name, "status": status, "conclusion": conclusion, "startedAt": started_at}


def _job(name, conclusion="failure", status="completed", steps=None):
    return {"name": name, "status": status, "conclusion": conclusion, "steps": steps or []}


NOW = datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc)


def _iso(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_全绿不处置():
    jobs = [_job("单元测试 (Python 3.12 / Shard 4 / windows-latest)", conclusion="success"),
            _job("失败基线回归（只允许收缩）", conclusion="success")]
    verdict = classify_jobs(jobs, now=NOW)
    assert verdict["flakes"] == [] and verdict["real"] == []
    assert verdict["ok"] == 2
    assert decide(verdict)["action"] == "none"


def test_分片挂起_在跑且超时_取消后全量重跑():
    stuck = _job("单元测试 (Python 3.12 / Shard 4 / windows-latest)",
                 conclusion=None, status="in_progress",
                 steps=[_step("运行单元测试", status="in_progress", conclusion=None,
                              started_at=_iso(STUCK_MINUTES + 5))])
    verdict = classify_jobs([stuck], now=NOW, run_conclusion=None)
    assert [f["flake"] for f in verdict["flakes"]] == [FLAKE_SHARD_HANG]
    plan = decide(verdict, run_status="in_progress")
    assert plan["action"] == "cancel_then_rerun_all"
    assert plan["scope"] == "all"


def test_分片挂起_run已收敛_全量重跑而不是再取消():
    shard = _job("单元测试 (Python 3.12 / Shard 4 / windows-latest)", conclusion="cancelled",
                 steps=[_step("运行单元测试", conclusion="cancelled")])
    verdict = classify_jobs([shard], run_conclusion="cancelled")
    assert [f["flake"] for f in verdict["flakes"]] == [FLAKE_SHARD_HANG]
    plan = decide(verdict, run_status="completed")
    assert plan["action"] == "rerun_all"


def test_基线OOM_只重跑失败job():
    base = _job("失败基线回归（只允许收缩）", conclusion="failure")
    verdict = classify_jobs([base])
    assert [f["flake"] for f in verdict["flakes"]] == [FLAKE_BASELINE_OOM]
    plan = decide(verdict, run_status="completed")
    assert plan["action"] == "rerun_failed" and plan["scope"] == "failed"


def test_其它job红算真失败_拒绝自动重跑():
    real = _job("代码质量检查", conclusion="failure")
    verdict = classify_jobs([real])
    assert [r["name"] for r in verdict["real"]] == ["代码质量检查"]
    assert decide(verdict)["action"] == "none"
    assert decide(verdict, force=False)["action"] == "none"


def test_已知flake与真失败并存_默认拒绝_force才继续():
    shard = _job("单元测试 (Python 3.12 / Shard 1 / ubuntu-22.04)", conclusion="failure",
                 steps=[_step("运行单元测试", conclusion="failure")])
    real = _job("安全扫描", conclusion="failure")
    verdict = classify_jobs([shard, real])
    assert decide(verdict)["action"] == "refuse"
    assert decide(verdict, force=True)["action"] == "rerun_all"


def test_attempt到上限不再重跑():
    base = _job("失败基线回归（只允许收缩）", conclusion="failure")
    verdict = classify_jobs([base])
    assert decide(verdict, attempt=MAX_RERUN_ATTEMPTS - 1)["action"] == "rerun_failed"
    assert decide(verdict, attempt=MAX_RERUN_ATTEMPTS)["action"] == "refuse"


def test_整条run被取消_在飞job是中断不是失败():
    jobs = [_job("代码质量检查", conclusion="cancelled"),
            _job("失败基线回归（只允许收缩）", conclusion="cancelled"),
            _job("安全扫描", conclusion="cancelled")]
    verdict = classify_jobs(jobs, run_conclusion="cancelled")
    assert verdict["real"] == []
    assert len(verdict["interrupted"]) == 3
    assert decide(verdict, run_status="completed")["action"] == "none"


def test_job单独取消除非整条run取消仍算真失败():
    jobs = [_job("代码质量检查", conclusion="cancelled")]
    verdict = classify_jobs(jobs, run_conclusion="failure")
    assert [r["name"] for r in verdict["real"]] == ["代码质量检查"]

def test_摘要与详情合并_详情优先且补上jobs():
    summary = {"databaseId": 1, "displayTitle": "标题", "attempt": 1, "status": "completed"}
    detail = {"databaseId": 1, "jobs": [{"name": "代码质量检查", "conclusion": "success"}], "status": "completed"}
    merged = merge_run_summary(summary, detail)
    assert merged["jobs"] and merged["displayTitle"] == "标题"
    assert merge_run_summary({"displayTitle": "旧标题"}, {"displayTitle": "新标题"})["displayTitle"] == "新标题"
    assert merge_run_summary({}, {}) == {}


def test_只有摘要时判读不会假绿():
    # 回归：run list 只回摘要（无 jobs）时，判读必须**先取详情**，否则会得出"0 个 job"。
    summary = {"databaseId": 2, "status": "completed", "conclusion": "failure"}
    verdict = classify_jobs([])
    assert verdict["real"] == []  # 空输入本身是空；真实入口必须先 merge 再判读
    merged = merge_run_summary(summary, {"jobs": [], "conclusion": "failure"})
    assert merged["conclusion"] == "failure"
