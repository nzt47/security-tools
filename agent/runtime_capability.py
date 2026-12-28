"""运行时能力探测（2026-12-28）—— 把「让模型自己试错探测环境」改为外部脚本摘要。

【为什么】文件权限、工具可用性、子代理机制这些探测是确定性的；让模型逐条试错
既费 token 又慢。统一在此探测，调用方只拿到一份 ≤300 字的摘要（或 JSON）。

【约束】只读探测；不导入 app_server/不加载模型/不读 .env 明文；不打印任何密钥。
"""
from __future__ import annotations

import importlib.util
import json
import os
import platform
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "runtime.capability.v1"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _temp_writable() -> bool:
    try:
        with tempfile.NamedTemporaryFile(prefix="yunshu_probe_", delete=True) as fh:
            fh.write(b"ok")
            fh.flush()
        return True
    except Exception:  # noqa: BLE001
        return False


def _count_dirs(path: Path) -> int:
    try:
        return sum(1 for p in path.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return 0


def _count_files(path: Path, pattern: str = "*") -> int:
    try:
        return sum(1 for p in path.glob(pattern) if p.is_file())
    except OSError:
        return 0


def _probe_subagent() -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "available": False}
    try:
        from agent.subagent import runs as _runs  # noqa: PLC0415
        out.update({
            "available": True,
            "ok": True,
            "enabled": bool(_runs.enabled()),
            "max_depth": int(_runs.max_depth()),
            "max_active_per_tree": int(_runs.max_active_per_tree()),
        })
        try:
            from agent.subagent import executor as _ex  # noqa: PLC0415
            out["default_max_concurrency"] = int(getattr(_ex, "DEFAULT_MAX_CONCURRENCY", 0) or 0)
        except Exception:  # noqa: BLE001
            out["default_max_concurrency"] = 0
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"[:160]
    return out


def probe_runtime_capabilities(root: Optional[str | Path] = None, *,
                               temp_write: bool = True) -> Dict[str, Any]:
    """探测运行时能力，返回结构化结果 + 一段可直接注入的摘要。"""
    base = Path(root).resolve() if root else ROOT
    warnings: List[str] = []

    py_ok = sys.version_info >= (3, 10)
    py = {"ok": py_ok, "version": platform.python_version(),
          "executable": Path(sys.executable).name}
    if not py_ok:
        warnings.append("Python 版本低于 3.10")

    workspace_writable = os.access(str(base), os.W_OK)
    data_dir = base / "data"
    data_writable = os.access(str(data_dir), os.W_OK) if data_dir.exists() else False
    temp_ok = _temp_writable() if temp_write else True
    fs_ok = bool(workspace_writable and temp_ok)
    fs = {"ok": fs_ok, "workspace_writable": bool(workspace_writable),
          "data_writable": bool(data_writable), "temp_writable": bool(temp_ok),
          "root": str(base)}
    if not workspace_writable:
        warnings.append("仓库目录不可写（只读模式）")
    if not temp_ok:
        warnings.append("系统临时目录不可写")

    tools_dir = data_dir / "tool_definitions"
    tool_count = _count_files(tools_dir, "*.yaml")
    tools = {"ok": bool(tools_dir.is_dir() and tool_count > 0),
             "definitions": tool_count, "dir_exists": tools_dir.is_dir()}
    if not tools["ok"]:
        warnings.append("工具定义目录缺失或为空（data/tool_definitions）")

    skills_dir = data_dir / "skills_repo"
    skill_count = _count_dirs(skills_dir)
    skills = {"ok": bool(skills_dir.is_dir() and skill_count > 0),
              "count": skill_count, "dir_exists": skills_dir.is_dir()}
    if not skills["ok"]:
        warnings.append("技能仓库缺失或为空（data/skills_repo）")

    subagent = _probe_subagent()
    if not subagent.get("ok"):
        warnings.append("子代理机制探测不可用")

    packages = {name: importlib.util.find_spec(name) is not None
                for name in ("tiktoken", "pytest", "requests")}
    if not packages.get("tiktoken"):
        warnings.append("tiktoken 不可用（token 计数将回退粗估）")

    checks = {
        "python": py,
        "filesystem": fs,
        "tools": tools,
        "skills": skills,
        "subagent": subagent,
        "python_packages": {"ok": bool(packages.get("tiktoken")), "packages": packages},
    }
    critical_ok = bool(py_ok and fs_ok and tools["ok"] and skills["ok"])
    sa = subagent if subagent.get("ok") else {}
    summary = (
        f"运行时能力: 写权限={'ok' if fs_ok else 'no'} "
        f"工具={tool_count} 技能={skill_count} "
        f"子代理={'可用' if subagent.get('ok') else '不可用'}"
        + (f"(深度{sa.get('max_depth')}/每树并发{sa.get('max_active_per_tree')}/引擎并发{sa.get('default_max_concurrency')})" if sa else "")
        + f" Python={py['version']}"
    )
    return {
        "schema": SCHEMA,
        "generated_at": _now_iso(),
        "ok": critical_ok,
        "summary": summary[:300],
        "warnings": warnings,
        "checks": checks,
    }


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="运行时能力探测（只读）")
    parser.add_argument("--root", default="", help="仓库根目录（默认当前仓库）")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    parser.add_argument("--summary", action="store_true", help="只输出单行摘要")
    parser.add_argument("--out", default="", help="把 JSON 写入指定文件")
    parser.add_argument("--check", action="store_true", help="关键项失败时退出码 1")
    args = parser.parse_args(argv)
    result = probe_runtime_capabilities(args.root or None)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["summary"])
        for w in result["warnings"]:
            print("[warn] " + w)
    if args.check and not result["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())