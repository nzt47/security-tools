"""两种「带走」包的内容清单与安装契约（2026-12-05）

## 为什么需要它（现状的缺口）

工作台里有两个"能带走"的东西，但都不是「带走一个云枢」：

| 东西 | 入口 | 实际内容 |
|---|---|---|
| 离线包 `*.tar.gz` | 分身 → 行操作「构建」 | `bundle.json`（一个分身的身份/技能/主题）+ wheelhouse + 安装脚本 + 可选 CPython。**不含云枢代码、不含 .env、不含任何 data** |
| 带走 / 自复制 | 分身 → 第 3 视图 | 只是把同一个 `bundle.json` 导出成文本再导入。**不产生文件包** |

于是"到新机器上还能像这台一样工作"这件事只有口头承诺。本模块把 Owner 2026-12-05 的两种诉求
固化成**可构建、可校验、可复现**的两种 profile：

- `full`（母体完全无缺迁移）：代码 + 前端产物 + 文档 + 环境（.env，**默认带**）+ 运行期数据
  （设置/技能/会话/记忆/审计…）+ **离线依赖与 CPython 运行时（默认带）**。
  目标：**新机器装完就是这一台**——除了跑一次安装脚本，不再装/配别的东西。
- `clone`（分身包）：代码 + 前端产物 + 最小数据骨架 + **轮换过令牌的 .env** + 一个分身 bundle。
  目标：**解压安装后能独立完成某类工作**；不带历史（会话/审计/lifetrace），导航里的观测/治理可不要。

## 设计取舍（都写进 manifest，不靠"记得"）

- **显式白名单，不按目录全量拷**：`data/` 里既有运行期状态也有 300 MB 的日志/回放/截图噪声；
  按规则表选，每一条都能被用例断言（"该带的一个不少、不该带的一个不多"）。
- **.env 默认不带走**：它含密钥。`full` 必须显式 `include_env=True`；`clone` 走 `rotate_env()`，
  只轮换 `FLASK_API_TOKEN`（保留模型/通道密钥，否则新环境根本跑不起来），并在 manifest 里写明。
- **运行时/依赖来自已构建的离线包**（`offline/` 目录）：本模块不联网、不装包；没有离线包时
  如实标注 `dependencies.embedded=False`，安装脚本会提示目标机需要联网装依赖。
- **安装脚本先备份再落盘**，并且**只覆盖同名文件**（不做删除），避免把目标机现有 data 抹掉。
- 纯标准库；不 import Flask / app_server。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from agent.subagent import takeaway_catalog as _cat

__all__ = [
    "PROFILES",
    "PROFILE_LABELS",
    "TakeawaySelection",
    "takeaway_env_action",
    "takeaway_rotate_api_token",
    "takeaway_resolve_selection",
    "takeaway_manifest",
    "takeaway_installer_ps1",
    "takeaway_installer_sh",
    "takeaway_start_ps1",
    "takeaway_start_sh",
    "takeaway_readme_md",
]

#: 两种打包口径
PROFILES: Tuple[str, ...] = ("full", "clone")
PROFILE_LABELS: Dict[str, str] = {
    "full": "母体完全无缺迁移",
    "clone": "分身包",
}

#: 内容目录是**单一真源**（条目 / 默认集 / 校验都在 takeaway_catalog）
#: 本模块只负责：按条目选文件 → 装成 TakeawaySelection → 写 manifest。
_CODE_EXCLUDE = _cat.CODE_EXCLUDE
# DATA_NEVER 不在这里做快照：一键处理会在运行中追加条目，快照会让本次构建看不到新规则。


@dataclass
class TakeawaySelection:
    """一个 profile 的选取结果（相对路径 + 字节数 + 说明）"""

    profile: str
    code: List[str] = field(default_factory=list)
    docs: List[str] = field(default_factory=list)
    data: List[str] = field(default_factory=list)
    static: List[str] = field(default_factory=list)
    bundle: List[str] = field(default_factory=list)
    env_action: str = "skip"          # skip | copy | rotate_token
    env_reason: str = ""
    items: Dict[str, Dict[str, object]] = field(default_factory=dict)
    selection: List[str] = field(default_factory=list)
    excluded_items: Dict[str, str] = field(default_factory=dict)
    excluded: Dict[str, str] = field(default_factory=dict)
    bytes_code: int = 0
    bytes_docs: int = 0
    bytes_data: int = 0
    bytes_static: int = 0

    @property
    def total_bytes(self) -> int:
        return self.bytes_code + self.bytes_docs + self.bytes_data + self.bytes_static

    def counts(self) -> Dict[str, int]:
        return {
            "code": len(self.code), "docs": len(self.docs), "data": len(self.data),
            "static": len(self.static), "bundle": len(self.bundle),
        }


# ── 文件系统助手（实现在 takeaway_catalog，这里保留同名薄封装）──────────
# 【为什么留薄封装】本模块的公开行为不变；把 git 遍历/目录展开收进目录层后，
# 只有一处实现（口径 §21「单一真源」），这里只是让老调用点不用改。

def _norm(path: str) -> str:
    return _cat._norm(path)


def _is_excluded(rel: str, prefixes: Iterable[str]) -> bool:
    return _cat._is_excluded(rel, prefixes)


def _walk_files(root: str, rel_dir: str,
                skip_dirs: Sequence[str] = ()) -> List[str]:
    return _cat._walk_files(root, rel_dir, skip_dirs)


def _tracked_files(root: str) -> List[str]:
    return _cat.tracked_files(root)


def _size(root: str, rels: Sequence[str]) -> int:
    return _cat._size(root, rels)


def _exists(root: str, rel: str) -> bool:
    return _cat._exists(root, rel)


def _expand(root: str, rels: Sequence[str]) -> List[str]:
    """把「文件或目录」展开成文件清单（目录递归；保留入参顺序）"""
    out: List[str] = []
    for rel in rels:
        out.extend(_cat._expand(root, _norm(rel)))
    return sorted(set(out))


def takeaway_env_action(profile: str, include_env: bool) -> Tuple[str, str]:
    """返回 (动作, 理由)；动作 ∈ skip / copy / rotate_token"""
    if profile not in PROFILES:
        raise ValueError("未知 profile: %r（只支持 full / clone）" % (profile,))
    if not include_env:
        return "skip", "未显式开启：.env 含密钥，默认不带走（目标机自己配）"
    if profile == "full":
        return "copy", "母体迁移：原样带走 .env（含密钥，仅离线介质）"
    return "rotate_token", "分身包：保留模型/通道密钥，但轮换 FLASK_API_TOKEN"


def takeaway_rotate_api_token(env_text: str, *, new_token: Optional[str] = None) -> Tuple[str, str]:
    """把 .env 里的 FLASK_API_TOKEN 换成一个新随机值（其它行逐字保留）

    Returns:
        (新文本, 新令牌)。原文件没有该键时**追加**（目标机至少要有一个令牌，
        否则 `require_token` 保护的路由全部不可用）。
    """
    token = str(new_token or secrets.token_hex(16))
    text = str(env_text or "")
    pattern = re.compile(r"(?m)^\s*(?:#\[unlocked\]\s*)?FLASK_API_TOKEN\s*=.*$")
    if pattern.search(text):
        text = pattern.sub("FLASK_API_TOKEN=" + token, text, count=1)
    else:
        if text and not text.endswith("\n"):
            text += "\n"
        text += "FLASK_API_TOKEN=" + token + "\n"
    return text, token


def takeaway_resolve_selection(repo_root: str, profile: str, *,
                      items: Optional[object] = None,
                      exclude: Optional[Sequence[str]] = None,
                      include_env: Optional[bool] = None,
                      with_audit: Optional[bool] = None,
                      with_lifetrace: Optional[bool] = None,
                      with_health: Optional[bool] = None,
                      with_replays: Optional[bool] = None,
                      tracked: Optional[Sequence[str]] = None) -> TakeawaySelection:
    """按「内容目录」选文件（纯函数：只读文件系统，不写不联网）

    Args:
        repo_root: 仓库根（读 git ls-files 与 data/ 现状）
        profile: full / clone
        items: 条目选择（{id: bool} 逐项覆盖 / id 列表=完整选择 / None=profile 默认）
        exclude: 要排除的条目 id（必选项 ⇒ SelectionError，不是静默忽略）
        include_env / with_audit / with_lifetrace / with_health / with_replays:
            **兼容旧调用方**的布尔开关；None = 用目录里的默认值。
            （CLI 与后台构建现在都走 items，这几个只为老脚本/老用例保留）
        tracked: 测试注入用（缺省读 git ls-files）

    Raises:
        SelectionError: 未知 profile / 未知条目 / 试图取消必选项。
    """
    key = _cat._check_profile(profile)
    root = os.path.abspath(repo_root)
    chosen = _cat.normalize_selection(key, items=items, exclude=exclude)
    for iid, flag in (("env", include_env), ("audit", with_audit),
                      ("lifetrace", with_lifetrace), ("health", with_health),
                      ("replays", with_replays)):
        if flag is not None:
            chosen[iid] = bool(flag)

    files = [_norm(x) for x in (tracked if tracked is not None else _tracked_files(root))]

    sel = TakeawaySelection(profile=key)
    sel.selection = [i.id for i in _cat.ITEMS if chosen.get(i.id)]
    action, reason = takeaway_env_action(key, bool(chosen.get("env")))
    sel.env_action, sel.env_reason = action, reason

    # ── 密钥类文件**绝不当代码带走**（.env 只走 env 条目） ──
    for raw in files:
        rel = _norm(raw)
        if _cat.is_secret_path(rel):
            if not chosen.get("env") or rel != ".env":
                sel.excluded[rel] = "密钥文件：只按「环境变量（.env）」条目处理"
        elif rel == ".secure_config.json":
            sel.excluded[rel] = "密钥/安全配置：不随代码带走"

    code_assign = _cat.assign_tracked(files, section="code")
    docs_assign = _cat.assign_tracked(files, section="docs")

    for item in _cat.ITEMS:
        if not chosen.get(item.id):
            continue
        # ── .env：不进 app/，由构建脚本写到包内 env/.env ──
        if item.source == _cat.SOURCE_ENV:
            present = _exists(root, ".env")
            sel.items[item.id] = _item_entry(item, [".env"] if present else [],
                                             _size(root, [".env"]) if present else 0)
            continue
        # ── 离线包内容：仓库根通常没有 offline/；由构建脚本从选中的离线包复制后补条目 ──
        if item.source == _cat.SOURCE_OFFLINE:
            continue
        # ── data/ 兜底：未被任何条目认领、也不是噪声的 data/ 文件（full 默认带）──
        if item.id == "data_rest":
            rest = _cat.data_rest_files(root)
            sel.data.extend(rest)
            sel.items[item.id] = _item_entry(item, rest, _size(root, rest))
            continue
        # ── 跟踪文件（代码 / 前端源码 / 文档）──
        if item.source == _cat.SOURCE_TRACKED:
            rels = docs_assign.get(item.id, []) if item.group == "docs" \
                else code_assign.get(item.id, [])
            if item.group == "docs":
                sel.docs.extend(rels)
            else:
                sel.code.extend(rels)
            sel.items[item.id] = _item_entry(item, rels, _size(root, rels))
            continue
        # ── 分身身份：优先仓库根 bundle.json ──
        if item.id == "bundle":
            picked = ""
            for rel in item.globs:
                if _exists(root, rel):
                    picked = rel
                    break
            sel.bundle = [picked] if picked else []
            sel.items[item.id] = _item_entry(item, [picked] if picked else [],
                                             _size(root, [picked]) if picked else 0)
            continue
        # ── 运行期数据 / 前端产物：按路径展开 ──
        found: List[str] = []
        for rel in item.globs:
            if _is_excluded(rel, _cat.DATA_NEVER):
                sel.excluded[_norm(rel)] = "按口径不带（日志/回放/导出/临时）"
                continue
            if not _exists(root, rel):
                sel.excluded[_norm(rel)] = "本机不存在"
                continue
            found.extend(_expand(root, [rel]))
        unique = sorted(set(found))
        if item.id == "static":
            sel.static = unique
        else:
            sel.data.extend(unique)
        sel.items[item.id] = _item_entry(item, unique, _size(root, unique))

    # ── 未选中的条目：写进 manifest 的「包里没有什么」 ──
    for item in _cat.ITEMS:
        if chosen.get(item.id):
            continue
        reason = _not_selected_reason(key, item)
        sel.excluded_items[item.id] = reason
        for rel in item.globs:
            if str(rel).strip() == "*":
                continue
            sel.excluded.setdefault(_norm(rel), reason)
    for rel in _cat.DATA_NEVER:
        if _exists(root, rel):
            sel.excluded.setdefault(_norm(rel), "按口径不带（日志/回放/导出/临时）")

    sel.code = sorted(set(sel.code))
    sel.docs = sorted(set(sel.docs))
    sel.data = sorted(set(sel.data))
    sel.static = sorted(set(sel.static))
    sel.bytes_code = _size(root, sel.code)
    sel.bytes_docs = _size(root, sel.docs)
    sel.bytes_data = _size(root, sel.data)
    sel.bytes_static = _size(root, sel.static)
    return sel


def _item_entry(item: "_cat.CatalogItem", rels: Sequence[str], nbytes: int) -> Dict[str, object]:
    """manifest / 摘要里的一条「实际包含的条目」"""
    return {
        "id": item.id, "label": item.label, "group": item.group,
        "files": len(rels), "bytes": int(nbytes),
        "required": bool(item.required), "risk": item.risk,
    }


def _not_selected_reason(profile: str, item: "_cat.CatalogItem") -> str:
    """没带这个条目的原因（写进 manifest.excluded，用户能看懂）"""
    if item.id == "env" and item.source == _cat.SOURCE_ENV:
        return "含 .env 明文：未勾选（勾选才会打进包）"
    if item.id == "data_rest":
        return "未勾选（full 的兜底条目：不勾会漏掉未列出的 data/ 状态）"
    if item.source == _cat.SOURCE_OFFLINE:
        return "离线依赖：默认不带（勾选后要选一个已构建的离线包）"
    if profile == "clone" and item.default_full and not item.default_clone:
        return "clone 不带（只随母体迁移）"
    if item.risk == "large":
        return "未勾选（大件默认不带）"
    return "未勾选（可选条目）"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def takeaway_manifest(sel: TakeawaySelection, *, root: str = "",
             files: Optional[Sequence[str]] = None,
             built_at: Optional[str] = None,
             dependencies: Optional[Mapping[str, object]] = None,
             max_checksums: int = 20000) -> Dict[str, object]:
    """包清单（profile / 内容 / 排除项 / 校验和 / 密钥声明 / 安装契约）

    `checksums` 逐文件 sha256；超过 `max_checksums` 时截断并置
    `checksums_truncated=True`（**如实标注**，不假装全量校验过）。
    """
    file_list = list(files or [])
    checksums: Dict[str, str] = {}
    truncated = len(file_list) > max(0, int(max_checksums))
    if root:
        for rel in file_list[:max(0, int(max_checksums))]:
            try:
                checksums[rel] = _sha256_file(os.path.join(root, rel))
            except OSError:
                continue
    return {
        "format": "yunshu.takeaway.v1",
        "profile": sel.profile,
        "profile_label": PROFILE_LABELS.get(sel.profile, sel.profile),
        "built_at": built_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "counts": sel.counts(),
        "bytes": {
            "code": sel.bytes_code, "docs": sel.bytes_docs,
            "data": sel.bytes_data, "static": sel.bytes_static,
            "total": sel.total_bytes,
        },
        "env": {"action": sel.env_action, "reason": sel.env_reason},
        # 实际包含 / 未包含的**条目**（UI 的勾选与产物逐项对得上，不用靠"记得"）
        "items": {
            "format": "yunshu.takeaway.items.v1",
            "included": [dict(sel.items[iid]) for iid in sel.selection if iid in sel.items],
            "excluded": [
                {"id": iid, "label": _cat.ITEM_BY_ID[iid].label, "reason": why}
                for iid, why in sel.excluded_items.items() if iid in _cat.ITEM_BY_ID
            ],
        },
        "secrets": {
            "contains_secrets": sel.env_action in ("copy", "rotate_token"),
            "note": ("包内含 .env（密钥）；只应经离线介质传递，不要上传到任何在线位置"
                     if sel.env_action != "skip" else
                     "包内不含 .env；目标机需自行配置密钥（至少 FLASK_API_TOKEN）"),
        },
        "dependencies": dict(dependencies or {}),
        "excluded": dict(sorted(sel.excluded.items())),
        "checksums": checksums,
        "checksums_truncated": truncated,
        "install": {
            "windows": "install.ps1（先备份目标 data，再覆盖；然后 start.ps1）",
            "posix": "install.sh（同上）",
            "start": "start.ps1 / start.sh：拉起 app_server 并打开工作台",
        },
    }


def takeaway_installer_ps1(profile: str) -> str:
    label = PROFILE_LABELS.get(profile, profile)
    return r"""# 云枢「%s」安装脚本（由 scripts/build_takeaway_pack.py 生成）
