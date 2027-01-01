"""「带走包」后台构建（2026-12-05）

【为什么后台】母体完整迁移要复制 250 MB / 7500 个文件、再打 tar（本机实测约 45s；
目标机上可能更久）。挂在 HTTP 请求里会超时、还会占死 worker（与离线包构建同一理由）。

【状态判定（fail-closed，不猜成功）】
  · 没有状态文件 ⇒ idle；
  · 状态里的 pid 还活着 ⇒ running（阶段只做提示）；
  · pid 没了 ⇒ 看日志：出现「已交付到下载目录」⇒ done，并且**真的找到 tar.gz** 才算完成
    （产物不在 ⇒ failed，不假装成功）；否则 failed（附日志最后一行）。

【单飞】同一 profile 同时只允许一个构建：重复提交 ⇒ E_TAKEAWAY_RUNNING。

【纯标准库】不 import Flask / app_server。
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from agent.subagent import takeaway_catalog as _cat
from agent.utils import proc as _proc

__all__ = [
    "ENV_TAKEAWAY_PACK_DIR",
    "DONE_MARKER",
    "offline_packs",
    "offline_pack_path",
    "pick_offline_pack",
    "offline_pack_requirement_gap",
    "E_TAKEAWAY_RUNNING",
    "E_TAKEAWAY_NOT_RUNNING",
    "E_TAKEAWAY_STALE",
    "TakeawayBuildError",
    "pack_root",
    "pack_paths",
    "pid_alive",
    "infer_stage",
    "read_status",
    "artifact",
    "start",
    "cancel",
    "profiles",
    "AUTOPILOT_FORMAT",
    "autopilot_paths",
    "read_autopilot",
    "start_autopilot",
    "cancel_autopilot",
]

#: 交付目录（默认 data/exports/takeaway；环境变量可覆盖，已登记 settings/registry.py）
ENV_TAKEAWAY_PACK_DIR = "CP_TAKEAWAY_PACK_DIR"
DEFAULT_PACK_DIR = "data/exports/takeaway"

DONE_MARKER = "已交付到下载目录"
#: 日志里出现这些 ⇒ 明确失败（比"没看到成功标记"更可读）
FAIL_MARKERS = ("复制失败", "生成包不合法", "[takeaway] 未知 profile", "bundle 不可读")

E_TAKEAWAY_RUNNING = "E_TAKEAWAY_RUNNING"
E_TAKEAWAY_NOT_RUNNING = "E_TAKEAWAY_NOT_RUNNING"
E_TAKEAWAY_STALE = "E_TAKEAWAY_STALE"
#: 勾了离线条目却没选离线包 / 选的包不存在 / 包里缺运行时（半包）
E_TAKEAWAY_OFFLINE_REQUIRED = "E_TAKEAWAY_OFFLINE_REQUIRED"
E_TAKEAWAY_OFFLINE_NOT_FOUND = "E_TAKEAWAY_OFFLINE_NOT_FOUND"
#: 离线包的 requirements.lock 没覆盖当前 requirements.txt（新依赖加了但没重建包）
E_TAKEAWAY_OFFLINE_STALE = "E_TAKEAWAY_OFFLINE_STALE"
#: 分身 bundle 不是合法 JSON 对象
E_TAKEAWAY_BAD_BUNDLE = "E_TAKEAWAY_BAD_BUNDLE"
OFFLINE_ITEM_IDS = ("offline_wheelhouse", "offline_runtime")
OFFLINE_BUILD_DIR = ("data", "exports", "_offline_build")

#: 旧的布尔开关 → 目录条目（只为兼容老调用方；新代码用 items/exclude）
LEGACY_OPTION_ITEMS: Dict[str, str] = {
    "include_env": "env",
    "with_audit": "audit",
    "with_lifetrace": "lifetrace",
    "with_health": "health",
    "with_replays": "replays",
}


def _legacy_defaults(profile: str) -> Dict[str, bool]:
    """旧布尔开关的默认值 = 目录里对应条目的默认勾选（单一真源）"""
    chosen = _cat.default_selection(profile)
    return {flag: bool(chosen.get(iid)) for flag, iid in LEGACY_OPTION_ITEMS.items()}


PROFILE_META: Dict[str, Dict[str, Any]] = {
    "full": {
        "label": "母体完整迁移",
        "desc": "代码 + 前端产物 + 文档 + 运行期数据（设置/技能/会话/记忆/审计）+ 环境；装完等价于原机",
        "options": list(LEGACY_OPTION_ITEMS),
        "defaults": _legacy_defaults("full"),
        "catalog": True,
    },
    "clone": {
        "label": "分身包",
        "desc": "同一套代码/前端/依赖 + 最小数据骨架 + 轮换令牌的 .env；不带历史，装完能独立干活",
        "options": ["include_env"],
        "defaults": {"include_env": _legacy_defaults("clone")["include_env"]},
        "catalog": True,
    },
}

_STAGE_MARKERS = (
    (DONE_MARKER, "已交付"),
    ("[takeaway] 已打包", "打包"),
    ("[takeaway] 已复制", "复制文件"),
    ("[takeaway] dry-run", "预检"),
)

_REPO_ROOT = Path(__file__).resolve().parents[2]


class TakeawayBuildError(Exception):
    """构建不可提交/不可取消（带稳定错误码）"""

    code = "E_TAKEAWAY"

    def __init__(self, message: str, *, code: str = "E_TAKEAWAY") -> None:
        super().__init__(message)
        self.code = str(code or "E_TAKEAWAY")


def profiles() -> list:
    """两种 profile 的元信息（前端卡片用）"""
    return [{"profile": k, **v} for k, v in PROFILE_META.items()]


def pack_root(environ: Optional[Mapping[str, str]] = None) -> str:
    """交付目录的绝对路径（未配置 ⇒ 默认 data/exports/takeaway）

    【为什么显式写 os.environ.get(常量)】settings 的 AST 提取器只认这一形状；
    如果先取局部变量再 `.get(常量)`，注册表里登记的键会被判成"注册了没人读"
    （与 agent/subagent/offline_pack.py 同一教训）。
    """
    if environ is None:
        raw = str(os.environ.get(ENV_TAKEAWAY_PACK_DIR, "") or "").strip()
    else:
        raw = str(environ.get(ENV_TAKEAWAY_PACK_DIR, "") or "").strip()
    base = raw or DEFAULT_PACK_DIR
    if not os.path.isabs(base):
        base = str(_REPO_ROOT / base)
    return os.path.abspath(base)


def pack_paths(profile: str, *, environ: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """某 profile 的构建产物路径（未知 profile ⇒ TakeawayBuildError）"""
    key = str(profile or "").strip().lower()
    if key not in PROFILE_META:
        raise TakeawayBuildError("未知 profile：%r（只支持 full / clone）" % (profile,),
                                 code="E_TAKEAWAY_BAD_PROFILE")
    root = os.path.join(pack_root(environ), key)
    return {
        "root": root,
        "status": os.path.join(root, "status.json"),
        "log": os.path.join(root, "build.log"),
        "dest": os.path.join(root, "out"),
    }


def _offline_root(root: Optional[str] = None) -> str:
    """离线包构建工作区（默认本模块所在仓库；CLI 传 --repo 时按那个仓库找）"""
    base = str(root) if str(root or "").strip() else str(_REPO_ROOT)
    return os.path.join(os.path.abspath(base), *OFFLINE_BUILD_DIR)


def offline_pack_path(name: Any, *, root: Optional[str] = None) -> str:
    """某分身已构建离线包的 pack 目录（非法名/不存在 ⇒ ""）

    只接受「一个名字」：拒绝路径分隔符、.. 与空名，避免把接口用成任意目录读取。
    """
    text = str(name or "").strip()
    if not text or text in (".", "..") or "/" in text or "\\" in text:
        return ""
    if any(ord(ch) < 32 for ch in text):
        return ""
    pack = os.path.join(_offline_root(root), text, "pack")
    return pack if os.path.isdir(pack) else ""


def offline_packs(*, root: Optional[str] = None) -> List[Dict[str, Any]]:
    """已构建的离线包清单（UI 选「复用哪个」用；只读文件系统）"""
    # 注意：root 参数是"仓库根"（_offline_root 会把它换成离线工作区），
    # stale 判定要对着**仓库根**的 requirements.txt，别用换过之后的目录。
    repo_root = str(root or _REPO_ROOT)
    root = _offline_root(root)
    out: List[Dict[str, Any]] = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        pack = os.path.join(root, name, "pack")
        manifest = _read_json(os.path.join(pack, "pack_manifest.json"))
        if not manifest:
            continue
        # 【布局】构建工作区的 <name>/pack 就是"离线包根"：wheelhouse / requirements.lock /
        # runtime 直接在这层（不是 pack/offline/…）。2026-12-06 真机端到端发现：按 pack/offline/
        # 判会把刚构建好的包报成"依赖不完整"。
        runtime_py = os.path.join(pack, "runtime", "python", "python.exe")
        runtime_posix = os.path.join(pack, "runtime", "bin", "python3")
        wheelhouse = os.path.join(pack, "wheelhouse")
        lock = os.path.join(pack, "requirements.lock")
        size = 0
        for dirpath, _dirs, files in os.walk(pack):
            for f in files:
                try:
                    size += os.path.getsize(os.path.join(dirpath, f))
                except OSError:
                    pass
        runtime = manifest.get("runtime") if isinstance(manifest.get("runtime"), Mapping) else {}
        # 是否覆盖当前 requirements（false = 可安全复用；true = 复用会被依赖闸拦下）
        gap = offline_pack_requirement_gap(pack, repo_root)
        out.append({
            "name": name,
            "path": pack,
            "stale": bool(gap),
            "gap": gap[:8],
            "bytes": int(size),
            "built_at": str(manifest.get("built_at") or ""),
            "version": str(manifest.get("version") or ""),
            "runtime_embedded": bool(runtime.get("embedded")) and (
                os.path.isfile(runtime_py) or os.path.isfile(runtime_posix)),
            "wheelhouse_ready": os.path.isdir(wheelhouse) and os.path.isfile(lock),
        })
    out.sort(key=lambda x: str(x.get("built_at") or ""), reverse=True)
    return out


def _req_names(text: str) -> set:
    """requirements 文本 → 包名集合（忽略注释/选项/版本/extra/marker；- 与 _ 归一）"""
    names = set()
    for line in str(text or "").splitlines():
        raw = line.split("#", 1)[0].strip()
        if not raw or raw.startswith("-"):
            continue
        name = re.split(r"[<>=!~;\[\s@]", raw, maxsplit=1)[0].strip().lower()
        if name:
            names.add(name.replace("_", "-"))
    return names


def offline_pack_requirement_gap(pack_dir: str, repo_root: str) -> List[str]:
    """当前 requirements.txt 里、离线包 requirements.lock 没覆盖的包名（空 = 新鲜）

    【为什么必须有这道闸】新增依赖后如果继续复用旧 wheelhouse，目标机会在
    `pip --no-index` 或首次 import 时失败 —— 而且是在"装完"之后才发现。
    """
    try:
        with open(os.path.join(os.path.abspath(repo_root), "requirements.txt"),
                  "r", encoding="utf-8", errors="replace") as fh:
            current = _req_names(fh.read())
    except OSError:
        return []
    if not current:
        return []
    try:
        with open(os.path.join(os.path.abspath(pack_dir), "requirements.lock"),
                  "r", encoding="utf-8", errors="replace") as fh:
            locked = _req_names(fh.read())
    except OSError:
        return sorted(current)  # 没 lock ⇒ 视为全缺（不假装覆盖）
    return sorted(current - locked)


def pick_offline_pack(offline_ids, *, root: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """按需要的部件挑一个**可用**的已构建离线包（依赖新鲜优先，其次最新）；没有 ⇒ None

    full 默认带离线依赖与运行时，所以构建不能要求用户每次手选：这里按
    "是否含运行时 / wheelhouse 是否完整"过滤，再按"覆盖当前 requirements"排序。

    【为什么"最新"不够（2026-12-06 真机第二次）】自带离线包是**按分身**构建的：
    demo-verify 后建（built_at 更新）但只声明 48 个依赖，full 默认要整份
    requirements.txt（155）⇒ 只看最新会挑到它，依赖新鲜度闸再把整包备份打成
    E_BACKUP_OFFLINE_STALE（"闸是对的，包不对"）。判据：gap 为空的包优先；
    全都不新鲜时保持原行为（最新优先），由闸如实报错，不静默降级。
    """
    need_runtime = "offline_runtime" in offline_ids
    need_wheel = "offline_wheelhouse" in offline_ids
    repo_root = str(root or _REPO_ROOT)

    def _usable(pack: Mapping[str, Any]) -> bool:
        if need_runtime and not pack.get("runtime_embedded"):
            return False
        if need_wheel and not pack.get("wheelhouse_ready"):
            return False
        return True

    usable = [p for p in offline_packs(root=root) if _usable(p)]
    fresh = [p for p in usable
             if not offline_pack_requirement_gap(str(p.get("path") or ""), repo_root)]
    selected = fresh or usable
    return selected[0] if selected else None


def pid_alive(pid: Any) -> bool:
    """进程是否还活着（跨平台；异常一律按"不活"）"""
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


def _read_tail(path: str, limit: int = 4000, since: int = 0) -> str:
    """读日志尾部（since = 本次构建开始时的日志字节偏移，避免把上一次的成功标记当成本次）"""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - limit, int(since or 0))
            if start > size:
                start = max(0, size - limit)
            fh.seek(start)
            raw = fh.read()
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return raw.decode("gb18030", errors="replace")
    except (OSError, ValueError):
        return ""


def infer_stage(tail: str) -> str:
    """从日志尾部推断阶段（只做提示，不参与成败判定）"""
    best_index, best_stage = -1, ""
    for marker, stage in _STAGE_MARKERS:
        idx = tail.rfind(marker)
        if idx > best_index:
            best_index, best_stage = idx, stage
    return best_stage or "构建中"


#: 包内 manifest 摘要缓存：路径 → (mtime, 摘要)。5 秒一次的轮询不该反复解析 2.6 MB JSON。
_MANIFEST_CACHE: Dict[str, Any] = {}


def manifest_summary(pack_dir: str) -> Dict[str, Any]:
    """读一次产物目录里的 pack_manifest.json，给出"这个包到底装了什么"的摘要。

    为什么需要（2026-12-09 Owner 提问）：界面上的「默认合计」是**勾选项的未压缩原始大小**，
    与 tar.gz 的实际体积差着压缩率；而"这次到底勾了哪些、含不含离线包"只有包内 manifest 说得清。
    没有 manifest ⇒ 返回空 dict（老包/构建中断），前端据此不显示这一段，**不猜**。
    """
    path = os.path.join(pack_dir, "pack_manifest.json")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    cached = _MANIFEST_CACHE.get(path)
    if cached and cached[0] == mtime:
        return dict(cached[1])
    doc = _read_json(path)
    if not doc:
        return {}
    items = ((doc.get("items") or {}).get("included")) or []
    deps = ((doc.get("dependencies") or {}).get("offline")) or {}
    try:
        raw = int((doc.get("bytes") or {}).get("total") or 0)
    except (TypeError, ValueError):
        raw = 0
    offline_parts = [str(p) for p in (deps.get("parts") or [])]
    out = {
        "included_count": len(items),
        "raw_bytes": raw,
        "contains_offline": bool(deps.get("embedded")) and bool(offline_parts),
        "offline_parts": offline_parts,
        "built_at": str(doc.get("built_at") or ""),
    }
    _MANIFEST_CACHE[path] = (mtime, out)
    return dict(out)


def artifact(profile: str, *, environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """最近一次产物 tar.gz（没有 ⇒ 空 dict）

    构建脚本把 tar 放在 `<dest>/<name>.tar.gz`；这里只扫 dest 一层（不递归，
    避免把旧目录里的包当成这次产物）。产物旁边的同名目录里有 pack_manifest.json，
    一并给出摘要（装了几项 / 原始多大 / 含不含离线包），让"已生成"能自己说明白。
    """
    paths = pack_paths(profile, environ=environ)
    base = paths["dest"]
    candidates = []
    if os.path.isdir(base):
        for name in os.listdir(base):
            if not name.endswith(".tar.gz"):
                continue
            full = os.path.join(base, name)
            try:
                candidates.append((os.path.getmtime(full), name, full, os.path.getsize(full)))
            except OSError:
                continue
    if not candidates:
        return {}
    _, name, full, size = max(candidates)
    stem = name[: -len(".tar.gz")] if name.endswith(".tar.gz") else name
    return {
        "artifact_name": name,
        "artifact_path": full,
        "size_bytes": int(size),
        "manifest": manifest_summary(os.path.join(base, stem)),
    }


def read_status(profile: str, *, environ: Optional[Mapping[str, str]] = None,
                alive: Optional[Callable[[Any], bool]] = None) -> Dict[str, Any]:
    """读一次构建状态（不抛；未知 profile ⇒ invalid）"""
    try:
        paths = pack_paths(profile, environ=environ)
    except TakeawayBuildError as exc:
        return {"status": "invalid", "code": exc.code, "detail": str(exc)}
    doc = _read_json(paths["status"])
    if not doc:
        return {"status": "idle", "detail": "尚未构建", "profile": profile,
                "artifact": artifact(profile, environ=environ)}
    state = str(doc.get("status") or "unknown")
    checker = alive or pid_alive
    try:
        since = int(doc.get("log_offset") or 0)
    except (TypeError, ValueError):
        since = 0
    tail = _read_tail(paths["log"], since=since)
    if state == "running" and checker(doc.get("pid")):
        return {**doc, "status": "running", "stage": infer_stage(tail)}
    if state == "cancelled":
        return {**doc, "status": "cancelled", "detail": "已取消"}
    if state == "running":
        if DONE_MARKER in tail:
            found = artifact(profile, environ=environ)
            if found:
                return {**doc, "status": "done", "stage": "已交付", **found}
            return {**doc, "status": "failed",
                    "detail": "日志说已交付，但下载目录里找不到 tar.gz（半包要如实）"}
        for marker in FAIL_MARKERS:
            if marker in tail:
                last = tail.strip().splitlines()[-1] if tail.strip() else ""
                return {**doc, "status": "failed", "detail": last[:300] or marker}
        return {**doc, "status": "failed",
                "detail": "构建进程已退出但没有成功标记（详见 build.log）"}
    return {**doc, "artifact": artifact(profile, environ=environ)}


def start(profile: str, *, options: Optional[Mapping[str, Any]] = None,
          environ: Optional[Mapping[str, str]] = None,
          spawn: Optional[Callable[..., Any]] = None,
          python_exe: Optional[str] = None) -> Dict[str, Any]:
    """提交一次构建（detached；立即返回）

    Args:
        profile: full / clone
        options: items（{id: bool} 或 id 列表）/ exclude，或兼容的
                 include_env / with_audit / with_lifetrace / with_health / with_replays
        spawn: 测试注入（缺省 subprocess.Popen）

    Raises:
        TakeawayBuildError: profile 非法 / 已有构建在跑 / 交付目录不可写。
        takeaway_catalog.SelectionError: 未知条目（E_TAKEAWAY_BAD_ITEM）/
            试图排除必选项（E_TAKEAWAY_REQUIRED）。
    """
    key = str(profile or "").strip().lower()
    paths = pack_paths(key, environ=environ)
    current = read_status(key, environ=environ)
    if current.get("status") == "running":
        raise TakeawayBuildError(
            "该 profile 已有构建在跑（pid=%s）：等它结束或取消后再试" % current.get("pid"),
            code=E_TAKEAWAY_RUNNING)
    raw = dict(options or {})
    # 条目选择：目录是单一真源；必选项被排除会在这里就报（不等到构建进程）
    chosen = _cat.normalize_selection(key, items=raw.get("items"),
                                      exclude=raw.get("exclude"))
    for flag, iid in LEGACY_OPTION_ITEMS.items():
        if flag in raw:
            chosen[iid] = bool(raw[flag])
    selected = [iid for iid in _cat.ITEM_IDS if chosen.get(iid)]
    # 离线依赖：勾了离线条目就必须选一个已构建的离线包（否则生成的是"半包"）
    offline_ids = [iid for iid in OFFLINE_ITEM_IDS if chosen.get(iid)]
    offline_pack = str(raw.get("offline_pack") or "").strip()
    offline_dir = str(raw.get("offline_pack_dir") or "").strip()
    if offline_pack and not offline_dir:
        offline_dir = offline_pack_path(offline_pack)
        if not offline_dir:
            raise TakeawayBuildError("选中的离线包不存在（先构建或刷新列表）",
                                     code=E_TAKEAWAY_OFFLINE_NOT_FOUND)
    if offline_ids and not offline_dir:
        # full 默认带依赖/运行时：自动复用最新**满足要求**的离线包（不让用户每次手选）
        picked = pick_offline_pack(offline_ids)
        if picked:
            offline_dir = str(picked.get("path") or "")
            offline_pack = str(picked.get("name") or "")
    if offline_ids and not offline_dir:
        raise TakeawayBuildError(
            "没有可用离线包（两种包默认都带依赖与运行时，2026-12-09 起）："
            "先在「离线依赖与运行时」里构建一个（要运行时请勾「随包带运行时」），"
            "或在目录表里取消这两条再构建", code=E_TAKEAWAY_OFFLINE_REQUIRED)
    if offline_dir and not os.path.isdir(offline_dir):
        raise TakeawayBuildError("离线包目录不存在（先构建或刷新列表）",
                                 code=E_TAKEAWAY_OFFLINE_NOT_FOUND)
    # 依赖新鲜度：requirements 变了而离线包没重建 ⇒ 目标机装不上/跑不起来
    if offline_dir and "offline_wheelhouse" in offline_ids:
        gap = offline_pack_requirement_gap(offline_dir, str(_REPO_ROOT))
        if gap:
            raise TakeawayBuildError(
                "离线包缺 %d 个当前依赖（%s）：先重建离线包再构建"
                % (len(gap), "、".join(gap[:5])),
                code=E_TAKEAWAY_OFFLINE_STALE)
    # data/ 顶层归类闸：把「新增未归类名」写进状态（构建前提示；默认不拦构建）。
    # 闸自己坏不许拖垮构建（缺基线等已知情况在 gate 里已结构化返回）。
    try:
        data_gate: Dict[str, Any] = _cat.takeaway_data_gate(str(_REPO_ROOT))
    except Exception:  # noqa: BLE001
        data_gate = {"ok": False, "baseline_error": "闸执行异常（详见服务日志）",
                     "new_count": 0, "unclassified": []}
    os.makedirs(paths["root"], exist_ok=True)
    # 分身 bundle：服务端按「选中的分身」导出 JSON，落盘后交给构建脚本（脚本不 import Flask）
    bundle_name = str(raw.get("bundle") or "").strip()
    bundle_file = ""
    if raw.get("bundle_text"):
        try:
            payload = json.loads(str(raw.get("bundle_text")))
        except ValueError as exc:
            raise TakeawayBuildError("分身 bundle 不是合法 JSON：%s" % exc,
                                     code=E_TAKEAWAY_BAD_BUNDLE)
        if not isinstance(payload, Mapping):
            raise TakeawayBuildError("分身 bundle 不是 JSON 对象",
                                     code=E_TAKEAWAY_BAD_BUNDLE)
        bundle_file = os.path.join(paths["root"], "bundle.json")
        with open(bundle_file, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
    argv = [str(python_exe or sys.executable), str(_REPO_ROOT / "scripts" / "build_takeaway_pack.py"),
            "--profile", key, "--dest", paths["dest"],
            "--name", "%s-%s" % (key, datetime.now().strftime("%Y%m%d-%H%M%S")),
            "--items", ",".join(selected)]
    # 只在**真的勾了离线条目**时才把目录传给子进程：否则老脚本会按"全带"兼容分支
    # 把 wheelhouse/runtime 也塞进去（与界面选择不一致）。
    if offline_dir and offline_ids:
        argv += ["--offline-pack-dir", offline_dir]
    if bundle_file:
        argv += ["--bundle-json", bundle_file]
    env = dict(environ if environ is not None else os.environ)
    try:
        log_offset = os.path.getsize(paths["log"])
    except OSError:
        log_offset = 0
    env.setdefault("PYTHONUNBUFFERED", "1")   # 日志实时落盘（否则长构建期间 build.log 一直不更新）
    env.setdefault("PYTHONIOENCODING", "utf-8")  # Windows 重定向到日志默认 GBK ⇒ 读状态按 UTF-8 找不到成功标记
    env.setdefault("PYTHONUTF8", "1")
    hidden_kwargs: Dict[str, Any] = dict(_proc.hidden_kwargs())
    kwargs: Dict[str, Any] = {"cwd": str(_REPO_ROOT), "env": env,
                              "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP：不随请求线程/服务退出而死
        hidden_kwargs["creationflags"] = int(hidden_kwargs.get("creationflags", 0)) | 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    log = open(paths["log"], "ab")
    kwargs["stdout"] = log
    kwargs["stderr"] = subprocess.STDOUT
    run = spawn or subprocess.Popen
    try:
        proc = run(argv, **hidden_kwargs, **kwargs)
    finally:
        log.close()
    pid = int(getattr(proc, "pid", 0) or 0)
    doc = {
        "status": "running",
        "profile": key,
        "pid": pid,
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "dest": paths["dest"],
        "log_offset": log_offset,
        "options": {"items": selected, "selection_count": len(selected),
                    "offline_pack": offline_pack or (os.path.basename(os.path.dirname(offline_dir))
                                                     if offline_dir else ""),
                    "offline_items": offline_ids,
                    "bundle": bundle_name,
                    "bundle_source": "subagent" if bundle_file else ""},
        "data_gate": data_gate,
    }
    with open(paths["status"], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    return doc


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                       capture_output=True, text=True, timeout=15,
                       **_proc.hidden_kwargs())
        return
    try:
        os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass


def cancel(profile: str, *, environ: Optional[Mapping[str, str]] = None,
           killer: Optional[Callable[[int], None]] = None,
           alive: Optional[Callable[[Any], bool]] = None,
           max_age_seconds: float = 6 * 3600) -> Dict[str, Any]:
    """取消在跑的构建（成功记 cancelled，不显示成 failed）"""
    paths = pack_paths(profile, environ=environ)
    doc = _read_json(paths["status"])
    if str(doc.get("status") or "") != "running":
        raise TakeawayBuildError("当前没有在跑的构建", code=E_TAKEAWAY_NOT_RUNNING)
    try:
        started = datetime.fromisoformat(str(doc.get("started_at")))
        if started.tzinfo is None:
            started = started.astimezone()
        age = (datetime.now().astimezone() - started).total_seconds()
    except (TypeError, ValueError):
        age = float("inf")
    checker = alive or pid_alive
    if age > float(max_age_seconds) or not checker(doc.get("pid")):
        if not checker(doc.get("pid")):
            raise TakeawayBuildError("构建进程已退出（状态文件未收尾）", code=E_TAKEAWAY_NOT_RUNNING)
        raise TakeawayBuildError("状态文件过久（pid 可能已被复用），拒绝按 pid 杀",
                                 code=E_TAKEAWAY_STALE)
    (killer or _kill_tree)(int(doc.get("pid")))
    doc.update({"status": "cancelled",
                "cancelled_at": datetime.now().astimezone().isoformat(timespec="seconds")})
    with open(paths["status"], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    return doc

# ════════════════════════════════════════════════════════════════════
#  一键到底（autopilot）：归类 → 离线包 → 带走包（2026-12-09）
# ════════════════════════════════════════════════════════════════════

AUTOPILOT_FORMAT = "yunshu.takeaway.autopilot.v1"
AUTOPILOT_DIR = "data/exports/takeaway/autopilot"


def autopilot_paths(root: Optional[str] = None) -> Dict[str, str]:
    base = os.path.join(str(root or _REPO_ROOT), *AUTOPILOT_DIR.split("/"))
    return {"root": base, "state": os.path.join(base, "state.json"),
            "log": os.path.join(base, "autopilot.log")}


def read_autopilot(root: Optional[str] = None, *,
                   alive: Optional[Callable[[Any], bool]] = None) -> Dict[str, Any]:
    """当前 autopilot 状态（fail-closed：running 但 pid 没了 ⇒ failed）。不写文件。"""
    paths = autopilot_paths(root)
    doc = _read_json(paths["state"])
    if not doc:
        return {"status": "idle", "stage": "", "detail": "尚未运行"}
    if str(doc.get("status") or "") == "running":
        checker = alive or pid_alive
        if not checker(doc.get("pid")):
            doc = {**doc, "status": "failed", "stage": str(doc.get("stage") or ""),
                   "detail": "进程已退出但状态未收尾（详见 autopilot.log）"}
    return {**doc, "log_tail": _read_tail(paths["log"], limit=4000)}


def start_autopilot(root: Optional[str] = None, *,
                    profiles: Optional[list] = None,
                    skip_offline: bool = False,
                    spawn: Optional[Callable[..., Any]] = None,
                    python_exe: Optional[str] = None,
                    alive: Optional[Callable[[Any], bool]] = None) -> Dict[str, Any]:
    """起一个 detached autopilot 进程（立即返回；进度看 read_autopilot）

    Raises:
        SelectionError(code=E_TAKEAWAY_NEEDS_OWNER): 有规则判不了的新增
        TakeawayBuildError(E_TAKEAWAY_RUNNING): 已有 autopilot / 带走包构建在跑
    """
    base = str(root or _REPO_ROOT)
    current = read_autopilot(base, alive=alive)
    if str(current.get("status") or "") == "running":
        raise TakeawayBuildError("已有一键处理在跑（pid=%s）" % current.get("pid"),
                                 code=E_TAKEAWAY_RUNNING)
    for prof in ("full", "clone"):
        if str(read_status(prof).get("status") or "") == "running":
            raise TakeawayBuildError("已有带走包构建在跑：等它结束或取消",
                                     code=E_TAKEAWAY_RUNNING)
    report = _cat.new_top_level_report(base)
    owner = [str(r["name"]) for r in report.get("rows") or []
             if r.get("suggestion") == "ask_owner"]
    if owner:
        raise _cat.SelectionError(
            "这些新增规则判不了，需要 Owner/LLM 拍板：%s" % "、".join(owner[:8]),
            code="E_TAKEAWAY_NEEDS_OWNER")
    keys = [str(p).strip().lower() for p in (profiles or ["full", "clone"])
            if str(p).strip()]
    keys = keys or ["full", "clone"]
    for key in keys:
        if key not in ("full", "clone"):
            raise TakeawayBuildError("未知的包类型：%s" % key, code="E_TAKEAWAY_BAD_PROFILE")
    paths = autopilot_paths(base)
    os.makedirs(paths["root"], exist_ok=True)
    argv = [str(python_exe or sys.executable),
            str(_REPO_ROOT / "scripts" / "takeaway_autopilot.py"),
            "--yes",
            "--state-file", paths["state"],
            "--profiles", ",".join(keys)]
    if skip_offline:
        argv.append("--skip-offline")
    hidden_kwargs: Dict[str, Any] = dict(_proc.hidden_kwargs())
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")   # 日志实时落盘（否则长构建期间 autopilot.log 一直不更新）
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    kwargs: Dict[str, Any] = {"cwd": base, "env": env,
                              "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        hidden_kwargs["creationflags"] = int(hidden_kwargs.get("creationflags", 0)) | 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    log = open(paths["log"], "ab")
    kwargs["stdout"] = log
    kwargs["stderr"] = subprocess.STDOUT
    run = spawn or subprocess.Popen
    try:
        proc = run(argv, **hidden_kwargs, **kwargs)
    finally:
        log.close()
    pid = int(getattr(proc, "pid", 0) or 0)
    doc = {
        "format": AUTOPILOT_FORMAT, "status": "running", "stage": "starting",
        "detail": "已受理", "pid": pid,
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "profiles": keys, "skip_offline": bool(skip_offline),
        "data_never": [], "baseline": [], "needs_owner": [],
        "offline": {}, "artifacts": {}, "exit_code": None,
    }
    # CLI 可能已经写了第一版状态（含自己的 pid）；只在没有状态时补写，避免覆盖进度
    if not _read_json(paths["state"]):
        with open(paths["state"], "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
    return doc


def cancel_autopilot(root: Optional[str] = None, *,
                     killer: Optional[Callable[[int], None]] = None,
                     alive: Optional[Callable[[Any], bool]] = None) -> Dict[str, Any]:
    """取消在跑的一键处理（按 pid 树；成功记 cancelled）"""
    base = str(root or _REPO_ROOT)
    paths = autopilot_paths(base)
    doc = _read_json(paths["state"])
    if str(doc.get("status") or "") != "running":
        raise TakeawayBuildError("当前没有在跑的一键处理", code=E_TAKEAWAY_NOT_RUNNING)
    checker = alive or pid_alive
    pid = int(doc.get("pid") or 0)
    if pid <= 0 or not checker(pid):
        raise TakeawayBuildError("进程已退出（状态文件未收尾）", code=E_TAKEAWAY_NOT_RUNNING)
    (killer or _kill_tree)(pid)
    doc.update({"status": "cancelled", "detail": "已取消",
                "cancelled_at": datetime.now().astimezone().isoformat(timespec="seconds")})
    with open(paths["state"], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    return doc

