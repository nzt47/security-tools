# -*- coding: utf-8 -*-
"""补齐缺 job 的草稿（只补缺、幂等；默认 dry-run，--apply 才写）。"""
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
    ap.add_argument("--apply", action="store_true", help="落盘（缺省只列候选，不写）")
    args = ap.parse_args()
    from agent.skills_mgmt.transform.reconcile import backfill_missing_draft_jobs
    res = backfill_missing_draft_jobs(dry_run=not args.apply)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    raise SystemExit(main())
