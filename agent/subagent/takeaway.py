"""两种「带走」包的内容清单与安装契约（2026-12-05）

## 为什么需要它（现状的缺口）

工作台里有两个"能带走"的东西，但都不是「带走一个云枢」：

| 东西 | 入口 | 实际内容 |
|---|---|---|
| 离线包 `*.tar.gz` | 分身 → 行操作「构建」 | `bundle.json`（一个分身的身份/技能/主题）+ wheelhouse + 安装脚本 + 可选 CPython。**不含云枢代码、不含 .env、不含任何 data** |
| 带走 / 自复制 | 分身 → 第 3 视图 | 只是把同一个 `bundle.json` 导出成文本再导入。**不产生文件包** |

于是"到新机器上还能像这台一样工作"这件事只有口头承诺。本模块把 Owner 2026-12-05 的两种诉求
固化成**可构建、可校验、可复现**的两种 profile：

- `full`（母体完全无缺迁移）：代码 + 前端产物 + 文档 + 环境（.env，需显式开启）+ 运行期数据
  （设置/技能/会话/记忆/审计…）+ 依赖与可选运行时。目标：**新机器装完就是这一台**。
- `clone`（独立分身）：代码 + 前端产物 + 最小数据骨架 + **轮换过令牌的 .env** + 一个分身 bundle。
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

from agent.utils import proc as _proc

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
    "clone": "独立分身",
}

#: 代码里**永远不带**的顶层目录（测试/CI 产物/派生报告/编辑器缓存）
_CODE_EXCLUDE = (
    "tests/", ".ci_logs/", ".superpowers/", ".github/", ".claude/",
    ".worktrees/", ".pytest_cache/", ".ruff_cache/", ".mypy_cache/",
    "node_modules/", "reports/", "_tmp_rootcause_probe/", "htmlcov/",
    "coverage_report/", "__pycache__/", "Yunshu.egg-info/",
)

#: clone 只带这些文档（设计记忆够用即可；full 带全部 docs/）
_CLONE_DOC_DIRS = ("docs/ui/", "docs/handoff/")

#: 两种 profile 都带的运行期状态（设置/身份/能力清单）
_DATA_ALWAYS: Tuple[str, ...] = (
    "data/ui_settings.json",
    "data/tools_config.json",
    "data/llm_gate_config.json",
    "data/scheduler_overrides.json",
    "data/descriptors.json",
    "data/skills_mgmt.json",
    "data/capability_manifest.json",
    "data/alarms_sources.json",
    "data/tool_definitions",
    "data/skills_repo",
)

#: 只有 full 带：会话历史 + 记忆 + 知识/消化 + 经验 + 策略
_DATA_FULL_HISTORY: Tuple[str, ...] = (
    "data/messages.jsonl",
    "data/session_events",
    "data/memory",
    "data/skill_vectors",
    "data/rag",
    "knowledge",
    "memory_data",
    "data/digestion",
    "data/ingestion",
    "data/experience",
    "data/policies",
    "data/feedback",
    "data/alarms",
    "data/ci",
)

#: 只有 full 且显式开启才带（体积大或纯排障）
_DATA_FULL_OPTIONAL: Dict[str, Tuple[str, ...]] = {
    "audit": ("data/audit",),
    "lifetrace": ("data/lifetrace",),
    "health": ("data/health",),
    "replays": ("data/replays",),
}

#: clone 的最小数据骨架（只放"能启动 + 能回答"所需，其余由首跑自检生成）
_DATA_CLONE: Tuple[str, ...] = (
    "data/ui_settings.json",
    "data/tools_config.json",
    "data/tool_definitions",
)

#: 任何 profile 都不带（日志/回放/导出/截图/临时/缓存）
_DATA_NEVER = (
    "data/logs", "data/exports", "data/replays", "data/snapshots",
    "data/cache", "data/mock", "data/_shots", "data/_shots_light",
    "data/_shots_ui_merge", "data/_ci_art", "data/_runtime", "data/_backup",
    "data/planning", "data/ask", "data/assets",
)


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


def _norm(path: str) -> str:
    return str(path or "").replace("\\", "/").strip("/")


def _is_excluded(rel: str, prefixes: Iterable[str]) -> bool:
    rel = _norm(rel)
    return any(rel == _norm(p) or rel.startswith(_norm(p) + "/") for p in prefixes if _norm(p))


def _walk_files(root: str, rel_dir: str,
                skip_dirs: Sequence[str] = ()) -> List[str]:
    """目录下的相对文件路径（不跟随符号链接；按字典序）"""
    base = os.path.join(root, rel_dir)
    out: List[str] = []
    if not os.path.isdir(base):
        return out
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__"))
        rel_dirpath = _norm(os.path.relpath(dirpath, root))
        if skip_dirs and _is_excluded(rel_dirpath, skip_dirs):
            dirnames[:] = []
            continue
        for name in sorted(filenames):
            out.append(_norm(os.path.join(rel_dirpath, name)))
    return out


def _tracked_files(root: str) -> List[str]:
    """git 跟踪文件（不是 git 仓库时回退为遍历，排除代码黑名单目录）

    【必须用 `-z`】`git ls-files` 默认对非 ASCII 路径做 C 风格转义并加双引号
    （core.quotepath）⇒ 会得到 `"docs/zh/xxx.md"` 这种带引号的假路径，复制时
    在 Windows 上是非法文件名（2026-12-05 实伤）。`-z` 输出原始字节、以 NUL 分隔。
    """
    try:
        import subprocess
        # 父进程无控制台时，不加 CREATE_NO_WINDOW 的子进程会在 Windows 上弹黑窗（守卫要求字面出现）
        proc = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True,
                              timeout=60, **_proc.hidden_kwargs())
        if proc.returncode == 0:
            raw = proc.stdout.decode("utf-8", "replace")
            return [_norm(x) for x in raw.split("\0") if x.strip()]
    except Exception:  # noqa: BLE001 回退遍历
        pass
    out: List[str] = []
    for name in sorted(os.listdir(root)):
        full = os.path.join(root, name)
        if os.path.isfile(full):
            out.append(name)
        elif os.path.isdir(full) and not _is_excluded(name, _CODE_EXCLUDE):
            out.extend(_walk_files(root, name, skip_dirs=_CODE_EXCLUDE))
    return out


def _size(root: str, rels: Sequence[str]) -> int:
    total = 0
    for rel in rels:
        try:
            total += os.path.getsize(os.path.join(root, rel))
        except OSError:
            continue
    return total


def _exists(root: str, rel: str) -> bool:
    return os.path.exists(os.path.join(root, _norm(rel)))


def _expand(root: str, rels: Sequence[str]) -> List[str]:
    """把「文件或目录」展开成文件清单（目录递归）"""
    out: List[str] = []
    for rel in rels:
        full = os.path.join(root, _norm(rel))
        if os.path.isdir(full):
            out.extend(_walk_files(root, _norm(rel)))
        elif os.path.isfile(full):
            out.append(_norm(rel))
    return sorted(set(out))


def takeaway_env_action(profile: str, include_env: bool) -> Tuple[str, str]:
    """返回 (动作, 理由)；动作 ∈ skip / copy / rotate_token"""
    if profile not in PROFILES:
        raise ValueError("未知 profile: %r（只支持 full / clone）" % (profile,))
    if not include_env:
        return "skip", "未显式开启：.env 含密钥，默认不带走（目标机自己配）"
    if profile == "full":
        return "copy", "母体迁移：原样带走 .env（含密钥，仅离线介质）"
    return "rotate_token", "独立分身：保留模型/通道密钥，但轮换 FLASK_API_TOKEN"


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
                      include_env: bool = False,
                      with_audit: bool = False,
                      with_lifetrace: bool = False,
                      with_health: bool = False,
                      with_replays: bool = False,
                      tracked: Optional[Sequence[str]] = None) -> TakeawaySelection:
    """按 profile 选文件（纯函数：只读文件系统，不写不联网）

    Args:
        repo_root: 仓库根（读 git ls-files 与 data/ 现状）
        profile: full / clone
        include_env: 是否带 .env（full 原样 / clone 轮换令牌）
        with_audit / with_lifetrace / with_health / with_replays: full 的可选大件
        tracked: 测试注入用（缺省读 git ls-files）
    """
    profile = str(profile or "").strip().lower()
    if profile not in PROFILES:
        raise ValueError("未知 profile: %r（只支持 full / clone）" % (profile,))
    root = os.path.abspath(repo_root)
    files = [_norm(x) for x in (tracked if tracked is not None else _tracked_files(root))]

    sel = TakeawaySelection(profile=profile)
    action, reason = takeaway_env_action(profile, include_env)
    sel.env_action, sel.env_reason = action, reason

    # ── 代码：跟踪文件 - 测试/CI/派生/无 YAML 的 data（data 走白名单） ──
    for rel in files:
        if _is_excluded(rel, _CODE_EXCLUDE):
            continue
        # .env 与密钥类文件**绝不当代码带走**（.env 只走 env_action 的显式开关）
        if rel == ".env" or (rel.startswith(".env.") and not rel.endswith(".example")):
            sel.excluded[rel] = "密钥文件：只按 --include-env 处理"
            continue
        if rel in (".secure_config.json",):
            sel.excluded[rel] = "密钥/安全配置：不随代码带走"
            continue
        if rel.startswith("data/") or rel.startswith("docs/"):
            continue
        sel.code.append(rel)
    sel.code = sorted(set(sel.code))
    sel.bytes_code = _size(root, sel.code)

    # ── 文档：full 全量；clone 只带设计记忆（docs/ui + docs/handoff） ──
    doc_files = [rel for rel in files if rel.startswith("docs/")]
    if profile == "clone":
        doc_files = [rel for rel in doc_files
                     if any(rel.startswith(d) for d in _CLONE_DOC_DIRS)]
    sel.docs = sorted(set(doc_files))
    sel.bytes_docs = _size(root, sel.docs)

    # ── 前端产物：static/（部署用的构建结果；源在 yunshu-ui/ 由代码段带走） ──
    sel.static = _expand(root, ["static"]) if _exists(root, "static") else []
    sel.bytes_static = _size(root, sel.static)

    # ── 运行期数据：白名单 ──
    wanted: List[str] = list(_DATA_ALWAYS if profile == "full" else _DATA_CLONE)
    if profile == "full":
        wanted.extend(_DATA_FULL_HISTORY)
        if with_audit:
            wanted.extend(_DATA_FULL_OPTIONAL["audit"])
        if with_lifetrace:
            wanted.extend(_DATA_FULL_OPTIONAL["lifetrace"])
        if with_health:
            wanted.extend(_DATA_FULL_OPTIONAL["health"])
        if with_replays:
            wanted.extend(_DATA_FULL_OPTIONAL["replays"])
    picked: List[str] = []
    for rel in wanted:
        if _is_excluded(rel, _DATA_NEVER):
            sel.excluded[_norm(rel)] = "命中 never 名单"
            continue
        if not _exists(root, rel):
            sel.excluded[_norm(rel)] = "本机不存在"
            continue
        picked.extend(_expand(root, [rel]))
    sel.data = sorted(set(picked))
    sel.bytes_data = _size(root, sel.data)

    # ── 分身 bundle（clone 必须带一个；full 作为"可导入样本"） ──
    for rel in ("bundle.json", "data/subagent_bundle.json"):
        if _exists(root, rel):
            sel.bundle.append(rel)

    # ── 被排除的大件（写进 manifest，让使用者知道"包里没有什么"） ──
    for rel in _DATA_NEVER:
        if _exists(root, rel):
            sel.excluded[_norm(rel)] = "按口径不带（日志/回放/导出/临时）"
    if profile == "clone":
        for rel in _DATA_FULL_HISTORY:
            if _exists(root, rel):
                sel.excluded[_norm(rel)] = "clone 不带历史"
    if profile == "full":
        for key, rels in _DATA_FULL_OPTIONAL.items():
            enabled = {"audit": with_audit, "lifetrace": with_lifetrace,
                       "health": with_health, "replays": with_replays}[key]
            if not enabled:
                for rel in rels:
                    if _exists(root, rel):
                        sel.excluded[_norm(rel)] = "可选大件未开启（--with-%s）" % key
    return sel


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
    return """# 云枢「%s」安装脚本（由 scripts/build_takeaway_pack.py 生成）