# 口径：只覆盖同名文件、不删除目标机文件；先备份 data 与 .env。
# 【布局】包内 app/ 是代码根：安装时把 app/ 的内容铺到**目标根目录**（不是 target/app/），
#         这样 target 根下就有 app_server.py；data/ docs/ static/ 仍按目录整份合并。
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
# 可选开关：-NoServiceTask（不注册 YunshuWorkbench 计划任务）
$NoServiceTask = $false
$posArgs = @()
foreach ($a in $args) {
  if ($a -eq '-NoServiceTask') { $NoServiceTask = $true } else { $posArgs += $a }
}
$target = if ($posArgs.Count -ge 1) { $posArgs[0] } else { Join-Path (Get-Location) 'yunshu' }
Write-Host "[takeaway] profile=%s -> $target"
New-Item -ItemType Directory -Force -Path $target | Out-Null

# ── 1) 备份目标机已有的 data / .env（存在才备份） ──
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
if (Test-Path (Join-Path $target 'data')) {
  Copy-Item (Join-Path $target 'data') (Join-Path $target "data.bak-$stamp") -Recurse -Force
  Write-Host "[takeaway] 已备份 data -> data.bak-$stamp"
}
if (Test-Path (Join-Path $target '.env')) {
  Copy-Item (Join-Path $target '.env') (Join-Path $target ".env.bak-$stamp") -Force
  Write-Host "[takeaway] 已备份 .env -> .env.bak-$stamp"
}

