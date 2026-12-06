#!/usr/bin/env python3
"""从仓库 requirements.txt 构建「仓库级」离线包（母体装完即用，2026-12-06）

【为什么需要它】现有的离线包构建入口（UI「离线依赖与运行时」）是从**分身 bundle 的
environment** 打包的 —— 那只覆盖该分身声明的 48 个依赖。母体 full 包要装的是整个
requirements.txt（155 个顶层依赖 + 传递依赖），所以依赖新鲜度闸会报缺（例如 six）。

本脚本把 requirements.txt 合成一个 bundle（借用任意已构建分身的 bundle.json 作模板，
只替换 identity/environment），再复用 scripts/build_offline_pack.py 完成下载/锁/自检/运行时。

用法：
    # 构建仓库级离线包（默认落到 data/exports/_offline_build/repo/pack）
    python scripts/build_repo_offline_pack.py --bundle-python --allow-sdist

    # 只打几个包（验证/排障；不覆盖正式包）
    python scripts/build_repo_offline_pack.py --only six --dest data/exports/_offline_build/_test/pack

    # 指定模板（默认取 data/exports/_offline_build/*/bundle.json 里最新的一个）
    python scripts/build_repo_offline_pack.py --template path/to/bundle.json

退出码与 build_offline_pack.py 一致（0 成功 / 2 参数 / 3 下载失败 / 4 包不合法）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_DEST = REPO_ROOT / "data" / "exports" / "_offline_build" / "repo" / "pack"


def _load_builder():
    path = REPO_ROOT / "scripts" / "build_offline_pack.py"
    spec = importlib.util.spec_from_file_location("cp_build_offline_pack", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 scripts/build_offline_pack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_template(explicit: str = "") -> Optional[Path]:
    """找一份可用的 bundle.json 作模板（只借结构，environment 会被整体替换）"""
    if explicit:
        path = Path(explicit)
        return path if path.is_file() else None
    base = REPO_ROOT / "data" / "exports" / "_offline_build"
    if not base.is_dir():
        return None
    candidates = [p for p in base.glob("*/bundle.json")
                  if p.is_file() and p.parent.name != "repo"]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def requirements_items(path: Path) -> List[Dict[str, str]]:
    """requirements.txt → bundle environment.items（name/required/status）"""
    from packaging.requirements import Requirement

    out: Dict[str, Dict[str, str]] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = line.split("#", 1)[0].strip()
        if not raw or raw.startswith("-"):
            continue
        try:
            req = Requirement(raw)
        except Exception:  # noqa: BLE001 非法行跳过（与 pip 的"看不懂就报错"不同：这里只想打包）
            continue
        key = req.name.lower().replace("_", "-")
        out[key] = {"name": req.name, "required": str(req.specifier),
                    "installed": "", "status": "ok"}
    return list(out.values())


def build_bundle(template: Path, items: List[Dict[str, str]]) -> Dict[str, Any]:
    bundle = json.loads(template.read_text(encoding="utf-8"))
    bundle["bundle_id"] = "repo-requirements"
    bundle["identity"] = {"name": "repo-requirements", "tags": ["repo"],
                          "ttl_seconds": 0, "context_window": 4096}
    environment = bundle.get("environment")
    if not isinstance(environment, dict):
        environment = {}
        bundle["environment"] = environment
    environment["source"] = "requirements.txt"
    environment["source_status"] = "ok"
    environment["items"] = items
    environment["counts"] = {"declared": len(items), "ok": len(items), "missing": 0,
                             "version_mismatch": 0, "unknown": 0}
    return bundle


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从 requirements.txt 构建仓库级离线包")
    ap.add_argument("--requirements", default=str(REPO_ROOT / "requirements.txt"))
    ap.add_argument("--template", default="", help="bundle.json 模板（默认最新分身包）")
    ap.add_argument("--dest", default=str(DEFAULT_DEST), help="包根目录（wheelhouse 所在层）")
    ap.add_argument("--only", default="", help="只打这些分发名（逗号分隔）")
    ap.add_argument("--allow-sdist", action="store_true",
                    help="允许把只有 sdist 的依赖现场构建成 wheel（需要编译器时如实失败）")
    ap.add_argument("--bundle-python", action="store_true", help="随包带 CPython 运行时")
    ap.add_argument("--no-verify", action="store_true", help="跳过 pip --no-index 自证")
    ap.add_argument("--tar", action="store_true", help="同时产出 tar.gz（默认只留目录）")
    args = ap.parse_args(argv)

    requirements = Path(args.requirements)
    if not requirements.is_file():
        print("requirements 不存在：%s" % requirements, file=sys.stderr)
        return 2
    template = find_template(args.template)
    if template is None:
        print("找不到 bundle 模板：先构建任意分身离线包，或用 --template 指定 bundle.json",
              file=sys.stderr)
        return 2
    items = requirements_items(requirements)
    if not items:
        print("requirements 里没有可打包的依赖", file=sys.stderr)
        return 2
    dest = Path(args.dest).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    bundle_path = dest.parent / "_repo_bundle.json"
    bundle_path.write_text(json.dumps(build_bundle(template, items), ensure_ascii=False,
                                      indent=1), encoding="utf-8")
    # 不显式传 --target-platform：本机构建就是原生目标；显式传会被判成"跨平台"，
    # 从而与 --allow-sdist 冲突（构建器明确拒绝为别的平台现场编译 sdist）。
    builder_argv = ["--bundle", str(bundle_path), "--dest", str(dest)]
    if args.only:
        builder_argv += ["--only", args.only]
    if args.allow_sdist:
        builder_argv.append("--allow-sdist")
    if args.bundle_python:
        builder_argv.append("--bundle-python")
    if args.no_verify:
        builder_argv.append("--no-verify")
    if not args.tar:
        builder_argv.append("--no-tar")
    print("[repo-pack] 模板=%s / 依赖=%d / 输出=%s" % (template, len(items), dest))
    try:
        return int(_load_builder().main(builder_argv) or 0)
    finally:
        try:
            bundle_path.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