# 口径：只覆盖同名文件、不删除目标机文件；先备份 data 与 .env。
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = if ($args.Count -ge 1) { $args[0] } else { Join-Path (Get-Location) 'yunshu' }
Write-Host "[takeaway] profile=%s → $target"
New-Item -ItemType Directory -Force -Path $target | Out-Null

# ── 1) 备份目标机已有的 data / .env（存在才备份） ──
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
if (Test-Path (Join-Path $target 'data')) {
  Copy-Item (Join-Path $target 'data') (Join-Path $target "data.bak-$stamp") -Recurse -Force
  Write-Host "[takeaway] 已备份 data → data.bak-$stamp"
}
if (Test-Path (Join-Path $target '.env')) {
  Copy-Item (Join-Path $target '.env') (Join-Path $target ".env.bak-$stamp") -Force
  Write-Host "[takeaway] 已备份 .env → .env.bak-$stamp"
}

# ── 2) 复制代码 / 文档 / 静态产物 / 数据（覆盖同名） ──
foreach ($part in @('app', 'data', 'docs', 'static')) {
  $src = Join-Path $here $part
  if (Test-Path $src) {
    Copy-Item $src $target -Recurse -Force
    Write-Host "[takeaway] 已安装 $part"
  }
}
$envFile = Join-Path $here 'env\\.env'
if (Test-Path $envFile) {
  Copy-Item $envFile (Join-Path $target '.env') -Force
  Write-Host "[takeaway] 已安装 .env（密钥文件，注意保管）"
}

