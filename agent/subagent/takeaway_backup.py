"""带走包定时备份（2026-12-06，Owner 拍板）

【为什么是"计划备份层"而不是新模块/插件】
  快照怎么做已经有了：脚本 scripts/build_takeaway_pack.py 产出可安装的 full 包；
  缺的是运行层五件事：定时、产物回读校验、保留清理、失败告警、恢复演练。
  第五件「每月恢复演练」2026-12-07 补上（CLI --drill 之外再由调度器每月跑一次），仍是同一个构建器：
  一个构建器、两个调用方（UI 手动 / 调度器定时）。

【配置（全部可改；已登记 agent/settings/registry.py）】
  CP_TAKEAWAY_BACKUP_ENABLED      默认 false（手动成功一次后再开）
  CP_TAKEAWAY_BACKUP_AT           默认 03:00（RPO 24h）
  CP_TAKEAWAY_BACKUP_DIR          默认 D:/yunshu-backups（同机，不是异机备份）
  CP_TAKEAWAY_BACKUP_KEEP_DAILY   默认 7
  CP_TAKEAWAY_BACKUP_KEEP_WEEKLY  默认 4
  CP_TAKEAWAY_BACKUP_INCLUDE_ENV  默认 true（恢复即可用；包=密钥）
CP_TAKEAWAY_BACKUP_EXTRA_ITEMS  默认 health,replays,collab（2026-12-16 起含协作台账；lifetrace 不进日备）
  CP_TAKEAWAY_BACKUP_ENCRYPT      默认 false；true 时 fail-closed（还不支持加密）

【每月恢复演练（2026-12-07）】与日备同一套 config() 与调度器：
  CP_TAKEAWAY_BACKUP_DRILL_ENABLED 默认 true（演练只读现网、不启第二个服务）
  CP_TAKEAWAY_BACKUP_DRILL_DAY     默认 1（1..28；避开"二月没有 30 号"）
  CP_TAKEAWAY_BACKUP_DRILL_AT      默认 04:00（每天触发、只有配置日真跑 ⇒ 每月一次）

【判定口径（fail-closed，不猜成功）】
  · 构建进程退出码非 0 ⇒ failed（离线包缺依赖映射为 E_BACKUP_OFFLINE_STALE）；
  · tar 不存在 ⇒ failed；
  · 回读 tar 逐文件 sha256：mismatch/missing > 0 ⇒ failed（不许把"打出来了"当"备份好了"）；
  · 保留策略永不删最近一次成功；先校验后删除；
  · 失败写 last.json + index.json，并由调度器记 task.failed（消息中心可见）。

【单飞】
  · 与 UI 手动构建互斥：手动构建在跑 ⇒ 本轮 skipped（不抢盘、不排队）；
  · 本模块用 backup.lock 记录 pid，重复触发 ⇒ E_BACKUP_RUNNING。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from agent.subagent import takeaway_build as _build
from agent.subagent import takeaway_catalog as _cat
from agent.utils import proc as _proc

__all__ = [
    "TASK_NAME",
    "BackupError",
    "config",
    "backup_root",
    "profile_dir",
    "plan",
    "run",
    "start_async",
    "verify",
    "prune",
    "status",
    "drill",
    "register_scheduler",
    "register_drill_scheduler",
    "DRILL_TASK_NAME",
    "E_BACKUP_RUNNING",
    "E_BACKUP_NO_SPACE",
    "E_BACKUP_BUILD_FAILED",
    "E_BACKUP_TIMEOUT",
    "E_BACKUP_VERIFY_FAILED",
    "E_BACKUP_OFFLINE_STALE",
    "E_BACKUP_ENCRYPT_UNSUPPORTED",
    "E_BACKUP_BAD_CONFIG",
]

TASK_NAME = "带走包每日备份"
DRILL_TASK_NAME = "带走备份·每月恢复演练"
OWNER = "agent/subagent/takeaway_backup.py"
PROFILE = "full"
GB = 1024 ** 3

ENV_ENABLED = "CP_TAKEAWAY_BACKUP_ENABLED"
ENV_AT = "CP_TAKEAWAY_BACKUP_AT"
ENV_DIR = "CP_TAKEAWAY_BACKUP_DIR"
ENV_KEEP_DAILY = "CP_TAKEAWAY_BACKUP_KEEP_DAILY"
ENV_KEEP_WEEKLY = "CP_TAKEAWAY_BACKUP_KEEP_WEEKLY"
ENV_INCLUDE_ENV = "CP_TAKEAWAY_BACKUP_INCLUDE_ENV"
ENV_EXTRA_ITEMS = "CP_TAKEAWAY_BACKUP_EXTRA_ITEMS"
ENV_ENCRYPT = "CP_TAKEAWAY_BACKUP_ENCRYPT"
#: 每月自动恢复演练（2026-12-07）：与日备同一套 config()，三个键都可在开关中心改
ENV_DRILL_ENABLED = "CP_TAKEAWAY_BACKUP_DRILL_ENABLED"
ENV_DRILL_DAY = "CP_TAKEAWAY_BACKUP_DRILL_DAY"
ENV_DRILL_AT = "CP_TAKEAWAY_BACKUP_DRILL_AT"

DEFAULT_ENABLED = False
DEFAULT_AT = "03:00"
DEFAULT_DIR = "D:/yunshu-backups"
DEFAULT_KEEP_DAILY = 7
DEFAULT_KEEP_WEEKLY = 4
DEFAULT_INCLUDE_ENV = True
# 2026-12-16 Owner 拍板：协作台账（data/collab）只进每日备份，不随普通带走包默认带走
DEFAULT_EXTRA_ITEMS = "health,replays,collab"
DEFAULT_ENCRYPT = False
DEFAULT_DRILL_ENABLED = True
DEFAULT_DRILL_DAY = 1
DEFAULT_DRILL_AT = "04:00"

E_BACKUP_RUNNING = "E_BACKUP_RUNNING"
E_BACKUP_NO_SPACE = "E_BACKUP_NO_SPACE"
E_BACKUP_BUILD_FAILED = "E_BACKUP_BUILD_FAILED"
E_BACKUP_TIMEOUT = "E_BACKUP_TIMEOUT"
E_BACKUP_VERIFY_FAILED = "E_BACKUP_VERIFY_FAILED"
E_BACKUP_OFFLINE_STALE = "E_BACKUP_OFFLINE_STALE"
E_BACKUP_ENCRYPT_UNSUPPORTED = "E_BACKUP_ENCRYPT_UNSUPPORTED"
E_BACKUP_BAD_CONFIG = "E_BACKUP_BAD_CONFIG"

_TRUTHY = frozenset({"1", "true", "yes", "on", "enable", "enabled"})
_FALSY = frozenset({"0", "false", "no", "off", "disable", "disabled"})
_AT_RE = re.compile(r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$")
_NAME_RE = re.compile(r"^full-([0-9]{8})-([0-9]{6})$")
_MAX_HISTORY = 60
_STALE_HOURS = 36

_REPO_ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger("agent.subagent.takeaway_backup")


class BackupError(RuntimeError):
    """备份失败（带稳定错误码；文案给调度日志/CLI，路由不直接回 str(e)）"""

    def __init__(self, message: str, *, code: str = E_BACKUP_BUILD_FAILED) -> None:
        super().__init__(message)
        self.code = str(code or E_BACKUP_BUILD_FAILED)


# ════════════════════════════════════════════════════════════
#  配置
# ════════════════════════════════════════════════════════════


def _bool(raw: Any, default: bool) -> bool:
    text = str(raw or "").strip().lower()
    if not text:
        return default
    if text in _TRUTHY:
        return True
    if text in _FALSY:
        return False
    return default


def _int(raw: Any, default: int) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def parse_at(text: str) -> Optional[tuple]:
    """HH:MM → (hour, minute)；非法返回 None（配置错误要显式失败，不静默改时刻）"""
    m = _AT_RE.match(str(text or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def config(environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """读一次配置（不抛：valid=False + error 给调用方决定怎么失败）"""
    if environ is None:
        enabled_raw = os.environ.get(ENV_ENABLED)
        at_raw = os.environ.get(ENV_AT)
        dir_raw = os.environ.get(ENV_DIR)
        keep_daily_raw = os.environ.get(ENV_KEEP_DAILY)
        keep_weekly_raw = os.environ.get(ENV_KEEP_WEEKLY)
        include_env_raw = os.environ.get(ENV_INCLUDE_ENV)
        extra_raw = os.environ.get(ENV_EXTRA_ITEMS)
        encrypt_raw = os.environ.get(ENV_ENCRYPT)
        drill_enabled_raw = os.environ.get(ENV_DRILL_ENABLED)
        drill_day_raw = os.environ.get(ENV_DRILL_DAY)
        drill_at_raw = os.environ.get(ENV_DRILL_AT)
    else:
        enabled_raw = environ.get(ENV_ENABLED)
        at_raw = environ.get(ENV_AT)
        dir_raw = environ.get(ENV_DIR)
        keep_daily_raw = environ.get(ENV_KEEP_DAILY)
        keep_weekly_raw = environ.get(ENV_KEEP_WEEKLY)
        include_env_raw = environ.get(ENV_INCLUDE_ENV)
        extra_raw = environ.get(ENV_EXTRA_ITEMS)
        encrypt_raw = environ.get(ENV_ENCRYPT)
        drill_enabled_raw = environ.get(ENV_DRILL_ENABLED)
        drill_day_raw = environ.get(ENV_DRILL_DAY)
        drill_at_raw = environ.get(ENV_DRILL_AT)

    at_text = str(at_raw or "").strip() or DEFAULT_AT
    parsed = parse_at(at_text)
    keep_daily = _int(keep_daily_raw, DEFAULT_KEEP_DAILY)
    keep_weekly = _int(keep_weekly_raw, DEFAULT_KEEP_WEEKLY)
    drill_at_text = str(drill_at_raw or "").strip() or DEFAULT_DRILL_AT
    drill_parsed = parse_at(drill_at_text)
    drill_day = _int(drill_day_raw, DEFAULT_DRILL_DAY)
    extra_text = str(extra_raw or "").strip()
    extra_items = ([x.strip() for x in re.split(r"[,;]", extra_text) if x.strip()]
                   if extra_text
                   else [x.strip() for x in DEFAULT_EXTRA_ITEMS.split(",") if x.strip()])
    errors: List[str] = []
    if not parsed:
        errors.append("CP_TAKEAWAY_BACKUP_AT 必须是 HH:MM（当前 %r）" % at_text)
    if not (1 <= keep_daily <= 90):
        errors.append("CP_TAKEAWAY_BACKUP_KEEP_DAILY 必须在 1..90（当前 %r）" % keep_daily)
    if not (0 <= keep_weekly <= 52):
        errors.append("CP_TAKEAWAY_BACKUP_KEEP_WEEKLY 必须在 0..52（当前 %r）" % keep_weekly)
    if not drill_parsed:
        errors.append("CP_TAKEAWAY_BACKUP_DRILL_AT 必须是 HH:MM（当前 %r）" % drill_at_text)
    if not (1 <= drill_day <= 28):
        # 只允许 1..28：每个自然月都有这一天，不会出现"二月没有 30 号"的静默漏跑
        errors.append("CP_TAKEAWAY_BACKUP_DRILL_DAY 必须在 1..28（当前 %r）" % drill_day)
    unknown = [iid for iid in extra_items if iid not in _cat.ITEM_BY_ID]
    if unknown:
        errors.append("CP_TAKEAWAY_BACKUP_EXTRA_ITEMS 含未知条目：%s" % ",".join(unknown))
    return {
        "enabled": _bool(enabled_raw, DEFAULT_ENABLED),
        "at": at_text,
        "hour": parsed[0] if parsed else None,
        "minute": parsed[1] if parsed else None,
        "dir": str(dir_raw or "").strip() or DEFAULT_DIR,
        "keep_daily": keep_daily,
        "keep_weekly": keep_weekly,
        "include_env": _bool(include_env_raw, DEFAULT_INCLUDE_ENV),
        "extra_items": extra_items,
        "encrypt": _bool(encrypt_raw, DEFAULT_ENCRYPT),
        "drill_enabled": _bool(drill_enabled_raw, DEFAULT_DRILL_ENABLED),
        "drill_day": drill_day,
        "drill_at": drill_at_text,
        "drill_hour": drill_parsed[0] if drill_parsed else None,
        "drill_minute": drill_parsed[1] if drill_parsed else None,
        "valid": not errors,
        "error": "；".join(errors),
    }


def backup_root(environ: Optional[Mapping[str, str]] = None) -> Path:
    """备份根目录（相对路径按仓库根解析；不存在不创建——plan 必须只读）"""
    raw = config(environ)["dir"]
    path = Path(raw)
    if not path.is_absolute():
        path = _REPO_ROOT / path
    return path


def profile_dir(environ: Optional[Mapping[str, str]] = None) -> Path:
    return backup_root(environ) / PROFILE


def index_path(environ: Optional[Mapping[str, str]] = None) -> Path:
    return backup_root(environ) / "index.json"


def last_path(environ: Optional[Mapping[str, str]] = None) -> Path:
    return backup_root(environ) / "last.json"


def lock_path(environ: Optional[Mapping[str, str]] = None) -> Path:
    return backup_root(environ) / "backup.lock"


def drill_path(environ: Optional[Mapping[str, str]] = None) -> Path:
    return backup_root(environ) / "drill.json"


# ════════════════════════════════════════════════════════════
#  小工具
# ════════════════════════════════════════════════════════════


def _now(now: Optional[datetime] = None) -> datetime:
    return now or datetime.now().astimezone()


def _iso(dt: datetime) -> str:
    return dt.astimezone().isoformat(timespec="seconds")


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dict(doc) if isinstance(doc, dict) else {}


def _write_json(path: Path, doc: Mapping[str, Any]) -> None:
    """原子写（tmp + replace）：读面永远看不到半个 JSON"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(dict(doc), fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _read_jsonl_tail(path: Path, limit: int = 4000) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    return data[-int(limit):].decode("utf-8", errors="replace")


