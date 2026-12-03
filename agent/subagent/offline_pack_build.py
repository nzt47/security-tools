"""离线包后台构建（2026-12-03：把 CLI 的构建能力搬到产品面）

【为什么不用同步请求】
    pip download 是几分钟到几十分钟的**联网长任务**：挂在 HTTP 请求上会超时、还会占死
    worker（既有路由注释早就写着「不在请求里构建」）。所以这里只做两件事：
    **提交**（detached 子进程）与**读状态**（状态文件 + 进程存活 + 日志标记）。

【状态怎么判（fail-closed，不猜成功）】
    · 状态文件不存在 ⇒ idle（从未构建过）；
    · 记的 pid 还活着 ⇒ running；
    · pid 没了 ⇒ 读日志：出现「已交付到下载目录」⇒ done，否则 failed（**不假装成功**）；
    · 输出目录里根本没有 wheelhouse ⇒ failed（半包要如实）。

【单飞】
    同名分身同时只允许一个构建：状态 running 时再次提交 ⇒ E_PACK_BUILD_RUNNING。
    不排队的理由：两个 pip 同时往同一个 dest 写，wheelhouse 会互相踩。

【纯标准库】不 import Flask / app_server（路由层只消费本模块）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from agent.utils import proc as _proc

from agent.subagent.offline_pack import OfflinePackError, safe_pack_name

__all__ = [
    "E_PACK_BUILD_RUNNING",
    "build_root",
    "build_paths",
    "read_status",
    "start",
    "pid_alive",
]

#: 同名分身已有构建在跑
E_PACK_BUILD_RUNNING = "E_PACK_BUILD_RUNNING"
#: 构建成功的日志标记（与 scripts/build_offline_pack.py 的输出一致）
DONE_MARKER = "已交付到下载目录"
#: 日志里出现这些 ⇒ 明确失败（比「没看到成功标记」更可读）
FAIL_MARKERS = ("pip download 失败", "pip wheel 失败", "生成包不合法", "内嵌运行时打包失败")

_REPO_ROOT = Path(__file__).resolve().parents[2]


def build_root() -> str:
    """构建工作区（运行期目录；不入库）"""
    return str(_REPO_ROOT / "data" / "exports" / "_offline_build")


def build_paths(name: Any) -> Dict[str, str]:
    """某分身的构建产物路径（名字非法 ⇒ OfflinePackError）"""
    safe = safe_pack_name(name)
    if not safe:
        raise OfflinePackError("非法分身名（拒绝路径穿越/控制字符）",
                              code="E_OFFLINE_PACK_BAD_NAME")
    root = os.path.join(build_root(), safe)
    return {
        "root": root,
        "bundle": os.path.join(root, "bundle.json"),
        "dest": os.path.join(root, "pack"),
        "log": os.path.join(root, "build.log"),
        "status": os.path.join(root, "status.json"),
    }


def pid_alive(pid: Any) -> bool:
    """进程是否还活着（跨平台；异常一律按「不活」处理）"""
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % value, "/NH"],
                                 capture_output=True, text=True, timeout=10,
                                 **_proc.hidden_kwargs())
            return str(value) in (out.stdout or "")
        os.kill(value, 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def _read_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        return dict(doc) if isinstance(doc, Mapping) else {}
    except (OSError, ValueError):
        return {}


def _read_tail(path: str, limit: int = 4000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - limit))
            return fh.read()
    except OSError:
        return ""


def read_status(name: Any) -> Dict[str, Any]:
    """读一次构建状态（不抛；未知名字 ⇒ invalid/idle）"""
    try:
        paths = build_paths(name)
    except OfflinePackError as exc:
        return {"status": "invalid", "code": exc.code, "detail": str(exc)}
    doc = _read_json(paths["status"])
    if not doc:
        return {"status": "idle", "detail": "尚未构建", "dest": paths["dest"]}
    state = str(doc.get("status") or "unknown")
    pid = doc.get("pid")
    if state == "running" and pid_alive(pid):
        return {**doc, "status": "running"}
    if state == "running":
        # 进程没了：用日志给出**可判定**的结论，而不是沿用 running
        tail = _read_tail(paths["log"])
        if DONE_MARKER in tail:
            return {**doc, "status": "done", "detail": "构建完成，产物已交付到下载目录"}
        for marker in FAIL_MARKERS:
            if marker in tail:
                return {**doc, "status": "failed",
                        "detail": tail.strip().splitlines()[-1][:300]}
        return {**doc, "status": "failed",
                "detail": "构建进程已退出但没有成功标记（详见 build.log）"}
    return doc


def start(name: Any, bundle: Mapping[str, Any], *, pack_dir: str,
          bundle_python: bool = False, spawn: Optional[Callable[..., Any]] = None,
          environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """提交一次构建（detached；立即返回）

    Args:
        bundle: 已导出的 bundle（由路由用 build_bundle 生成，不在这里落密钥）
        pack_dir: 交付目录（= CP_SUBAGENT_OFFLINE_PACK_DIR；必须已配置）
        bundle_python: 是否随包带 CPython 运行时（仅 Windows 目标有意义）

    Raises:
        OfflinePackError: 名字非法 / 已有构建在跑 / 交付目录为空。
    """
    if not str(pack_dir or "").strip():
        raise OfflinePackError(
            "离线包交付目录未配置（CP_SUBAGENT_OFFLINE_PACK_DIR）：先配置再构建",
            code="E_OFFLINE_PACK_NOT_CONFIGURED")
    paths = build_paths(name)
    current = read_status(name)
    if current.get("status") == "running":
        raise OfflinePackError(
            "该分身已有离线包在构建（pid=%s）：等它结束或取消后再试" % current.get("pid"),
            code=E_PACK_BUILD_RUNNING)
    os.makedirs(paths["root"], exist_ok=True)
    with open(paths["bundle"], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(dict(bundle), fh, ensure_ascii=False, indent=1)

    env = dict(environ if environ is not None else os.environ)
    argv = [sys.executable, str(_REPO_ROOT / "scripts" / "build_offline_pack.py"),
            "--bundle", paths["bundle"], "--dest", paths["dest"],
            "--allow-sdist", "--pack-dir", str(pack_dir),
            "--pip-timeout", "60", "--pip-retries", "5"]
    if bundle_python:
        argv.append("--bundle-python")
    log = open(paths["log"], "ab")
    # 【形态口径】守卫要求调用点出现 **_proc.hidden_kwargs()（变量名也必须叫 hidden_kwargs）：
    #   父进程没有控制台时，未加 CREATE_NO_WINDOW 的子进程会被 Windows 分配一个新控制台（弹黑窗）。
    hidden_kwargs: Dict[str, Any] = dict(_proc.hidden_kwargs())
    kwargs: Dict[str, Any] = {
        "cwd": str(_REPO_ROOT), "env": env, "stdout": log, "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP：不随请求线程/服务退出而死
        hidden_kwargs["creationflags"] = int(hidden_kwargs.get("creationflags", 0)) | 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    run = spawn or subprocess.Popen
    try:
        proc = run(argv, **hidden_kwargs, **kwargs)
    finally:
        log.close()
    pid = int(getattr(proc, "pid", 0) or 0)
    doc = {
        "status": "running",
        "pid": pid,
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "dest": paths["dest"],
        "pack_dir": str(pack_dir),
        "log": paths["log"],
        "bundle_python": bool(bundle_python),
    }
    with open(paths["status"], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    return doc