# ── 2) 代码：app/ 的内容铺到目标根（Get-ChildItem -Force：星号通配会漏掉 dotfile） ──
$appSrc = Join-Path $here 'app'
if (Test-Path $appSrc) {
  Get-ChildItem -LiteralPath $appSrc -Force | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $target -Recurse -Force
  }
  Write-Host "[takeaway] 已安装 app/ 内容 -> $target"
}

# ── 3) 数据 / 文档 / 前端产物：整份目录合并（覆盖同名，不删除） ──
foreach ($part in @('data', 'docs', 'static')) {
  $src = Join-Path $here $part
  if (Test-Path $src) {
    New-Item -ItemType Directory -Force -Path (Join-Path $target $part) | Out-Null
    Copy-Item $src $target -Recurse -Force
    Write-Host "[takeaway] 已安装 $part"
  }
}
# ── 3.1) 保留目标机已有的交接队列（2026-12-15 口径：旧包不得覆盖较新的 handoff_next） ──
$bakHandoff = Join-Path $target ("data.bak-$stamp\handoff_next.json")
if (Test-Path $bakHandoff) {
  Copy-Item $bakHandoff (Join-Path $target 'data\handoff_next.json') -Force
  Write-Host '[takeaway] 已保留目标机原有 data/handoff_next.json（不被包内交接队列覆盖）'
}
$envFile = Join-Path $here 'env\.env'
if (Test-Path $envFile) {
  Copy-Item $envFile (Join-Path $target '.env') -Force
  Write-Host "[takeaway] 已安装 .env（密钥文件，注意保管）"
}

