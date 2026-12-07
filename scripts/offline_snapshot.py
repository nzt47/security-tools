#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""反馈中心「离线只读快照」——云枢不启动也能看（2026-12-08，Owner 反馈 #56）

为什么是"快照"而不是"第二个后端"：
  · 口径里服务只 bind 127.0.0.1、所有 /api/* 都要令牌 + 后端进程；为了"没启动时能看"
    再起一个 Flask 就是第二个真源、第二套鉴权、第二个端口 —— 不值。
  · 反馈真源是一张 SQLite 表（data/feedback/feedback.db）。**只读打开**它、渲染成一个
    **自包含 HTML**（内联 CSS、无外链、无脚本），双击就能看，断网也能看。

用法：
    python scripts/offline_snapshot.py                 # 生成 data/exports/offline/feedback_latest.html
    python scripts/offline_snapshot.py --open          # 生成并用默认浏览器打开
    python scripts/offline_snapshot.py --json          # 只输出读数（路径/条数），给脚本用
    python scripts/offline_snapshot.py --db <path> --out <dir> --limit 500

边界（如实标注）：
  · 只读 feedback 表；资产/提示词/记忆不在这里（它们要各自的真源，另行扩展）；
  · 打开的是**生成那一刻**的内容；要最新就再跑一次（或双击桌面「云枢反馈快照」）；
  · 不写任何库、不改状态；要处理（编辑/标记已解决）仍然要启动云枢。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sqlite3
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "feedback" / "feedback.db"
DEFAULT_OUT = REPO_ROOT / "data" / "exports" / "offline"
LATEST_NAME = "feedback_latest.html"

#: 与页面上「反馈中心」同一套状态中文（读快照的人不该再查代码）
STATUS_LABEL = {"pending": "待处理", "analyzed": "已分析", "resolved": "已解决", "archived": "已归档"}

_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 28px 48px; font: 14px/1.55 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
       background: #0b1220; color: #e6edf7; }
h1 { font-size: 20px; margin: 0 0 4px; }
.sub { color: #8aa0bd; font-size: 12px; margin-bottom: 18px; }
.cards { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; }
.card { border: 1px solid #1e2b45; background: #111c33; border-radius: 8px; padding: 8px 12px; min-width: 96px; }
.card .k { color: #8aa0bd; font-size: 11px; }
.card .v { font-family: ui-monospace, Consolas, monospace; font-size: 18px; color: #5fd0ff; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { border-bottom: 1px solid #1e2b45; padding: 7px 8px; text-align: left; vertical-align: top; }
th { color: #8aa0bd; font-weight: 600; font-size: 12px; position: sticky; top: 0; background: #0b1220; }
td.time { white-space: nowrap; color: #8aa0bd; font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
.comment { white-space: pre-wrap; word-break: break-word; }
.tag { display: inline-block; padding: 0 6px; border-radius: 4px; background: #1b2942; color: #b9cbe6; font-size: 11px; }
.tag.resolved { background: #14351f; color: #6ee7a0; }
.tag.pending { background: #3a2c12; color: #f5c26b; }
.empty { color: #8aa0bd; padding: 24px 0; }
.foot { margin-top: 18px; color: #6f8099; font-size: 12px; }
"""


def _dt(ts: Optional[float]) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def _read_rows(db_path: Path, limit: int) -> Dict[str, Any]:
    """只读打开 feedback.db；库/表不存在时如实返回空（不是报错、也不造库）"""
    out: Dict[str, Any] = {"ok": False, "error": "", "rows": [], "counts": {}, "total": 0}
    if not db_path.exists():
        out["error"] = "反馈库不存在：%s（云枢还没写过反馈？）" % db_path
        return out
    try:
        uri = "file:%s?mode=ro" % db_path.as_posix()
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        out["error"] = "打不开反馈库（只读）：%s" % exc
        return out
    try:
        rows = conn.execute(
            "SELECT feedback_id, trace_id, feedback_type, rating, comment, category, status,"
            " created_at, resolved_at FROM feedback ORDER BY created_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        out["rows"] = [dict(r) for r in rows]
        out["total"] = conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
        by_status = {r[0]: r[1] for r in conn.execute(
            "SELECT status, COUNT(*) FROM feedback GROUP BY status").fetchall()}
        by_type = {r[0]: r[1] for r in conn.execute(
            "SELECT feedback_type, COUNT(*) FROM feedback GROUP BY feedback_type").fetchall()}
        out["counts"] = {"by_status": by_status, "by_type": by_type}
        out["ok"] = True
    except sqlite3.Error as exc:
        out["error"] = "查询失败：%s" % exc
    finally:
        conn.close()
    return out


def render_html(data: Dict[str, Any], *, db_path: Path, limit: int) -> str:
    """把读数渲染成自包含 HTML（所有文本都过 html.escape）"""
    esc = html.escape
    rows = data.get("rows") or []
    counts = data.get("counts") or {}
    by_status = counts.get("by_status") or {}
    by_type = counts.get("by_type") or {}
    cards = [
        ("总反馈", data.get("total", 0)),
        ("待处理", by_status.get("pending", 0)),
        ("已分析", by_status.get("analyzed", 0)),
        ("已解决", by_status.get("resolved", 0)),
        ("建议", by_type.get("suggestion", 0)),
        ("差评", by_type.get("dislike", 0)),
    ]
    card_html = "".join(
        '<div class="card"><div class="k">%s</div><div class="v">%s</div></div>' % (esc(str(k)), esc(str(v)))
        for k, v in cards
    )
    if rows:
        body = "".join(
            '<tr>'
            '<td class="time">%s</td>'
            '<td><span class="tag">%s</span></td>'
            '<td><span class="tag">%s</span></td>'
            '<td><span class="tag %s">%s</span></td>'
            '<td>%s</td>'
            '<td class="comment">%s</td>'
            '</tr>' % (
                esc(_dt(r.get("created_at"))),
                esc(str(r.get("feedback_type") or "")),
                esc(str(r.get("category") or "")),
                esc(str(r.get("status") or "")),
                esc(STATUS_LABEL.get(str(r.get("status") or ""), str(r.get("status") or ""))),
                esc(str(r.get("rating") if r.get("rating") is not None else "")),
                esc(str(r.get("comment") or "")),
            )
            for r in rows
        )
        table = (
            '<table><thead><tr><th>时间</th><th>类型</th><th>分类</th><th>状态</th><th>评分</th>'
            '<th>内容</th></tr></thead><tbody>%s</tbody></table>' % body
        )
    else:
        table = '<div class="empty">没有反馈记录。</div>'

    note = ""
    if data.get("error"):
        note = '<div class="sub" style="color:#f5c26b">%s</div>' % esc(str(data["error"]))
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>云枢 · 反馈快照（只读）</title><style>%s</style></head><body>"
        "<h1>云枢 · 反馈快照（只读）</h1>"
        '<div class="sub">生成于 %s · 数据源 %s · 最近 %d 条（共 %s）· 本页不依赖云枢后端</div>'
        "%s%s%s"
        '<div class="foot">要处理（编辑 / 标记已解决 / 提交）请启动云枢 → 工作台 → 治理与运营 → 反馈中心。<br>'
        "本页是只读快照：重新生成请双击桌面「云枢反馈快照」，或运行 "
        "<code>python scripts/offline_snapshot.py --open</code>。</div>"
        "</body></html>\n"
    ) % (
        _CSS,
        esc(datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        esc(str(db_path)),
        int(limit),
        esc(str(data.get("total", 0))),
        note, card_html, table,
    )


def build(db_path: Path = DEFAULT_DB, out_dir: Path = DEFAULT_OUT, *,
          limit: int = 200, open_browser: bool = False) -> Dict[str, Any]:
    """生成快照并返回读数（路径/条数/错误），供 CLI 与用例共用。"""
    data = _read_rows(db_path, limit)
    page = render_html(data, db_path=db_path, limit=limit)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / LATEST_NAME
    target.write_text(page, encoding="utf-8")
    result = {
        "ok": bool(data.get("ok")),
        "error": data.get("error", ""),
        "path": str(target),
        "total": data.get("total", 0),
        "shown": len(data.get("rows") or []),
        "counts": data.get("counts") or {},
    }
    if open_browser:
        webbrowser.open(target.resolve().as_uri())
    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="生成反馈中心离线只读快照（自包含 HTML）")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="反馈库路径（只读打开）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    ap.add_argument("--limit", type=int, default=200, help="最多渲染多少条（默认 200）")
    ap.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    ap.add_argument("--json", action="store_true", help="只输出 JSON 读数")
    args = ap.parse_args(argv)

    result = build(Path(args.db), Path(args.out), limit=max(1, args.limit),
                   open_browser=args.open)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        if result["error"]:
            print("[warn] %s" % result["error"])
        print("快照：%s（显示 %d / 共 %d）" % (result["path"], result["shown"], result["total"]))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
