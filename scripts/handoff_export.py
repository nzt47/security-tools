#!/usr/bin/env python3
"""交接草稿导出：从**会话日志**生成一份 markdown（轮次表 + 工具统计 + 仓库/服务读数 + 提示词骨架）。

【为什么要有】交接文档此前靠人手写散文（本轮实测是用 _append*.py / Node 追加拼出来的）：
数字要另开脚本查、提示词四要素要手抄、漏一项就要下一轮补。DSH 的做法是「日志是唯一事实，
导出/投影都是它的纯函数」；本脚本按同一口径把**已有**读数拼成草稿 —— 机器出表，人补判断。

口径（与 docs/handoff/口径.md §10 一致）：
- **只读**：不写 messages.jsonl、不写 handoff_state.json、不碰任何 data 运行期文件；
- 轮次 / 工具 / 统计复用 `agent/context/session_insight.py`（同一份解析，不另造第二套）；
- 提示词骨架的四要素（HEAD / 未推送 / CI run / 下一步）**能取到就填，取不到写 TODO(人补)**，
  绝不编数字；数字权威仍是 `python scripts/handoff_snapshot.py`；
- `/api/version` 需要 FLASK_API_TOKEN：只从 .env 读、**不打印**、不进日志。

用法：
    python scripts/handoff_export.py --session <session_id>
    python scripts/handoff_export.py --latest                 # 最近有消息的会话
    python scripts/handoff_export.py --session <id> --out data/_handoff_draft.md
    python scripts/handoff_export.py --session <id> --no-live  # 不探后端
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[1]
# 直接 `python scripts/handoff_export.py` 时仓库根不在 sys.path 上（agent.* 导入会失败）；
# 只插入不覆盖，避免污染调用方环境（与其它脚本同一写法）。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SESSIONS_DIR = ROOT / "data" / "sessions"
NEXT_ITEMS = ROOT / "data" / "handoff_next.json"
STATE_FILE = ROOT / "data" / "handoff_state.json"
ENV_FILE = ROOT / ".env"

#: 轮次表最多列多少行（超出只提示条数，不静默丢）
MAX_TABLE_ROWS = 40
#: 表内预览的单格字符上限
PREVIEW_CHARS = 70
#: /api/version 的超时（秒）；服务没起来时不该拖住交接
LIVE_TIMEOUT_S = 5.0
#: CI 查询超时（gh 有时会慢）
CI_TIMEOUT_S = 20.0
#: 提示词骨架里带的最近提交条数
RECENT_COMMITS = 5

TODO = "TODO(人补)"
#: 换行符：用 chr(10) 而不是 "\n" 字面量 —— 本文件的字符串经多层工具链写入，
#: 转义容易被吃掉（2026-11-29 实测：写成 "\n" 后发现文件里是真换行，直接把字符串截断）。
NL = chr(10)


# ──────────────────────────────────────────────────────────
#  读取（全部只读）
# ──────────────────────────────────────────────────────────

def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    """读 jsonl；坏行跳过，文件缺失返回空表（不抛、不猜）。"""
    if not path.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def session_dir(session_id: str, root: Path = ROOT) -> Path:
    return root / "data" / "sessions" / session_id


def load_messages(session_id: str, root: Path = ROOT) -> List[Dict[str, Any]]:
    return _read_jsonl(session_dir(session_id, root) / "messages.jsonl")


def latest_session(root: Path = ROOT) -> str:
    """最近修改过 messages.jsonl 的会话（没有就返回空串）。"""
    base = root / "data" / "sessions"
    if not base.is_dir():
        return ""
    best, best_mtime = "", -1.0
    for child in base.iterdir():
        msg = child / "messages.jsonl"
        if not msg.is_file():
            continue
        try:
            mtime = msg.stat().st_mtime
        except OSError:
            continue
        if mtime > best_mtime:
            best, best_mtime = child.name, mtime
    return best


# ──────────────────────────────────────────────────────────
#  仓库 / CI / 服务读数（只读、能降级）
# ──────────────────────────────────────────────────────────

def _git(root: Path, *args: str) -> str:
    from agent.utils import proc as _proc  # 仓库纪律：一律走 hidden_kwargs（不弹窗）

    try:
        out = subprocess.run(
            ["git", *args], cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="ignore", timeout=20, **_proc.hidden_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout if out.returncode == 0 else ""


def tracked_dirty(porcelain_lines: Iterable[str]) -> List[str]:
    """从 git status --porcelain 里挑出**会被误提交**的改动。

    口径：未跟踪(??) 与 data/ 运行期文件都不算 —— 交接文档里"tracked 改动"说的就是剩下的这些。
    """
    rows: List[str] = []
    for raw in porcelain_lines:
        line = raw.rstrip()
        if not line:
            continue
        if line.startswith("??"):
            continue
        path = line[3:].strip()
        if path.startswith("data/") or path.startswith('"data/'):
            continue
        rows.append(line)
    return rows


def repo_facts(root: Path = ROOT) -> Dict[str, Any]:
    head = _git(root, "rev-parse", "--short", "HEAD").strip()
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    porcelain = _git(root, "status", "--porcelain").splitlines()
    commits = [c for c in _git(root, "log", "--oneline", "-%d" % RECENT_COMMITS).splitlines() if c.strip()]
    behind = ahead = None
    counts = _git(root, "rev-list", "--left-right", "--count", "origin/master...HEAD").split()
    if len(counts) == 2 and all(part.isdigit() for part in counts):
        behind, ahead = int(counts[0]), int(counts[1])
    return {
        "head": head,
        "branch": branch or "?",
        "tracked_dirty": tracked_dirty(porcelain),
        "commits": commits,
        "behind": behind,
        "ahead": ahead,
    }


def ci_facts(root: Path = ROOT) -> Dict[str, str]:
    """最近一条 ci.yml run；gh 不在 / 未登录就返回空字典（界面写"未取到"）。"""
    from agent.utils import proc as _proc

    argv = ["gh", "run", "list", "--workflow=ci.yml", "--limit", "1",
            "--json", "databaseId,headSha,conclusion,status,name"]
    try:
        out = subprocess.run(
            argv, cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="ignore", timeout=CI_TIMEOUT_S, **_proc.hidden_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if out.returncode != 0:
        return {}
    try:
        rows = json.loads(out.stdout or "[]")
    except ValueError:
        return {}
    if not isinstance(rows, list) or not rows:
        return {}
    row = rows[0] if isinstance(rows[0], dict) else {}
    return {
        "id": str(row.get("databaseId") or ""),
        "sha": str(row.get("headSha") or "")[:9],
        "conclusion": str(row.get("conclusion") or row.get("status") or ""),
    }


def _token() -> str:
    """从 .env 读 token（只读、不打印）。"""
    try:
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("FLASK_API_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def live_facts(port: int = 5678) -> Dict[str, str]:
    """探一次 /api/version（后端未起就返回空字典）。"""
    import urllib.request

    req = urllib.request.Request("http://127.0.0.1:%d/api/version" % port)
    token = _token()
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=LIVE_TIMEOUT_S) as resp:
            payload = json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:  # noqa: BLE001 服务未起/无 token 都不该让交接失败
        return {}
    data = payload.get("data") if isinstance(payload, dict) else None
    data = data if isinstance(data, dict) else payload
    backend = (data or {}).get("backend") or {}
    frontend = (data or {}).get("frontend") or {}
    return {
        "backend": str(backend.get("commit") or "")[:9],
        "build_commit": str(frontend.get("build_commit") or "")[:9],
        "bundle": str(frontend.get("bundle") or ""),
    }


def open_items(root: Path = ROOT) -> List[Dict[str, str]]:
    """handoff_next.json 里 status=open 的条目（只读；坏文件返回空表）。"""
    path = root / "data" / "handoff_next.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = rows if isinstance(rows, list) else (rows.get("items") if isinstance(rows, dict) else [])
    out: List[Dict[str, str]] = []
    for item in items or []:
        if not isinstance(item, dict) or str(item.get("status")) != "open":
            continue
        out.append({
            "id": str(item.get("id") or ""),
            "priority": str(item.get("priority") or ""),
            "title": str(item.get("title") or ""),
        })
    return out


def snapshot_time(root: Path = ROOT) -> str:
    """handoff_state.json 的生成时间（只读；取不到就空串，提示"没有读数"）。"""
    try:
        data = json.loads((root / "data" / "handoff_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("generated_at") or "") if isinstance(data, dict) else ""


# ──────────────────────────────────────────────────────────
#  渲染
# ──────────────────────────────────────────────────────────

def _clip(text: Any, limit: int = PREVIEW_CHARS) -> str:
    body = " ".join(str(text or "").split())
    return body if len(body) <= limit else body[: limit - 1] + "…"


def _cell(text: Any) -> str:
    """markdown 表格单元格：竖线要转义，换行已由 _clip 压平。"""
    return _clip(text).replace("|", "\\|")


def prompt_skeleton(session_id: str, facts: Dict[str, Any], ci: Dict[str, str],
                    live: Dict[str, str], pending: List[Dict[str, str]]) -> str:
    """可直接复制的「下一轮独立提示词」骨架（四要素齐，缺的写 TODO）。"""
    head = facts.get("head") or TODO
    behind, ahead = facts.get("behind"), facts.get("ahead")
    sync = "（同步状态未知，先 git fetch）" if behind is None else (
        "无未推送提交" if ahead == 0 else "有 %d 个未推送提交" % ahead)
    ci_line = ("%s 的 run %s %s" % (ci.get("sha") or "?", ci.get("id") or "?", ci.get("conclusion") or "?")
               if ci else TODO)
    live_line = ("backend=%s / build_commit=%s / bundle=%s"
                 % (live.get("backend") or "?", live.get("build_commit") or "?", live.get("bundle") or "?")
                 if live else "服务未探到（先 python scripts/handoff_snapshot.py）")
    pending_lines = NL.join(
        "- %s（%s）：%s" % (i["id"], i["priority"], i["title"]) for i in pending) or "- " + TODO
    return NL.join([
        "你是云枢仓库（C:/Users/Administrator/agent，branch master）的主线会话。接手先做四件事：",
        "",
        "1) git log --oneline -5 && git status -sb",
        "   预期 HEAD = %s；%s；工作区只有 data/ 运行期脏文件与未跟踪噪声。" % (head, sync),
        "2) python scripts/handoff_snapshot.py，核对服务 backend 与 frontend.build_commit 三处一致。",
        "3) 读 docs/handoff/口径.md、AGENTS.md、交接文档 §0/§2/§4 与文末最新一节。",
        "4) 最近 CI：%s。" % ci_line,
        "",
        "【当前读数】%s" % live_line,
        "【未完成（status=open）】",
        pending_lines,
        "【已经做完，不要重做】%s" % TODO,
        "【下一步】%s" % TODO,
        "",
        "【交付纪律】新工具同批改计数契约 + 干净 worktree 派生；新 env 登记 registry.py；新路由同批有",
        "前端引用并登记 route_domains.json；前端 /api 字面量只写在 src/api/endpoints.ts；提交一律",
        "git commit -F <msg> -- <paths>；部署 --no-fetch --smoke 且先停后端；判绿以 CI 为准。",
    ])


def render(session_id: str, messages: List[Dict[str, Any]], facts: Dict[str, Any],
           ci: Dict[str, str], live: Dict[str, str], pending: List[Dict[str, str]],
           snap_at: str = "", now: Optional[str] = None) -> str:
    """把已取到的读数渲染成 markdown（纯函数：不读盘、不联网）。"""
    from agent.context import session_insight

    rows = session_insight.rounds(messages)
    stats = session_insight.stats(messages)
    stamp = now or datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    timestamps = [str(m.get("timestamp") or "") for m in messages if m.get("timestamp")]

    lines: List[str] = []
    lines.append("# 交接草稿 · %s（%s）" % (session_id or "(未指定会话)", stamp))
    lines.append("")
    lines.append("> 由 `python scripts/handoff_export.py --session %s` 生成。**这是草稿**：轮次/工具/读数"
                 "是机器填的，" % (session_id or "<id>"))
    lines.append("> 标 `%s` 的地方要人补判断。**数字以 `python scripts/handoff_snapshot.py` 为准**；" % TODO)
    lines.append("> 条目以 `data/handoff_next.json` 为准（口径 §10）。")
    lines.append("")
    lines.append("## 1. 会话概览")
    lines.append("")
    lines.append("- 会话：`%s`（%d 轮 / %d 条消息）" % (session_id or "?", len(rows), len(messages)))
    if timestamps:
        lines.append("- 时间：%s → %s" % (timestamps[0][:19], timestamps[-1][:19]))
    totals = stats.get("totals") or {}
    lines.append("- token 估算：入 %s / 出 %s（session_insight.stats，与 LLMMonitor 同口径）"
                 % (totals.get("tokens_in", 0), totals.get("tokens_out", 0)))
    lines.append("")
    lines.append("## 2. 轮次表")
    lines.append("")
    lines.append("| # | 用户（截断） | 末条回复（截断） | 工具 | 消息数 |")
    lines.append("|---|---|---|---|---|")
    shown = rows[-MAX_TABLE_ROWS:]
    for row in shown:
        lines.append("| %d | %s | %s | %s | %d |" % (
            int(row.get("round", 0)), _cell(row.get("user")), _cell(row.get("assistant")),
            ", ".join(row.get("tools") or []) or "—", int(row.get("messages", 0))))
    if len(rows) > len(shown):
        lines.append("")
        lines.append("（只列最近 %d 轮，共 %d 轮；完整内容看会话日志）" % (len(shown), len(rows)))
    lines.append("")
    lines.append("> %s：每轮的「结论一句话」要人工提炼（这里给的是末条回复首段）。" % TODO)
    lines.append("")
    lines.append("## 3. 工具使用")
    lines.append("")
    counter: Dict[str, int] = {}
    for row in rows:
        for name in row.get("tools") or []:
            counter[str(name)] = counter.get(str(name), 0) + 1
    if counter:
        lines.append("| 工具 | 出现在几轮 |")
        lines.append("|---|---|")
        for name, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append("| %s | %d |" % (_cell(name), count))
    else:
        lines.append("（本会话没有工具调用）")
    lines.append("")
    lines.append("## 4. 改动面（走 git，不是日志）")
    lines.append("")
    dirty = facts.get("tracked_dirty") or []
    if dirty:
        lines.append("- **tracked 改动 %d 处**（data/ 运行期与未跟踪文件不计）：" % len(dirty))
        for line in dirty:
            lines.append("  - `%s`" % line.replace("|", "\\|"))
    else:
        lines.append("- tracked 改动：无（只有 data/ 运行期脏文件或未跟踪噪声）")
    lines.append("")
    lines.append("## 5. 仓库与服务读数")
    lines.append("")
    lines.append("- HEAD：`%s`（%s）" % (facts.get("head") or "?", facts.get("branch") or "?"))
    behind, ahead = facts.get("behind"), facts.get("ahead")
    if behind is None:
        lines.append("- 与 origin/master：未取到（先 `git fetch`）")
    else:
        lines.append("- 与 origin/master：落后 %d / 领先 %d" % (behind, ahead))
    if facts.get("commits"):
        lines.append("- 最近提交：")
        for line in facts["commits"]:
            lines.append("  - `%s`" % line.replace("|", "\\|"))
    lines.append("- 最近 CI：%s" % (
        "%s 的 run %s **%s**" % (ci.get("sha"), ci.get("id"), ci.get("conclusion"))
        if ci else "未取到（gh 不可用或未登录）"))
    lines.append("- /api/version：%s" % (
        "backend `%s` / build_commit `%s` / bundle `%s`"
        % (live.get("backend") or "?", live.get("build_commit") or "?", live.get("bundle") or "?")
        if live else "未探到（后端未启动或无 token；不算失败）"))
    lines.append("- 交接卡时间：%s" % (snap_at or "未取到（跑一次 handoff_snapshot.py 即可）"))
    lines.append("")
    lines.append("## 6. 未完成（`status=open`）")
    lines.append("")
    if pending:
        for item in pending:
            lines.append("- **%s**（%s）：%s" % (item["id"], item["priority"], item["title"]))
    else:
        lines.append("（没有 open 条目）")
    lines.append("")
    lines.append("## 7. 下一轮独立提示词（骨架；复制前把 TODO 补完）")
    lines.append("")
    lines.append("```text")
    lines.append(prompt_skeleton(session_id, facts, ci, live, pending))
    lines.append("```")
    lines.append("")
    return NL.join(lines)


# ──────────────────────────────────────────────────────────
#  CLI
# ──────────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="从会话日志生成交接草稿（只读）")
    ap.add_argument("--session", default="", help="会话 id（默认配合 --latest 或取最近会话）")
    ap.add_argument("--latest", action="store_true", help="取最近有消息的会话")
    ap.add_argument("--out", default="", help="写到文件（默认打印到 stdout）")
    ap.add_argument("--no-live", action="store_true", help="不探 /api/version")
    ap.add_argument("--no-ci", action="store_true", help="不查 gh run list")
    args = ap.parse_args(argv)

    session_id = args.session.strip()
    if not session_id and args.latest:
        session_id = latest_session()
    if not session_id:
        print("::error::缺少会话 id（用 --session <id> 或 --latest）", file=sys.stderr)
        return 2

    messages = load_messages(session_id)
    if not messages:
        print("::warning::会话 %s 没有消息（data/sessions/%s/messages.jsonl 为空或不存在）"
              % (session_id, session_id), file=sys.stderr)

    try:
        from agent.context import session_insight  # noqa: F401  提前暴露导入错误
    except Exception as exc:  # noqa: BLE001
        print("::error::无法导入 session_insight：%s" % exc, file=sys.stderr)
        return 1

    facts = repo_facts()
    ci = {} if args.no_ci else ci_facts()
    live = {} if args.no_live else live_facts()
    text = render(session_id, messages, facts, ci, live, open_items(), snapshot_time())

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print("已写入 %s（%d 行）" % (out, text.count(NL) + 1))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
