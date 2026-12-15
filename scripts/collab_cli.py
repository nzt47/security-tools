# -*- coding: utf-8 -*-
"""DSH ↔ 云枢 协作 CLI（DSH 侧入口，零 token）。

用法：
  python scripts/collab_cli.py status [--side dsh] [--json]         # git/CI + 未读
  python scripts/collab_cli.py list [--side dsh] [--limit 20]       # 台账最近消息
  python scripts/collab_cli.py post --title T --body B --to yunshu  # 给云枢/操作者留言
  python scripts/collab_cli.py post --title T --body-file f.md --kind handoff
  python scripts/collab_cli.py ack <id...> | --all                  # 标记已读
  python scripts/collab_cli.py reply <id> --body B                  # 回复（自动回执原消息）
  python scripts/collab_cli.py check                                # 交接开场自检（status 精简版）

消息作者固定为 dsh（--author 可改成 owner 做人工留言）；默认 to=yunshu。
与云枢侧接口 /api/collab/messages 读写同一份 data/collab/ledger.jsonl。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.collab import git_activity, ledger  # noqa: E402


def _stdout_utf8() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _live_ci(root: Path) -> dict:
    """现场查主 CI（gh 网络请求，仅 CLI 显式 --live-ci 时用；失败如实返回）。"""
    try:
        proc = subprocess.run(
            ["gh", "run", "list", "--workflow=ci.yml", "--branch", "master", "-L", "1",
             "--json", "databaseId,headSha,status,conclusion,displayTitle,createdAt,url"],
            cwd=str(root), capture_output=True, timeout=25,
        )
        if proc.returncode != 0:
            return {"error": "gh_failed"}
        rows = json.loads((proc.stdout or b"{}[]").decode("utf-8", errors="replace") or "[]")
        if not isinstance(rows, list) or not rows:
            return {"error": "no_runs"}
        r = rows[0]
        return {
            "id": r.get("databaseId"), "head": r.get("headSha"),
            "status": r.get("status"), "conclusion": r.get("conclusion"),
            "title": r.get("displayTitle"), "created_at": r.get("createdAt"),
            "url": r.get("url"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}


def _snapshot(root: Path, live_ci: bool = False) -> dict:
    snap = git_activity.snapshot(root, recent=5, cache_ttl=0)
    if live_ci:
        snap["ci_live"] = _live_ci(root)
    return snap


def _print_status(root: Path, side: str, snap: dict, as_json: bool) -> None:
    unread = ledger.unread_for(side, root=root)
    recent = ledger.read_messages(side=side, limit=5, root=root)
    if as_json:
        print(json.dumps({"side": side, "git_ci": snap,
                          "unread": len(unread), "recent": recent},
                         ensure_ascii=False, indent=2))
        return
    text = git_activity.render_text(snap)
    if text:
        print(text)
    live = snap.get("ci_live")
    if live:
        if live.get("error"):
            print("CI 实时查询失败：%s" % live.get("error"))
        else:
            print("CI 实时（gh）：run %s %s %s — %s" % (
                live.get("id"), live.get("status"), live.get("conclusion"),
                str(live.get("title") or "")[:50]))
    print("协作台账：未读 %s %d 条（最近 %d 条）" % (side, len(unread), len(recent)))
    for m in recent:
        mark = "*" if m in unread else " "
        print("  %s [%s] %s — %s（%s，%s）" % (
            mark, m.get("kind"), m.get("title") or "（无标题）",
            str(m.get("body") or "")[:100], m.get("author"), m.get("ts")))
        if m.get("id"):
            print("      id=%s" % m.get("id"))
    if not recent:
        print("  （暂无消息）")


def cmd_status(args) -> int:
    root = Path(args.root)
    snap = _snapshot(root, live_ci=args.live_ci)
    if args.json:
        _print_status(root, args.side, snap, True)
    else:
        _print_status(root, args.side, snap, False)
    return 0


def cmd_check(args) -> int:
    root = Path(args.root)
    snap = _snapshot(root)
    text = git_activity.render_text(snap)
    if text:
        print(text)
    for side in ("dsh", "yunshu"):
        unread = ledger.unread_for(side, root=root)
        print("未读 %s：%d 条" % (side, len(unread)))
        for m in unread[-3:]:
            print("  [%s] %s（from %s，id %s）" % (
                m.get("kind"), m.get("title") or "（无标题）", m.get("author"), m.get("id")))
    return 0


def cmd_list(args) -> int:
    root = Path(args.root)
    rows = (ledger.unread_for(args.side, root=root) if args.unread
            else ledger.read_messages(side=args.side, limit=args.limit, root=root))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("（暂无消息）")
        return 0
    for m in rows:
        print("[%s] %s — %s" % (m.get("kind"), m.get("title") or "（无标题）",
                               str(m.get("body") or "")[:200]))
        print("    id=%s from=%s to=%s at=%s read_by=%s" % (
            m.get("id"), m.get("author"), m.get("to"), m.get("ts"), m.get("read_by")))
    return 0


def _read_body(args) -> str:
    if args.body is not None:
        return args.body
    if args.body_file:
        return Path(args.body_file).read_text(encoding="utf-8")
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def cmd_post(args) -> int:
    root = Path(args.root)
    body = _read_body(args)
    try:
        msg = ledger.append_message(
            args.title or "", body,
            author=args.author, to=args.to, kind=args.kind,
            refs=args.refs.split(",") if args.refs else None,
            reply_to=args.reply_to or "", root=root)
    except ValueError as exc:
        print("参数错误：%s" % exc, file=sys.stderr)
        return 2
    print("已写入协作台账：id=%s at=%s" % (msg.get("id"), msg.get("ts")))
    return 0


def cmd_reply(args) -> int:
    root = Path(args.root)
    body = _read_body(args)
    try:
        msg = ledger.append_message(
            args.title or ("回复 " + args.reply_to), body,
            author=args.author, to=args.to or "yunshu", kind=args.kind or "answer",
            reply_to=args.reply_to, root=root)
    except ValueError as exc:
        print("参数错误：%s" % exc, file=sys.stderr)
        return 2
    print("已回复并回执：id=%s reply_to=%s" % (msg.get("id"), args.reply_to))
    return 0


def cmd_ack(args) -> int:
    root = Path(args.root)
    ids = []
    if args.all:
        ids = [m.get("id") for m in ledger.unread_for(args.side, root=root) if m.get("id")]
    else:
        ids = list(args.ids or [])
    if not ids:
        print("没有需要标记的消息")
        return 0
    n = ledger.ack_messages(args.side, ids, root=root, by="cli")
    print("已标记 %d 条为 %s 已读" % (n, args.side))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="DSH ↔ 云枢 协作台账 / git 共同认知 CLI")
    p.add_argument("--root", default=str(ROOT), help="仓库根（默认本仓库）")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("status", help="git/CI + 未读消息")
    sp.add_argument("--side", default="dsh")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--live-ci", action="store_true")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("check", help="交接开场自检（两方未读 + git）")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("list", help="列出台账消息")
    sp.add_argument("--side", default=None)
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--unread", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("post", help="写一条消息")
    sp.add_argument("--title", default="")
    sp.add_argument("--body", default=None)
    sp.add_argument("--body-file", default="")
    sp.add_argument("--to", default="yunshu", choices=list(ledger.TARGETS))
    sp.add_argument("--kind", default="note", choices=list(ledger.KINDS))
    sp.add_argument("--author", default="dsh", choices=list(ledger.AUTHORS))
    sp.add_argument("--refs", default="", help="逗号分隔的引用（commit/doc/CI）")
    sp.add_argument("--reply-to", default="")
    sp.set_defaults(func=cmd_post)

    sp = sub.add_parser("reply", help="回复一条消息（自动回执）")
    sp.add_argument("reply_to")
    sp.add_argument("--title", default="")
    sp.add_argument("--body", default=None)
    sp.add_argument("--body-file", default="")
    sp.add_argument("--to", default="yunshu", choices=list(ledger.TARGETS))
    sp.add_argument("--kind", default="answer", choices=list(ledger.KINDS))
    sp.add_argument("--author", default="dsh", choices=list(ledger.AUTHORS))
    sp.set_defaults(func=cmd_reply)

    sp = sub.add_parser("ack", help="标记已读")
    sp.add_argument("ids", nargs="*")
    sp.add_argument("--side", default="dsh")
    sp.add_argument("--all", action="store_true")
    sp.set_defaults(func=cmd_ack)
    return p


def main(argv=None) -> int:
    _stdout_utf8()
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