# ── 4) 依赖（有离线 wheelhouse 才装；没有就提示） ──
$py = Join-Path $here 'offline\runtime\python\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
$lock = Join-Path $here 'offline\requirements.lock'
if (Test-Path $lock) {
  & $py -m pip install --no-index --find-links (Join-Path $here 'offline\wheelhouse') -r $lock
} else {
  Write-Host '[takeaway] 包里没有离线依赖（offline/ 缺失）：目标机需联网装 requirements.txt'
}

# ── 5) 自检：入口必须落在目标根（否则如实失败） ──
if (-not (Test-Path (Join-Path $target 'app_server.py'))) {
  Write-Host '[takeaway] 安装后目标根没有 app_server.py：包不完整（如实失败）' -ForegroundColor Red
  exit 1
}
# ── 6) 随包运行时自检：清单声明 runtime.embedded 就必须真有解释器（半包不假装可用） ──
$manifestPath = Join-Path $here 'pack_manifest.json'
if (Test-Path $manifestPath) {
  $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
  if ($manifest.runtime -and $manifest.runtime.embedded -eq $true) {
    if (-not (Test-Path (Join-Path $here 'offline\runtime\python\python.exe'))) {
      Write-Host '[takeaway] 清单声明随包 CPython，但包内没有 offline\runtime\python\python.exe：半包（如实失败）' -ForegroundColor Red
      exit 1
    }
    Write-Host '[takeaway] 随包运行时自检通过'
  }
}
# ── 7) 看护计划任务（需管理员；失败不影响本机启动，如实提示） ──
if (-not $NoServiceTask) {
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  if ($isAdmin) {
    & $py (Join-Path $target 'scripts\service_install.py') --install
    if ($LASTEXITCODE -ne 0) {
      Write-Host '[takeaway] 计划任务注册失败（不影响手动启动；可稍后重试）' -ForegroundColor Yellow
    }
  } else {
    Write-Host '[takeaway] 当前不是管理员：跳过 YunshuWorkbench 计划任务注册。' -ForegroundColor Yellow
    Write-Host '  要开机/崩溃自动拉起：以管理员重跑本脚本，或手动执行：'
    Write-Host "  & '$py' (Join-Path '$target' 'scripts\service_install.py') --install"
  }
}
Write-Host "[takeaway] 完成。启动：.\start.ps1 $target"
""" % (label, profile)


def takeaway_installer_sh(profile: str) -> str:
    label = PROFILE_LABELS.get(profile, profile)
    return r"""#!/usr/bin/env sh