def _pid_alive(pid: Any) -> bool:
    return _build.pid_alive(pid)


def _lock_pid(environ: Optional[Mapping[str, str]] = None) -> int:
    doc = _read_json(lock_path(environ))
    try:
        pid = int(doc.get("pid") or 0)
    except (TypeError, ValueError):
        return 0
    return pid if _pid_alive(pid) else 0


def next_run(cfg: Mapping[str, Any], now: Optional[datetime] = None) -> Optional[datetime]:
    """下一次触发时刻（本地时区；配置非法返回 None）"""
    hour = cfg.get("hour")
    minute = cfg.get("minute")
    if hour is None or minute is None:
        return None
    current = _now(now)
    target = current.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    if target <= current:
        target = target + timedelta(days=1)
    return target


def backup_items(cfg: Mapping[str, Any]) -> List[str]:
    """定时备份的条目 = full 默认集 + 额外条目（不改目录默认集）"""
    chosen = _cat.default_selection(PROFILE)
    for iid in cfg.get("extra_items") or []:
        if iid in _cat.ITEM_BY_ID:
            chosen[iid] = True
    if not cfg.get("include_env", True):
        chosen["env"] = False
    return [iid for iid in _cat.ITEM_IDS if chosen.get(iid)]


# ════════════════════════════════════════════════════════════
#  计划（只读）
# ════════════════════════════════════════════════════════════


