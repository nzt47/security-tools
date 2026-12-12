# -*- coding: utf-8 -*-
"""shadow 观测台账 + 放行判据报告 —— 单测（2026-12-10 · P0 toolset-budget-shadow-gate）

## 这个文件防的是什么

Owner 2026-12-05 定的放行路径是「继续 shadow 累计一周，等出现多轮 safe 且无反例」。
这句话在实现上曾经**不可能满足**：裁决只写进 `context_stats`（纯内存）与
stderr 日志（每次部署一个文件），部署一次就归零。所以本文件的判据不是"函数能跑"，
而是三件**可回归**的事：

1. 一轮观测**真的落盘**（追加一行、字段与 `shadow_verdict` 同口径），重启后还在；
2. 台账坏行/半行/不可写**都不得打断对话**（旁路姿态），且坏行被跳过而不是整份报废；
3. 报告把「既是 would_drop、又真被调用」的工具点名为**结构性反例**，
   并据此判"不可放行" —— 不允许在无反例证据时判可放行（宁可少放行，不可假绿）。
"""
from __future__ import annotations

import json
import os

import pytest

from agent.capregistry import pruning as P
from scripts.audit import toolset_budget_shadow_report as R


# ── 台账写入 ────────────────────────────────────────────────

def test_一轮观测落盘且字段与裁决同口径(tmp_path):
    target = tmp_path / "ledger.jsonl"
    rec = P.record_shadow_observation(
        budget=7000, tool_count=39, would_drop=["compress", "read_spill", "xlsx_read"],
        used_tools=["xlsx_read", "read_file"], used_tokens=9538, now=1765382400.0,
        path=target)
    assert rec is not None and rec["verdict"] == "counterexample"
    assert rec["used_dropped"] == ["xlsx_read"]
    lines = target.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    on_disk = json.loads(lines[0])
    for key in ("ts", "at", "source", "budget", "tool_count", "used_tokens",
                "would_drop", "would_drop_count", "used_tools_count",
                "used_dropped", "verdict"):
        assert key in on_disk, key
    assert on_disk["would_drop"] == ["compress", "read_spill", "xlsx_read"]
    assert on_disk["used_tokens"] == 9538


def test_不给裁决时自己算_safe(tmp_path):
    target = tmp_path / "ledger.jsonl"
    rec = P.record_shadow_observation(would_drop=["compress"], used_tools=["read_file"],
                                      path=target)
    assert rec["verdict"] == "safe" and rec["used_dropped"] == []


def test_给了裁决就照抄不重算(tmp_path):
    target = tmp_path / "ledger.jsonl"
    rec = P.record_shadow_observation(
        would_drop=["compress"], used_tools=["compress"], path=target,
        verdict={"used_dropped": [], "verdict": "safe"})
    # 调用方已裁决 ⇒ 台账不得自作主张把 safe 翻成反例（口径由上游唯一决定）
    assert rec["verdict"] == "safe" and rec["used_dropped"] == []


def test_追加而不是覆盖(tmp_path):
    target = tmp_path / "ledger.jsonl"
    for i in range(3):
        P.record_shadow_observation(budget=7000, would_drop=["compress"], path=target,
                                    used_tools=["read_file"])
    assert len(P.read_shadow_observations(path=target)) == 3


def test_坏行跳过而不是整份报废(tmp_path):
    target = tmp_path / "ledger.jsonl"
    P.record_shadow_observation(would_drop=["compress"], path=target)
    with target.open("a", encoding="utf-8") as fh:
        fh.write("{不是合法 JSON\n")
        fh.write("\n")
    P.record_shadow_observation(would_drop=["read_spill"], path=target)
    rows = P.read_shadow_observations(path=target)
    assert len(rows) == 2 and rows[0]["would_drop"] == ["compress"]


def test_read_limit_取最近N条(tmp_path):
    target = tmp_path / "ledger.jsonl"
    for name in ("a", "b", "c"):
        P.record_shadow_observation(would_drop=[name], path=target)
    rows = P.read_shadow_observations(path=target, limit=2)
    assert [r["would_drop"] for r in rows] == [["b"], ["c"]]


def test_不可写路径不抛只返回None(tmp_path):
    # 把目录当文件写 ⇒ 必然失败；台账是旁路，不得把异常抛进对话
    assert P.record_shadow_observation(would_drop=["x"], path=tmp_path) is None
    assert P.read_shadow_observations(path=tmp_path) == []


def test_超上限裁剪保留最近N行(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "SHADOW_LEDGER_MAX_BYTES", 400)
    monkeypatch.setattr(P, "SHADOW_LEDGER_KEEP_LINES", 5)
    target = tmp_path / "ledger.jsonl"
    for i in range(40):
        P.record_shadow_observation(would_drop=["tool_%d" % i], path=target,
                                    used_tokens=1000)
    rows = P.read_shadow_observations(path=target)
    # 裁剪保留的必须是**最新**的尾巴，不是最早的头（写一次最多留 KEEP+1 行）
    assert 1 <= len(rows) <= 6
    assert rows[-1]["would_drop"] == ["tool_39"]
    assert all(r["would_drop"] != ["tool_00"] for r in rows)