# 云枢「%s」安装脚本（由 scripts/build_takeaway_pack.py 生成）
# 口径：只覆盖同名文件、不删除目标机文件；先备份 data 与 .env。
# 【布局】包内 app/ 是代码根：安装时把 app/ 的内容铺到**目标根**（不是 target/app/），
#         这样 target 根下就有 app_server.py；data/ docs/ static/ 仍按目录整份合并。
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target="$1"
[ -n "$target" ] || target="$PWD/yunshu"
echo "[takeaway] profile=%s → $target"
mkdir -p "$target"
stamp=$(date +%%Y%%m%%d-%%H%%M%%S)
[ -d "$target/data" ] && cp -a "$target/data" "$target/data.bak-$stamp" && echo "[takeaway] 已备份 data"
[ -f "$target/.env" ] && cp -a "$target/.env" "$target/.env.bak-$stamp" && echo "[takeaway] 已备份 .env"
if [ -d "$here/app" ]; then
  cp -a "$here/app/." "$target/"
  echo "[takeaway] 已安装 app/ 内容 → $target"
fi
for part in data docs static; do
  if [ -e "$here/$part" ]; then
    mkdir -p "$target/$part"
    cp -a "$here/$part/." "$target/$part/" 2>/dev/null || true
  fi
done
# 2026-12-15 口径：旧包不得覆盖目标机已有的交接队列；备份里的新版原样保留
if [ -f "$target/data.bak-$stamp/handoff_next.json" ]; then
  cp -a "$target/data.bak-$stamp/handoff_next.json" "$target/data/handoff_next.json"
  echo "[takeaway] 已保留目标机原有 data/handoff_next.json（不被包内交接队列覆盖）"
