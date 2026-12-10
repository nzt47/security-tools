#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""用户可见文案的「退役词」守卫（2026-12-10）

【它防的是什么】2026-10-31 把导航里的「吞噬」改成「能力获取」之后，**只改了导航这一层**：
页面卡片仍是「本机可吞噬源」、帮助仍是「获取外来能力」、评审页仍是「吞噬生成的草稿」。
同一个入口在界面上三套叫法，用户不知道是不是同一个东西。

【怎么判】禁词表**只从** docs/ui/术语表.md 的 terms:forbidden 标记块读
（单一真源，脚本里不写死任何词）。
扫描范围 = ① yunshu-ui/src/**/*.ts(x)，且**先剥注释再扫**；② docs/ui/页面说明/*.md 的 **H1**
（只扫标题：正文里的旧名常是"重组前…"这类历史陈述，判红会把事实记录逼成谎言）：
  - 注释（// 与 /* */）里的旧词不算（注释不是用户可见文案）；
  - 字符串字面量与 JSX 文本里的旧词要红（那就是用户会看到的字）。
剥注释用的是**带字符串状态的小状态机**，不是正则：
  - "http://x" 里的 // 不会被当注释（否则会把整行后半截吃掉，造成假绿）；
  - 模板字符串整体当字符串（里面的中文若渲染出去，也算文案）。

【为什么不用 lint 规则】eslint 只认 AST 的文本节点，取不到「这段话是不是给用户看的」；
而本仓的旧词清理是「按名字批量改名」的运维动作，用一份可读的禁词表 + 一个几十行扫描器
更容易被下一个人维护（改名词只需改术语表一行）。

用法::

    python scripts/audit/ui_terms_guard.py            # 等价 --check
    python scripts/audit/ui_terms_guard.py --check    # 有命中 => 退出码 1
    python scripts/audit/ui_terms_guard.py --json     # 机器可读
    python scripts/audit/ui_terms_guard.py --list     # 只打印禁词表

退出码：0 = 干净；1 = 有命中；2 = 术语表读不了。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GLOSSARY = os.path.join(ROOT, "docs", "ui", "术语表.md")
SRC_DIR = os.path.join(ROOT, "yunshu-ui", "src")
#: 页面说明目录：这里的 **H1** 也扫（正文不扫，见 scan_doc_titles）
PAGE_DOCS = os.path.join(ROOT, "docs", "ui", "页面说明")

START_MARK = "<!-- terms:forbidden -->"
END_MARK = "<!-- /terms:forbidden -->"
SKIP_SUFFIXES = (".test.tsx", ".test.ts", ".guard.test.ts", ".d.ts")
#: 三种字符串引号；反引号用 chr 写，避免本文件自己的模板/转义混乱
QUOTES = ('"', "'", chr(96))


def load_forbidden(path: str = GLOSSARY) -> List[Tuple[str, str, str]]:
    """从术语表读禁词：返回 [(退役词, 替换为, 生效日期)]，按词长降序（长子串先匹配）"""
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if START_MARK not in text or END_MARK not in text:
        raise ValueError("术语表缺少 terms:forbidden 标记块：%s" % path)
    block = text.split(START_MARK, 1)[1].split(END_MARK, 1)[0]
    rows: List[Tuple[str, str, str]] = []
    for raw in block.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        term, repl = cells[0], cells[1]
        if not term or term == "退役词" or set(term) <= set("-: "):
            continue
        date = cells[2] if len(cells) > 2 else ""
        rows.append((term, repl, date))
    rows.sort(key=lambda r: -len(r[0]))
    return rows


def strip_comments(src: str) -> str:
    """把 JS/TS 源码里的注释替换成空格（保留换行与列位置），字符串原样保留"""
    out: List[str] = []
    i, n = 0, len(src)
    mode: Optional[str] = None  # None | "line" | "block" | 引号字符
    while i < n:
        ch = src[i]
        if mode == "line":
            if ch == "\n":
                mode = None
                out.append(ch)
            else:
                out.append(" ")
            i += 1
            continue
        if mode == "block":
            if src.startswith("*/", i):
                mode = None
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue
        if mode in QUOTES:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if ch == mode:
                mode = None
            i += 1
            continue
        if src.startswith("//", i):
            mode = "line"
            out.append("  ")
            i += 2
            continue
        if src.startswith("/*", i):
            mode = "block"
            out.append("  ")
            i += 2
            continue
        if ch in QUOTES:
            mode = ch
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def scan_text(text: str, forbidden: Sequence[Tuple[str, str, str]]) -> List[Dict[str, Any]]:
    """在（已剥注释的）文本里找禁词；同一位置被长子串命中后遮蔽，避免重复计数"""
    hits: List[Dict[str, Any]] = []
    masked = text
    for term, repl, date in forbidden:
        start = 0
        while True:
            idx = masked.find(term, start)
            if idx < 0:
                break
            line_no = masked.count("\n", 0, idx) + 1
            line_start = masked.rfind("\n", 0, idx) + 1
            line_end = text.find("\n", idx)
            if line_end < 0:
                line_end = len(text)
            hits.append({
                "term": term, "replacement": repl, "since": date,
                "line": line_no, "col": idx - line_start + 1,
                "snippet": text[line_start:line_end].strip()[:140],
            })
            masked = masked[:idx] + (" " * len(term)) + masked[idx + len(term):]
            start = idx + len(term)
    return hits


