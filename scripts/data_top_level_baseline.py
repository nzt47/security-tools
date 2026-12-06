#!/usr/bin/env python3
"""data/ 顶层归类基线：生成 / 校验（2026-12-07）

带走包的 `data_rest` 是**目录级兜底**：任何没被条目认领、也不在 `DATA_NEVER` 的 data/
顶层名，都会被整目录静默带走（本机实测 174 个名字 / 28 个目录 / 222 个文件）。
本脚本把「当前确认可以交给兜底」的那批名字固化成基线
（`config/takeaway_data_top_level.json`），构建脚本再按它报「新增未归类」。

口径（见 docs/handoff/口径.md §24）：
  * **committed baseline**：基线进仓库，review 后才变；不靠"本机看起来正常"；
  * **数字折叠 glob**：基线里带数字的名字折成 `*` 模式（`skill_usage_events-2026-10-28.jsonl`
    ⇒ `skill_usage_events-*-*-*.jsonl`），按日期滚动的台账每天换名也不会天天报"新增"；
  * **构建前告警**：构建脚本默认只提示并写进状态；`--strict-data-classify` 才拦构建。

用法：
    python scripts/data_top_level_baseline.py --check   # 有新增/基线缺失 ⇒ exit 1
    python scripts/data_top_level_baseline.py --write   # 重生成基线（review 后再提交）

退出码：0 通过 / 1 有新增或基线不可用 / 2 参数错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:  # 允许从任意 cwd 运行
    sys.path.insert(0, str(_REPO_ROOT))

from agent.subagent import takeaway_catalog as _cat  # noqa: E402


def baseline_path(root: str) -> str:
    return os.path.join(os.path.abspath(root), *_cat.DATA_TOP_LEVEL_BASELINE.split("/"))


def build_doc(root: str) -> Dict[str, object]:
    """当前基线文档（--write 写它；--check 用它对比）"""
    names = _cat.data_top_level_unclaimed(root)
    return {
        "format": _cat.DATA_TOP_LEVEL_FORMAT,
        "note": ("这些 data/ 顶层名当前都交给 data_rest 兜底带走（已确认可接受）。"
                 "新增顶层名默认告警：要么加目录条目（include），要么进 DATA_NEVER，"
                 "确认就该兜底后再 --write 重生成并提交。"),
        "fold": "digits",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "names": names,
    }


def write_baseline(root: str) -> Dict[str, object]:
    path = baseline_path(root)
    before = _cat.load_data_top_level_baseline(root)
    old = {str(n) for n in (before.get("names") or [])}
    doc = build_doc(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    names = [str(n) for n in doc["names"]]  # type: ignore[index]
    return {"path": path, "count": len(names),
            "added": sorted(set(names) - old), "removed": sorted(old - set(names))}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="data/ 顶层归类基线（生成 / 校验）")
    ap.add_argument("--repo", default="", help="仓库根（默认本脚本所在仓库）")
    ap.add_argument("--write", action="store_true", help="重生成基线（review 后再提交）")
    ap.add_argument("--check", action="store_true", help="校验基线是否覆盖当前 data/ 顶层（默认动作）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.repo or str(_REPO_ROOT))
    if args.write and args.check:
        print("[data-top-level] --write 与 --check 只能二选一", file=sys.stderr)
        return 2
    if args.write:
        res = write_baseline(root)
        print("[data-top-level] 已写 %s（%d 个名字）" % (res["path"], res["count"]))
        for name in res["added"]:  # type: ignore[union-attr]
            print("[data-top-level]   + %s" % name)
        for name in res["removed"]:  # type: ignore[union-attr]
            print("[data-top-level]   - %s" % name)
        return 0
    gate = _cat.takeaway_data_gate(root)
    counts = gate["counts"]  # type: ignore[index]
    print("[data-top-level] 未归类 %s / 基线 %s / 新增 %s"
          % (counts["unclaimed"], counts["baseline"], counts["new"]))
    if gate["baseline_error"]:
        print("[data-top-level] 基线不可用：%s" % gate["baseline_error"])
    new: List[str] = list(gate["unclassified"])  # type: ignore[arg-type]
    if new:
        print("[data-top-level] 新增未归类（会被 data_rest 兜底带走）：%s" % "、".join(new))
        print("[data-top-level] %s" % gate["hint"])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