fi
[ -f "$here/env/.env" ] && cp -a "$here/env/.env" "$target/.env" && echo "[takeaway] 已安装 .env"
py="$here/offline/runtime/python/python.exe"
[ -x "$py" ] || py=python3
if [ -f "$here/offline/requirements.lock" ]; then
  "$py" -m pip install --no-index --find-links "$here/offline/wheelhouse" -r "$here/offline/requirements.lock"
else
  echo "[takeaway] 包里没有离线依赖（offline/ 缺失）：目标机需联网装 requirements.txt"
fi
if [ ! -f "$target/app_server.py" ]; then
  echo "[takeaway] 安装后目标根没有 app_server.py：包不完整（如实失败）" >&2
  exit 1
fi
# 随包运行时自检：清单声明 runtime.embedded 就必须真有解释器（半包不假装可用）
if [ -f "$here/pack_manifest.json" ] && grep -q '"embedded": true' "$here/pack_manifest.json"; then
  if [ ! -x "$here/offline/runtime/python/python.exe" ] && [ ! -x "$here/offline/runtime/bin/python3" ]; then
    echo "[takeaway] 清单声明随包 CPython，但包内没有解释器：半包（如实失败）" >&2
    exit 1
  fi
  echo "[takeaway] 随包运行时自检通过"
fi
echo "[takeaway] 完成。启动：sh start.sh $target"
""" % (label, profile)


def takeaway_start_ps1() -> str:
    return r"""# 云枢启动脚本（由 scripts/build_takeaway_pack.py 生成）
# 用法：.\start.ps1 D:\yunshu   （先跑 .\install.ps1 D:\yunshu）
# 【首跑自检 2026-12-06】后台拉起 app_server → 轮询 /api/health（带 .env 令牌）→ 打开工作台
#   → 等进程结束。180s 未就绪或进程提前退出 ⇒ 打印日志尾巴并 exit 1（不假装启动成功）。
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = if ($args.Count -ge 1) { $args[0] } else { Split-Path -Parent $here }
if (-not (Test-Path (Join-Path $target 'app_server.py'))) {
  Write-Host "[takeaway] $target 里没有 app_server.py：先运行 .\install.ps1 $target" -ForegroundColor Red
  exit 1
}
$py = Join-Path $here 'offline\runtime\python\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

# .env 里的令牌（健康检查用；没有也照探，只是可能 401）
$token = ''
$envFile = Join-Path $target '.env'
if (Test-Path $envFile) {
  foreach ($line in Get-Content -LiteralPath $envFile) {
    if ($line -match '^\s*FLASK_API_TOKEN\s*=\s*(.+)$') {
      $token = $matches[1].Trim().Trim('"').Trim("'")
      break
    }
  }
}

# 【2026-12-09】5678 是固定端口（app_server.py 写死）：**母体与分身、两个分身之间都不能同时跑**。
# 旧版直接起进程再探 /api/health —— 端口被另一个实例占着时探到的是**别人的** 200，
# 于是"首跑自检通过"却打开别人的工作台；更糟：app_server 的端口守卫会**杀掉**旧实例来抢端口。
# 这里先看端口是否已被占：占了就明确报错退出（绝不顶掉别人）；起来后再用 /api/version 的
# process.pid 证明"这个 200 是我拉起的进程"，不是别人的。
$busy = $false
try {
  # 用"谁在 LISTEN"判占用（比 TcpClient 探测稳：连接被拒/超时不会把占用误判成空闲）
  $busy = [bool](Get-NetTCPConnection -State Listen -LocalPort 5678 -ErrorAction Stop | Select-Object -First 1)
} catch { $busy = $false }
if ($busy) {
  Write-Host '[takeaway] 5678 已被另一个云枢实例占用（母体或另一个分身）。同一台机器上只能跑一个：' -ForegroundColor Red
  Write-Host '           先停掉那个实例（它自己的窗口 Ctrl+C，或任务管理器结束对应 python.exe），再启动本实例。' -ForegroundColor Red
  exit 2
}

$logDir = Join-Path $target 'data\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'start.log'
Write-Host "[takeaway] 启动 $target（$py app_server.py；日志 $logFile）"
$proc = Start-Process -FilePath $py -ArgumentList 'app_server.py' -WorkingDirectory $target -RedirectStandardOutput $logFile -RedirectStandardError ($logFile + '.err') -PassThru -WindowStyle Hidden

