
"""后端 markdown 星号扫描（只读）：把 agent/ 里"会进 JSON 载荷的字符串"与"别处"分开。

为什么需要：前端已有 literalBold 守卫，但后端拼给界面的文案（note / description / detail ...）
是把星号原样送进 JSON 的 —— 前端渲染不了 markdown，用户看到 **重点**。
而同一批星号在别处是**有意**的：IM 通知（markdown 端会渲染）、喂给 LLM 的提示词、日志。

本脚本按 AST 找到"字符串字面量里成对星号"，并尽量标出它属于哪个字段
（dict 的键 / 关键字参数名），供人工分三类：
  ① 上屏载荷（note/hint/description/detail/label/title/message）→ 应去星或改「」
  ② 其它位置（提示词/日志/IM/PR 模板）→ 保留，但要在文档写明"这里的星号是有意的"

用法：python scripts/audit/backend_markdown_scan.py [--json] [--only-tagged]
退出码恒 0（扫描报告，不是闸门）。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
AGENT = ROOT / "agent"
PAIR = re.compile(r"\*\*[^*\n]+\*\*")
UI_KEYS = {"note", "hint", "description", "detail", "reason", "label", "title",
           "text", "summary", "tips", "help", "message", "error"}
SKIP = {"data", "__pycache__", "checkpoints"}


def _scan_file(path: Path) -> list[dict]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return []
    doc: set[tuple[int, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                doc.add((body[0].value.lineno, body[0].value.end_lineno))
    tagged: dict[tuple[int, int], str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value in UI_KEYS \
                        and isinstance(v, ast.Constant) and isinstance(v.value, str):
                    tagged[(v.lineno, v.end_lineno)] = "dict:" + str(k.value)
        if isinstance(node, ast.Call):
            for kw in node.keywords or []:
                if kw.arg in UI_KEYS and isinstance(kw.value, ast.Constant) \
                        and isinstance(kw.value.value, str):
                    tagged[(kw.value.lineno, kw.value.end_lineno)] = "kw:" + str(kw.arg)
            # 【2026-12-12】位置参数描述：registry 的 _c/_a/_b/_d(key, cat, default, "desc", ...)
            #   上一版只按"关键字参数名"打标 ⇒ 682 条开关说明全部漏掉（部署后真机才发现 71 条带星号）。
            fname = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if fname in {"_c", "_a", "_b", "_d"} and len(node.args) >= 4:
                arg = node.args[3]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    tagged[(arg.lineno, arg.end_lineno)] = "pos:" + str(fname) + "[3]"
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if (node.lineno, node.end_lineno) in doc:
            continue
        if not PAIR.search(node.value):
            continue
        out.append({
            "file": str(path.relative_to(ROOT)),
            "line": node.lineno,
            "field": tagged.get((node.lineno, node.end_lineno), ""),
            "text": node.value.replace("\n", " ")[:140],
        })
    return out


def scan() -> list[dict]:
    rows = []
    for p in sorted(AGENT.rglob("*.py")):
        if any(part in SKIP for part in p.parts):
            continue
        rows.extend(_scan_file(p))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="后端 markdown 星号扫描（只读）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--only-tagged", action="store_true", help="只列带字段名的（疑似上屏）")
    args = ap.parse_args(argv)

    rows = scan()
    tagged = [r for r in rows if r["field"]]
    if args.only_tagged:
        rows = tagged
    if args.json:
        print(json.dumps({"total": len(rows), "tagged": len(tagged), "rows": rows},
                         ensure_ascii=False, indent=1))
        return 0
    print(f"后端成对星号：{len(rows)} 处（其中带字段名、疑似上屏 {len(tagged)} 处）")
    by_field: dict[str, int] = {}
    for r in tagged:
        by_field[r["field"]] = by_field.get(r["field"], 0) + 1
    print("字段分布:", dict(sorted(by_field.items(), key=lambda kv: -kv[1])))
    print("")
    for r in tagged:
        print(f"{r['file']}:{r['line']} [{r['field']}] {r['text'][:110]}")
    if not args.only_tagged and len(rows) > len(tagged):
        print("")
        print(f"另有 {len(rows) - len(tagged)} 处无字段名（提示词/日志/IM 等，需人工判断）")
    print("")
    print("处置：① 上屏载荷 → 去星或改「」；② 提示词/日志/IM → 保留，并在文档写明是有意的。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
