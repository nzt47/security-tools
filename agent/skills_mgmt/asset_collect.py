"""共享技能资产收集器（2026-12-18，S2）。

Claude 导入器与能力获取（ingestion）适配器原先各写一份只收 scripts/*.py 的收集器。
这里统一成一份「资产层」口径：
  - 顶层非 SKILL.md 的说明文件（README 等）
  - scripts/ 下非 .py（.mjs/.cjs/.js/.ts/.sh/.ps1 …）
  - references/、examples/、assets/ 下全部文件（递归）

只读、只存、不执行。相对路径 -> bytes；符号链接不收；有数量/大小上限。
scripts/*.py 仍走既有 `files`（可执行脚本）通道，不在本模块重复收。
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

#: 资产层的顶级目录（scripts/*.py 另走既有可执行脚本通道）
ASSET_DIRS = ("scripts", "references", "examples", "assets")
MAX_ASSET_FILES = 200
MAX_ASSET_FILE_BYTES = 5 * 1024 * 1024
MAX_ASSET_TOTAL_BYTES = 20 * 1024 * 1024
_SKIP_PARTS = {"__pycache__", ".git", ".svn", ".hg", "node_modules"}


def collect_skill_assets(root: Path | str, *, max_files: int = MAX_ASSET_FILES,
                        max_file_bytes: int = MAX_ASSET_FILE_BYTES,
                        max_total_bytes: int = MAX_ASSET_TOTAL_BYTES
                        ) -> Tuple[Dict[str, bytes], List[str]]:
    """收集资产层：相对 posix 路径 -> bytes（只读、不执行、无符号链接）。"""
    root = Path(root)
    warnings: List[str] = []
    candidates: List[Tuple[Path, str]] = []
    try:
        children = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        return {}, [f"资产目录读取失败: {exc}"]
    for f in children:
        if f.is_file() and not f.is_symlink() and f.name.lower() != "skill.md":
            candidates.append((f, f.name))
    for top in ASSET_DIRS:
        d = root / top
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if not f.is_file() or f.is_symlink():
                continue
            rel = f.relative_to(root).as_posix()
            if any(part in _SKIP_PARTS for part in rel.split("/")):
                continue
            if rel.startswith("scripts/") and rel.endswith(".py"):
                continue  # 可执行脚本仍走 scripts/ 老口径
            candidates.append((f, rel))
    out: Dict[str, bytes] = {}
    total = 0
    for path, rel in candidates:
        if len(out) >= max_files:
            warnings.append(f"资产超过 {max_files} 文件上限，其余已跳过")
            break
        try:
            size = path.stat().st_size
            if size > max_file_bytes:
                warnings.append(f"资产超过 {max_file_bytes} 字节已跳过：{rel}")
                continue
            if total + size > max_total_bytes:
                warnings.append(f"资产总量超过 {max_total_bytes} 字节，已跳过：{rel}")
                continue
            data = path.read_bytes()
        except OSError:
            continue
        out[rel] = data
        total += len(data)
    return out, warnings


__all__ = ["ASSET_DIRS", "MAX_ASSET_FILES", "MAX_ASSET_FILE_BYTES",
           "MAX_ASSET_TOTAL_BYTES", "collect_skill_assets"]
