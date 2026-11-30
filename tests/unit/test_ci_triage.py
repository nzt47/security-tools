"""`scripts/ci_triage.py` —— 一次看完 CI 失败（2026-11-30）

【为什么钉】它是"判读 + 定性"的合流点：判据本身在 ci_flake_rerun / daily_regression_triage
里，这里只有**折成一句结论 + 一条下一步命令**。写错会让人把真失败当 flake 重跑（放水），
所以把四种结论（green / flake / real / refuse）逐条钉死。
"""
from __future__ import annotations

from scripts.ci_triage import recommend

FLAKE = {"name": "单元测试 (Python 3.12 / Shard 4 / windows-latest)", "conclusion": "failure",
         "status": "completed", "flake": "shard_hang", "reason": "分片单元测试失败/取消"}


def test_全绿时无需处置():
    advice = recommend({"ok": 30, "flakes": [], "real": []}, {"action": "none"}, [], 1)
    assert advice["verdict"] == "green" and advice["command"] == ""


def test_只有已知flake时给重跑命令与唯一失败用例():
    verdict = {"ok": 29, "flakes": [FLAKE], "real": []}
    plan = {"action": "rerun_failed", "scope": "failed", "reason": "只有已知 flake"}
    failures = [{"classname": "tests.unit.test_x.T", "name": "test_y", "message": "boom"}]
    advice = recommend(verdict, plan, failures, 42)
    assert advice["verdict"] == "flake"
    assert "test_x.T::test_y" in advice["text"]
    assert advice["command"] == "python scripts/ci_flake_rerun.py --run 42 --execute"


def test_真有非已知失败时拒绝自动重跑且不给命令():
    verdict = {"ok": 28, "flakes": [FLAKE],
               "real": [{"name": "代码质量检查", "conclusion": "failure"}]}
    advice = recommend(verdict, {"action": "refuse"}, [], 7)
    assert advice["verdict"] == "real"
    assert "代码质量检查" in advice["text"] and advice["command"] == ""


def test_判读拒绝时如实说不重跑():
    verdict = {"ok": 29, "flakes": [FLAKE], "real": []}
    advice = recommend(verdict, {"action": "refuse", "reason": "attempt 已达上限"}, [], 9)
    assert advice["verdict"] == "refuse" and advice["command"] == ""
    assert "attempt 已达上限" in advice["text"]