def plan(environ: Optional[Mapping[str, str]] = None,
         now: Optional[datetime] = None) -> Dict[str, Any]:
    """只读预检：将带哪些条目、多少文件/字节、需要多少空闲空间、将删哪些旧包"""
    cfg = config(environ)
    if not cfg["valid"]:
        raise BackupError(cfg["error"], code=E_BACKUP_BAD_CONFIG)
    items = backup_items(cfg)
    root = _cat.repo_root()
    tracked = _cat.tracked_files(root)
    files = 0
    total = 0
    per_item: Dict[str, Dict[str, int]] = {}
    for iid in items:
        item = _cat.ITEM_BY_ID[iid]
        rels = _cat.item_files(root, item, tracked)
        size = int(_cat._size(root, rels))
        per_item[iid] = {"files": len(rels), "bytes": size}
        files += len(rels)
        total += size
    target = profile_dir(environ)
    # 目标目录可能还没建（首跑）：沿父目录找到已存在的卷再问空间
    probe = target
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    need = max(5 * GB, int(total * 2.5))
    to_delete = _prune_candidates(cfg, environ)
    return {
        "profile": PROFILE,
        "items": items,
        "item_count": len(items),
        "files": files,
        "bytes": total,
        "free_bytes": int(free),
        "required_bytes": need,
        "space_ok": free >= need,
        "target": str(target),
        "keep_daily": cfg["keep_daily"],
        "keep_weekly": cfg["keep_weekly"],
        "prune_candidates": [p.name for p in to_delete],
        "next_at": _iso(next_run(cfg, now)) if next_run(cfg, now) else "",
        "per_item": per_item,
        "read_only": True,
    }


# ════════════════════════════════════════════════════════════
#  校验
# ════════════════════════════════════════════════════════════