def test_默认路径在已归类的data_monitoring下且随仓库根():
    path = P.shadow_ledger_path()
    assert path.name == "toolset_budget_shadow.jsonl"
    # 必须落在**已归类**的 data/ 子目录里：新顶层名会被归类闸点名（口径 §24）
    assert "data" in path.parts and "monitoring" in path.parts
    assert path.is_absolute()


# ── 报告：把观测翻成放行判据 ─────────────────────────────────

def _seed(tmp_path, rows):
    target = tmp_path / "ledger.jsonl"
    for row in rows:
        P.record_shadow_observation(path=target, **row)
    return target


def test_报告_有结构性反例即不可放行(tmp_path):
    target = _seed(tmp_path, [
        {"budget": 7000, "would_drop": ["compress", "xlsx_read"], "used_tools": ["xlsx_read"]},
    ])
    report = R.build_report(30, min_observations=1, ledger_path=str(target), budget=7000)
    assert report["counterexample"] == 1
    assert report["structural_blockers"] == ["xlsx_read"]
    assert report["ready"] is False
    assert "结构性反例" in report["reason"]


def test_报告_全safe且样本足够才放行(tmp_path):
    rows = [{"budget": 7000, "would_drop": ["compress"], "used_tools": ["read_file"]}
            for _ in range(14)]
    target = _seed(tmp_path, rows)
    report = R.build_report(30, min_observations=14, ledger_path=str(target), budget=7000)
    assert report["safe"] == 14 and report["counterexample"] == 0
    assert report["ready"] is True and "可达放行条件" in report["reason"]


def test_报告_样本不足不放行(tmp_path):
    target = _seed(tmp_path, [{"budget": 7000, "would_drop": ["compress"],
                               "used_tools": ["read_file"]}])
    report = R.build_report(30, min_observations=14, ledger_path=str(target), budget=7000)
    assert report["ready"] is False and "样本不足" in report["reason"]


# ── 判定预算：历史预算的行不参与判定（否则出口条件永远达不到）────

def test_报告_历史预算的行不参与判定(tmp_path):
    """2026-12-10 预算 7000→12000 后复现的坑：把两种预算混在一个窗口里判，
    「≥14 轮 would_drop 恒空」永远不可能达成（历史行不会消失）。"""
    rows = [{"budget": 7000, "would_drop": ["compress", "read_spill"],
             "used_tools": ["read_file"]} for _ in range(2)]
    rows += [{"budget": 12000, "would_drop": [], "used_tools": ["read_file"]}
             for _ in range(2)]
    target = _seed(tmp_path, rows)
    report = R.build_report(30, min_observations=2, ledger_path=str(target), budget=12000)
    assert report["target_budget"] == 12000
    assert report["observations"] == 2, "只判当前预算的行"
    assert report["excluded_observations"] == 2
    assert report["excluded_budgets"] == {"7000": 2}
    assert report["would_drop_freq"] == [], "历史预算的 would_drop 不许算进当前判据"
    assert report["ready"] is True and "不参与判定" in report["reason"]


def test_报告_历史预算的反例也不阻挡当前预算(tmp_path):
    rows = [{"budget": 7000, "would_drop": ["xlsx_read"], "used_tools": ["xlsx_read"]}]
    rows += [{"budget": 12000, "would_drop": [], "used_tools": ["read_file"]}
             for _ in range(2)]
    target = _seed(tmp_path, rows)
    report = R.build_report(30, min_observations=2, ledger_path=str(target), budget=12000)
    assert report["counterexample"] == 0 and report["ready"] is True
    assert report["excluded_observations"] == 1


def test_报告_当前预算的反例仍然阻挡(tmp_path):
    rows = [{"budget": 12000, "would_drop": ["compress"], "used_tools": ["compress"]}]
    rows += [{"budget": 12000, "would_drop": [], "used_tools": ["read_file"]}
             for _ in range(2)]
    target = _seed(tmp_path, rows)
    report = R.build_report(30, min_observations=2, ledger_path=str(target), budget=12000)
    assert report["ready"] is False and report["structural_blockers"] == ["compress"]


def test_当前预算读运行期配置而不是模块常量(tmp_path, monkeypatch):
    """A 级键已解锁 ⇒ 真值在覆盖层；pruning 的模块常量是导入期读 env 的，读它必然读到 0。"""
    class _Resolved:
        value = 12000

    import agent.settings.resolver as resolver

    monkeypatch.setattr(resolver, "resolve", lambda *a, **k: _Resolved())
    assert R.current_budget() == 12000

    def _boom(*a, **k):
        raise RuntimeError("resolver 不可用")

    monkeypatch.setattr(resolver, "resolve", _boom)
    monkeypatch.setattr(P, "default_token_budget", lambda: 4321)
    assert R.current_budget() == 4321


# ── 报告：台账上线前的历史日志（两种 INFO 格式 + 反例告警）────────

