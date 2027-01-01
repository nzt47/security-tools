#!/usr/bin/env python
"""会话任务台账投影重建/一致性检查（Phase 0）。

用法：
  python scripts/task_rebuild.py --db data/tasks.db --check
  python scripts/task_rebuild.py --db data/tasks.db --rebuild

从 task_events 重放 tasks 状态字段（步骤明细不从事件重建，但计数器按 steps 表重算）。
--check 只读，不一致返回非零。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from agent.tasks import recovery  # noqa: E402
from agent.tasks.service import default_db_path  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="会话任务台账投影重建/一致性检查")
    parser.add_argument("--db", default="", help="任务库路径（默认 CP_TASKS_DB 或 data/tasks.db）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="只读一致性检查")
    group.add_argument("--rebuild", action="store_true", help="从事件重放重建任务投影")
    args = parser.parse_args(argv)
    path = args.db or default_db_path()
    if not os.path.exists(path):
        print(json.dumps({"ok": False, "code": "not_found",
                          "error": "任务库不存在：%s" % path}, ensure_ascii=False))
        return 1
    if args.check:
        out = recovery.check_projection(path)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0 if out.get("ok") else 1
    out = recovery.rebuild_projection(path)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
