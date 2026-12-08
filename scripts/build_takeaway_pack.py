#!/usr/bin/env python3
"""构建「带走」包：母体完全迁移 / 独立分身（2026-12-05）

两种 profile 的内容与安装契约在仓库里只有一处实现：`agent/subagent/takeaway.py`。
本脚本只做 IO（选文件 → 复制 → 写清单/安装脚本 → 打 tar.gz），不联网、不装包。

用法：
    # 母体完整迁移（默认带审计链；.env 必须显式 --include-env）
    python scripts/build_takeaway_pack.py --profile full --include-env --dest D:\\packs

    # 独立分身（.env 轮换 FLASK_API_TOKEN；不带历史）
    python scripts/build_takeaway_pack.py --profile clone --include-env --dest D:\\packs

    # 先看会带什么（不写盘；逐条目列出体积）
    python scripts/build_takeaway_pack.py --profile full --dry-run

    # 按条目定制（条目 id 见 GET /api/takeaway/catalog 或 --dry-run 输出）
    python scripts/build_takeaway_pack.py --profile full \
        --items code_backend,code_entry,code_scripts,code_ui_src,static,code_other,docs_ui,docs_handoff,settings_ui
    python scripts/build_takeaway_pack.py --profile full --exclude lifetrace,health,replays

    # 复用已构建离线包的运行时/依赖
    python scripts/build_takeaway_pack.py --profile clone --include-env \
        --offline-pack-dir data/exports/_offline_build/<name>/pack --dest D:\\packs

退出码：0 成功 / 2 参数或环境错误 / 3 复制失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:  # 允许从任意 cwd 运行
    sys.path.insert(0, str(_REPO_ROOT))

from agent.subagent import takeaway as T  # noqa: E402
from agent.subagent import takeaway_catalog as _cat  # noqa: E402
from agent.subagent.takeaway_build import (  # noqa: E402
    offline_pack_requirement_gap,
    pick_offline_pack,
)

DONE_MARKER = "已交付到下载目录"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="构建云枢「带走」包（full / clone）")
    ap.add_argument("--profile", required=True, choices=list(T.PROFILES),
                    help="full=母体完全无缺迁移 / clone=独立分身")
    ap.add_argument("--dest", default="", help="输出目录（产物写在这里；默认 data/exports/takeaway）")
    ap.add_argument("--repo", default="", help="仓库根（默认本脚本所在仓库）")
    ap.add_argument("--name", default="", help="包目录名（默认 云枢-<profile>-时间戳）")
    ap.add_argument("--items", default="",
                    help="按「内容目录」的条目 id 精确选择（逗号分隔；**完整选择**，"
                         "列出的带走、其余不带；必须项恒带）")
    ap.add_argument("--exclude", default="",
                    help="在默认选择上排除若干条目（逗号分隔；必须项会报错）")
    # 这些开关**只用于覆盖目录默认**：不传 = 用目录里的 default_full/default_clone。
    # default=None 是关键：store_true 的默认 False 会把「full 默认带 .env」顶掉（2026-12-06 实伤）。
    ap.add_argument("--include-env", action="store_true", default=None,
                    help="强制带 .env（不传则按目录默认；full/clone 现默认都带）")
    ap.add_argument("--with-audit", dest="with_audit", action="store_true", default=None,
                    help="full：强制带审计链（目录默认已带）")
    ap.add_argument("--no-audit", dest="with_audit", action="store_false", default=None,
                    help="full：强制不带审计链")
    ap.add_argument("--with-lifetrace", action="store_true", default=None,
                    help="full：强制带 lifeTrace 长期记忆（体积大）")
    ap.add_argument("--with-health", action="store_true", default=None, help="full：强制带健康历史")
    ap.add_argument("--with-replays", action="store_true", default=None, help="full：强制带回放数据")
    ap.add_argument("--offline-pack-dir", default="",
                    help="已构建离线包目录（含 wheelhouse/ runtime/ requirements.lock）")
    ap.add_argument("--bundle-json", default="",
                    help="分身 bundle 的 JSON 文件（服务端按「选中的分身」导出；写进包内 bundle.json）")
    ap.add_argument("--no-tar", action="store_true", help="只生成目录，不打 tar.gz")
    ap.add_argument("--strict-data-classify", action="store_true",
                    help="data/ 顶层有「未归类新增名」时直接失败（默认只告警并写进状态）")
    ap.add_argument("--dry-run", action="store_true", help="只打印将带什么，不写盘")
    ap.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    return ap


def _human(n: int) -> str:
    value = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return "%.1f %s" % (value, unit)
        value /= 1024
    return "%.1f GB" % value


def _worktree_state(repo: str) -> Dict[str, object]:
    """工作区是否有未提交内容（有 ⇒ 包里不包含它们，必须如实提示）"""
    try:
        import subprocess
        proc = subprocess.run(["git", "status", "--porcelain"], cwd=repo,
                              capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return {"git": False}
        lines = [x for x in proc.stdout.splitlines() if x.strip()]
        tracked = [x for x in lines if not x.startswith("??")]
        untracked = [x for x in lines if x.startswith("??")]
        return {"git": True, "dirty_tracked": len(tracked), "untracked": len(untracked),
                "note": ("工作区有未提交内容：包里**只收 git 跟踪的版本**，未提交改动不在包内"
                         if (tracked or untracked) else "")}
    except Exception:  # noqa: BLE001
        return {"git": False}


def _read_env(repo: str) -> str:
    path = os.path.join(repo, ".env")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


#: SQLite 库后缀（构建时走在线备份 API，而不是文件级复制）
SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3")
#: SQLite 的旁路文件（-wal/-shm/-journal）：库走在线备份后，这些**不能**再进包
SQLITE_SIDE_SUFFIXES = ("-wal", "-shm", "-journal")


def _copy_sqlite(src: str, dst: str) -> bool:
    """用 SQLite 在线备份 API 复制活动库（开着 WAL 时文件级复制会页撕裂）

    返回 True = 已完成在线备份；False = 不是可识别的 SQLite 库（调用方回落 copyfile）。
    【为什么不能用 copyfile】`agent/retention/archiver.py` 的既定口径：活动库开着 WAL
    且有后台写线程，文件级复制会得到"能打开、行数不对"的副本。备份 API 会把一致性
    快照写进目标文件，读端无需再套旧 WAL。
    """
    con = None
    out = None
    try:
        con = sqlite3.connect(src, timeout=5)
        out = sqlite3.connect(dst)
        con.backup(out)
        return True
    except sqlite3.Error:
        return False
    finally:
        for conn in (out, con):
            try:
                if conn is not None:
                    conn.close()
            except sqlite3.Error:
                pass


def _copy(src: str, dst: str) -> None:
    """复制单个文件（**不保留只读属性**）

    `shutil.copy2` 会连权限一起复制：审计链的签名私钥是只读的，复制后目标也是只读，
    下次重建/安装就会 `WinError 5 拒绝访问`（2026-12-05 实伤）。这里用 copyfile 只搬内容。
    SQLite 库（.db/.sqlite/.sqlite3）改走在线备份 API（见 `_copy_sqlite`）。
    """
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        try:
            os.chmod(dst, 0o644)
        except OSError:
            pass
    if dst.lower().endswith(SQLITE_SUFFIXES) and _copy_sqlite(src, dst):
        return
    shutil.copyfile(src, dst)


def _force_rmtree(path: str) -> None:
    """删除目录（先清只读位；Windows 上 rmtree 遇只读文件会 WinError 5）"""
    def _onexc(func, target, _exc):  # Python 3.12 的 rmtree(onexc=...)
        try:
            os.chmod(target, 0o644)
        except OSError:
            pass
        func(target)
    shutil.rmtree(path, onexc=_onexc) if sys.version_info >= (3, 12) else shutil.rmtree(path, onerror=_onexc)


def _sqlite_sidecar_base(rel: str) -> str:
    """-wal/-shm/-journal 文件 → 所属库的相对路径；不是旁路文件则返回空串"""
    low = rel.lower()
    for suffix in SQLITE_SIDE_SUFFIXES:
        if low.endswith(suffix):
            return rel[:-len(suffix)]
    return ""


def _copy_tree(root: str, rels: Sequence[str], dest_root: str, prefix: str,
               strip: str = "") -> int:
    """把 rels 复制到 dest_root/prefix/<去掉 strip 前缀的相对路径>；返回文件数

    【为什么要 strip】`_expand("docs")` 返回的是 `docs/ui/a.md`，直接拼
    `dest/docs/` 会得到 `dest/docs/docs/ui/a.md`（2026-12-05 实伤）。
    """
    n = 0
    for rel in rels:
        src = os.path.join(root, rel)
        body = rel
        if strip and (rel == strip or rel.startswith(strip + "/")):
            body = rel[len(strip):].lstrip("/")
        dst = os.path.join(dest_root, prefix, body) if prefix else os.path.join(dest_root, body)
        try:
            _copy(src, dst)
            n += 1
        except OSError as exc:
            print("[takeaway] 复制失败 %s: %s" % (rel, exc), file=sys.stderr)
            raise
    return n


def _copy_data(root: str, rels: Sequence[str], dest_root: str,
               sqlite_bases: Sequence[str] = ()) -> int:
    """数据桶按**仓库相对路径**落盘（data/… → data/…，knowledge/ 与 memory_data/ 留在根）

    【为什么不能一律 strip "data"】白名单里既有 data/… 也有仓库根的 knowledge/、memory_data/；
    以前统一套 data 前缀 ⇒ 目标机得到 data/knowledge/，而运行期读的是仓库根 knowledge/
    （2026-12-05 复核包内布局时发现的实伤，见 §11.84.7）。
    """
    bases = {str(x) for x in sqlite_bases}
    n = 0
    skipped = 0
    for rel in rels:
        base = _sqlite_sidecar_base(rel)
        if base and base in bases:
            # 库已用在线备份写入（快照含 WAL 内容）；旧 -wal/-shm 再进包，
            # 还原时会被当成"未提交事务"套到新库上 ⇒ 必须丢掉。
            skipped += 1
            continue
        src = os.path.join(root, rel)
        dst = os.path.join(dest_root, rel)
        try:
            _copy(src, dst)
            n += 1
        except OSError as exc:
            print("[takeaway] 复制失败 %s: %s" % (rel, exc), file=sys.stderr)
            raise
    if skipped:
        print("[takeaway] 跳过 %d 个 SQLite 旁路文件（-wal/-shm，已并入在线备份）" % skipped)
    return n


#: 离线条目 → 离线包里要复制的部件
OFFLINE_PARTS: Dict[str, Sequence[str]] = {
    "offline_wheelhouse": ("wheelhouse", "requirements.lock"),
    "offline_runtime": ("runtime",),
}


def _copy_offline(pack_dir: str, dest: str, parts: Sequence[str]) -> Dict[str, object]:
    """把离线包里的指定部件复制到 dest/offline/（只复制要求的部件）

    【为什么按部件】目录现在把 wheelhouse 与 CPython 拆成两个条目：用户只要依赖时
    不该把 12 MB 运行时也塞进去（反之亦然）。老 CLI 不传 --items 时按"全带"处理，保持兼容。
    """
    info: Dict[str, object] = {"embedded": False, "source": pack_dir, "parts": []}
    if not pack_dir:
        info["note"] = "未指定离线包：包内没有运行时/依赖，目标机需联网装 requirements"
        return info
    base = os.path.abspath(pack_dir)
    if not os.path.isdir(base):
        raise FileNotFoundError("离线包目录不存在：%s" % pack_dir)
    target = os.path.join(dest, "offline")
    os.makedirs(target, exist_ok=True)
    for part in parts:
        src = os.path.join(base, part)
        if not os.path.exists(src):
            continue
        dst = os.path.join(target, part)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            _copy(src, dst)
        info["parts"].append(part)
    info["embedded"] = "runtime" in info["parts"]
    info["offline_ready"] = "wheelhouse" in info["parts"] and "requirements.lock" in info["parts"]
    if not info["offline_ready"]:
        info["note"] = "离线包缺 wheelhouse 或 requirements.lock：依赖不完整"
    return info


def _tree_stat(path: str) -> tuple:
    """目录/文件 → (文件数, 字节数)；不存在返回 (0, 0)"""
    files = 0
    size = 0
    if os.path.isfile(path):
        try:
            return 1, os.path.getsize(path)
        except OSError:
            return 0, 0
    for dirpath, _dirs, names in os.walk(path):
        for name in names:
            files += 1
            try:
                size += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return files, size


def _runtime_python(pack: str) -> str:
    """包内 CPython 解释器路径（三种常见布局）；找不到返回 "" """
    for rel in ("runtime/python/python.exe", "runtime/bin/python3", "runtime/python"):
        full = os.path.join(pack, "offline", rel)
        if os.path.isfile(full):
            return rel
    return ""


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    repo = os.path.abspath(args.repo or str(_REPO_ROOT))
    profile = str(args.profile).strip().lower()
    dest_root = os.path.abspath(args.dest or os.path.join(repo, "data", "exports", "takeaway"))
    name = str(args.name or "").strip() or "云枢-%s-%s" % (profile, datetime.now().strftime("%Y%m%d-%H%M"))

    # 条目：--items 是**完整选择**（列出的带走），否则用 profile 默认 + --exclude。
    # 给了 --items 就不再叠加旧的 --with-* 开关（两套口径同时用会互相覆盖）。
    items_arg = [x.strip() for x in str(args.items or "").split(",") if x.strip()]
    exclude_arg = [x.strip() for x in str(args.exclude or "").split(",") if x.strip()]
    try:
        if items_arg:
            sel = T.takeaway_resolve_selection(repo, profile, items=items_arg,
                                               tracked=None)
        else:
            sel = T.takeaway_resolve_selection(
                repo, profile, include_env=args.include_env, exclude=exclude_arg,
                with_audit=args.with_audit, with_lifetrace=args.with_lifetrace,
                with_health=args.with_health, with_replays=args.with_replays)
    except ValueError as exc:
        print("[takeaway] %s" % exc, file=sys.stderr)
        return 2

    summary = T.takeaway_summary(sel)
    # data/ 顶层归类闸：新增未归类名会被 data_rest **静默**带走 ⇒ 构建前先提示（目录见 catalog）
    gate = _cat.takeaway_data_gate(repo)
    if not gate["ok"]:
        if gate["baseline_error"]:
            print("[takeaway] 警告：data/ 顶层归类基线不可用：%s" % gate["baseline_error"])
        new_names = list(gate["unclassified"])
        if new_names:
            print("[takeaway] 警告：data/ 顶层有 %d 个未归类名会被 data_rest 兜底带走：%s"
                  % (gate["new_count"], "、".join(new_names[:15])))
            print("[takeaway] 处置：%s" % gate["hint"])
        if args.strict_data_classify:
            print("[takeaway] --strict-data-classify：data/ 顶层有未归类新增名 ⇒ 不构建",
                  file=sys.stderr)
            return 2
    if args.dry_run:
        payload = {"dry_run": True, **summary, "data_gate": gate,
                   "name": name, "dest": dest_root}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else
              _dry_text(summary, name, dest_root))
        return 0

    pack = os.path.join(dest_root, name)
    if os.path.isdir(pack):
        _force_rmtree(pack)  # 同名重建：dir 是我们自己的产物目录
    os.makedirs(pack, exist_ok=True)
    try:
        n_code = _copy_tree(repo, sel.code, pack, "app")
        n_docs = _copy_tree(repo, sel.docs, pack, "docs", strip="docs")
        # static/ 去掉前缀落到 <pack>/static/；同条目里的 templates/yunshu.html 必须保留仓库相对路径
        # （落到 <pack>/templates/…），否则 /chat 找不到入口 HTML（2026-12-09 实伤）。
        _static_only = [r for r in sel.static
                        if r == "static" or r.startswith("static/")]
        _static_extra = [r for r in sel.static if r not in _static_only]
        n_static = _copy_tree(repo, _static_only, pack, "static", strip="static")
        if _static_extra:
            n_static += _copy_tree(repo, _static_extra, pack, "")
        sqlite_bases = [r for r in sel.data if r.lower().endswith(SQLITE_SUFFIXES)]
        n_data = _copy_data(repo, sel.data, pack, sqlite_bases=sqlite_bases)
        print("[takeaway] 已复制 code=%d docs=%d static=%d data=%d" % (n_code, n_docs, n_static, n_data))
        # 入口 HTML 缺失 = 包"看起来有前端、实际打不开"（/chat 只回"工作台尚未构建"）：
        # 本机没跑过 npm run build:flask 时如实告警，别让用户在目标机上才发现。
        if "static" in (sel.items or {}) and not os.path.isfile(
                os.path.join(pack, "templates", "yunshu.html")):
            print("[takeaway] 警告：包里没有 templates/yunshu.html —— 目标机打开 /chat 会提示"
                  "「工作台尚未构建」。先在本机 cd yunshu-ui && npm run build:flask 再重新构建带走包。",
                  file=sys.stderr)
    except OSError:
        return 3

    # 界面 profile：写进**包内配置**（安装后原样保留）。clone 的前端会隐藏「观测/治理」两个桶。
    ui_profile_file = os.path.join(pack, "data", "ui_profile.json")
    os.makedirs(os.path.dirname(ui_profile_file), exist_ok=True)
    with open(ui_profile_file, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"profile": profile,
                   "note": "clone=隐藏观测/治理导航；full=全量"}, fh, ensure_ascii=False)
        fh.write("\n")

    # bundle：优先用服务端按「选中的分身」导出的 bundle；否则沿用仓库根 bundle.json（CLI 兼容）
    bundle_meta: Dict[str, object] = {"included": False}
    if args.bundle_json:
        try:
            with open(args.bundle_json, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            if not isinstance(payload, dict):
                raise ValueError("bundle 不是 JSON 对象")
        except (OSError, ValueError) as exc:
            print("[takeaway] bundle 不可读：%s" % exc, file=sys.stderr)
            return 2
        _copy(args.bundle_json, os.path.join(pack, "bundle.json"))
        bundle_meta = {"included": True, "source": "subagent"}
    else:
        for rel in sel.bundle:
            src = os.path.join(repo, rel)
            if os.path.isfile(src):
                _copy(src, os.path.join(pack, "bundle.json"))
                bundle_meta = {"included": True, "source": rel}
                break
    if profile == "clone" and not bundle_meta["included"]:
        print("[takeaway] 警告：clone 包里没有 bundle.json（目标机需自行新建分身）", file=sys.stderr)

    # .env：copy / rotate_token / skip
    env_meta: Dict[str, object] = {"action": sel.env_action, "reason": sel.env_reason}
    if sel.env_action != "skip":
        text = _read_env(repo)
        if sel.env_action == "rotate_token":
            text, token = T.takeaway_rotate_api_token(text)
            env_meta["rotated_token"] = token[:4] + "…（完整值只在包内 .env）"
        os.makedirs(os.path.join(pack, "env"), exist_ok=True)
        with open(os.path.join(pack, "env", ".env"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    # 离线依赖/运行时：按目录里勾选的离线条目决定复制哪些部件（老 CLI 不传 --items 时全带）
    offline_ids = [iid for iid in OFFLINE_PARTS if iid in sel.selection]
    parts: List[str] = []
    if offline_ids:
        for iid in offline_ids:
            parts.extend(OFFLINE_PARTS[iid])
        if not args.offline_pack_dir:
            # full 默认带依赖/运行时：CLI 也自动复用最新可用包（与服务端同口径）
            picked = pick_offline_pack(offline_ids, root=repo)
            if not picked:
                print("[takeaway] 勾选了离线依赖/运行时，但没有可用离线包：先构建一个"
                      "（要运行时用 --bundle-python）", file=sys.stderr)
                return 2
            args.offline_pack_dir = str(picked.get("path") or "")
            print("[takeaway] 自动复用离线包：%s" % picked.get("name"))
    elif args.offline_pack_dir and not items_arg:
        # 老 CLI（不传 --items）的兼容语义：给了离线包就"全带"
        parts = ["wheelhouse", "requirements.lock", "runtime"]
    if args.offline_pack_dir and "offline_wheelhouse" in offline_ids:
        gap = offline_pack_requirement_gap(args.offline_pack_dir, repo)
        if gap:
            print("[takeaway] 离线包缺 %d 个当前依赖（%s）：先重建离线包"
                  % (len(gap), "、".join(gap[:5])), file=sys.stderr)
            return 2
    try:
        offline = _copy_offline(str(args.offline_pack_dir or ""), pack, parts)
    except OSError as exc:
        print("[takeaway] 离线包复制失败：%s" % exc, file=sys.stderr)
        return 2
    if "runtime" in parts and not _runtime_python(pack):
        print("[takeaway] 声明了随包运行时但缺 offline/runtime 解释器：按半包失败", file=sys.stderr)
        return 2
    if "wheelhouse" in parts and not all(
            os.path.exists(os.path.join(pack, "offline", x))
            for x in ("wheelhouse", "requirements.lock")):
        print("[takeaway] 声明了离线依赖但缺 wheelhouse/requirements.lock：按半包失败", file=sys.stderr)
        return 2
    # manifest 按**实际复制的文件**给离线条目记账（勾选与产物逐项对得上）
    for iid in offline_ids:
        item = _cat.ITEM_BY_ID[iid]
        nfiles = 0
        nbytes = 0
        for part in OFFLINE_PARTS[iid]:
            a, b = _tree_stat(os.path.join(pack, "offline", part))
            nfiles += a
            nbytes += b
        sel.items[iid] = {"id": iid, "label": item.label, "group": item.group,
                          "files": nfiles, "bytes": int(nbytes),
                          "required": False, "risk": item.risk}

    # 清单 + 安装/启动脚本 + README
    all_files: List[str] = []
    for base, _dirs, files in os.walk(pack):
        for f in files:
            rel = os.path.relpath(os.path.join(base, f), pack).replace("\\", "/")
            all_files.append(rel)
    all_files = sorted(all_files)
    doc = T.takeaway_manifest(sel, root=pack, files=all_files,
                     dependencies={"offline": offline, "bundle": bundle_meta},
                     )
    doc["env"] = env_meta
    offline_bytes = int(sum(int(sel.items[iid]["bytes"]) for iid in offline_ids))
    doc["bytes"]["offline"] = offline_bytes
    doc["bytes"]["total"] = int(sel.total_bytes) + offline_bytes
    doc["ui"] = {"profile": profile}
    doc["runtime"] = {
        "embedded": bool(offline.get("embedded")),
        # 只有 Windows x64 的离线包会带 python.exe；其它平台如实标空
        "target": "windows-x64" if offline.get("embedded") else "",
        "python": _runtime_python(pack) if offline.get("embedded") else "",
    }
    doc["source"] = _worktree_state(repo)
    # 闸的结论随包走（谁打开 pack_manifest.json 都能看到"当时有没有未归类新增"）
    doc["data_gate"] = {k: gate[k] for k in
                        ("ok", "new_count", "counts", "unclassified",
                         "baseline", "baseline_error")}
    if doc["source"].get("note"):
        print("[takeaway] 注意：%s" % doc["source"]["note"], file=sys.stderr)
    with open(os.path.join(pack, "pack_manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    for fname, text in (("install.ps1", T.takeaway_installer_ps1(profile)),
                        ("install.sh", T.takeaway_installer_sh(profile)),
                        ("start.ps1", T.takeaway_start_ps1()),
                        ("start.sh", T.takeaway_start_sh()),
                        ("README.md", T.takeaway_readme_md(sel))):
        # 【.ps1 必须带 BOM】Windows PowerShell 5.1 对无 BOM 的 UTF-8 按本地码页（cp936）解码：
        # 中文提示会变成乱码并**吃掉引号** ⇒ 整个脚本 ParserError（2026-12-06 实伤，
        # 第一次真跑 install.ps1 就炸）。utf-8-sig 对 pwsh 7 也无害。
        enc = "utf-8-sig" if fname.endswith(".ps1") else "utf-8"
        with open(os.path.join(pack, fname), "w", encoding=enc, newline="\n") as fh:
            fh.write(text)

    print("[takeaway] 目录已生成：%s（%d 个文件，%s）"
          % (pack, len(all_files), _human(sel.total_bytes)))

    if not args.no_tar:
        out = os.path.join(dest_root, name + ".tar.gz")
        with tarfile.open(out, "w:gz") as tar:
            tar.add(pack, arcname=name)
        print("[takeaway] 已打包：%s（%s）" % (out, _human(os.path.getsize(out))))
    print("[takeaway] %s" % DONE_MARKER)
    if args.json:
        print(json.dumps({"ok": True, "name": name, "pack": pack,
                          "summary": summary, "manifest": doc},
                         ensure_ascii=False, indent=2))
    return 0


def _dry_text(summary: Dict[str, object], name: str, dest: str) -> str:
    b = summary.get("bytes") or {}
    c = summary.get("counts") or {}
    excluded = summary.get("excluded") or {}
    items = summary.get("items") or []
    lines = [
        "[takeaway] dry-run  name=%s  dest=%s" % (name, dest),
        "  profile : %s（%s）" % (summary.get("profile"), summary.get("label")),
        "  code    : %4d 个文件  %s" % (c.get("code", 0), _human(int(b.get("code") or 0))),
        "  docs    : %4d 个文件  %s" % (c.get("docs", 0), _human(int(b.get("docs") or 0))),
        "  static  : %4d 个文件  %s" % (c.get("static", 0), _human(int(b.get("static") or 0))),
        "  data    : %4d 个文件  %s" % (c.get("data", 0), _human(int(b.get("data") or 0))),
        "  total   : %s" % _human(int(b.get("total") or 0)),
        "  env     : %s" % summary.get("env_action"),
    ]
    if items:
        lines.append("  条目（%d 个）：" % len(items))
        for it in items:
            lines.append("    - %-16s %7s  %s%s" % (
                it.get("id"), _human(int(it.get("bytes") or 0)),
                "必须  " if it.get("required") else "可选  ",
                it.get("label")))
    not_selected = summary.get("excluded_items") or {}
    if not_selected:
        lines.append("  未包含的条目（%d 个）：" % len(not_selected))
        for iid, why in list(not_selected.items())[:12]:
            lines.append("    - %s（%s）" % (iid, why))
        if len(not_selected) > 12:
            lines.append("    … 其余 %d 个见 manifest" % (len(not_selected) - 12))
    if excluded:
        lines.append("  不带（路径 %d 项）：" % len(excluded))
        for k, v in list(excluded.items())[:12]:
            lines.append("    - %s（%s）" % (k, v))
        if len(excluded) > 12:
            lines.append("    … 其余 %d 项见 manifest" % (len(excluded) - 12))
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