def iter_sources(src_dir: str) -> List[str]:
    files: List[str] = []
    for base, dirs, names in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "dist", ".git")]
        for name in names:
            if not (name.endswith(".ts") or name.endswith(".tsx")):
                continue
            if name.endswith(SKIP_SUFFIXES):
                continue
            files.append(os.path.join(base, name))
    return sorted(files)


def scan_doc_titles(docs_dir: str, forbidden: Sequence[Tuple[str, str, str]]) -> List[Dict[str, Any]]:
    """页面说明的 **H1** 也必须用现行导航名（2026-12-11 补）

    【为什么只扫 H1】正文里的旧桶名常常是**历史陈述**（"2026-11-21 重组前，这是「治理与运营」
    桶里的五个独立叶子"），判红会把事实记录逼成谎言；而 H1 是"这页在哪"的**现行坐标**，
    写旧名就是错的 —— 2026-12-11 实测 4 个页面说明的标题还写着拆桶前的路径
    （系统管理 → …、治理与运营 → …），正是因为 11-21 那轮只改了导航。
    """
    out: List[Dict[str, Any]] = []
    if not os.path.isdir(docs_dir):
        return out
    for name in sorted(os.listdir(docs_dir)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(docs_dir, name)
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            title = ""
            for line in fh:
                if line.strip():
                    title = line.strip()
                    break
        if not title.startswith("# "):
            continue
        for hit in scan_text(title, forbidden):
            try:  # 跨盘符时 relpath 会抛 ValueError（Windows 的 tmp 在 D:、仓在 C:，CI 实测）
                hit["file"] = os.path.relpath(path, ROOT).replace("\\", "/")
            except ValueError:
                hit["file"] = path.replace("\\", "/")
            hit["scope"] = "doc-title"
            out.append(hit)
    return out


def run(src_dir: str = SRC_DIR, glossary: str = GLOSSARY,
        docs_dir: str = PAGE_DOCS) -> Dict[str, Any]:
    forbidden = load_forbidden(glossary)
    findings: List[Dict[str, Any]] = []
    for path in iter_sources(src_dir):
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        for hit in scan_text(strip_comments(raw), forbidden):
            hit["file"] = os.path.relpath(path, ROOT).replace("\\", "/")
            findings.append(hit)
    doc_findings = scan_doc_titles(docs_dir, forbidden)
    findings.extend(doc_findings)
    return {
        "forbidden": [{"term": t, "replacement": r, "since": d} for t, r, d in forbidden],
        "scanned_dir": os.path.relpath(src_dir, ROOT).replace("\\", "/"),
        "scanned_docs": os.path.relpath(docs_dir, ROOT).replace("\\", "/"),
        "findings": findings,
        "ok": not findings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="用户可见文案的退役词守卫（禁词表读 docs/ui/术语表.md）")
    ap.add_argument("--check", action="store_true", help="有命中就退出码 1（默认行为）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--list", action="store_true", help="只打印禁词表")
    ap.add_argument("--src", default=SRC_DIR, help="扫描目录（默认 yunshu-ui/src）")
    ap.add_argument("--glossary", default=GLOSSARY, help="术语表路径")
    args = ap.parse_args(argv)

    try:
        report = run(args.src, args.glossary)
    except Exception as exc:  # noqa: BLE001 读不到术语表属于配置错误，明确报出来
        print("[ERR] 读取术语表失败：%s" % exc, file=sys.stderr)
        return 2

    if args.list:
        for row in report["forbidden"]:
            print("%s -> %s（%s）" % (row["term"], row["replacement"], row["since"]))
        return 0
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    print("== 用户可见文案 · 退役词 ==")
    print("禁词表   : docs/ui/术语表.md（%d 条）" % len(report["forbidden"]))
    print("扫描目录 : %s" % report["scanned_dir"])
    if report["ok"]:
        print("结论     : OK（没有退役词）")
        return 0
    print("命中     : %d 处" % len(report["findings"]))
    for hit in report["findings"]:
        print("  %s:%d:%d  「%s」→「%s」" % (hit["file"], hit["line"], hit["col"], hit["term"], hit["replacement"]))
        print("      %s" % hit["snippet"])
    print("结论     : 失败。按术语表逐处改文案；别改禁词表来放水（改名走术语表第 4 节三步）。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
