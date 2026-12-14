#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""会话任务交接 CLI（Rollover Handoff）：构建 / 查看 / 渲染。

用法：
  python scripts/session_handoff_cli.py --session <id> --build
  python scripts/session_handoff_cli.py --session <id> --show [--version N]
  python scripts/session_handoff_cli.py --session <id> --render

只读会话消息文件（data/sessions/<id>/messages.jsonl）并写 data/session_handoffs/；
不调用模型（确定性提取；提取不到的字段在 unknowns 里明示）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.context import session_handoff as H  # noqa: E402

_SAFE_SID = re.compile(r"^[\w.\-]{1,128}$")


def _messages(session_id: str):
    if not _SAFE_SID.match(session_id):
        raise SystemExit("session id 非法（只允许字母数字 . _ -）")
    path = ROOT / "data" / "sessions" / session_id / "messages.jsonl"
    if not path.exists():
        raise SystemExit("找不到会话消息：%s" % path)
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            out.append(doc)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="会话任务交接（Rollover Handoff）")
    ap.add_argument("--session", required=True)
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--version", type=int, default=None)
    args = ap.parse_args(argv)
    sid = args.session
    if args.build:
        doc = H.build_handoff(sid, _messages(sid))
        res = H.save_handoff(doc)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.show:
        doc = H.load_handoff(sid, version=args.version)
        if doc is None:
            print("没有交接（先 --build）")
            return 1
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    if args.render:
        doc = H.load_handoff(sid, version=args.version)
        if doc is None:
            print("没有交接（先 --build）")
            return 1
        print(H.render_handoff_text(doc))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
