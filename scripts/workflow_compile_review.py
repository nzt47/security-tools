#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""编译/L2 重规划人审 CLI（Phase 2 残余；默认关，只取候选、不保存/不执行）。

用法：
  python scripts/workflow_compile_review.py compile --intent "读取 README"
  python scripts/workflow_compile_review.py replan --workflow-id wf-xxx --failed-step s1 --error "timeout"
需要服务已部署且 CP_WORKFLOW_COMPILER_ENABLED=1（否则 403 COMPILER_DISABLED）。
token 取环境变量 FLASK_API_TOKEN 或仓库根 .env；base 取 YUNSHU_API_BASE 或 http://127.0.0.1:5678。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENDPOINTS = {
    "compile": "/api/workflow-learning/compile",
    "replan": "/api/workflow-learning/replan",
    "accept": "/api/workflow-learning/review/accept",
}


def _token() -> str:
    tok = os.environ.get("FLASK_API_TOKEN", "").strip()
    if tok:
        return tok
    env = ROOT / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("FLASK_API_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _post(endpoint: str, body: dict) -> tuple:
    base = os.environ.get("YUNSHU_API_BASE", "http://127.0.0.1:5678").rstrip("/")
    token = _token()
    if not token:
        raise SystemExit("缺少 FLASK_API_TOKEN（环境变量或 .env）")
    req = urllib.request.Request(
        base + endpoint, method="POST",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return exc.code, {"ok": False, "error": raw[:300]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="workflow compile/replan human-review CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compile")
    c.add_argument("--intent", required=True)
    c.add_argument("--params", default="")
    c.add_argument("--max-attempts", type=int, default=2)
    r = sub.add_parser("replan")
    r.add_argument("--workflow-id", required=True)
    r.add_argument("--failed-step", required=True)
    r.add_argument("--error", default="")
    r.add_argument("--intent", default="")
    a = sub.add_parser("accept")
    a.add_argument("--candidate", required=True, help="候选 IR 的 JSON 文件路径")
    a.add_argument("--approve", action="store_true", help="显式人审批准")
    a.add_argument("--task-text", default="")
    a.add_argument("--source", default="cli")
    a.add_argument("--source-workflow-id", default="",
                   help="重规划来源工作流 id；批准后重置其 L2 重规划计数")
    args = ap.parse_args(argv)
    if args.cmd == "accept":
        if not args.approve:
            print("必须显式加 --approve 才能保存候选（存为 draft/disabled，不执行/不启用）",
                  file=sys.stderr)
            return 2
        try:
            candidate = json.loads(Path(args.candidate).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise SystemExit("读取候选 JSON 失败: %s" % exc)
        body = {"candidate": candidate, "approve": True, "source": args.source}
        if args.task_text:
            body["task_text"] = args.task_text
        if args.source_workflow_id:
            body["source_workflow_id"] = args.source_workflow_id
    elif args.cmd == "compile":
        body = {"intent": args.intent, "max_attempts": args.max_attempts}
        if args.params:
            try:
                body["params"] = json.loads(args.params)
            except Exception as exc:  # noqa: BLE001
                raise SystemExit("--params 必须是 JSON 对象: %s" % exc)
    else:
        body = {"workflow_id": args.workflow_id, "failed_step": args.failed_step,
                "error": args.error}
        if args.intent:
            body["intent"] = args.intent
    status, data = _post(ENDPOINTS[args.cmd], body)
    print(json.dumps(data, ensure_ascii=False, indent=1))
    if status >= 400:
        print("候选未返回（HTTP %s）；需人审、不会自动发布/执行。" % status, file=sys.stderr)
        return 1
    print("候选已返回：requires_human_review=true；本命令不保存/不执行，请人工复核。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())