def _sha256_stream(fh) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def verify(artifact: str) -> Dict[str, Any]:
    """回读 tar 逐文件比对 manifest 的 sha256（fail-closed）

    返回 {ok, checked, mismatch, missing, unlisted, truncated, error}。
    mismatch/missing 非空 ⇒ ok=False（"打出来了"不等于"备份好了"）。
    """
    tar_path = Path(artifact)
    if not tar_path.is_file():
        return {"ok": False, "checked": 0, "mismatch": [], "missing": [],
                "unlisted": 0, "truncated": False, "error": "产物不存在"}
    stem = tar_path.name[:-len(".tar.gz")] if tar_path.name.endswith(".tar.gz") else tar_path.stem
    staging_manifest = tar_path.with_name(stem) / "pack_manifest.json"
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            members = tf.getmembers()
            prefix = ""
            for member in members:
                if member.name.endswith("/pack_manifest.json"):
                    prefix = member.name[:-len("pack_manifest.json")]
                    break
            manifest: Dict[str, Any] = {}
            if staging_manifest.is_file():
                manifest = _read_json(staging_manifest)
            elif prefix:
                handle = tf.extractfile(prefix + "pack_manifest.json")
                if handle is not None:
                    manifest = json.loads(handle.read().decode("utf-8"))
            checks = manifest.get("checksums") if isinstance(manifest, dict) else None
            if not isinstance(checks, dict) or not checks:
                return {"ok": False, "checked": 0, "mismatch": [], "missing": [],
                        "unlisted": 0, "truncated": bool(manifest.get("checksums_truncated")),
                        "error": "清单没有逐文件校验和（无法判定）"}
            mismatch: List[str] = []
            seen = set()
            checked = 0
            unlisted = 0
            for member in members:
                if not member.isfile():
                    continue
                name = member.name
                if not prefix or not name.startswith(prefix):
                    continue
                rel = name[len(prefix):]
                if rel == "pack_manifest.json":
                    continue
                if rel not in checks:
                    unlisted += 1
                    continue
                handle = tf.extractfile(member)
                if handle is None:
                    continue
                actual = _sha256_stream(handle)
                seen.add(rel)
                checked += 1
                if actual != str(checks.get(rel)):
                    mismatch.append(rel)
            missing = sorted(str(rel) for rel in checks if rel not in seen)
            truncated = bool(manifest.get("checksums_truncated"))
            return {
                "ok": not mismatch and not missing,
                "checked": checked,
                "mismatch": mismatch[:20],
                "mismatch_count": len(mismatch),
                "missing": missing[:20],
                "missing_count": len(missing),
                "unlisted": unlisted,
                "truncated": truncated,
                "error": "",
            }
    except (OSError, tarfile.TarError, ValueError) as exc:
        return {"ok": False, "checked": 0, "mismatch": [], "missing": [],
                "unlisted": 0, "truncated": False,
                "error": "产物不可读：%s" % type(exc).__name__}


# ════════════════════════════════════════════════════════════
#  保留
# ════════════════════════════════════════════════════════════


def _artifact_time(path: Path) -> Optional[datetime]:
    stem = path.name[:-len(".tar.gz")] if path.name.endswith(".tar.gz") else path.name
    m = _NAME_RE.match(stem)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _artifacts(environ: Optional[Mapping[str, str]] = None) -> List[Path]:
    base = profile_dir(environ)
    if not base.is_dir():
        return []
    out = []
    for path in base.glob("full-*.tar.gz"):
        if _artifact_time(path) is not None:
            out.append(path)
    out.sort(key=lambda p: _artifact_time(p) or datetime.min, reverse=True)
    return out


def _keep_set(artifacts: Sequence[Path], keep_daily: int, keep_weekly: int) -> set:
    """日备（每个自然日留最新）+ 周备（每个 ISO 周留最新）+ 永远留最新一份"""
    if not artifacts:
        return set()
    keep = {artifacts[0]}
    days = set()
    for path in artifacts:
        stamp = _artifact_time(path)
        if stamp is None:
            continue
        day = stamp.date()
        if day not in days and len(days) < max(1, int(keep_daily)):
            days.add(day)
            keep.add(path)
    weeks = set()
    for path in artifacts:
        stamp = _artifact_time(path)
        if stamp is None:
            continue
        week = stamp.isocalendar()[:2]
        if week not in weeks and len(weeks) < max(0, int(keep_weekly)):
            weeks.add(week)
            keep.add(path)
    return keep


def _prune_candidates(cfg: Mapping[str, Any],
                      environ: Optional[Mapping[str, str]] = None) -> List[Path]:
    artifacts = _artifacts(environ)
    keep = _keep_set(artifacts, cfg["keep_daily"], cfg["keep_weekly"])
    return [p for p in artifacts if p not in keep]


def prune(environ: Optional[Mapping[str, str]] = None,
          keep_daily: Optional[int] = None,
          keep_weekly: Optional[int] = None) -> Dict[str, Any]:
    """按保留策略删旧包（先算保留集；永不删最新；同时清 staging 目录）"""
    cfg = config(environ)
    daily = int(keep_daily if keep_daily is not None else cfg["keep_daily"])
    weekly = int(keep_weekly if keep_weekly is not None else cfg["keep_weekly"])
    artifacts = _artifacts(environ)
    keep = _keep_set(artifacts, daily, weekly)
    deleted: List[str] = []
    freed = 0
    for path in artifacts:
        if path in keep:
            continue
        try:
            freed += path.stat().st_size
        except OSError:
            pass
        try:
            path.unlink()
            deleted.append(path.name)
        except OSError:
            continue
        staging = path.with_name(path.name[:-len(".tar.gz")])
        _rmtree(staging)
    # staging 目录不属于任何保留包时也清掉（构建成功后 tar 已自证，不再需要目录）
    base = profile_dir(environ)
    if base.is_dir():
        for child in base.iterdir():
            if not child.is_dir():
                continue
            stem = child.name
            if not _NAME_RE.match(stem):
                continue
            if (base / (stem + ".tar.gz")) not in keep:
                _rmtree(child)
    return {"deleted": deleted, "kept": [p.name for p in artifacts if p in keep],
            "bytes_freed": int(freed)}


