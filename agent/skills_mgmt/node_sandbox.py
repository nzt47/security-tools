# -*- coding: utf-8 -*-
"""Node .mjs 资产脚本的受控试运行（2026-12-20 万能转化器二期）。

- 只允许真实技能 assets/ 里列出的 .mjs/.cjs/.js（file_store.list_assets 白名单）；
- 沙箱 = 把该技能全部 assets 复制到独立临时目录 + Node 权限模型：
  `node --permission --allow-fs-read=<tmp> --allow-fs-write=<tmp>`；无 --allow-net /
  --allow-child-process / --allow-worker / --allow-addons ⇒ 默认拒绝；
- cwd=临时目录、最小环境、超时（默认 20s 上限 60s）、输出截 64KB；
- 只供显式确认后的「试运行」，不自动执行，不改技能状态。
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent.utils import proc as _proc

logger = logging.getLogger(__name__)

NODE_DEFAULT_TIMEOUT = 20
NODE_MAX_TIMEOUT = 60
NODE_MAX_OUTPUT_BYTES = 64 * 1024
NODE_MAX_ARGS = 32
NODE_MAX_ARG_LEN = 300
NODE_EXTS = (".mjs", ".cjs", ".js")
SANDBOX_ROOT = Path(__file__).resolve().parents[2] / "data" / "ingestion" / "node_runs"


class NodeSandboxError(RuntimeError):
    """显式失败：脚本不在白名单 / Node 缺失 / 参数非法。"""


def _file_store():
    from agent.state_manager import get_skills_mgmt_service
    return get_skills_mgmt_service().file_store


def list_node_assets(skill_id: str, file_store: Any = None) -> List[Dict[str, Any]]:
    """列出技能 assets 里可试运行的 Node 脚本（只读）。"""
    store = file_store if file_store is not None else _file_store()
    out: List[Dict[str, Any]] = []
    for rel in store.list_assets(skill_id):
        if not str(rel).lower().endswith(NODE_EXTS):
            continue
        try:
            size = store.get_asset_path(skill_id, rel).stat().st_size
        except Exception:  # noqa: BLE001 单个坏资产不让整列失败
            continue
        out.append({"path": rel, "name": rel.rsplit("/", 1)[-1], "bytes": int(size)})
    return out


def _valid_args(args: Optional[List[str]]) -> List[str]:
    if args is None:
        return []
    if not isinstance(args, list):
        raise NodeSandboxError("args 必须是字符串列表")
    if len(args) > NODE_MAX_ARGS:
        raise NodeSandboxError("args 最多 %d 项" % NODE_MAX_ARGS)
    out: List[str] = []
    for a in args:
        if not isinstance(a, str):
            raise NodeSandboxError("args 必须是字符串列表")
        if len(a) > NODE_MAX_ARG_LEN:
            raise NodeSandboxError("单个 arg 过长（≤%d）" % NODE_MAX_ARG_LEN)
        out.append(a)
    return out


def _node_exe() -> str:
    exe = shutil.which("node")
    if not exe:
        raise NodeSandboxError("未找到 Node 运行时（node.exe）")
    return exe


_PERM_FLAG: Dict[str, str] = {}


def _permission_flag(exe: str) -> str:
    """Node 25 用 --permission；Node 20/22 旧版用 --experimental-permission（按 --help 探测）。"""
    if exe not in _PERM_FLAG:
        try:
            r = subprocess.run([exe, "--help"], **_proc.hidden_kwargs(), capture_output=True, text=True, timeout=15)
            h = (r.stdout or "") + (r.stderr or "")
            _PERM_FLAG[exe] = "--permission" if "--permission" in h else "--experimental-permission"
        except Exception:  # noqa: BLE001
            _PERM_FLAG[exe] = "--permission"
    return _PERM_FLAG[exe]


def _brief(text: Any) -> str:
    raw = text if isinstance(text, (str, bytes)) else ""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return raw[:NODE_MAX_OUTPUT_BYTES]


def run_node_asset(skill_id: str, rel_path: str, *, args: Optional[List[str]] = None,
                   timeout_sec: int = NODE_DEFAULT_TIMEOUT, file_store: Any = None) -> Dict[str, Any]:
    """在 Node 权限模型沙箱里试运行一个 assets .mjs/.cjs/.js 脚本（需调用方显式确认）。"""
    store = file_store if file_store is not None else _file_store()
    assets = store.list_assets(skill_id)
    rel = str(rel_path or "").strip()
    if rel not in assets:
        raise NodeSandboxError("脚本不在该技能的 assets 白名单里: %s" % rel)
    if not rel.lower().endswith(NODE_EXTS):
        raise NodeSandboxError("只允许试运行 .mjs / .cjs / .js 资产脚本")
    argv = _valid_args(args)
    try:
        timeout = max(1, min(int(timeout_sec), NODE_MAX_TIMEOUT))
    except (TypeError, ValueError):
        timeout = NODE_DEFAULT_TIMEOUT
    exe = _node_exe()
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    sandbox = Path(tempfile.mkdtemp(prefix="node-", dir=str(SANDBOX_ROOT)))
    try:
        for r in assets:
            src = store.get_asset_path(skill_id, r)
            dst = sandbox / r
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        target = sandbox / rel
        # 最小 env：不继承父进程环境（防泄漏）；也不读 os.environ（settings 扫描器把动态读判 <unresolved>）
        env = {"PATH": os.path.dirname(exe), "TEMP": str(sandbox), "TMP": str(sandbox),
               "HOME": str(sandbox)}
        if os.name == "nt":
            env.update({"SYSTEMROOT": r"C:\Windows", "WINDIR": r"C:\Windows",
                        "COMSPEC": r"C:\Windows\System32\cmd.exe"})
        cmd = [exe, _permission_flag(exe), "--allow-fs-read=" + str(sandbox),
               "--allow-fs-write=" + str(sandbox), "--max-old-space-size=256", str(target), *argv]
        start = time.monotonic()
        p = subprocess.Popen(cmd, cwd=str(sandbox), env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, **_proc.hidden_kwargs())
        try:
            out, err = p.communicate(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate()
            timed_out = True
        return {"ok": (not timed_out) and p.returncode == 0, "exit_code": None if timed_out else p.returncode,
                "timed_out": timed_out, "stdout": _brief(out), "stderr": _brief(err),
                "script": rel, "args": argv, "timeout_sec": timeout,
                "duration_ms": round((time.monotonic() - start) * 1000, 1),
                "sandbox": "node --permission (fs read/write sandbox only; network/child/worker denied)"}
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


__all__ = ["NodeSandboxError", "list_node_assets", "run_node_asset",
           "NODE_DEFAULT_TIMEOUT", "NODE_MAX_TIMEOUT", "NODE_MAX_OUTPUT_BYTES"]
