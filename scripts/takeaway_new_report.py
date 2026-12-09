#!/usr/bin/env python3
"""「新增了什么」人话清单 + 无 LLM 归类建议（2026-12-09）

Owner 口径：出现新增后只告诉我新增什么，再问要不要用 LLM；最好不调 LLM 也能处理。
本脚本就是那条确定性流水线的**第 1 步（只读盘点）**：

1. data/ 顶层新增（catalog 归类闸的 unclassified）；
2. 最近离线包的依赖缺口（wheelhouse 是否覆盖声明依赖）；
3. 条目体积相对上次快照变化超过阈值（默认 10%）。

每个新增名给出**规则建议**（不调 LLM）：
  * data_never —— 命中噪声规则（logs/tmp/cache/exports/_* 等），建议进 DATA_NEVER；
  * baseline   —— 不像噪声、也不含代码，建议重生成 data/ 顶层基线（由 data_rest 兜底）；
  * ask_owner  —— 含 .py/.ps1/.exe 等代码文件或空目录，规则判不了，只列出、请人拍板。

用法：
    python scripts/takeaway_new_report.py            # 人话清单（有新增 exit 1）
    python scripts/takeaway_new_report.py --json     # 机读（给 UI / 自动化）
    python scripts/takeaway_new_report.py --no-save  # 不更新体积快照

退出码：0 无新增 / 1 有新增待处置 / 2 参数或环境错误。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from agent.subagent import takeaway_catalog as _cat  # noqa: E402

#: 噪声同族（DATA_NEVER 里 67 条的形态；只用于**建议**，不自动改代码）
NOISE_RE = re.compile(
    r"^(?:"
    r"_.*|.*(?:logs?|tmp|temp|cache|caches|exports?|reports?|backups?|snapshots?|shots?"
    r"|artifacts?|art|ci|junit|probe|demo|test|tests|stress|simulation|mock|benchmark"
    r"|traces?|metrics?|monitor|state|planning|maintenance)"
    r".*)$",
    re.IGNORECASE,
)

#: 出现这些扩展名 ⇒ 顶层名里混了代码/可执行物，不该按"运行期数据"静默兜底
CODE_EXTS = (".py", ".ps1", ".sh", ".bat", ".cmd", ".exe", ".dll", ".js", ".ts", ".tsx")

SIZE_SNAPSHOT = "data/exports/takeaway/new_report_sizes.json"


def _top_files(root: str, name: str) -> List[str]:
    rel = "data/" + name
    base = os.path.join(root, "data", name)
    out: List[str] = []
    if os.path.isfile(base):
        return [rel]
    for dirpath, _dirnames, filenames in os.walk(base):
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            r = os.path.relpath(full, root).replace(os.sep, "/")
            if _cat._is_excluded(r, _cat.DATA_NEVER) or _cat.is_secret_path(r):
                continue
            out.append(r)
    return out


def _impact(root: str, name: str) -> Dict[str, object]:
    files = _top_files(root, name)
    nbytes = 0
    for r in files:
        try:
            nbytes += os.path.getsize(os.path.join(root, *r.split("/")))
        except OSError:
            pass
    return {"files": len(files), "bytes": nbytes,
            "has_code": any(os.path.splitext(r)[1].lower() in CODE_EXTS for r in files)}


def classify(name: str, impact: Dict[str, object]) -> str:
    """无 LLM 规则：noise / ask_owner / baseline"""
    if NOISE_RE.match(name):
        return "noise"
    if impact.get("has_code") or int(impact.get("files") or 0) == 0:
        return "ask_owner"
    return "baseline"


def _load_sizes(root: str) -> Dict[str, Dict[str, object]]:
    path = os.path.join(root, "data", "exports", "takeaway", "catalog_sizes.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _save_sizes(root: str, sizes: Dict[str, Dict[str, object]]) -> None:
    path = os.path.join(root, *SIZE_SNAPSHOT.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sizes, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


def _size_changes(root: str, sizes: Dict[str, Dict[str, object]], threshold: float) -> List[Dict[str, object]]:
    path = os.path.join(root, *SIZE_SNAPSHOT.split("/"))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            prev = json.load(fh)
    except (OSError, ValueError):
        return []
    out = []
    for iid, cur in (sizes or {}).items():
        old = (prev or {}).get(iid) or {}
        try:
            cb, ob = int(cur.get("bytes")), int(old.get("bytes"))
        except (TypeError, ValueError):
            continue
        if ob <= 0:
            continue
        pct = (cb - ob) * 100.0 / ob
        if abs(pct) >= threshold:
            out.append({"id": iid, "from_bytes": ob, "to_bytes": cb,
                        "delta_pct": round(pct, 1)})
    return sorted(out, key=lambda x: -abs(float(x["delta_pct"])))


def build_report(root: str, *, threshold: float = 10.0) -> Dict[str, object]:
    gate = _cat.takeaway_data_gate(root)
    names = [str(n) for n in (gate.get("unclassified") or [])]
    new: List[Dict[str, object]] = []
    for name in names:
        imp = _impact(root, name)
        bucket = classify(name, imp)
        new.append({"name": name, **imp, "suggestion": bucket,
                    "action": {
                        "noise": "改 takeaway_catalog.DATA_NEVER 增加 data/" + name,
                        "baseline": "确认后 python scripts/data_top_level_baseline.py --write",
                        "ask_owner": "规则判不了：请 Owner 决定（可再问是否调 LLM 分析）",
                    }[bucket]})
    # 已被条目 globs 认领的顶层名（新增文件会自动计入，不需要处置）
    claimed: List[Dict[str, str]] = []
    try:
        for name in sorted(os.listdir(os.path.join(root, "data"))):
            rel = "data/" + name
            if _cat._is_excluded(rel, _cat.DATA_NEVER) or _cat.is_secret_path(rel):
                continue
            for item in _cat.ITEMS:
                if item.id == "data_rest" or item.source != _cat.SOURCE_FS or item.group == "offline":
                    continue
                if any(_cat._match_fs_glob(rel, g) for g in item.globs):
                    claimed.append({"name": name, "item": item.id})
                    break
    except OSError:
        pass

    deps: Dict[str, object] = {}
    try:
        from agent.subagent import takeaway_build as _tb
        packs = _tb.offline_packs(root=root)
        latest = packs[0] if packs else None
        deps = {"pack": (latest or {}).get("name"),
                "built_at": (latest or {}).get("built_at"),
                "stale": bool((latest or {}).get("stale")) if latest else None,
                "missing": list((latest or {}).get("gap") or [])[:20],
                "ok": bool(latest) and not (latest or {}).get("stale")
                and not (latest or {}).get("gap")}
    except Exception as exc:  # noqa: BLE001 依赖读不到只少一块
        deps = {"error": type(exc).__name__, "ok": None}

    sizes = _load_sizes(root)
    changes = _size_changes(root, sizes, threshold)
    counts = {"noise": 0, "baseline": 0, "ask_owner": 0}
    for row in new:
        counts[str(row["suggestion"])] += 1
    return {
        "format": "yunshu.takeaway.new_report.v1",
        "ok": bool(gate.get("ok")) and not new,
        "data_top_level": {
            "baseline": gate.get("baseline"),
            "baseline_error": gate.get("baseline_error"),
            "new_count": len(new),
            "counts": counts,
            "new": new,
            "hint": gate.get("hint"),
        },
        "claimed": claimed[:50],
        "dependencies": deps,
        "size_threshold_pct": threshold,
        "size_changes": changes,
        "sizes": sizes,
    }


def render(doc: Dict[str, object]) -> str:
    d = doc["data_top_level"]  # type: ignore[index]
    lines: List[str] = []
    lines.append("新增盘点：data 顶层新增 %d（噪声 %d / 可兜底 %d / 需拍板 %d）"
                 % (d["new_count"], d["counts"]["noise"], d["counts"]["baseline"],
                    d["counts"]["ask_owner"]))  # type: ignore[index]
    if d.get("baseline_error"):
        lines.append("  ! 基线不可用：%s" % d["baseline_error"])
    for row in d["new"]:  # type: ignore[index]
        lines.append("  + data/%s  %d 文件 / %.1f KB  → %s"
                     % (row["name"], row["files"], int(row["bytes"]) / 1024.0,
                        {"noise": "建议进 DATA_NEVER（噪声）",
                         "baseline": "建议重生成基线（data_rest 兜底）",
                         "ask_owner": "规则判不了，请 Owner 拍板"}[row["suggestion"]]))
        lines.append("      下一步：%s" % row["action"])
    if not d["new"]:  # type: ignore[index]
        lines.append("  （无）")
    if doc["claimed"]:
        lines.append("已被现有条目认领、自动计入：%s" % "、".join(
            "%s→%s" % (c["name"], c["item"]) for c in doc["claimed"][:10]))  # type: ignore[index]
    dep = doc["dependencies"]  # type: ignore[index]
    if dep.get("ok") is False:
        lines.append("依赖：离线包 %s 有缺口（stale=%s，缺 %s）→ 需重建离线包"
                     % (dep.get("pack"), dep.get("stale"), "、".join(dep.get("missing") or []) or "—"))
    elif dep.get("ok") is True:
        lines.append("依赖：离线包 %s 覆盖声明依赖（无需处理）" % dep.get("pack"))
    else:
        lines.append("依赖：无可用离线包信息（%s）" % (dep.get("error") or "未构建"))
    if doc["size_changes"]:
        lines.append("条目体积变化 > %s%%：" % doc["size_threshold_pct"])
        for c in doc["size_changes"]:  # type: ignore[index]
            lines.append("  ~ %s  %.1f KB → %.1f KB（%+.1f%%）"
                         % (c["id"], c["from_bytes"] / 1024.0, c["to_bytes"] / 1024.0, c["delta_pct"]))
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="新增盘点 + 无 LLM 归类建议")
    ap.add_argument("--repo", default="", help="仓库根（默认本脚本所在仓库）")
    ap.add_argument("--json", action="store_true", help="输出机读 JSON")
    ap.add_argument("--threshold", type=float, default=10.0, help="体积变化告警百分比（默认 10）")
    ap.add_argument("--no-save", action="store_true", help="不更新体积快照")
    args = ap.parse_args(argv)
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # 管道/CI 统一 UTF-8，避免 cp936 乱码
        except (AttributeError, OSError):
            pass
    root = os.path.abspath(args.repo or str(_REPO_ROOT))
    if not os.path.isdir(os.path.join(root, "data")):
        print("[new-report] 找不到 data/：%s" % root, file=sys.stderr)
        return 2
    doc = build_report(root, threshold=args.threshold)
    if not args.no_save and doc["sizes"]:
        _save_sizes(root, doc["sizes"])  # type: ignore[arg-type]
    if args.json:
        print(json.dumps({k: v for k, v in doc.items() if k != "sizes"},
                         ensure_ascii=False, indent=1))
    else:
        print(render(doc))
    actionable = bool(doc["data_top_level"]["new_count"])  # type: ignore[index]
    dep = doc["dependencies"]  # type: ignore[index]
    return 1 if actionable or dep.get("ok") is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
