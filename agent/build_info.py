# -*- coding: utf-8 -*-
"""构建/版本信息采集（部署漂移可视化，2026-10-16）。

【它回答什么】"现在这个进程到底加载的是哪一版？线上前端又是哪一版？"

背景事故（2026-10-16 实测）：主仓工作树停在旧 commit 而远端 PR 已合并，看护进程
只探活、不换代码 ⇒ 线上长期跑旧代码却无人察觉；前端产物又是**另一个**独立步骤。
故这里把"后端 commit / 前端 bundle / 进程启动"三件事收成一份只读快照。

【口径】
- backend：**进程导入本模块那一刻**解析的 git commit（不是每次请求现查工作树）——
  这才代表"本进程加载的代码"；工作树之后被改动不应改变本进程的答案。用 refresh=True 可强制重查。
- frontend：读 templates/yunshu.html（build:flask 的产物）里引用的主 bundle 文件名；built_at
  优先取 static/assets/.build-stamp.json（deploy_workbench.py 构建成功后写入），无戳时退回该文件 mtime。
- 构建戳还记录构建时的源码 commit（build_commit），可用于核对前后端是否同版；无戳则为 None。
- 全部 best-effort：没有 git / 没有产物 / 命令失败都不抛异常，字段为 None 并带 error。

本模块**不 import Flask / app_server**，可被插件、脚本、测试自由导入。
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from agent.utils import proc as _proc

logger = logging.getLogger(__name__)

#: 仓库根 = 本文件（agent/build_info.py）的上一级
REPO_ROOT = Path(__file__).resolve().parents[1]

#: 本进程的启动时间（导入即固定）
PROCESS_STARTED_AT = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

#: 主 bundle 形如 src="/static/assets/index-BjKvrIBE.js"
_MAIN_BUNDLE = re.compile(r'src="/static/assets/(index-[^"]+\.js)"')

#: 前端构建戳（deploy_workbench.py 构建成功后写入；static/assets/ 不入库）
_BUILD_STAMP_REL = ("static", "assets", ".build-stamp.json")

_BACKEND_CACHE: Optional[Dict[str, Any]] = None


def _run(cmd, cwd: Path, timeout: float = 10.0) -> Tuple[Optional[str], str]:
    """跑一条外部命令，返回 (stdout, error)；失败不抛异常。"""
    try:
        proc = subprocess.run(
            list(cmd), **_proc.hidden_kwargs(), cwd=str(cwd), capture_output=True, text=True,
            timeout=timeout, encoding="utf-8", errors="replace",
        )
    except Exception as e:  # noqa: BLE001 无 git / 超时 / 权限问题一律降级
        # 【C-6】原文只进日志：error 字段会经 /api/version 进响应体（py/stack-trace-exposure）。
        logger.warning("[build_info] 命令失败 cmd=%s: %s",
                       (list(cmd) or ["?"])[0], e)
        return None, "%s（详见服务日志）" % type(e).__name__
    if proc.returncode != 0:
        return None, (proc.stderr or "").strip()[:300]
    return (proc.stdout or "").strip(), ""


def _porcelain_path(line: str) -> str:
    """从 `git status --porcelain` 的一行里取路径。

    porcelain 形态是 `XY<space>PATH`（路径从下标 3 开始），但 `_run()` 会对整体
    stdout 做 `.strip()`，于是**首行**的前导空格被削掉（` M data/x` → `M data/x`）；
    此时再按固定偏移 `line[3:]` 切就会吃掉路径首字符（线上实测 `data/logs/...`
    被显示成 `ata/logs/...`）。先剥掉 1 位状态码再 strip，两种形态都能取到完整路径。
    """
    return line[2:].strip() if len(line) > 2 else ""


def backend_info(repo_root: Path = REPO_ROOT, *, refresh: bool = False) -> Dict[str, Any]:
    """后端 git 信息（默认缓存：代表本进程加载的代码）。"""
    global _BACKEND_CACHE
    if _BACKEND_CACHE is not None and not refresh:
        return dict(_BACKEND_CACHE)

    info: Dict[str, Any] = {
        "commit": None, "commit_subject": None, "committed_at": None,
        "dirty": None, "dirty_files": None, "error": None,
    }
    sha, err = _run(["git", "rev-parse", "HEAD"], repo_root)
    if not sha:
        info["error"] = err or "git rev-parse 无输出"
        _BACKEND_CACHE = info
        return dict(info)
    info["commit"] = sha
    subject, _ = _run(["git", "log", "-1", "--format=%s"], repo_root)
    info["commit_subject"] = subject
    committed_at, _ = _run(["git", "log", "-1", "--format=%cI"], repo_root)
    info["committed_at"] = committed_at
    porcelain, _ = _run(["git", "status", "--porcelain"], repo_root)
    if porcelain is not None:
        files = [_porcelain_path(ln) for ln in porcelain.splitlines() if ln.strip()]
        info["dirty_files"] = files
        info["dirty"] = bool(files)
    _BACKEND_CACHE = info
    return dict(info)


def _read_build_stamp(repo_root: Path) -> Optional[Dict[str, Any]]:
    """读前端构建戳（deploy_workbench.py 构建成功后写入）；没有/损坏返回 None。"""
    path = Path(repo_root).joinpath(*_BUILD_STAMP_REL)
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def frontend_info(repo_root: Path = REPO_ROOT) -> Dict[str, Any]:
    """线上前端产物信息（templates/yunshu.html 引用的主 bundle）。

    built_at 优先取构建戳（构建成功那一刻），无戳时退回产物文件 mtime（built_at_source
    标明来源）；build_commit 是构建戳记录的源码 commit，用于核对前后端是否同版。
    """
    html = Path(repo_root) / "templates" / "yunshu.html"
    out: Dict[str, Any] = {
        "index_html": str(html), "index_html_present": html.exists(),
        "bundle": None, "built_at": None, "built_at_source": None,
        "build_commit": None, "error": None,
    }
    if not html.exists():
        return out
    try:
        text = html.read_text(encoding="utf-8", errors="replace")
        m = _MAIN_BUNDLE.search(text)
        if m:
            out["bundle"] = m.group(1)
    except OSError as e:  # noqa: PERF203 读不到就如实报错（原文只进日志）
        logger.warning("[build_info] 读取 index.html 失败: %s", e)
        out["error"] = "%s（详见服务日志）" % type(e).__name__
    stamp = _read_build_stamp(repo_root)
    if stamp:
        if isinstance(stamp.get("commit"), str) and stamp.get("commit"):
            out["build_commit"] = stamp["commit"]
        if isinstance(stamp.get("built_at"), str) and stamp["built_at"]:
            out["built_at"] = stamp["built_at"]
            out["built_at_source"] = "build-stamp"
    if out["built_at"] is None:
        try:
            out["built_at"] = datetime.fromtimestamp(
                html.stat().st_mtime, tz=timezone.utc
            ).astimezone().isoformat(timespec="seconds")
            out["built_at_source"] = "mtime"
        except OSError as e:
            logger.warning("[build_info] 取 index.html mtime 失败: %s", e)
            if not out["error"]:
                out["error"] = "%s（详见服务日志）" % type(e).__name__
    return out


#: 服务账号判据（口径 §18）：这些账号**没有用户凭据**（gh keyring / SSH key / 用户级配置），
#: 依赖凭据的能力（gh、git push、用户级证书）会静默退化。
_SERVICE_ACCOUNT_NAMES = frozenset({
    "SYSTEM", "LOCAL SYSTEM", "LOCALSYSTEM", "NETWORK SERVICE", "LOCAL SERVICE",
})

#: 启动身份台账（每次启动追加一行 JSON；交接卡 / 07:40 自检直接读）
BOOT_IDENTITY_REL = ("data", "maintenance", "service_boot_identity.jsonl")

#: 服务账号告警标记：**只在当前实例是服务账号时存在**；AdminWT 实例启动时自愈删除。
IDENTITY_ALERT_REL = ("data", "maintenance", "service_identity_alert.json")

#: 身份守卫在消息中心用的报警 key（raise / resolve 用同一个 key，自愈不新建条目）
IDENTITY_ALARM_KEY = "ops.service.identity"

_IDENTITY_CACHE: Optional[Dict[str, Any]] = None


def identity_from_username(user: str) -> Dict[str, Any]:
    """把进程 owner 判成「交互用户 / 服务账号」（纯函数，用例直接打这个）

    服务账号必须能被**读面**看出来：2026-12-07 实伤——机器睡眠唤醒后看护（SYSTEM）
    把后端拉起来，commit/bundle 三处仍然一致（同一份文件），身份错了却看不出来；
    只有人工 GetOwner 才能发现。
    """
    text = str(user or "").strip()
    account = text.rsplit("\\", 1)[-1].strip().upper()
    service = account in _SERVICE_ACCOUNT_NAMES
    return {
        "user": text,
        "account": account,
        "service_account": service,
        "note": ("服务账号：没有用户凭据（gh keyring / SSH key / 用户级配置不可用），"
                 "依赖凭据的能力会静默退化（口径 §18）") if service else "",
    }


def process_identity() -> Dict[str, Any]:
    """本进程的运行身份（psutil 读一次并缓存；读不到如实给 error，不抛）"""
    global _IDENTITY_CACHE
    if _IDENTITY_CACHE is not None:
        return dict(_IDENTITY_CACHE)
    user = ""
    err = ""
    try:
        import psutil

        user = str(psutil.Process().username() or "")
    except Exception as e:  # noqa: BLE001 读不到身份不许拖垮 /api/version
        err = "%s（详见服务日志）" % type(e).__name__
        logger.warning("[build_info] 读取进程 owner 失败: %s", e)
    out = identity_from_username(user)
    out["error"] = err
    if out["service_account"]:
        logger.warning("[build_info] 运行身份是服务账号 %s：缺少用户凭据（口径 §18）", user)
    _IDENTITY_CACHE = out
    return dict(out)


def process_info() -> Dict[str, Any]:
    """本进程信息（区分"同名但不同进程/不同启动时间"；含运行身份，口径 §18）。"""
    ident = process_identity()
    return {
        "pid": os.getpid(),
        "python": sys.version.split()[0],
        "started_at": PROCESS_STARTED_AT,
        "cwd": os.getcwd(),
        # 身份进读面：SYSTEM 实例的 commit/bundle 仍可与目标一致，"身份错了"必须能被看到
        "user": ident.get("user") or "",
        "account": ident.get("account") or "",
        "service_account": bool(ident.get("service_account")),
        "identity_note": ident.get("note") or "",
        "identity_error": ident.get("error") or "",
    }


def collect(repo_root: Path = REPO_ROOT, *, refresh: bool = False) -> Dict[str, Any]:
    """后端 + 前端 + 进程三部分快照。"""
    return {
        "backend": backend_info(repo_root, refresh=refresh),
        "frontend": frontend_info(repo_root),
        "process": process_info(),
    }


def record_boot_identity(repo_root: Path = REPO_ROOT, *, identity: Optional[Dict[str, Any]] = None,
                         pid: Optional[int] = None, now: Optional[str] = None) -> Dict[str, Any]:
    """启动自检：本进程身份写台账；**服务账号就落一个告警标记**（交互用户启动则自愈清除）。

    【为什么要有这个函数】2026-12-13 实伤：22:11 部署的 AdminWT 实例在 22:21:49 无
    traceback 消失，看护（当时任务主体 = SYSTEM）随即以 SYSTEM 拉起 —— 22:10 才发现。
    ``/api/version`` 的 ``process.user`` 能"看见"身份，但**没人会每分钟去读**；
    启动自检把它变成**落盘告警**：交接卡与每日自检读 ``service_identity_alert.json``
    即可，不依赖谁正好打开页面。

    【为什么"自愈清除"】标记语义是"**当前**实例是服务账号"。若只写不清，一次 SYSTEM
    事故会永久报警（狼来了），下一次 AdminWT 启动必须把标记删掉。

    全程 best-effort：任何 IO / 权限错误都**不抛**（启动不得被守卫拖垮），只记日志并放进
    返回值的 ``error``。``identity`` / ``pid`` / ``now`` 可注入，用例无需真起进程。
    """
    root = Path(repo_root)
    ident = dict(identity) if identity is not None else process_identity()
    stamp = now or datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    record: Dict[str, Any] = {
        "at": stamp,
        "pid": os.getpid() if pid is None else int(pid),
        "user": ident.get("user") or "",
        "account": ident.get("account") or "",
        "service_account": bool(ident.get("service_account")),
        "started_at": PROCESS_STARTED_AT,
        "error": "",
        "alert_written": False,
        "alert_cleared": False,
    }
    alert = root.joinpath(*IDENTITY_ALERT_REL)
    if record["service_account"]:
        try:
            alert.parent.mkdir(parents=True, exist_ok=True)
            alert.write_text(json.dumps({
                "at": record["at"], "pid": record["pid"], "user": record["user"],
                "account": record["account"], "severity": "critical",
                "detail": "后端以服务账号启动：没有用户凭据（gh keyring / SSH key / 用户级配置），"
                          "且部署/推送类能力会静默退化（口径 §18）。应由 AdminWT 实例服务。",
            }, ensure_ascii=False), encoding="utf-8")
            record["alert_written"] = True
        except Exception as e:  # noqa: BLE001
            record["error"] = record["error"] or "%s（详见服务日志）" % type(e).__name__
            logger.warning("[build_info] 写身份告警标记失败: %s", e)
        logger.warning("[build_info] 启动身份自检：服务账号 %s ⇒ 已落告警标记 %s",
                       record["user"], alert)
    else:
        try:
            if alert.exists():
                alert.unlink()
                record["alert_cleared"] = True
                logger.info("[build_info] 启动身份自检：交互用户 %s ⇒ 清除历史告警标记",
                            record["user"])
        except OSError as e:
            record["error"] = record["error"] or "%s（详见服务日志）" % type(e).__name__
            logger.warning("[build_info] 清除身份告警标记失败: %s", e)

    # 台账**最后**写：它要如实记下"这次启动有没有落告警 / 有没有清标记"。
    # 【2026-12-14 实伤】原来先写台账再动标记 ⇒ 台账里 alert_written/alert_cleared 恒为 false
    #   （SYSTEM 实测那行写 false，而 probe 返回 true），复盘时会被读成"没报警"。
    try:
        ledger = root.joinpath(*BOOT_IDENTITY_REL)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001 守卫自身不得阻断启动
        record["error"] = record["error"] or "%s（详见服务日志）" % type(e).__name__
        logger.warning("[build_info] 写启动身份台账失败: %s", e)
    return record


def identity_alarm_decision(record: Dict[str, Any]) -> Dict[str, Any]:
    """把启动身份结论翻成**消息中心动作**（纯函数，用例直接打）。

    【为什么单独抽出来】raise/resolve 要碰 alarms 的 JSON 状态文件（有锁、可能失败），
    而"该报还是该销"是纯逻辑。抽出来后：启动路径只负责 try/except 执行，判据可被用例锁住。
    语义与落盘标记一致 —— 服务账号 ⇒ raise；交互用户 ⇒ resolve（**自愈**，否则一次 SYSTEM
    事故会让消息中心永久挂一条红）。
    """
    who = "pid=%s user=%s" % (record.get("pid") or "-", record.get("user") or "?")
    if record.get("service_account"):
        return {
            "action": "raise",
            "key": IDENTITY_ALARM_KEY,
            "severity": "critical",
            "title": "后端以服务账号启动（应为 AdminWT）",
            "detail": who + "：没有用户凭据（gh keyring / SSH key / 用户级配置），"
                      "部署/推送类能力会静默退化（口径 §18）。",
        }
    return {
        "action": "resolve",
        "key": IDENTITY_ALARM_KEY,
        "detail": "AdminWT 实例已接替：" + who,
    }