$ready = $false
for ($i = 0; $i -lt 90; $i++) {
  Start-Sleep -Seconds 2
  if ($proc.HasExited) { break }
  try {
    $headers = @{}
    if ($token) { $headers['X-API-Token'] = $token }
    # 先证明"是我"：/api/version 里的 process.pid 必须等于 $proc.Id。
    # 没有令牌时退一步只看 /api/health（端口已确认没被别人占，误判风险可接受）。
    if ($token) {
      $ver = Invoke-RestMethod -Uri 'http://127.0.0.1:5678/api/version' -Headers $headers -TimeoutSec 5
      $servedPid = $ver.data.process.pid
      if ($servedPid -and ([int]$servedPid -eq [int]$proc.Id)) { $ready = $true; break }
    } else {
      $resp = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:5678/api/health' -Headers $headers -TimeoutSec 5
      if ($resp.StatusCode -eq 200) { $ready = $true; break }
    }
  } catch { }
}
if (-not $ready) {
  Write-Host '[takeaway] 首跑自检失败：180s 内没有等到"本进程"在 5678 上提供 /api/version（依赖缺失 / 启动报错 / 见日志）' -ForegroundColor Red
  if (Test-Path $logFile) { Get-Content -LiteralPath $logFile -Tail 20 | ForEach-Object { Write-Host "  | $_" } }
  if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
  exit 1
}
Write-Host '[takeaway] 首跑自检通过（/api/health 200）'
Start-Process 'http://127.0.0.1:5678/chat'
Wait-Process -Id $proc.Id
"""


def takeaway_start_sh() -> str:
    return r"""#!/usr/bin/env sh
# 云枢启动脚本（由 scripts/build_takeaway_pack.py 生成）
# 【首跑自检 2026-12-06】后台拉起 app_server → 轮询 /api/health（带 .env 令牌，curl 缺失时用包内 python）
#   → 打开工作台 → wait。180s 未就绪或进程提前退出 ⇒ 打印日志尾巴并 exit 1。
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target="$1"
[ -n "$target" ] || target="$(dirname "$here")"
if [ ! -f "$target/app_server.py" ]; then
  echo "[takeaway] $target 里没有 app_server.py：先运行 sh install.sh $target" >&2
  exit 1
fi
py="$here/offline/runtime/python/python.exe"
[ -x "$py" ] || py=python3
token=''
if [ -f "$target/.env" ]; then
  token=$(sed -n 's/^[[:space:]]*FLASK_API_TOKEN[[:space:]]*=[[:space:]]*//p' "$target/.env" | head -n 1 | tr -d '"')
fi
# 【2026-12-09】5678 固定端口：母体 / 分身不能同时跑。旧版直接起进程再探 /api/health，
# 端口被别的实例占着时探到的是**别人的** 200（还会触发端口守卫杀掉旧实例）。这里先判占用。
if "$py" -c "import socket,sys; s=socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1',5678))==0 else 1)" 2>/dev/null; then
  echo "[takeaway] 5678 已被另一个云枢实例占用（母体或另一个分身）。同一台机器上只能跑一个：" >&2
  echo "           先停掉那个实例（它自己的窗口 Ctrl+C），再启动本实例。" >&2
  exit 2
fi
mkdir -p "$target/data/logs"
log="$target/data/logs/start.log"
echo "[takeaway] 启动 $target（$py app_server.py；日志 $log）"
cd "$target"
"$py" app_server.py >"$log" 2>&1 &
pid=$!
ready=0
i=0
while [ "$i" -lt 90 ]; do
  sleep 2
  i=$((i + 1))
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  # 证明"这个 200 是我"：/api/version 的 process.pid 必须等于我们拉起的 $pid
  if "$py" -c "import json,sys,urllib.request; req=urllib.request.Request('http://127.0.0.1:5678/api/version', headers={'X-API-Token': sys.argv[1]}); d=json.load(urllib.request.urlopen(req, timeout=5)); sys.exit(0 if int(d['data']['process']['pid'])==int(sys.argv[2]) else 1)" "$token" "$pid" 2>/dev/null; then ready=1; break; fi
done
if [ "$ready" -ne 1 ]; then
  echo "[takeaway] 首跑自检失败：180s 内没有等到本进程在 5678 上提供 /api/version（依赖缺失 / 启动报错 / 见日志）" >&2
  tail -n 20 "$log" 2>/dev/null || true
  kill "$pid" 2>/dev/null || true
  exit 1