def test_日志模式能解析两种INFO与反例告警(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    name = "deploy_spawn_20261205_164006.err.log"
    (logs / name).write_text(
        "16:00:19 [INFO    ] agent.tool_schema_pruner : [SchemaPruner] token 预算 shadow"
        "（只看不裁）：39 个工具，预算 7000，若启用会裁 5 个 ['submit_task', 'xlsx_read',"
        " 'compress', 'read_spill']；估算 9538 tok\n"
        "16:00:52 [INFO    ] agent.lines.assembler : [lines] token 预算 shadow（只看不裁）："
        "预算 7000，若启用会裁 2 个 ['compress', 'read_spill']；估算 6898 tok\n"
        "16:41:06 [WARNING ] plugins.chat.stream      : [workbench][SSE] 预算 shadow **反例**："
        "本轮用了会被裁的工具 ['xlsx_read']（预算 7000，would_drop=['submit_task',"
        " 'ui_guard_check', 'xlsx_read', 'compress', 'read_spill']）—— 置 SHADOW=0 前必须先保护它们\n",
        encoding="utf-8")
    report = R.build_report(3650, from_logs=True, logs_dir=str(logs), min_observations=1)
    assert report["source"] == "logs"
    assert report["observations"] == 3
    assert report["counterexample"] == 1
    assert report["unknown"] == 2
    assert report["structural_blockers"] == ["xlsx_read"]
    freq = {row["tool"]: row["turns_in_would_drop"] for row in report["would_drop_freq"]}
    assert freq["compress"] == 3 and freq["ui_guard_check"] == 1
    assert report["ready"] is False


def test_日志模式无日志目录时返回空报告(tmp_path):
    report = R.build_report(30, from_logs=True, logs_dir=str(tmp_path / "nope"))
    assert report["observations"] == 0 and report["ready"] is False


def test_退出码_未达为1_soft为0(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "build_report", lambda *a, **k: {
        "ready": False, "reason": "x", "source": "ledger", "window_days": 30,
        "observations": 0, "safe": 0, "counterexample": 0, "unknown": 0,
        "days_with_data": 0, "budgets": {}, "would_drop_freq": [],
        "structural_blockers": [], "first_at": "", "last_at": ""})
    assert R.main(["--soft"]) == 0
    assert R.main([]) == 1


def test_退出码_天数越界为2():
    assert R.main(["--days", "0"]) == 2
    assert R.main(["--days", "999"]) == 2


# ── 编排器每轮接入（2026-12-12）───────────────────────────────
#
# 台账 12-10 上线后一直**没有生产调用方**：9 行全是探针写的（used_tools 全 None）⇒
# 「≥14 轮 would_drop 恒空」永远到不了。下面是接入点的契约：
#   · 只有 shadow 轮 + 本轮真的调了工具，才写一行（纯文本轮不记，否则判据被刷成 safe）；
#   · 判定沿用 shadow_verdict，不另算一套；
#   · 真实调用工具 ∩ 会裁工具 ⇒ counterexample（这正是闸门要拦的那一类）。


def _plan(shadow=True, dropped=(), budget=12000, kept=35, used_tokens=9000):
    return {"shadow": shadow, "dropped": list(dropped), "budget_tokens": budget,
            "kept_count": kept, "used_tokens": used_tokens}


def _steps(*names):
    out = []
    for i, name in enumerate(names):
        out.append({"type": "tool_call", "tool": name, "args": {}, "id": f"c{i}"})
        out.append({"type": "tool_result", "tool": name, "id": f"c{i}",
                    "status": "success", "summary": ""})
    return out


def test_每轮接入_把本轮真调用的工具写进台账(tmp_path):
    target = tmp_path / "ledger.jsonl"
    rec = P.record_round_from_steps(plan=_plan(dropped=["compress"]),
                                    steps=_steps("read_file"), path=target)
    assert rec is not None
    assert rec["used_tools_count"] == 1 and rec["verdict"] == "safe"
    assert rec["budget"] == 12000
    assert rec["tool_count"] == 36          # kept 35 + dropped 1
    on_disk = json.loads(target.read_text(encoding="utf-8").strip())
    assert on_disk["used_tools_count"] == 1


def test_每轮接入_真用到会裁的工具就是反例(tmp_path):
    target = tmp_path / "ledger.jsonl"
    rec = P.record_round_from_steps(plan=_plan(dropped=["read_spill"]),
                                    steps=_steps("read_spill"), path=target)
    assert rec["verdict"] == "counterexample"
    assert rec["used_dropped"] == ["read_spill"]


def test_每轮接入_非shadow轮不记(tmp_path):
    target = tmp_path / "ledger.jsonl"
    assert P.record_round_from_steps(plan=_plan(shadow=False, dropped=["compress"]),
                                     steps=_steps("compress"), path=target) is None
    assert not target.exists()


def test_每轮接入_纯文本轮不记_否则判据被刷成safe(tmp_path):
    target = tmp_path / "ledger.jsonl"
    assert P.record_round_from_steps(plan=_plan(dropped=["compress"]),
                                     steps=[], path=target) is None
    assert not target.exists()