# ── 3) 依赖（有离线 wheelhouse 才装；没有就提示） ──
$py = Join-Path $here 'offline\\runtime\\python\\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
$lock = Join-Path $here 'offline\\requirements.lock'
if (Test-Path $lock) {
  & $py -m pip install --no-index --find-links (Join-Path $here 'offline\\wheelhouse') -r $lock
} else {
  Write-Host '[takeaway] 包里没有离线依赖（offline/ 缺失）：目标机需联网装 requirements.txt'
}

Write-Host "[takeaway] 完成。启动：.\\start.ps1 $target"
""" % (label, profile)


def takeaway_installer_sh(profile: str) -> str:
    label = PROFILE_LABELS.get(profile, profile)
    return """#!/usr/bin/env sh
# 云枢「%s」安装脚本（由 scripts/build_takeaway_pack.py 生成）
# 口径：只覆盖同名文件、不删除目标机文件；先备份 data 与 .env。
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target=${1:-"$PWD/yunshu"}
echo "[takeaway] profile=%s → $target"
mkdir -p "$target"
stamp=$(date +%%Y%%m%%d-%%H%%M%%S)
[ -d "$target/data" ] && cp -a "$target/data" "$target/data.bak-$stamp" && echo "[takeaway] 已备份 data"
[ -f "$target/.env" ] && cp -a "$target/.env" "$target/.env.bak-$stamp" && echo "[takeaway] 已备份 .env"
for part in app data docs static; do
  [ -e "$here/$part" ] && cp -a "$here/$part/." "$target/$part/" 2>/dev/null || true
