# -*- coding: utf-8 -*-
"""DSH ↔ 云枢 共同可见的 git / CI 只读快照（不写仓库，不抢锁）。

【为什么单独一层】DSH 与云枢各自都该知道「仓库现在在做什么」：当前分支/HEAD、
是否有未提交改动、与 origin 的领先/落后、最近提交、最近一次 CI 结论。
DSH 通过脚本读它（scripts/collab_cli.py status）并写进交接；云枢通过易变提示块读它。

【边界】
  - git 只用只读命令（rev-parse/log/status/rev-list），timeout 短、失败即返回 error 字段；
  - CI 读本地缓存 data/ci/status.json（服务每 30 分钟同步一次）；没有该文件/没有主 CI 条目
    时如实写「缓存未见」，不伪造结论、不现场跑 gh 拖慢对话轮次；
  - 快照结果在进程内缓存 10 秒（同样的根只算一次），避免每轮多次 git 子进程。
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from agent.utils import proc as _proc

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_CI_WORKFLOW = "云枢系统测试流程"
MAIN_CI_BRANCH = "master"
_CACHE: Dict[str, Any] = {"key": None, "at": 0.0, "value": None}
_CACHE_TTL_S = 10.0


def _root_path(root: Optional[os.PathLike]) -> Path:
    return Path(root) if root is not None else REPO_ROOT


def _run_git(root: Path, args: Sequence[str], *, timeout: float = 5.0) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(root), capture_output=True,
            timeout=timeout, **_proc.hidden_kwargs(),
        )
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    except Exception:  # noqa: BLE001 只读快照失败不抛给对话/接口
        return 1, ""
    text = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    return int(proc.returncode), text


def _logs(root: Path, args: Sequence[str]) -> str:
    rc, out = _run_git(root, args)
    return out if rc == 0 else ""


def _parse_count(text: str) -> Tuple[int, int]:
    parts = (text or "").split()
    if len(parts) != 2:
        return 0, 0
    try:
        return int(parts[0]), int(parts[1])
    except (TypeError, ValueError):
        return 0, 0


def git_snapshot(root: Optional[os.PathLike] = None, *, recent: int = 5) -> Dict[str, Any]:
    """只读 git 快照。失败不抛，字段置空。"""
    base = _root_path(root)
    out: Dict[str, Any] = {
        "root": str(base),
        "branch": "", "head": "", "head_full": "", "head_subject": "",
        "head_at": "", "upstream": "", "ahead": 0, "behind": 0,
        "tracked_dirty": 0, "untracked": 0, "commits": [], "error": "",
    }
    try:
        rc, head = _run_git(base, ["rev-parse", "--short", "HEAD"])
        if rc != 0 or not head:
            out["error"] = "not_a_git_repo"
            return out
        out["head"] = head.splitlines()[0].strip()
        out["head_full"] = _logs(base, ["rev-parse", "HEAD"]).splitlines()[0].strip()
        out["branch"] = _logs(base, ["rev-parse", "--abbrev-ref", "HEAD"]).splitlines()[0].strip()
        subject = _logs(base, ["log", "-1", "--pretty=%cI%x09%s"])
        if "\t" in subject:
            at, subj = subject.split("\t", 1)
            out["head_at"], out["head_subject"] = at.strip(), subj.strip()
        else:
            out["head_subject"] = subject.strip()
        upstream = _logs(base, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
        out["upstream"] = upstream.splitlines()[0].strip() if upstream else ""
        if out["upstream"]:
            behind, ahead = _parse_count(_logs(
                base, ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"]))
            out["behind"], out["ahead"] = behind, ahead
        porcelain = _logs(base, ["status", "--porcelain"])
        lines = [ln for ln in porcelain.splitlines() if ln.strip()]
        out["tracked_dirty"] = sum(1 for ln in lines if not ln.startswith("??"))
        out["untracked"] = sum(1 for ln in lines if ln.startswith("??"))
        try:
            n = max(1, min(20, int(recent or 5)))
        except (TypeError, ValueError):
            n = 5
        log_text = _logs(base, ["log", "-%d" % n, "--pretty=%h%x09%cI%x09%s"])
        commits: List[Dict[str, str]] = []
        for line in log_text.splitlines():
            parts = line.split("\t", 2)
            if len(parts) == 3:
                commits.append({"hash": parts[0], "at": parts[1], "subject": parts[2]})
        out["commits"] = commits
    except Exception as exc:  # noqa: BLE001
        out["error"] = type(exc).__name__
    return out


def _pick_run(run: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "workflow": str(run.get("workflow") or ""),
        "status": str(run.get("status") or ""),
        "conclusion": str(run.get("conclusion") or ""),
        "title": str(run.get("title") or ""),
        "branch": str(run.get("branch") or ""),
        "created_at": str(run.get("created_at") or ""),
        "id": run.get("database_id"),
        "url": str(run.get("url") or ""),
    }


def ci_snapshot(root: Optional[os.PathLike] = None) -> Optional[Dict[str, Any]]:
    """读本地 CI 状态缓存（data/ci/status.json）；没有/坏了返回 None。"""
    base = _root_path(root)
    path = base / "data" / "ci" / "status.json"
    try:
        import json
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(raw, dict):
        return None
    runs = [r for r in (raw.get("runs") or []) if isinstance(r, dict)]
    # 主流程只认 master（2026-12-17）：同步侧专门取一条 main_run；旧缓存没有该字段
    # 时退回「workflow=主流程 且 branch=master」过滤 —— 不能把 PR 分支的 run
    # 冒充主流程（同仓库的 dependabot 分支曾顶替 master 被显示成「CI 主流程」）。
    main_run = raw.get("main_run") if isinstance(raw.get("main_run"), dict) else None
    if main_run is None:
        for r in runs:
            if (str(r.get("workflow") or "") == MAIN_CI_WORKFLOW
                    and str(r.get("branch") or "") == MAIN_CI_BRANCH):
                main_run = r
                break
    out: Dict[str, Any] = {
        "synced_at": str(raw.get("synced_at") or ""),
        "repo": str(raw.get("repo") or ""),
        "source": str(raw.get("source") or ""),
        "main": _pick_run(main_run) if main_run else None,
        "latest": _pick_run(runs[0]) if runs else None,
        "run_count": len(runs),
    }
    return out


def snapshot(root: Optional[os.PathLike] = None, *, recent: int = 5,
             cache_ttl: float = _CACHE_TTL_S) -> Dict[str, Any]:
    """git + CI 合并快照；TTL 缓存（key=root+recent）。失败不抛。"""
    base = _root_path(root)
    key = "%s|%s" % (base.resolve() if base.exists() else base, recent)
    now = time.time()
    try:
        ttl = float(cache_ttl or 0)
    except (TypeError, ValueError):
        ttl = 0.0
    if ttl > 0 and _CACHE.get("key") == key and (now - float(_CACHE.get("at") or 0)) < ttl:
        return _CACHE["value"]
    out = {"git": git_snapshot(base, recent=recent), "ci": ci_snapshot(base)}
    _CACHE.update({"key": key, "at": now, "value": out})
    return out


def _short_hash(h: str) -> str:
    return str(h or "")[:9]


def _run_state(run: Optional[Dict[str, Any]]) -> str:
    if not run:
        return ""
    status = str(run.get("status") or "")
    conclusion = str(run.get("conclusion") or "")
    state = conclusion or status or "unknown"
    if status and status != "completed" and not conclusion:
        state = status
    return state


def render_text(snap: Optional[Dict[str, Any]], *, max_commits: int = 2) -> str:
    """把快照渲染成几行紧凑中文（给提示块/CLI 共用同一份口径）。"""
    if not isinstance(snap, dict):
        return ""
    git = snap.get("git") or {}
    ci = snap.get("ci")
    lines: List[str] = []
    if git.get("error"):
        lines.append("仓库：git 状态不可用（%s）" % git.get("error"))
    else:
        track = int(git.get("tracked_dirty") or 0)
        untracked = int(git.get("untracked") or 0)
        ahead = int(git.get("ahead") or 0)
        behind = int(git.get("behind") or 0)
        upstream = str(git.get("upstream") or "")
        if upstream:
            sync = ("与 %s 同步" % upstream) if (ahead == 0 and behind == 0) \
                else ("相对 %s：领先 %d / 落后 %d" % (upstream, ahead, behind))
        else:
            sync = "无上游分支"
        dirty = "未提交 tracked %d 项" % track
        lines.append("仓库：%s @ %s「%s」· %s · %s" % (
            git.get("branch") or "?", git.get("head") or "?",
            str(git.get("head_subject") or "")[:60], dirty, sync))
        commits = git.get("commits") or []
        if commits:
            k = max(0, int(max_commits or 0))
            shown = "; ".join("%s %s" % (c.get("hash"), str(c.get("subject") or "")[:48])
                               for c in commits[:k])
            if shown:
                lines.append("最近提交：" + shown)
    if ci is None:
        lines.append("CI：本地缓存不可用（data/ci/status.json 缺失）")
    else:
        main = ci.get("main")
        if main:
            lines.append("CI 主流程：run %s %s（%s）" % (
                main.get("id") or "?", _run_state(main),
                str(main.get("title") or "")[:40]))
        else:
            lines.append("CI：本地缓存近 %d 条未见主流程（缓存于 %s；主 CI 结论以 DSH 交接卡/gh 为准）" % (
                int(ci.get("run_count") or 0), str(ci.get("synced_at") or "?")))
    return "\n".join(lines)


__all__ = [
    "REPO_ROOT", "MAIN_CI_WORKFLOW", "MAIN_CI_BRANCH", "git_snapshot", "ci_snapshot", "snapshot",
    "render_text",
]
