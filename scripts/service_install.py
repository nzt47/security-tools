#!/usr/bin/env python
"""把后端托管成**计划任务**（跨会话存活），或卸载/查看状态。

背景：后端原先由 deploy 脚本在当前交互会话里直接拉起，会话切换（注销/切换用户）会把它带走
（2026-11-30 09:13 实测：进程消失 + Winlogon 6000）。计划任务每 N 分钟跑
`scripts/service_run.py`，它**先探端口再启动** ⇒ 幂等，不会和 deploy 抢端口。

用法：

    python scripts/service_install.py --status           # 看任务存在与上次运行结果
    python scripts/service_install.py --install          # 当前用户（需已登录时会话）
    python scripts/service_install.py --install --system # SYSTEM（跨会话存活，需要管理员）
    python scripts/service_install.py --uninstall

退出码：0 成功；2 schtasks 不可用或权限不足（错误原文会打印）。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = "YunshuWorkbench"
RUN_SCRIPT = REPO_ROOT / "scripts" / "service_run.py"


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True,
                          encoding="gbk", errors="replace")


def install(*, interval: int, system: bool, python_exe: str) -> int:
    tr = '"%s" "%s"' % (python_exe, RUN_SCRIPT)
    args = ["/Create", "/TN", TASK_NAME, "/TR", tr,
            "/SC", "MINUTE", "/MO", str(interval), "/F"]
    if system:
        args += ["/RU", "SYSTEM"]
    proc = _schtasks(*args)
    if proc.returncode != 0:
        print("[service_install] 注册失败（%s）" % (proc.stderr or proc.stdout).strip()[:300], file=sys.stderr)
        print("[service_install] --system 需要管理员；当前用户模式只在登录会话内有效。", file=sys.stderr)
        return 2
    print("[service_install] 已注册 %s：每 %d 分钟检查一次（%s）" % (
        TASK_NAME, interval, "SYSTEM" if system else "当前用户"))
    return 0


def uninstall() -> int:
    proc = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    if proc.returncode != 0:
        print("[service_install] 删除失败：%s" % (proc.stderr or proc.stdout).strip()[:300], file=sys.stderr)
        return 2
    print("[service_install] 已删除 %s" % TASK_NAME)
    return 0


def status() -> int:
    proc = _schtasks("/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V")
    if proc.returncode != 0:
        print("[service_install] 任务不存在（%s）" % TASK_NAME)
        return 2
    keep = ("TaskName", "任务名", "Status", "状态", "Last Run Time", "上次运行时间",
            "Last Result", "上次结果", "Run As User", "以用户身份运行", "Schedule Type", "计划类型")
    for line in (proc.stdout or "").splitlines():
        if any(k in line for k in keep):
            print(line.strip())
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="后端计划任务托管（安装/卸载/状态）")
    parser.add_argument("--install", action="store_true", help="注册/覆盖计划任务")
    parser.add_argument("--uninstall", action="store_true", help="删除计划任务")
    parser.add_argument("--status", action="store_true", help="查看任务状态")
    parser.add_argument("--system", action="store_true", help="以 SYSTEM 运行（跨会话存活，需管理员）")
    parser.add_argument("--interval", type=int, default=5, help="检查间隔分钟（默认 5）")
    parser.add_argument("--python", default=sys.executable, help="解释器（默认当前）")
    args = parser.parse_args(argv)
    if args.install:
        return install(interval=args.interval, system=args.system, python_exe=args.python)
    if args.uninstall:
        return uninstall()
    return status()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
