#!/usr/bin/env python
"""幂等拉起后端（给计划任务用）：已有实例（进程或端口）就什么都不做。

【为什么需要】后端原先由 deploy 脚本在当前**交互会话**里直接 Popen（`已直接拉起后端 pid=…`），
会话切换 / 注销会把它带走 —— 2026-11-30 09:13 实测：进程消失、日志停在 09:13:24、
事件日志同一秒有 Winlogon 6000（会话切换）。计划任务每 N 分钟调本脚本，**先探端口再启动**，
所以不会出现双主（deploy 刚拉起的实例会被原样沿用）。

用法（计划任务里就是这么调的）：

    python scripts/service_run.py            # 默认 5678
    python scripts/service_run.py --port 5678

退出码：0 = 已在跑或已拉起；1 = 启动失败（计划任务会按策略重试）。
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable, List

REPO_ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = REPO_ROOT / "logs"
BACKEND_ARGV = ["app_server.py"]
CONNECT_TIMEOUT = 0.5


def is_listening(port: int, host: str = "127.0.0.1") -> bool:
    """端口上是否已有进程在听（有 ⇒ 认为后端已在跑）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(CONNECT_TIMEOUT)
        return sock.connect_ex((host, port)) == 0


def _is_backend_cmdline(cmdline) -> bool:
    """命令行里是否以 app_server.py 结尾（不依赖端口：启动窗口内它还没 bind）。"""
    for arg in cmdline or []:
        text = str(arg).replace("\\", "/").strip()
        if text == "app_server.py" or text.endswith("/app_server.py"):
            return True
    return False


def _scan_backend_pids(processes: Iterable) -> List[int]:
    """从 psutil 风格的进程迭代器里挑出后端进程（测试注入用）。"""
    me = os.getpid()
    pids: List[int] = []
    for proc in processes:
        try:
            info = getattr(proc, "info", None) or {}
            pid = info.get("pid")
            if pid is None or int(pid) == me:
                continue
            if _is_backend_cmdline(info.get("cmdline")):
                pids.append(int(pid))
        except Exception:  # noqa: BLE001 进程恰好退出 / 无权限读命令行：跳过，别让探活整体失败
            continue
    return pids


def find_backend_pids() -> List[int]:
    """当前已在跑的 app_server 进程（跨平台，psutil 装不上时退回空 = 只看端口）。

    【为什么不能只看端口】后端从 spawn 到 bind 要 ~60s（实测），这段窗口里端口是"没在跑"
    的假象；计划任务每 5 分钟一次、还可能被手工 Start-ScheduledTask 提前触发 ⇒ 会再拉
    起一个实例抢端口（2026-12-03 实测双开）。进程存在才是"正在启动"的权威判据。
    """
    try:
        import psutil
    except ImportError:  # 部署机没装 psutil：保留旧的端口探活，不因探活本身失败而起不来
        return []
    return _scan_backend_pids(psutil.process_iter(["pid", "cmdline"]))


def spawn(port: int, python_exe: str) -> subprocess.Popen:
    """分离进程拉起后端，输出落到 logs/service_watchdog_<时间>.log。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = open(LOG_DIR / ("service_watchdog_%s.log" % stamp), "ab")
    # 【必须】以 SYSTEM 跑时 git 会对"别人的"仓库报 dubious ownership ⇒ /api/version 的
    #   backend.commit 变 None（实测 2026-11-30 13:07 那次）。用 GIT_CONFIG_* 只对**本进程树**
    #   放开 safe.directory，不去改全局 git 配置（对交互用户零影响）。
    env = dict(os.environ)
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "safe.directory"
    env["GIT_CONFIG_VALUE_0"] = str(REPO_ROOT)
    kwargs = dict(cwd=str(REPO_ROOT), env=env, stdout=out, stderr=subprocess.STDOUT,
                  stdin=subprocess.DEVNULL)
    if sys.platform == "win32":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP：不随调用方（计划任务实例）退出而死
        kwargs["creationflags"] = 0x00000008 | 0x00000200
    return subprocess.Popen([python_exe, *BACKEND_ARGV, "--port", str(port)], **kwargs)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="幂等拉起后端（计划任务用）")
    parser.add_argument("--port", type=int, default=5678, help="后端端口（默认 5678）")
    parser.add_argument("--python", default=sys.executable, help="解释器（默认当前）")
    args = parser.parse_args(argv)

    # 进程优先于端口：正在启动的实例还没 bind，只看端口会双开
    running = find_backend_pids()
    if running:
        print("[service_run] 已有 app_server 进程 pid=%s，跳过"
              % ",".join(str(pid) for pid in running))
        return 0
    if is_listening(args.port):
        print("[service_run] 已在监听 %d，跳过" % args.port)
        return 0
    try:
        proc = spawn(args.port, args.python)
    except OSError as exc:
        print("[service_run] 启动失败：%s" % type(exc).__name__, file=sys.stderr)
        return 1
    print("[service_run] 已拉起 pid=%s port=%d" % (proc.pid, args.port))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
