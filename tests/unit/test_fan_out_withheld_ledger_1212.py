"""fan_out 审批扣留台账（2026-12-12）：让「闸门收窄多久」这个决定有数据可依。

此前 withheld_approval 只活在每次调用的返回体里 —— 没有历史、没有分母，
「扣留频率」只能靠翻对话。本台账每次调用写一行（含「没有扣留」的那次）。
"""

from __future__ import annotations

import json
import os

from agent.tools import fan_out_tools as F


def test_写台账带逐任务扣留项(tmp_path):
    path = tmp_path / "fan_out_withheld.jsonl"
    items = [
        {"index": 0, "line": "netops", "withheld_approval": ["shell_exec"]},
        {"index": 1, "line": "netops", "withheld_approval": []},
    ]
    assert F.record_withheld_observation(items, path=str(path)) is True
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert row["tasks"] == 2
    assert row["tasks_with_withheld"] == 1
    assert row["withheld_tools"] == ["shell_exec"]
    assert row["withheld_by_task"][0] == {"index": 0, "line": "netops",
                                          "tools": ["shell_exec"]}
    assert row["ts"]


def test_没有扣留也写一行_否则分母缺失(tmp_path):
    path = tmp_path / "w.jsonl"
    F.record_withheld_observation([{"index": 0, "withheld_approval": []}], path=str(path))
    F.record_withheld_observation([{"index": 1, "withheld_approval": []}], path=str(path))
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 2
    assert all(r["tasks_with_withheld"] == 0 for r in rows)
    assert all(r["withheld_tools"] == [] for r in rows)


def test_写失败不打断委派():
    bad = (os.path.join("Z:", "no-such-dir-xyz", "w.jsonl")
           if os.name == "nt" else "/proc/nonexistent/w.jsonl")
    assert F.record_withheld_observation([{"withheld_approval": ["a"]}], path=bad) is False


def test_默认路径在_data_monitoring():
    assert F.WITHHELD_LEDGER_RELPATH == os.path.join("data", "monitoring",
                                                     "fan_out_withheld.jsonl")