def _rmtree(path: Path) -> None:
    if not path.exists():
        return

    def _onexc(func, target, _exc):
        try:
            os.chmod(target, 0o644)
        except OSError:
            pass
        func(target)
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_onexc)
        else:
            shutil.rmtree(path, onerror=_onexc)
    except OSError:
        pass


# ════════════════════════════════════════════════════════════
#  状态
# ════════════════════════════════════════════════════════════


def _history(environ: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    doc = _read_json(index_path(environ))
    entries = doc.get("entries")
    return list(entries) if isinstance(entries, list) else []


def _record(entry: Mapping[str, Any], environ: Optional[Mapping[str, str]] = None) -> None:
    entries = [dict(entry)] + _history(environ)
    _write_json(index_path(environ), {"format": "yunshu.takeaway.backup.index.v1",
                                      "entries": entries[:_MAX_HISTORY]})
    _write_json(last_path(environ), dict(entry))


def status(environ: Optional[Mapping[str, str]] = None,
           now: Optional[datetime] = None) -> Dict[str, Any]:
    """读面：配置 + 最近一次 + 历史（给 /api/takeaway/<profile>/status 用）"""
    cfg = config(environ)
    last = _read_json(last_path(environ))
    entries = _history(environ)
    last_success = next((e for e in entries
                         if e.get("status") == "success" and e.get("at")), None)
    hours = None
    if last_success:
        try:
            stamp = datetime.fromisoformat(str(last_success.get("at")))
            hours = round((_now(now) - stamp).total_seconds() / 3600, 1)
        except (TypeError, ValueError):
            hours = None
    return {
        "enabled": bool(cfg["enabled"]),
        "valid": bool(cfg["valid"]),
        "config_error": cfg["error"],
        "at": cfg["at"],
        "dir": cfg["dir"],
        "keep_daily": cfg["keep_daily"],
        "keep_weekly": cfg["keep_weekly"],
        "include_env": bool(cfg["include_env"]),
        "encrypt": bool(cfg["encrypt"]),
        "extra_items": list(cfg["extra_items"]),
        "next_at": _iso(next_run(cfg, now)) if next_run(cfg, now) else "",
        "running": bool(_lock_pid(environ)),
        "last": last or None,
        "last_drill": _read_json(drill_path(environ)) or None,
        "history": entries[:10],
        "last_success_hours": hours,
        "stale": bool(not last_success or (hours is not None and hours > _STALE_HOURS)),
    }


# ════════════════════════════════════════════════════════════
#  执行
# ════════════════════════════════════════════════════════════


def _spawn(argv: Sequence[str], log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    hidden_kwargs = dict(_proc.hidden_kwargs())
    handle = open(log_path, "ab")
    try:
        return subprocess.Popen(list(argv), cwd=str(_REPO_ROOT),
                                stdin=subprocess.DEVNULL,
                                stdout=handle, stderr=subprocess.STDOUT,
                                **hidden_kwargs)
    finally:
        handle.close()


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                           capture_output=True, text=True, timeout=15,
                           **_proc.hidden_kwargs())
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(os.getpgid(int(pid)), 15)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _fail(code: str, message: str, started: datetime,
          environ: Optional[Mapping[str, str]] = None,
          extra: Optional[Mapping[str, Any]] = None) -> None:
    entry = {
        "at": _iso(_now()),
        "status": "failed",
        "profile": PROFILE,
        "error_code": code,
        "error": str(message)[:300],
        "duration_s": round((_now() - started).total_seconds(), 1),
        "artifact": "",
        "name": "",
        "bytes": 0,
        "files": 0,
        "verify": {},
        "pruned": [],
    }
    if extra:
        entry.update(dict(extra))
    _record(entry, environ)
    raise BackupError(message, code=code)


def run(*, environ: Optional[Mapping[str, str]] = None,
        now: Optional[datetime] = None,
        timeout: int = 1800,
        poll: float = 2.0,
        sleep=time.sleep) -> Dict[str, Any]:
    """跑一次备份（同步；失败抛 BackupError，并在 last/index 留痕）"""
    cfg = config(environ)
    if not cfg["valid"]:
        raise BackupError(cfg["error"], code=E_BACKUP_BAD_CONFIG)
    if cfg["encrypt"]:
        raise BackupError("加密尚未实现（CP_TAKEAWAY_BACKUP_ENCRYPT=true 时 fail-closed，"
                          "不假装已加密）", code=E_BACKUP_ENCRYPT_UNSUPPORTED)
    started = _now(now)
    # 与 UI 手动构建互斥：手动构建在跑 ⇒ 本轮让路（不抢盘、不排队）
    manual = _build.read_status(PROFILE, environ=environ)
    if manual.get("status") == "running":
        entry = {
            "at": _iso(started), "status": "skipped", "profile": PROFILE,
            "error_code": "", "error": "UI 手动构建在跑，本轮让路",
            "duration_s": 0, "artifact": "", "name": "", "bytes": 0,
            "files": 0, "verify": {}, "pruned": [],
        }
        _record(entry, environ)
        return entry
    if _lock_pid(environ):
        _fail(E_BACKUP_RUNNING, "已有备份在跑（backup.lock 指向存活进程）", started, environ)
    plan_doc = plan(environ, now=started)
    if not plan_doc["space_ok"]:
        _fail(E_BACKUP_NO_SPACE,
              "磁盘空间不足：需要 %d GB，可用 %d GB（目标 %s）"
              % (plan_doc["required_bytes"] // GB, plan_doc["free_bytes"] // GB,
                 plan_doc["target"]), started, environ)
    target = profile_dir(environ)
    target.mkdir(parents=True, exist_ok=True)
    _write_json(lock_path(environ), {"pid": os.getpid(), "at": _iso(started)})
    name = "full-" + started.strftime("%Y%m%d-%H%M%S")
    artifact = target / (name + ".tar.gz")
    log_path = target / "backup.log"
    argv = [sys.executable, str(_REPO_ROOT / "scripts" / "build_takeaway_pack.py"),
            "--profile", PROFILE, "--dest", str(target), "--name", name,
            "--items", ",".join(plan_doc["items"])]
    proc = None
    try:
        try:
            proc = _spawn(argv, log_path)
        except OSError as exc:
            _fail(E_BACKUP_BUILD_FAILED, "无法启动构建进程：%s" % type(exc).__name__,
                  started, environ)
        deadline = time.monotonic() + max(30, int(timeout))
        while proc.poll() is None:
            if time.monotonic() > deadline:
                _kill(proc.pid)
                _fail(E_BACKUP_TIMEOUT, "构建超时（%ds），已终止" % int(timeout),
                      started, environ)
            sleep(max(0.2, float(poll)))
        code = int(proc.returncode or 0)
        if code != 0:
            tail = _read_jsonl_tail(log_path, 1200)
            if "离线包" in tail and ("缺" in tail or "没有可用" in tail):
                _fail(E_BACKUP_OFFLINE_STALE,
                      "离线包与当前 requirements 不一致或没有可用包：先重建离线包", started, environ)
            _fail(E_BACKUP_BUILD_FAILED, "构建失败（exit=%d）：%s" % (code, tail.strip()[-200:]),
                  started, environ)
        if not artifact.is_file():
            _fail(E_BACKUP_BUILD_FAILED, "构建返回成功但找不到 tar.gz", started, environ)
        check = verify(str(artifact))
        if not check.get("ok"):
            _fail(E_BACKUP_VERIFY_FAILED,
                  "产物校验不通过：mismatch=%s missing=%s"
                  % (check.get("mismatch_count", 0), check.get("missing_count", 0)),
                  started, environ, {"verify": check, "name": name,
                                     "artifact": str(artifact)})
        # 校验通过后 staging（约 730 MB）没有保留价值：tar 已自证，删掉省盘
        _rmtree(artifact.with_name(name))
        pruned = prune(environ, cfg["keep_daily"], cfg["keep_weekly"])
        entry = {
            "at": _iso(_now()),
            "status": "success",
            "profile": PROFILE,
            "error_code": "",
            "error": "",
            "duration_s": round((_now() - started).total_seconds(), 1),
            "artifact": str(artifact),
            "name": name,
            "bytes": int(artifact.stat().st_size),
            "files": int(check.get("checked") or 0),
            "verify": check,
            "pruned": pruned.get("deleted") or [],
        }
        _record(entry, environ)
        return entry
    finally:
        try:
            lock_path(environ).unlink()
        except OSError:
            pass


# ════════════════════════════════════════════════════════════
#  异步触发（UI「手动备份」）
# ════════════════════════════════════════════════════════════

_ASYNC_LOCK = threading.Lock()
_STARTING = False


def start_async(*, environ: Optional[Mapping[str, str]] = None,
                now: Optional[datetime] = None,
                timeout: int = 1800,
                poll: float = 2.0) -> Dict[str, Any]:
    """后台跑一次备份：**立即返回**，不在 HTTP 请求线程里打包（约 108s / 540 MB）。

    单飞判定用两把闸（缺一就会双跑）：
      · status()["running"]：backup.lock 指向存活 pid（已经在跑）；
      · 进程内 _STARTING：线程刚起、run() 还没写 lock 的窗口期。
    两次点击命中其一 ⇒ BackupError(E_BACKUP_RUNNING)（路由 409）。

    配置非法 / 加密未实现属于"必定失败"，在起线程前就拒绝（稳定错误码，fail-closed）；
    run() 之后的失败只进日志 —— 调用方已拿到 202，失败原因仍由 run 内部写 last/index。
    """
    global _STARTING
    cfg = config(environ)
    if not cfg["valid"]:
        raise BackupError(cfg["error"], code=E_BACKUP_BAD_CONFIG)
    if cfg["encrypt"]:
        raise BackupError("加密尚未实现（CP_TAKEAWAY_BACKUP_ENCRYPT=true 时 fail-closed，"
                          "不假装已加密）", code=E_BACKUP_ENCRYPT_UNSUPPORTED)
    with _ASYNC_LOCK:
        if _STARTING or status(environ)["running"]:
            raise BackupError("已有备份在跑（等它结束，状态条会显示进度）", code=E_BACKUP_RUNNING)
        _STARTING = True
    started_at = _iso(_now(now))

    def _worker() -> None:
        global _STARTING
        try:
            run(environ=environ, now=now, timeout=timeout, poll=poll)
        except BackupError as exc:
            # 失败已由 run() 写进 last.json / index.json（error_code），这里只留日志
            logger.warning("[TakeawayBackup] 后台备份失败：%s（code=%s）",
                           str(exc)[:300], exc.code)
        except Exception:  # noqa: BLE001 后台线程不能把异常抛给调用方
            logger.exception("[TakeawayBackup] 后台备份异常")
        finally:
            with _ASYNC_LOCK:
                _STARTING = False

    thread = threading.Thread(target=_worker, name="takeaway-backup", daemon=True)
    try:
        thread.start()
    except Exception:
        with _ASYNC_LOCK:
            _STARTING = False
        raise
    return {"status": "running", "profile": PROFILE, "started_at": started_at}


# ════════════════════════════════════════════════════════════
#  恢复演练（--drill）
# ════════════════════════════════════════════════════════════

DRILL_PREFIX = "yunshu-drill-"
SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3")
#: 入口候选：安装布局把 app/ 的内容铺到目标根，包里则是 app/app_server.py
ENTRY_FILES = ("app_server.py", "app/app_server.py")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sqlite_quick_check(path: Path, label: str = "") -> Dict[str, Any]:
    """只读打开 + PRAGMA quick_check（坏库/半包在这里暴露，不碰现网库）"""
    from urllib.parse import quote
    uri = "file:" + quote(str(path).replace("\\", "/"), safe="/:") + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=15)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
        detail = str((row or [""])[0] or "")
        return {"path": label or path.name, "ok": detail.lower() == "ok", "detail": detail[:200]}
    except Exception as exc:  # noqa: BLE001 坏库就是演练失败，不抛
        return {"path": label or path.name, "ok": False,
                "detail": "%s: %s" % (type(exc).__name__, str(exc)[:160])}