fi
echo "[takeaway] 首跑自检通过（/api/health 200）"
if command -v xdg-open >/dev/null 2>&1; then xdg-open http://127.0.0.1:5678/chat >/dev/null 2>&1 || true; fi
wait "$pid"
"""


def takeaway_readme_md(sel: TakeawaySelection) -> str:
    label = PROFILE_LABELS.get(sel.profile, sel.profile)
    env_line = {
        "copy": "包含 `.env`（**含密钥**，只走离线介质）",
        "rotate_token": "包含 `.env`（模型密钥保留，`FLASK_API_TOKEN` 已轮换）",
        "skip": "不含 `.env`：目标机需自行配置（至少 `FLASK_API_TOKEN`）",
    }.get(sel.env_action, "")
    if sel.profile == "full":
        scope = ("装完即等价于原机：设置/技能/会话/记忆/知识都在；默认带 .env、离线依赖与 CPython 运行时，"
                 "跑一次 install 就能启动；lifetrace/health/replay 等大件按需再勾")
    else:
        scope = ("装完是一个**能干活的独立实例**：有代码、前端、依赖与最小数据骨架；"
                 "不带会话历史/审计链/lifetrace；导航里的观测与治理可以不要")
    return """# 云枢 · %s 包

%s。

## 包内结构

```
app/          代码（agent / plugins / scripts / yunshu-ui 源 / config.yaml …）
              ——安装时内容铺到目标根（target 根下就有 app_server.py），不是 target/app/
static/       已构建的前端产物（工作台直接可用）
templates/    前端**入口 HTML**（yunshu.html）：/chat 读它；缺了只会提示「工作台尚未构建」
docs/         设计记忆与页面说明
data/         运行期状态（按内容目录勾选挑选）
knowledge/ memory_data/  只有勾了「知识库 / 记忆」时才有（保持在仓库根，不塞进 data/）
env/.env      %s
offline/      离线依赖与 CPython 运行时（full 默认带；安装脚本用 --no-index 装依赖）
bundle.json   可选：一个分身 bundle（clone 必带）
pack_manifest.json  清单：内容/排除项/校验和/密钥声明
install.ps1 / install.sh   安装（先备份目标机 data 与 .env，再把 app/ 内容铺到目标根）
start.ps1 / start.sh       启动（先 Set-Location 到目标根，再拉起 app_server 并打开工作台）
```

## 安装（Windows）

```powershell
.\\install.ps1 D:\\yunshu
.\\start.ps1 D:\\yunshu
```

## 安装（Linux / macOS）

```sh
sh install.sh ~/yunshu
sh start.sh ~/yunshu
```

## 端口与并发（重要）

- 端口**固定 5678**（后端写死；没有"自动换端口"）。因此**同一台机器上只能跑一个云枢实例**：
  母体与分身不能同时跑，两个分身也不能同时跑。
- `start.ps1` / `start.sh` 启动前会先看 5678 是否已被占用：**被占就报错退出（exit 2），不会顶掉正在跑的那个**。
  要跑这个实例，先把另一个停掉（它自己的窗口 Ctrl+C，或结束对应的 python 进程）。
- 起来之后脚本用 `/api/version` 里的 `process.pid` 核对"这个 200 是我拉起的进程"，不是别人的。
- 想两个一起跑 ⇒ 自己改后端端口（`app_server.py` 的 `serve(..., port=5678)`），目前不作为默认支持。

## 校验

- `pack_manifest.json.checksums` 里是逐文件 sha256；`items` 是**实际包含的条目**（与界面勾选逐项对得上），`excluded` 写明**包里没有什么**（日志/回放/缓存/未勾选的条目）。
- 目标机先跑 `install`（自动备份）再 `start`；启动后打开 <http://127.0.0.1:5678/chat>。
- 分身包首跑建议：先看「设置中心 → 开关」确认模型密钥，再在「分身」里导入/新建自己的身份。

## 边界（如实说）

- 母体迁移**不是**镜像级克隆：目标机仍需同架构（Windows x64 或同平台）、可用端口 5678。
- `data/` 采用**覆盖同名文件**，不删除目标机旧文件；要"完全一致"请用空目录安装。
- 本包不包含 `tests/`（体积大且与运行无关）；需要开发/CI 时从仓库拉取。
""" % (label, scope, env_line)


def takeaway_summary(sel: TakeawaySelection) -> Dict[str, object]:
    """给 CLI/UI 的一行摘要（不含文件清单）"""
    return {
        "profile": sel.profile,
        "label": PROFILE_LABELS.get(sel.profile, sel.profile),
        "counts": sel.counts(),
        "bytes": {"code": sel.bytes_code, "docs": sel.bytes_docs,
                  "data": sel.bytes_data, "static": sel.bytes_static,
                  "total": sel.total_bytes},
        "env_action": sel.env_action,
        "items": [dict(sel.items[iid]) for iid in sel.selection if iid in sel.items],
        "excluded_items": dict(sel.excluded_items),
        "excluded": dict(sorted(sel.excluded.items())),
    }
