# -*- coding: utf-8 -*-
"""受控试运行技能 assets 里的 .mjs/.cjs/.js（Node 权限模型沙箱，需 --confirm）。"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skill-id", required=True)
    ap.add_argument("--path", default="", help="assets 下相对路径，如 scripts/novel-art.mjs")
    ap.add_argument("--list", action="store_true", help="只列出可试运行的 Node 脚本")
    ap.add_argument("--confirm", action="store_true", help="显式确认执行（缺少则只预览，不跑）")
    ap.add_argument("--timeout", type=int, default=20)
    args = ap.parse_args()
    from agent.skills_mgmt import node_sandbox
    if args.list or not args.path:
        print(json.dumps(node_sandbox.list_node_assets(args.skill_id), ensure_ascii=False, indent=1))
        return 0
    if not args.confirm:
        print("未确认：加 --confirm 才能在沙箱里执行（Node --permission，fs 只限临时目录）")
        return 2
    out = node_sandbox.run_node_asset(args.skill_id, args.path, timeout_sec=args.timeout)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    raise SystemExit(main())