done
[ -f "$here/env/.env" ] && cp -a "$here/env/.env" "$target/.env" && echo "[takeaway] 已安装 .env"
py="$here/offline/runtime/python/python.exe"
[ -x "$py" ] || py=python3
if [ -f "$here/offline/requirements.lock" ]; then
  "$py" -m pip install --no-index --find-links "$here/offline/wheelhouse" -r "$here/offline/requirements.lock"
else
  echo "[takeaway] 包里没有离线依赖（offline/ 缺失）：目标机需联网装 requirements.txt"
fi
echo "[takeaway] 完成。启动：./start.sh $target"
""" % (label, profile)


def takeaway_start_ps1() -> str:
    return """# 云枢启动脚本（由 scripts/build_takeaway_pack.py 生成）
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = if ($args.Count -ge 1) { $args[0] } else { Split-Path -Parent $here }
$py = Join-Path $here 'offline\\runtime\\python\\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
Write-Host "[takeaway] 启动 $target（$py app_server.py）"
Start-Process -FilePath 'http://127.0.0.1:5678/chat'
& $py app_server.py
"""


def takeaway_start_sh() -> str:
    return """#!/usr/bin/env sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target=${1:-"$(dirname "$here")"}
py="$here/offline/runtime/python/python.exe"
[ -x "$py" ] || py=python3
echo "[takeaway] 启动 $target（$py app_server.py）"
cd "$target"
exec "$py" app_server.py
"""


def takeaway_readme_md(sel: TakeawaySelection) -> str:
    label = PROFILE_LABELS.get(sel.profile, sel.profile)
    env_line = {
        "copy": "包含 `.env`（**含密钥**，只走离线介质）",
        "rotate_token": "包含 `.env`（模型密钥保留，`FLASK_API_TOKEN` 已轮换）",
        "skip": "不含 `.env`：目标机需自行配置（至少 `FLASK_API_TOKEN`）",
    }.get(sel.env_action, "")
    if sel.profile == "full":
        scope = ("装完即等价于原机：设置/技能/会话/记忆/知识都在；"
                 "`--with-audit/--with-lifetrace/--with-health` 决定审计链、生活轨迹、健康历史是否随包")
    else:
        scope = ("装完是一个**能干活的独立实例**：有代码、前端、依赖与最小数据骨架；"
                 "不带会话历史/审计链/lifetrace；导航里的观测与治理可以不要")
    return """# 云枢 · %s 包

%s。

## 包内结构

```
app/          代码（agent / plugins / scripts / yunshu-ui 源 / config.yaml …）
static/       已构建的前端产物（工作台直接可用）
docs/         设计记忆与页面说明
data/         运行期状态（按 profile 白名单挑选）
env/.env      %s
offline/      可选：CPython 运行时 + wheelhouse + requirements.lock（来自离线包）
bundle.json   可选：一个分身 bundle（clone 必带）
pack_manifest.json  清单：内容/排除项/校验和/密钥声明
install.ps1 / install.sh   安装（先备份目标机 data 与 .env，再覆盖）
start.ps1 / start.sh       启动（拉起 app_server 并打开工作台）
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

## 校验

- `pack_manifest.json.checksums` 里是逐文件 sha256；`excluded` 写明**包里没有什么**（日志/回放/缓存/未开启的大件）。
- 目标机先跑 `install`（自动备份）再 `start`；启动后打开 <http://127.0.0.1:5678/chat>。
- 独立分身首跑建议：先看「设置中心 → 开关」确认模型密钥，再在「分身」里导入/新建自己的身份。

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
        "excluded": dict(sorted(sel.excluded.items())),
    }
