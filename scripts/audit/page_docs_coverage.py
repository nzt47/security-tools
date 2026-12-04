#!/usr/bin/env python
"""页面说明文档覆盖检查（2026-12-04）

【为什么需要】Owner 口径：**每次开发界面都要附一份说明性文档**（意义作用 / 设计目的 / 能做什么）
+ 操作指南。靠"记得写"必然漏；这里把它变成和 UI 量具同级的门禁。

规则：
  · 每个页面入口（src/pages/**/index.tsx）都要有 docs/ui/页面说明/<slug>.md；
  · slug = 相对 pages 的路径，'/' 换成 '-'，去掉 '/index.tsx'
    （例：src/pages/hub/assets/index.tsx → hub-assets.md）；
  · 存量缺口记在 data/page_docs_baseline.json（**只降不升**）：新页面缺文档 ⇒ 红；
    补了文档但没从基线里删 ⇒ 也红（防止基线永远躺着）。

用法：
    python scripts/audit/page_docs_coverage.py            # 生成/更新缺失清单（不写基线）
    python scripts/audit/page_docs_coverage.py --check    # 门禁（CI / npm run ui:check 用）
    python scripts/audit/page_docs_coverage.py --write-baseline   # 补文档后收紧基线

退出码：0 通过 / 1 有新增缺口或基线过期 / 2 环境错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "yunshu-ui" / "src" / "pages"
DOCS = ROOT / "docs" / "ui" / "页面说明"
BASELINE = ROOT / "data" / "page_docs_baseline.json"


def page_slugs() -> list[str]:
    out: list[str] = []
    if not PAGES.is_dir():
        return out
    for path in sorted(PAGES.rglob("index.tsx")):
        rel = path.relative_to(PAGES).as_posix()
        out.append(rel[: -len("/index.tsx")].replace("/", "-"))
    return out


def load_baseline() -> set[str]:
    try:
        doc = json.loads(BASELINE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    items = doc.get("missing") if isinstance(doc, dict) else doc
    return {str(x) for x in (items or [])}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="页面说明文档覆盖检查")
    parser.add_argument("--check", action="store_true", help="门禁模式：新增缺口/基线过期即非零退出")
    parser.add_argument("--write-baseline", action="store_true", help="把当前缺口写进基线（只应在补完文档后收紧）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    slugs = page_slugs()
    if not slugs:
        print("[ERR] 找不到页面入口：" + str(PAGES), file=sys.stderr)
        return 2
    have = {s for s in slugs if (DOCS / (s + ".md")).is_file()}
    missing = sorted(set(slugs) - have)
    baseline = load_baseline()
    new_gaps = sorted(set(missing) - baseline)
    stale = sorted(baseline - set(missing))

    report = {"pages": len(slugs), "documented": len(have),
              "missing": missing, "new_gaps": new_gaps, "stale_baseline": stale}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("页面入口 %d 个 / 已写说明 %d / 缺 %d" % (len(slugs), len(have), len(missing)))
        for s in missing:
            print("  缺：" + s)
        if new_gaps:
            print("[FAIL] 以下页面缺 docs/ui/页面说明/<slug>.md（规范：每个界面都要有说明 + 操作指南）：")
            for s in new_gaps:
                print("  - " + s)
        if stale:
            print("[FAIL] 基线里有已补上文档的页面，请删掉（基线只降不升）：")
            for s in stale:
                print("  - " + s)

    if args.write_baseline:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps({"missing": missing}, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
        print("[OK] 已写入基线：" + str(BASELINE.relative_to(ROOT)) + "（%d 项）" % len(missing))
        return 0

    if not args.check:
        return 0
    if new_gaps or stale:
        return 1
    print("[OK] 页面说明文档覆盖通过（缺口 %d 个，均在基线内）" % len(missing))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