def _record_drill(doc: Dict[str, Any], environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    doc["duration_s"] = round(float(doc.get("duration_s") or 0), 1)
    try:
        _write_json(drill_path(environ), doc)
    except OSError:
        pass
    return doc


def drill(artifact: str, *, environ: Optional[Mapping[str, str]] = None,
          keep: bool = False, workdir: Optional[str] = None,
          max_files: int = 500000) -> Dict[str, Any]:
    """恢复演练：解包到临时目录 → 逐文件 sha256 → 每个 SQLite quick_check → 入口/清单检查。

    **不启第二个服务、不动现网**（只读打开解出来的库）。判据 fail-closed：
      · tar 解不开 / 含路径穿越成员 / 成员数超限 ⇒ ok=False（不假装演练过）；
      · 清单里的文件缺失或 sha256 不一致 ⇒ ok=False；
      · 任一 SQLite PRAGMA quick_check != ok ⇒ ok=False；
      · 缺 app_server.py / 启动脚本 / pack_manifest.json ⇒ ok=False。
    结果写 <备份根>/drill.json（status().last_drill 可读）；临时目录默认删除（keep=True 保留）。
    """
    started = _now()
    art = Path(str(artifact or ""))
    out: Dict[str, Any] = {"at": _iso(started), "artifact": str(art), "ok": False,
                           "files": 0, "checked": 0, "mismatch": 0, "missing": 0,
                           "sqlite": [], "entries": [], "errors": [],
                           "duration_s": 0.0, "kept": ""}

    def _fail(message: str) -> Dict[str, Any]:
        out["errors"].append(message)
        out["duration_s"] = (_now() - started).total_seconds()
        return _record_drill(out, environ)

    if not art.is_file():
        return _fail("产物不存在：%s" % art)
    try:
        need = int(art.stat().st_size * 1.2) + (1 << 30)
        usage = shutil.disk_usage(str(Path(workdir or tempfile.gettempdir())))
        if usage.free < need:
            return _fail("临时目录空间不足：需要约 %d MB，可用 %d MB"
                         % (need // (1024 * 1024), usage.free // (1024 * 1024)))
    except OSError:
        pass

    tmp = Path(tempfile.mkdtemp(prefix=DRILL_PREFIX, dir=workdir))
    try:
        try:
            with tarfile.open(art, "r:gz") as tf:
                members = tf.getmembers()
                if len(members) > int(max_files):
                    return _fail("成员数 %d 超过上限 %d" % (len(members), max_files))
                try:
                    tf.extractall(tmp, filter="data")   # Python 3.12：拒绝绝对路径/.. 成员
                except TypeError:  # pragma: no cover 老解释器
                    tf.extractall(tmp)
        except Exception as exc:  # noqa: BLE001 坏包/路径穿越(filter)/权限都会在这里失败
            return _fail("解包失败：%s" % type(exc).__name__)

        roots = [p for p in tmp.iterdir() if p.is_dir()]
        root = roots[0] if len(roots) == 1 else tmp
        manifest = _read_json(root / "pack_manifest.json")
        if not manifest:
            return _fail("缺少 pack_manifest.json")

        entries = []
        for rel in ENTRY_FILES + ("start.ps1", "start.sh", "pack_manifest.json"):
            if not (root / rel).is_file():
                continue
            entries.append({"path": rel, "ok": True})
        out["entries"] = entries
        if not any((root / rel).is_file() for rel in ENTRY_FILES):
            out["errors"].append("缺少入口（app_server.py 或 app/app_server.py）")
        if not ((root / "start.ps1").is_file() or (root / "start.sh").is_file()):
            out["errors"].append("缺少启动脚本 start.ps1/start.sh")

        checks = manifest.get("checksums")
        checks = checks if isinstance(checks, Mapping) else {}
        for rel, want in checks.items():
            path = root / str(rel)
            if not path.is_file():
                out["missing"] += 1
                continue
            out["checked"] += 1
            try:
                if _sha256_file(path) != str(want):
                    out["mismatch"] += 1
            except OSError:
                out["mismatch"] += 1

        files = 0
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                files += 1
                low = name.lower()
                if not low.endswith(SQLITE_SUFFIXES):
                    continue
                if low.endswith(("-wal", "-shm", "-journal")):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), str(root))
                out["sqlite"].append(_sqlite_quick_check(Path(dirpath) / name, rel))
        out["files"] = files
        out["ok"] = (not out["errors"] and out["mismatch"] == 0 and out["missing"] == 0
                     and all(e["ok"] for e in out["entries"])
                     and all(s["ok"] for s in out["sqlite"]))
        out["duration_s"] = (_now() - started).total_seconds()
        if keep:
            out["kept"] = str(tmp)
        return _record_drill(out, environ)
    finally:
        if not keep:
            _rmtree(tmp)   # 成功/失败都清；keep=True 保留现场供人工看


# ════════════════════════════════════════════════════════════
#  调度
# ════════════════════════════════════════════════════════════


def register_scheduler(scheduler: Any = None,
                       environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """把每日备份注册为 TaskScheduler 的 cron 任务（失败不抛）

    【2026-12-07 改口径：关闭时**也注册**】开关中心改 ENABLED（解锁后写覆盖层）不会重跑
    app_server 的注册 ⇒「开机时是关的、后来打开了」要等下次重启才生效，而 `status()` 里
    enabled 已经是 true（"说开着，其实没任务"）。现在恒定注册、**每次触发再读开关**：
    关着的那天只写一行日志（零 token、一天一次），打开后下一次触发就生效，不需要重启。
    """
    cfg = config(environ)
    if not cfg["valid"]:
        return {"status": "error", "error": cfg["error"]}
    try:
        if scheduler is None:
            from agent.task_scheduler import get_scheduler
            scheduler = get_scheduler()
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__}

    def _tick() -> Dict[str, Any]:
        # 开关中心关掉后**下一次触发就不再跑**（不需要重启；任务恒定在调度器里）。
        if not config(environ)["enabled"]:
            logger.info("[TakeawayBackup] 已关闭（CP_TAKEAWAY_BACKUP_ENABLED=false），本轮跳过")
            return {"status": "skipped", "reason": "backup disabled"}
        try:
            entry = run(environ=environ)
        except BackupError:
            raise
        except Exception as exc:  # noqa: BLE001 调度器只留异常类名
            raise BackupError("备份执行异常：%s" % type(exc).__name__) from exc
        return {"status": "success", "bytes": entry.get("bytes"),
                "artifact": entry.get("name")}

    try:
        scheduler.add_cron_task(
            name=TASK_NAME, func=_tick, hour=int(cfg["hour"]), minute=int(cfg["minute"]),
            zero_token=True, owner=OWNER,
            zero_token_note="全量复制 + tar + sha256 回读校验，不调 LLM",
            description="每日全量备份（full 包）到 %s；校验后按 %d 日 + %d 周保留，"
                        "失败进消息中心" % (cfg["dir"], cfg["keep_daily"], cfg["keep_weekly"]),
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__}
    task_id = ""
    for task in reversed(getattr(scheduler, "tasks", []) or []):
        if task.get("name") == TASK_NAME:
            task_id = str(task.get("task_id") or "")
            break
    return {"status": "scheduled", "task_id": task_id, "enabled": bool(cfg["enabled"]),
            "at": cfg["at"], "dir": cfg["dir"], "keep_daily": cfg["keep_daily"],
            "keep_weekly": cfg["keep_weekly"], "include_env": cfg["include_env"],
            "extra_items": cfg["extra_items"]}


def register_drill_scheduler(scheduler: Any = None,
                            environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """把「每月恢复演练」注册为 TaskScheduler 的 cron 任务（失败不抛）

    【为什么是「每天触发 + 日期判断」】task_scheduler 的 cron 只有 day_of_week / hour / minute
    （没有 day_of_month）⇒ 月任务只能写成"每天 04:00 触发，不是配置日就直接 skipped"。
    零 token、一天一次，代价可忽略；好处是不改调度器（改调度器要动 29 个任务的共同路径）。

    演练对象 = 最近一次产物（_artifacts 第一份，按产物名里的时间戳倒序）。
    没有产物 / 正在备份 / 今天不是演练日 ⇒ skipped（**不是失败**，别把"没得练"记成失败）；
    真演练失败（解包/校验/quick_check/入口）⇒ 抛 BackupError，由调度器记 task.failed 进消息中心。
    """
    cfg = config(environ)
    if not cfg["valid"]:
        return {"status": "error", "error": cfg["error"]}
    if not cfg["drill_enabled"]:
        return {"status": "disabled",
                "note": "每月恢复演练已关闭（CP_TAKEAWAY_BACKUP_DRILL_ENABLED=false）"}
    try:
        if scheduler is None:
            from agent.task_scheduler import get_scheduler
            scheduler = get_scheduler()
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__}

    def _drill_tick() -> Dict[str, Any]:
        # 与备份同一个口径：**每次触发再读配置**（开关中心改完不用重启）
        now_cfg = config(environ)
        if not now_cfg["drill_enabled"]:
            logger.info("[TakeawayBackup] 恢复演练已关闭，本轮跳过")
            return {"status": "skipped", "reason": "drill disabled"}
        if _now().day != int(now_cfg["drill_day"]):
            return {"status": "skipped", "reason": "not drill day (%d)" % now_cfg["drill_day"]}
        if _lock_pid(environ):
            return {"status": "skipped", "reason": "backup running"}
        arts = _artifacts(environ)
        if not arts:
            return {"status": "skipped", "reason": "no artifact"}
        out = drill(str(arts[0]), environ=environ)
        if not out.get("ok"):
            raise BackupError(
                "恢复演练失败：%s" % "；".join(str(x) for x in (out.get("errors") or []))[:200],
                code=E_BACKUP_VERIFY_FAILED)
        return {"status": "success", "artifact": str(arts[0]),
                "files": out.get("files"), "checked": out.get("checked"),
                "duration_s": out.get("duration_s")}

    try:
        scheduler.add_cron_task(
            name=DRILL_TASK_NAME, func=_drill_tick,
            hour=int(cfg["drill_hour"]), minute=int(cfg["drill_minute"]),
            zero_token=True, owner=OWNER,
            zero_token_note="解包 + 逐文件 sha256 + SQLite quick_check + 入口检查，不调 LLM",
            description="每月 %d 日 %s 对最近一次备份做恢复演练（对象在 %s；"
                        "结果写 <备份根>/drill.json）"
                        % (cfg["drill_day"], cfg["drill_at"], cfg["dir"]),
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__}
    task_id = ""
    for task in reversed(getattr(scheduler, "tasks", []) or []):
        if task.get("name") == DRILL_TASK_NAME:
            task_id = str(task.get("task_id") or "")
            break
    return {"status": "scheduled", "task_id": task_id, "day": cfg["drill_day"],
            "at": cfg["drill_at"], "dir": cfg["dir"]}
