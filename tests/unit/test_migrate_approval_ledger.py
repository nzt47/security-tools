"""审批台账合并迁移（2026-12-12）：只测纯函数（不碰真实台账）。

钉三件：
  1. 按 record_id 去重，primary 优先，按 created_at 升序；
  2. 状态分布统计如实（不合并口径）；
  3. 坏行跳过，不因一行脏数据丢整份。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import migrate_approval_ledger as M  # noqa: E402


def _rec(rid, created, state="approved"):
    return {"record_id": rid, "created_at": created, "state": state}


def test_按id去重且primary优先():
    primary = [_rec("a", "2026-01-02"), _rec("b", "2026-01-01", "rejected")]
    secondary = [_rec("a", "2026-01-02", "merged"), _rec("c", "2026-01-03")]
    rows, dup = M.merge_records(primary, secondary)
    assert dup == 1
    assert [r["record_id"] for r in rows] == ["b", "a", "c"], "按 created_at 升序"
    assert rows[1]["state"] == "approved", "primary 优先（不被 secondary 覆盖）"


def test_状态分布():
    rows = [_rec("a", "x", "pending_review"), _rec("b", "y", "rejected"),
            _rec("c", "z", "rejected"), {"record_id": "d", "created_at": "w"}]
    assert M.state_counts(rows) == {"pending_review": 1, "rejected": 2, "?": 1}


def test_坏行跳过(tmp_path):
    p = tmp_path / "ledger.jsonl"
    p.write_text(
        json.dumps(_rec("ok1", "2026-01-01")) + "\n"
        + "{not json\n"
        + "\n"
        + json.dumps({"record_id": ""}) + "\n"
        + json.dumps(_rec("ok2", "2026-01-02")) + "\n",
        encoding="utf-8")
    rows = M.read_ledger(p)
    assert [r["record_id"] for r in rows] == ["ok1", "ok2"]


def test_文件不存在返回空(tmp_path):
    assert M.read_ledger(tmp_path / "nope.jsonl") == []
