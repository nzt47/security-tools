#!/usr/bin/env python3
"""一键到底（2026-12-09）：新增归类 → 依赖重建 → 带走包重建

为什么是独立脚本而不是塞进 HTTP 请求：
  * 仓库级离线包要联网下载 + 校验，几分钟；带走包 full 约 45-100s；
  * 这些步骤必须可中断、可重跑、失败能看出停在哪一步，不能占住请求线程。

用法：
    python scripts/takeaway_autopilot.py                 # 只读预演（默认）
    python scripts/takeaway_autopilot.py --yes           # 真执行
    python scripts/takeaway_autopilot.py --yes --profiles full
    python scripts/takeaway_autopilot.py --yes --skip-offline
    python scripts/takeaway_autopilot.py --json

阶段：
  1) data/ 顶层新增按规则落地（noise→DATA_NEVER / baseline→基线）；ask_owner 存在 ⇒ 停，交人；
  2) 最近离线包 stale/gap ⇒ 跑 scripts/build_repo_offline_pack.py --bundle-python --allow-sdist --tar；
  3) 每个 profile 跑 scripts/build_takeaway_pack.py（复用最新离线包目录）。

退出码：0 完成/预演无阻塞；2 规则判不了（需 Owner/LLM）；3 某一步失败。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from agent.subagent import takeaway_build as _build  # noqa: E402
from agent.subagent import takeaway_catalog as _cat  # noqa: E402


def _run(cmd: Sequence[str], root: str) -> int:
    print("[autopilot] $ " + " ".join(cmd))
    proc = subprocess.run(list(cmd), cwd=root)
    return int(proc.returncode)


def _offline_state(root: str) -> Dict[str, object]:
    packs = _build.offline_packs(root=root)
    latest = packs[0] if packs else None
    # 只要有一个不 stale 的包就不必重建；优先用它（最新包可能只是某个分身的小包）
    fresh = next((p for p in packs if not p.get("stale")), None)
    selected = fresh or latest
    return {"packs": packs, "latest": latest, "fresh": fresh, "selected": selected,
            "stale": selected is None or bool(selected.get("stale")),
            "gap": list((selected or {}).get("gap") or [])}


def build_plan(root: str) -> Dict[str, object]:
    rep = _cat.new_top_level_report(root)
    rows = list(rep.get("rows") or [])
    noise = [r["name"] for r in rows if r.get("suggestion") == "noise"]
    baseline = [r["name"] for r in rows if r.get("suggestion") == "baseline"]
    owner = [r["name"] for r in rows if r.get("suggestion") == "ask_owner"]
    off = _offline_state(root)
    return {"report": rep, "noise": noise, "baseline": baseline, "owner": owner,
            "offline": off, "blocked": bool(owner)}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="一键到底：归类 → 依赖 → 带走包")
    ap.add_argument("--repo", default="", help="仓库根（默认本脚本所在仓库）")
    ap.add_argument("--profiles", default="full,clone", help="要重建的包，默认 full,clone")
    ap.add_argument("--yes", action="store_true", help="真执行（默认只预演）")
    ap.add_argument("--skip-offline", action="store_true", help="即使依赖过期也不重建离线包")
    ap.add_argument("--json", action="store_true", help="输出计划/结果 JSON")
    args = ap.parse_args(argv)
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    root = os.path.abspath(args.repo or str(_REPO_ROOT))
    plan = build_plan(root)
    profiles = [p.strip() for p in str(args.profiles).split(",") if p.strip()]
    bad = [p for p in profiles if p not in ("full", "clone")]
    if bad:
        print("[autopilot] 未知 profile：%s（只认 full/clone）" % "、".join(bad), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({k: v for k, v in plan.items() if k != "report"},
                         ensure_ascii=False, indent=1))
    else:
        print("[autopilot] 新增：噪声 %d / 可兜底 %d / 需拍板 %d"
              % (len(plan["noise"]), len(plan["baseline"]), len(plan["owner"])))
        for name in plan["noise"]:
            print("  + data/%s → DATA_NEVER" % name)
        for name in plan["baseline"]:
            print("  + data/%s → 顶层基线（data_rest 兜底）" % name)
        for name in plan["owner"]:
            print("  ! data/%s → 规则判不了，停（交 Owner/LLM）" % name)
        off = plan["offline"]
        print("[autopilot] 离线包：%s，%s"
              % ((off["selected"] or {}).get("name") or "无",
                 ("需重建（缺 %s）" % "、".join(off["gap"] or ["?"])) if off["stale"] else "新鲜（可直接复用）"))
        print("[autopilot] 计划重建：%s" % "、".join(profiles))
    if plan["blocked"]:
        return 2
    if not args.yes:
        print("[autopilot] 预演结束；确认后加 --yes 真执行")
        return 0

    if plan["noise"] or plan["baseline"]:
        res = _cat.apply_new_top_level(root)
        print("[autopilot] 已归类：DATA_NEVER %s / 基线 %s"
              % (res.get("data_never"), res.get("baseline")))
    if plan["offline"]["stale"] and not args.skip_offline:
        code = _run([sys.executable, "scripts/build_repo_offline_pack.py",
                     "--bundle-python", "--allow-sdist", "--tar"], root)
        if code != 0:
            print("[autopilot] 离线包重建失败（exit %d）" % code, file=sys.stderr)
            return 3
    selected = _offline_state(root)["selected"] or {}
    pack_dir = str(selected.get("path") or "")
    for profile in profiles:
        cmd = [sys.executable, "scripts/build_takeaway_pack.py", "--profile", profile]
        if pack_dir:
            cmd += ["--offline-pack-dir", pack_dir]
        code = _run(cmd, root)
        if code != 0:
            print("[autopilot] %s 包构建失败（exit %d）" % (profile, code), file=sys.stderr)
            return 3
    print("[autopilot] 完成：%s" % "、".join(profiles))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
