#!/usr/bin/env python
"""把后端托管成**计划任务**（跨会话存活），或卸载/查看状态。

背景：后端原先由 deploy 脚本在当前交互会话里直接拉起，会话切换（注销/切换用户）会把它带走
（2026-11-30 09:13 实测：进程消失 + Winlogon 6000）。计划任务每 N 分钟跑
`scripts/service_run.py`，它**先探端口再启动** ⇒ 幂等，不会和 deploy 抢端口。

用法：

    python scripts/service_install.py --status           # 看任务存在与上次运行结果
    python scripts/service_install.py --install          # 当前用户 S4U / Highest（无需存密码，跨会话存活）
    python scripts/service_install.py --install --system # SYSTEM（显式旧路径；不推荐，身份守卫会告警）
    python scripts/service_install.py --uninstall

退出码：0 成功；2 schtasks 不可用或权限不足（错误原文会打印）。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional
from xml.sax.saxutils import escape as _xml_escape

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = "YunshuWorkbench"
RUN_SCRIPT = REPO_ROOT / "scripts" / "service_run.py"


def _decode(raw: bytes) -> str:
    """解码 schtasks 输出：/XML 是 UTF-16（带 BOM），/Query 列表是本地代码页（中文=GBK）"""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig", "replace")
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gbk", "replace")


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    proc = subprocess.run(["schtasks", *args], capture_output=True)
    return subprocess.CompletedProcess(proc.args, proc.returncode,
                                       _decode(proc.stdout), _decode(proc.stderr))


def current_subject() -> str:
    """S4U 计划任务主体：当前交互用户（优先 DOMAIN\\User）。"""
    user = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()
    domain = (os.environ.get("USERDOMAIN") or "").strip()
    if user and domain:
        return "%s\\%s" % (domain, user)
    return user


def s4u_task_xml(*, python_exe: str, interval: int, subject: str,
                 start_boundary: Optional[str] = None) -> str:
    """构造 AdminWT/S4U/Highest 看护任务 XML（纯函数，便于单测）。

    2026-12-15 口径：看护任务缺失时的自愈重建也必须用当前交互用户（本机 AdminWT）
    + S4U + Highest，不再用 `/RU SYSTEM` —— 否则 360 删任务后自愈会把后端换回 SYSTEM 身份。
    """
    start = start_boundary or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    cmd = _xml_escape('"%s"' % python_exe)
    args = _xml_escape('"%s"' % RUN_SCRIPT)
    who = _xml_escape(subject)
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        '  <RegistrationInfo>\n'
        '    <Date>%s</Date>\n'
        '    <Author>%s</Author>\n'
        '    <URI>\\%s</URI>\n'
        '  </RegistrationInfo>\n'
        '  <Principals>\n'
        '    <Principal id="Author">\n'
        '      <UserId>%s</UserId>\n'
        '      <LogonType>S4U</LogonType>\n'
        '      <RunLevel>HighestAvailable</RunLevel>\n'
        '    </Principal>\n'
        '  </Principals>\n'
        '  <Settings>\n'
        '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n'
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n'
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n'
        '    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>\n'
        '  </Settings>\n'
        '  <Triggers>\n'
        '    <TimeTrigger>\n'
        '      <StartBoundary>%s</StartBoundary>\n'
        '      <Repetition>\n'
        '        <Interval>PT%dM</Interval>\n'
        '      </Repetition>\n'
        '    </TimeTrigger>\n'
        '  </Triggers>\n'
        '  <Actions Context="Author">\n'
        '    <Exec>\n'
        '      <Command>%s</Command>\n'
        '      <Arguments>%s</Arguments>\n'
        '    </Exec>\n'
        '  </Actions>\n'
        '</Task>\n'
    ) % (start, who, TASK_NAME, who, start, int(interval), cmd, args)


def install(*, interval: int, system: bool, python_exe: str,
            subject: Optional[str] = None) -> int:
    """注册看护任务。system=True ⇒ SYSTEM（显式旧路径）；否则当前用户 S4U/Highest。"""
    if system:
        tr = '"%s" "%s"' % (python_exe, RUN_SCRIPT)
        args = ["/Create", "/TN", TASK_NAME, "/TR", tr,
                "/SC", "MINUTE", "/MO", str(interval), "/F", "/RU", "SYSTEM"]
        proc = _schtasks(*args)
        if proc.returncode != 0:
            print("[service_install] 注册失败（%s）" % (proc.stderr or proc.stdout).strip()[:300], file=sys.stderr)
            print("[service_install] --system 需要管理员。", file=sys.stderr)
            return 2
        print("[service_install] 已注册 %s：每 %d 分钟检查一次（SYSTEM）" % (TASK_NAME, interval))
        return 0
    who = (subject or current_subject() or "").strip()
    if not who:
        print("[service_install] 注册失败：读不到当前用户（S4U 主体未知）", file=sys.stderr)
        return 2
    xml = s4u_task_xml(python_exe=python_exe, interval=interval, subject=who)
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(prefix="yunshu_task_", suffix=".xml")
        with os.fdopen(fd, "wb") as fh:
            fh.write(xml.encode("utf-16"))
        proc = _schtasks("/Create", "/TN", TASK_NAME, "/XML", tmp, "/F")
    except OSError as exc:
        print("[service_install] 注册失败（%s: %s）" % (type(exc).__name__, exc), file=sys.stderr)
        return 2
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
    if proc.returncode != 0:
        print("[service_install] 注册失败（%s）" % (proc.stderr or proc.stdout).strip()[:300], file=sys.stderr)
        print("[service_install] S4U 注册需要管理员；请以管理员重试。", file=sys.stderr)
        return 2
    print("[service_install] 已注册 %s：每 %d 分钟检查一次（%s / S4U / Highest）" % (
        TASK_NAME, interval, who))
    return 0


def uninstall() -> int:
    proc = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    if proc.returncode != 0:
        print("[service_install] 删除失败：%s" % (proc.stderr or proc.stdout).strip()[:300], file=sys.stderr)
        return 2
    print("[service_install] 已删除 %s" % TASK_NAME)
    return 0


def task_exists() -> bool:
    """任务是否存在（schtasks /Query 退出码 0）"""
    return _schtasks("/Query", "/TN", TASK_NAME).returncode == 0


def task_enabled() -> Optional[bool]:
    """任务是否启用；读不到 XML/没有 Enabled 节点 ⇒ None（不猜）"""
    proc = _schtasks("/Query", "/TN", TASK_NAME, "/XML")
    if proc.returncode != 0:
        return None
    m = re.search(r"<Enabled>\s*(true|false)\s*</Enabled>", proc.stdout or "", re.I)
    return None if not m else m.group(1).lower() == "true"


def ensure_task(*, interval: int = 5, python_exe: Optional[str] = None,
                subject: Optional[str] = None, platform: Optional[str] = None) -> Dict[str, Any]:
    """**看护任务自愈**：存在就不动；缺失就按 schtasks 重建；被禁用就重新启用。

    为什么要这个（2026-12-06）：`YunshuWorkbench` 当天两次自行消失（任务文件被删，
    TaskScheduler/Operational 日志当时是**关闭**的，查不到删除记录）。任务在，后端挂了
    5 分钟内会被拉起；任务没了，就再也没人拉起 —— 所以部署收尾必须检查一次。

    一律**不抛**：返回 {name, exists, created, enabled, repaired, ok, error, skipped}，
    部署脚本只记日志、不因自愈失败而失败（把处置权留给人）。
    """
    plat = platform or sys.platform
    out: Dict[str, Any] = {"name": TASK_NAME, "exists": False, "created": False,
                           "enabled": None, "repaired": False, "ok": False,
                           "error": "", "skipped": "", "subject": ""}
    if not str(plat).startswith("win"):
        out.update({"ok": True, "skipped": "not-windows"})
        return out
    if task_exists():
        out["exists"] = True
        enabled = task_enabled()
        out["enabled"] = enabled
        if enabled is False:
            rc = _schtasks("/Change", "/TN", TASK_NAME, "/ENABLE").returncode
            if rc == 0:
                out["enabled"] = task_enabled()
                out["repaired"] = out["enabled"] is not False
        out["ok"] = out["enabled"] is not False
        if not out["ok"]:
            out["error"] = "任务存在但处于禁用状态，启用失败"
        return out
    py = python_exe or sys.executable
    who = (subject or current_subject() or "").strip()
    rc = install(interval=interval, system=False, python_exe=py, subject=who)
    out["created"] = rc == 0
    out["subject"] = who if rc == 0 else ""
    if rc != 0:
        out["error"] = "schtasks /Create 失败（rc=%d）" % rc
        return out
    out["exists"] = task_exists()
    out["enabled"] = task_enabled() if out["exists"] else None
    out["ok"] = bool(out["exists"]) and out["enabled"] is not False
    if not out["ok"]:
        out["error"] = "创建后复查仍不可用（exists=%s enabled=%s）" % (
            out["exists"], out["enabled"])
    return out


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


#: 每日自检任务名（进程内调度器里显示的名字；与计划任务名区分）
DAILY_CHECK_NAME = "维护·看护任务自检"


def identity_problem() -> str:
    """后端运行身份是**服务账号**时返回要报的话，否则空串（2026-12-10 实伤）。

    【为什么放进每日自检】2026-12-10 实测：部署后是 `pid 74348 / AdminWT`，4 小时后变成
    `pid 77580 / SYSTEM` —— 旧进程没了，看护（SYSTEM）按端口把它拉起来。commit/bundle 三处
    仍然一致，"身份错了"从读面上看不出来；而 SYSTEM 没有用户凭据 ⇒ gh/git 静默退化（口径 §18）。
    【为什么只报不自愈】自检本身跑在那个 SYSTEM 进程里；换身份要"以交互用户重新拉起"，
    它没有用户凭据，重启只会再造一个 SYSTEM。故抛错进消息中心，天天点名，处置仍走 §18。
    """
    try:
        from agent.build_info import process_identity

        ident = process_identity()
    except Exception:  # noqa: BLE001 读不到身份不算"有问题"，不额外制造告警
        return ""
    if not ident.get("service_account"):
        return ""
    return ("后端运行身份是服务账号 %s：gh / git push 等依赖用户凭据的能力会静默退化（口径 §18）；"
            "请以交互用户重新拉起后端（python scripts/deploy_workbench.py --no-fetch）"
            % (ident.get("user") or "?"))


def register_daily_check(scheduler: Any = None, *, hour: int = 7, minute: int = 40,
                         interval: int = 5) -> Dict[str, Any]:
    """把「每天检查看护任务是否还在」注册进进程内调度器（零 token；失败不抛）。

    【为什么需要（2026-12-07 复发）】YunshuWorkbench 会在**服务运行期间**被删除
    （Operational 141：操作者 AdminWT@DESKTOP-CN00D5I，删除发生在任务自身跑完 7 秒后）。
    部署收尾的 ensure_task 只在部署时跑 ⇒ 任务没了之后，再也没人拉起后端，直到下一次部署。
    这里补一个**运行期**自检：每天 07:40 检查一次，缺失就重建、被禁用就启用；
    修不好则抛 RuntimeError，让调度器记 task.failed（进消息中心，不再静默）。

    返回结构化结果（便于 app_server 打印 / 用例断言）；scheduler 注入用于测试。
    """
    try:
        if scheduler is None:
            from agent.task_scheduler import get_scheduler
            scheduler = get_scheduler()
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__}

    def _tick() -> Dict[str, Any]:
        heal = ensure_task(interval=interval)
        if not heal.get("ok"):
            raise RuntimeError("看护任务自检失败：%s" % (heal.get("error") or "unknown"))
        # 身份也在这一天检查一次：运行期被看护换成 SYSTEM 不会报错，只会静默退化
        ident = identity_problem()
        if ident:
            raise RuntimeError(ident)
        return {"status": "ok", "created": bool(heal.get("created")),
                "repaired": bool(heal.get("repaired")), "exists": bool(heal.get("exists")),
                "identity": "interactive"}

    try:
        scheduler.add_cron_task(
            name=DAILY_CHECK_NAME, func=_tick, hour=int(hour), minute=int(minute),
            zero_token=True, owner="scripts/service_install.py",
            zero_token_note="只跑 schtasks /Query（必要时 /Create、/Change），不调 LLM",
            description=("每天 %02d:%02d 检查 YunshuWorkbench 是否存在且启用；"
                         "缺失即按当前用户 S4U/Highest、每 %d 分钟重建（P1 看护任务消失）" % (hour, minute, interval)),
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__}
    task_id = ""
    for task in reversed(getattr(scheduler, "tasks", []) or []):
        if task.get("name") == DAILY_CHECK_NAME:
            task_id = str(task.get("task_id") or "")
            break
    return {"status": "scheduled", "task_id": task_id, "at": "%02d:%02d" % (hour, minute)}
