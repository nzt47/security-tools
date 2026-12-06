#!/usr/bin/env python3
"""带走包备份 CLI（2026-12-06）

用法：
    python scripts/takeaway_backup.py --status          # 配置 + 最近一次 + 历史（只读）
    python scripts/takeaway_backup.py --plan            # 将带什么/需要多少空间/将删哪些（只读）
    python scripts/takeaway_backup.py --now             # 立刻跑一次（构建→校验→保留）
    python scripts/takeaway_backup.py --verify <tar.gz> # 只回读校验一个产物
    python scripts/takeaway_backup.py --drill [tar.gz]  # 恢复演练（缺省用最近一次产物）
    python scripts/takeaway_backup.py --prune           # 只按保留策略清理

退出码：0 成功 / 1 备份失败（带 error_code）/ 2 参数或配置错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# CLI 也要读 .env：否则 --status 会把 ENABLED/AT/KEEP_* 读成代码默认值（与线上不一致）
try:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
except ImportError:  # pragma: no cover 没装 python-dotenv 时退化为纯环境变量
    pass

from agent.subagent import takeaway_backup as B  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="带走包每日备份")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="读状态（配置/最近一次/历史）")
    group.add_argument("--plan", action="store_true", help="只读预检")
    group.add_argument("--now", action="store_true", help="立刻备份一次")
    group.add_argument("--prune", action="store_true", help="只清理旧包")
    group.add_argument("--verify", default="", metavar="TAR_GZ", help="回读校验产物")
    group.add_argument("--drill", nargs="?", const="", default=None, metavar="TAR_GZ",
                       help="恢复演练：解包 + 逐文件校验 + SQLite quick_check（缺省用最近一次产物）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    if args.drill is not None and not args.drill:
        last = B.status().get("last") or {}
        args.drill = str(last.get("artifact") or "")
        if not args.drill:
            print("[backup] 没有可演练的产物（先跑一次 --now）")
            return 2

    try:
        if args.status:
            doc = B.status()
        elif args.plan:
            doc = B.plan()
        elif args.prune:
            doc = B.prune()
        elif args.verify:
            doc = B.verify(args.verify)
        elif args.drill:
            doc = B.drill(args.drill)
        else:
            doc = B.run()
    except B.BackupError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "error": str(exc)},
                         ensure_ascii=False, indent=1) if args.json
              else "[backup] 失败 %s：%s" % (exc.code, exc))
        return 1
    if args.json:
        print(json.dumps({"ok": True, **doc}, ensure_ascii=False, indent=1))
        return 0
    if args.verify:
        print("[backup] 校验 %s：%s（checked=%d mismatch=%d missing=%d）"
              % (args.verify, "通过" if doc.get("ok") else "不通过",
                 doc.get("checked", 0), doc.get("mismatch_count", 0),
                 doc.get("missing_count", 0)))
        return 0 if doc.get("ok") else 1
    if args.drill:
        print("[backup] 演练 %s：%s（文件 %d / 清单校验 %d / mismatch %d / missing %d / sqlite %d）"
              % (doc.get("artifact"), "通过" if doc.get("ok") else "不通过",
                 doc.get("files") or 0, doc.get("checked") or 0,
                 doc.get("mismatch") or 0, doc.get("missing") or 0,
                 len(doc.get("sqlite") or [])))
        for err in (doc.get("errors") or []):
            print("[backup] 错误：%s" % err)
        return 0 if doc.get("ok") else 1
    if args.status:
        last = doc.get("last") or {}
        print("[backup] 启用=%s 时刻=%s 目录=%s 保留=%s日/%s周 下次=%s"
              % (doc.get("enabled"), doc.get("at"), doc.get("dir"),
                 doc.get("keep_daily"), doc.get("keep_weekly"), doc.get("next_at")))
        print("[backup] 最近一次：%s %s %s"
              % (last.get("status", "无"), last.get("at", ""),
                 last.get("name", "")))
        print("[backup] 过期=%s 上次成功=%s 小时前"
              % (doc.get("stale"), doc.get("last_success_hours")))
        drill = doc.get("last_drill") or {}
        if drill:
            print("[backup] 最近演练：%s %s（文件 %s / mismatch %s / missing %s）"
                  % ("通过" if drill.get("ok") else "不通过",
                     drill.get("at", ""), drill.get("files"), drill.get("mismatch"),
                     drill.get("missing")))
        return 0
    if args.plan:
        print("[backup] 预检：%d 项 / %d 文件 / %.1f MB；需要 %.1f GB 可用 %.1f GB（%s）"
              % (doc["item_count"], doc["files"], doc["bytes"] / 1048576,
                 doc["required_bytes"] / 1073741824, doc["free_bytes"] / 1073741824,
                 "够" if doc["space_ok"] else "不够"))
        print("[backup] 将清理：%s" % (", ".join(doc["prune_candidates"]) or "无"))
        return 0
    if args.prune:
        deleted = doc.get("deleted") or []
        print("[backup] 已删 %d 个：%s" % (len(deleted), ", ".join(deleted)))
        return 0
    print("[backup] 完成：%s %s（%.1f MB，校验 %d 文件，耗时 %.1fs）"
          % (doc.get("status"), doc.get("name"), (doc.get("bytes") or 0) / 1048576,
             doc.get("files") or 0, doc.get("duration_s") or 0))
    if doc.get("pruned"):
        print("[backup] 已清理：%s" % ", ".join(doc["pruned"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
