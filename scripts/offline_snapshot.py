#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""云枢「离线只读快照」——不启动后端也能看（2026-12-08，Owner 反馈 #56）

为什么是"快照"而不是"第二个后端"：
  · 口径里服务只 bind 127.0.0.1、所有 /api/* 都要令牌 + 后端进程；为了"没启动时能看"
    再起一个 Flask 就是第二个真源、第二套鉴权、第二个端口 —— 不值。
  · 真源是本地文件/库（data/feedback/feedback.db、data/assets/*.json）。**只读**打开它们、
    渲染成一个**自包含 HTML**（内联 CSS、无外链、无脚本），双击就能看，断网也能看。

用法：
    python scripts/offline_snapshot.py                     # 生成反馈 + 本地资产两节
    python scripts/offline_snapshot.py --section feedback   # 只反馈
    python scripts/offline_snapshot.py --open               # 生成并用默认浏览器打开
    python scripts/offline_snapshot.py --json               # 只输出读数（路径/条数），给脚本用
    python scripts/offline_snapshot.py --db <path> --out <dir> --limit 500

边界（如实标注）：
  · 反馈读 data/feedback/feedback.db；资产读**本地账本** data/assets/*.json
    （记忆/提示词/工具/技能的真实条目来自各自子系统，不在这些文件里 —— 不假装有）；
  · 打开的是**生成那一刻**的内容；要最新就再跑一次（或双击桌面「云枢反馈快照」）；
  · 不写任何库/文件（除了 HTML 本身）、不改状态；要处理仍然要启动云枢。
"""
from __future__ import annotations

import argparse
import html
import json
import sqlite3
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "feedback" / "feedback.db"
DEFAULT_ASSETS = REPO_ROOT / "data" / "assets"
DEFAULT_OUT = REPO_ROOT / "data" / "exports" / "offline"
LATEST_NAME = "offline_latest.html"

#: 与页面上「反馈中心」同一套状态中文（读快照的人不该再查代码）
STATUS_LABEL = {"pending": "待处理", "analyzed": "已分析", "resolved": "已解决", "archived": "已归档"}
CATEGORY_LABEL = {
    "memory": "记忆数据", "prompts": "提示词库", "tools": "工具资源", "skills": "技能与工作流",
    "habits": "用户习惯", "inspires": "灵感想法", "hobbies": "爱好创造", "interactions": "交互记忆",
}

_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 28px 48px; font: 14px/1.55 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
       background: #0b1220; color: #e6edf7; }
h1 { font-size: 20px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 26px 0 8px; padding-top: 10px; border-top: 1px solid #1e2b45; }
.sub { color: #8aa0bd; font-size: 12px; margin-bottom: 18px; }
.cards { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; }
.card { border: 1px solid #1e2b45; background: #111c33; border-radius: 8px; padding: 8px 12px; min-width: 96px; }
.card .k { color: #8aa0bd; font-size: 11px; }
.card .v { font-family: ui-monospace, Consolas, monospace; font-size: 18px; color: #5fd0ff; }
table { width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 6px; }
th, td { border-bottom: 1px solid #1e2b45; padding: 7px 8px; text-align: left; vertical-align: top; }
th { color: #8aa0bd; font-weight: 600; font-size: 12px; position: sticky; top: 0; background: #0b1220; }
td.time { white-space: nowrap; color: #8aa0bd; font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
.comment { white-space: pre-wrap; word-break: break-word; }
.tag { display: inline-block; padding: 0 6px; border-radius: 4px; background: #1b2942; color: #b9cbe6; font-size: 11px; }
.tag.resolved { background: #14351f; color: #6ee7a0; }
.tag.pending { background: #3a2c12; color: #f5c26b; }
.empty { color: #8aa0bd; padding: 14px 0; }
.foot { margin-top: 22px; color: #6f8099; font-size: 12px; }
"""


def _dt(ts: Optional[float]) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


# ════════════════════════════════════════════════════════════
#  读真源（只读；缺库/缺目录都如实返回，不造任何东西）
# ════════════════════════════════════════════════════════════

def read_feedback(db_path: Path, limit: int) -> Dict[str, Any]:
    """只读打开 feedback.db；库/表不存在时如实返回空"""
    out: Dict[str, Any] = {"ok": False, "error": "", "rows": [], "counts": {}, "total": 0}
    if not db_path.exists():
        out["error"] = "反馈库不存在：%s（云枢还没写过反馈？）" % db_path
        return out
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db_path.as_posix(), uri=True)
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
        out["counts"] = {
            "by_status": {r[0]: r[1] for r in conn.execute(
                "SELECT status, COUNT(*) FROM feedback GROUP BY status").fetchall()},
            "by_type": {r[0]: r[1] for r in conn.execute(
                "SELECT feedback_type, COUNT(*) FROM feedback GROUP BY feedback_type").fetchall()},
        }
        out["ok"] = True
    except sqlite3.Error as exc:
        out["error"] = "查询失败：%s" % exc
    finally:
        conn.close()
    return out


def read_assets(assets_dir: Path, limit_per: int = 50) -> Dict[str, Any]:
    """读本地资产账本 data/assets/*.json（每类最多 limit_per 条上屏）

    【只读本地账本】记忆/提示词/工具/技能的真实条目来自各自子系统（要跑进程才能取），
    这里只认"用户自己补录的那些条目"，不假装能替代子系统读数。
    """
    out: Dict[str, Any] = {"ok": True, "error": "", "categories": {}}
    if not assets_dir.is_dir():
        out["ok"] = False
        out["error"] = "资产账本目录不存在：%s" % assets_dir
        return out
    for path in sorted(assets_dir.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out["error"] = (out["error"] + "；" if out["error"] else "") + "读不了 %s" % path.name
            continue
        items = doc if isinstance(doc, list) else []
        out["categories"][path.stem] = [i for i in items if isinstance(i, dict)][:limit_per]
    return out


# ════════════════════════════════════════════════════════════
#  渲染（所有文本都过 html.escape；页面无 <script>、无外链）
# ════════════════════════════════════════════════════════════

def render_feedback_section(data: Dict[str, Any]) -> str:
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
    note = ('<div class="sub" style="color:#f5c26b">%s</div>' % esc(str(data["error"]))) if data.get("error") else ""
    if rows:
        body = "".join(
            '<tr><td class="time">%s</td><td><span class="tag">%s</span></td>'
            '<td><span class="tag">%s</span></td><td><span class="tag %s">%s</span></td>'
            '<td>%s</td><td class="comment">%s</td></tr>' % (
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
        table = ('<table><thead><tr><th>时间</th><th>类型</th><th>分类</th><th>状态</th><th>评分</th>'
                 '<th>内容</th></tr></thead><tbody>%s</tbody></table>' % body)
    else:
        table = '<div class="empty">没有反馈记录。</div>'
    return "<h2>反馈中心</h2>%s%s%s" % (note, card_html, table)


def render_assets_section(assets: Dict[str, Any]) -> str:
    esc = html.escape
    cats = assets.get("categories") or {}
    note = ('<div class="sub" style="color:#f5c26b">%s</div>' % esc(str(assets["error"]))) if assets.get("error") else ""
    if not cats:
        return "<h2>本地资产（data/assets）</h2>%s<div class=\"empty\">没有本地补录条目。</div>" % note
    blocks = []
    for cat in sorted(cats):
        items = cats[cat]
        label = CATEGORY_LABEL.get(cat, cat)
        if items:
            body = "".join(
                '<tr><td>%s</td><td class="comment">%s</td><td class="time">%s</td></tr>' % (
                    esc(str(it.get("title") or it.get("name") or it.get("id") or "")),
                    esc(str(it.get("description") or it.get("content") or "")),
                    esc(str(it.get("created_at") or "")),
                )
                for it in items
            )
            table = ('<table><thead><tr><th>条目</th><th>说明</th><th>创建时间</th></tr></thead>'
                     '<tbody>%s</tbody></table>' % body)
        else:
            table = '<div class="empty">这一类没有本地条目。</div>'
        blocks.append('<h2>%s（%d）</h2>%s' % (esc("%s · %s" % (label, cat)), len(items), table))
    return note + "".join(blocks)


def render_html(*, feedback: Optional[Dict[str, Any]] = None,
                 assets: Optional[Dict[str, Any]] = None,
                 db_path: Path, assets_dir: Path, limit: int) -> str:
    parts: List[str] = []
    if feedback is not None:
        parts.append(render_feedback_section(feedback))
    if assets is not None:
        parts.append(render_assets_section(assets))
    total = (feedback or {}).get("total", 0)
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>云枢 · 离线快照（只读）</title><style>%s</style></head><body>"
        "<h1>云枢 · 离线快照（只读）</h1>"
        '<div class="sub">生成于 %s · 无需云枢后端 · 反馈 %s 条（显示最近 %d 条）· 数据源 %s / %s</div>'
        "%s"
        '<div class="foot">只读快照：不写库、不改状态。<br>要处理（编辑 / 标记已解决 / 提交 / 资产增删）请启动云枢 → 工作台。<br>'
        "重新生成：双击桌面「云枢反馈快照」，或 <code>python scripts/offline_snapshot.py --open</code>。</div>"
        "</body></html>\n"
    ) % (
        _CSS,
        html.escape(datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        html.escape(str(total)),
        int(limit),
        html.escape(str(db_path)),
        html.escape(str(assets_dir)),
        "".join(parts),
    )


def build(db_path: Path = DEFAULT_DB, out_dir: Path = DEFAULT_OUT, *,
          limit: int = 200, open_browser: bool = False,
          assets_dir: Path = DEFAULT_ASSETS,
          sections: Sequence[str] = ("feedback", "assets")) -> Dict[str, Any]:
    """生成快照并返回读数（路径/条数/错误），供 CLI 与用例共用。"""
    feedback = read_feedback(db_path, limit) if "feedback" in sections else None
    assets = read_assets(assets_dir) if "assets" in sections else None
    page = render_html(feedback=feedback, assets=assets,
                       db_path=db_path, assets_dir=assets_dir, limit=limit)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / LATEST_NAME
    target.write_text(page, encoding="utf-8")
    result = {
        "ok": (feedback is None or bool(feedback.get("ok"))) and (assets is None or bool(assets.get("ok", True))),
        "error": "；".join(x for x in [(feedback or {}).get("error", ""), (assets or {}).get("error", "")] if x),
        "path": str(target),
        "sections": list(sections),
        "feedback_total": (feedback or {}).get("total", 0),
        "feedback_shown": len((feedback or {}).get("rows") or []),
        "asset_categories": {k: len(v) for k, v in ((assets or {}).get("categories") or {}).items()},
    }
    if open_browser:
        webbrowser.open(target.resolve().as_uri())
    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="生成云枢离线只读快照（自包含 HTML）")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="反馈库路径（只读打开）")
    ap.add_argument("--assets-dir", default=str(DEFAULT_ASSETS), help="本地资产账本目录（只读）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    ap.add_argument("--limit", type=int, default=200, help="反馈最多渲染多少条（默认 200）")
    ap.add_argument("--section", default="all", choices=["all", "feedback", "assets"],
                    help="只生成某一节（默认两节都生成）")
    ap.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    ap.add_argument("--json", action="store_true", help="只输出 JSON 读数")
    args = ap.parse_args(argv)

    sections = ("feedback", "assets") if args.section == "all" else (args.section,)
    result = build(Path(args.db), Path(args.out), limit=max(1, args.limit),
                   open_browser=args.open, assets_dir=Path(args.assets_dir),
                   sections=sections)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        if result["error"]:
            print("[warn] %s" % result["error"])
        print("快照：%s（反馈 %d / 共 %d；资产 %s）" % (
            result["path"], result["feedback_shown"], result["feedback_total"],
            result["asset_categories"]))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
