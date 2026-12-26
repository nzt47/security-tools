# -*- coding: utf-8 -*-
"""工作流运行 checkpoint（Phase 1b，2026-12-26）：断点续跑的持久化最小实现。

设计：每次工作流执行一个 run_id；失败时把「已完成步骤 + 上下文」写入
data/workflow_runs/<run_id>.json；调用方用 resume_run_id 续跑，跳过已完成步骤。
成功或 dry-run 不落盘/清理；文件属运行期留痕（.gitignore 已忽略）。
锁纪律：本模块的 I/O 由执行器在锁外调用（_execute_workflow 的 with 块之外）。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[2]
RUN_DIR = ROOT / "data" / "workflow_runs"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _path(run_id: str) -> Optional[Path]:
    text = str(run_id or "").strip()
    if not _ID_RE.match(text):
        return None
    return RUN_DIR / (text + ".json")


def save_checkpoint(run_id: str, workflow_id: str, task_text: str, params: Dict[str, Any],
                    ctx: Dict[str, Any], done_steps: Iterable[str]) -> Optional[str]:
    path = _path(run_id)
    if path is None:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "run_id": run_id,
            "workflow_id": workflow_id,
            "task_text": str(task_text or "")[:500],
            "params": params or {},
            "done_steps": list(done_steps or []),
            "ctx": ctx or {},
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(str(tmp), str(path))
        return str(path)
    except Exception:  # noqa: BLE001  checkpoint 失败不得影响主流程
        return None


def load_checkpoint(run_id: str) -> Optional[Dict[str, Any]]:
    path = _path(run_id)
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def clear_checkpoint(run_id: str) -> bool:
    path = _path(run_id)
    if path is None:
        return False
    try:
        if path.is_file():
            path.unlink()
        return True
    except Exception:  # noqa: BLE001
        return False


def list_checkpoints() -> List[str]:
    try:
        return sorted(p.stem for p in RUN_DIR.glob("*.json"))
    except Exception:  # noqa: BLE001
        return []