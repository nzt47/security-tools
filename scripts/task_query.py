#!/usr/bin/env python
"""会话任务台账只读查询 CLI（Phase 0）。

用法：
  python scripts/task_query.py summary
  python scripts/task_query.py running [--limit 50]
  python scripts/task_query.py list [--status failed,partial] [--session-id X] [--limit 50]
  python scripts/task_query.py show <task_id>
  python scripts/task_query.py why <task_id>

只读：不创建/恢复任务；--db 可指向测试库（默认 data/tasks.db 或 CP_TASKS_DB）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from agent.tasks.service import TaskService, default_db_path  # noqa: E402


def _svc(args) -> TaskService:
    return TaskService(args.db or default_db_path())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="云枢会话任务台账只读查询")
    parser.add_argument("--db", default="", help="任务库路径（默认 CP_TASKS_DB 或 data/tasks.db）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("summary", help="各状态计数/阻塞原因/最老 running")
    p_run = sub.add_parser("running", help="当前未终态任务（queued/running/blocked/cancelling）")
    p_run.add_argument("--limit", type=int, default=50)
    p_list = sub.add_parser("list", help="按状态/会话列出任务")
    p_list.add_argument("--status", default="")
    p_list.add_argument("--session-id", default="")
    p_list.add_argument("--kind", default="")
    p_list.add_argument("--limit", type=int, default=50)
    p_list.add_argument("--offset", type=int, default=0)
    p_show = sub.add_parser("show", help="任务详情（步骤/阻塞/失败步骤）")
    p_show.add_argument("task_id")
    p_why = sub.add_parser("why", help="失败/部分完成原因（失败步骤 + 事件时间线）")
    p_why.add_argument("task_id")
    p_why.add_argument("--limit", type=int, default=200)
    args = parser.parse_args(argv)

    svc = _svc(args)
    if args.cmd == "summary":
        out = svc.summary()
    elif args.cmd == "running":
        out = svc.list_tasks(statuses=["queued", "running", "blocked", "cancelling"],
                             limit=args.limit)
    elif args.cmd == "list":
        statuses = [s.strip() for s in str(args.status or "").split(",") if s.strip()]
        out = svc.list_tasks(statuses=statuses or None, session_id=args.session_id,
                             kind=args.kind, limit=args.limit, offset=args.offset)
    elif args.cmd == "show":
        detail = svc.detail(args.task_id)
        out = detail if detail is not None else {
            "ok": False, "code": "not_found", "error": "任务不存在：%s" % args.task_id}
    elif args.cmd == "why":
        detail = svc.detail(args.task_id)
        if detail is None:
            out = {"ok": False, "code": "not_found", "error": "任务不存在：%s" % args.task_id}
        else:
            task = detail.get("task") or {}
            out = {
                "ok": True, "task_id": args.task_id, "status": task.get("status"),
                "error_code": task.get("error_code"), "error_message": task.get("error_message"),
                "unresolved_failures": task.get("unresolved_failures"),
                "failed_steps": detail.get("failed_steps") or [],
                "events": svc.events(args.task_id, limit=args.limit),
            }
    else:
        out = {"ok": False, "code": "unknown_command", "error": str(args.cmd)}
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
