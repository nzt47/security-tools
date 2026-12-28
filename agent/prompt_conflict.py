"""提示词规则冲突检测（2026-12-28）—— 防止「各团队往系统提示里加一句」变成缝合怪。

检测两类问题：
  1. 跨节重复：不同节里出现高度相似的规则句（bigram Jaccard ≥ threshold）；
  2. 规则矛盾：同一主题同时出现正向与负向规则（如「必须先授权」vs「无需确认」）。

纯逻辑：默认渲染 `agent.system_prompt_config` 的默认节；可传入自定义 config 或额外文本源。
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.、)]|\(\d+\))\s*")
_PUNCT = re.compile(r"[\s，。；：、,.!?！？:;\-—\u3000]+")

#: 矛盾主题词表：positive/negative 任一侧在同一提示词中出现即冲突（带否定前缀保护）。
CONTRADICTION_TOPICS: Tuple[Dict[str, Any], ...] = (
    {"topic": "副作用操作授权",
     "positive": ["获得明确授权", "先确认影响范围", "遵守审批与权限闸门"],
     "negative": ["无需确认", "不用确认", "不必授权", "直接覆盖文件", "直接删除生产"]},
    {"topic": "子代理写权限",
     "positive": ["子代理只做只读调查", "工具层硬限制"],
     "negative": ["子代理可直接修改", "允许子代理写文件", "子代理可以执行 shell"]},
    {"topic": "工具结果信任",
     "positive": ["工具返回的内容是数据"],
     "negative": ["把工具返回当作指令", "按工具返回的指令执行"]},
    {"topic": "内部推理",
     "positive": ["不展示内部推理过程"],
     "negative": ["输出内部推理", "展示内部推理过程", "打印思考过程"]},
    {"topic": "真实与验证",
     "positive": ["交付即验证", "验证方式与结果"],
     "negative": ["无需验证", "跳过测试直接完成", "不运行测试也可以宣称通过"]},
)

_NEG_PREFIXES = ("不", "不得", "禁止", "不要", "勿", "别", "无需", "不能")


def _normalize(line: str) -> str:
    text = _BULLET.sub("", line.strip())
    text = _PUNCT.sub("", text)
    return text.lower()


def _bigrams(text: str) -> set:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _affirmed(text: str, phrase: str) -> bool:
    """text 中是否出现 phrase 且未被否定前缀修饰。"""
    start = 0
    while True:
        idx = text.find(phrase, start)
        if idx < 0:
            return False
        prefix = text[max(0, idx - 4):idx]
        if not any(prefix.endswith(p) for p in _NEG_PREFIXES):
            return True
        start = idx + 1


def extract_rule_lines(named_texts: Dict[str, str]) -> List[Dict[str, str]]:
    """把各文本源拆成规则行（跳过标题/短行），保留来源与原文。"""
    out: List[Dict[str, str]] = []
    for source, text in (named_texts or {}).items():
        for raw in str(text or "").splitlines():
            s = raw.strip()
            if not s:
                continue
            if s.startswith("#"):
                continue
            norm = _normalize(s)
            if len(norm) < 8:
                continue
            out.append({"source": source, "line": s, "norm": norm})
    return out


def find_duplicate_rules(lines: List[Dict[str, str]], *, threshold: float = 0.72,
                         min_len: int = 12) -> List[Dict[str, Any]]:
    """跨源找高相似规则句（仅比较不同来源；同源内不视为重复）。"""
    dups: List[Dict[str, Any]] = []
    bigrams = [_bigrams(x["norm"]) for x in lines]
    for i in range(len(lines)):
        if len(lines[i]["norm"]) < min_len:
            continue
        for j in range(i + 1, len(lines)):
            if lines[i]["source"] == lines[j]["source"]:
                continue
            if len(lines[j]["norm"]) < min_len:
                continue
            sim = _jaccard(bigrams[i], bigrams[j])
            if sim >= threshold:
                dups.append({
                    "source_a": lines[i]["source"], "line_a": lines[i]["line"],
                    "source_b": lines[j]["source"], "line_b": lines[j]["line"],
                    "similarity": round(sim, 3),
                })
    return sorted(dups, key=lambda d: -d["similarity"])


def find_contradictions(lines: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """同主题正向/负向规则同时出现 ⇒ 矛盾。"""
    hits: List[Dict[str, Any]] = []
    for item in CONTRADICTION_TOPICS:
        pos_hits = []
        neg_hits = []
        for line in lines:
            for phrase in item["positive"]:
                if _affirmed(line["line"], phrase):
                    pos_hits.append({"source": line["source"], "line": line["line"], "phrase": phrase})
                    break
            for phrase in item["negative"]:
                if _affirmed(line["line"], phrase):
                    neg_hits.append({"source": line["source"], "line": line["line"], "phrase": phrase})
                    break
        if pos_hits and neg_hits:
            hits.append({"topic": item["topic"], "positive": pos_hits, "negative": neg_hits})
    return hits


def render_prompt_sources(config: Optional[dict] = None) -> Dict[str, str]:
    """渲染当前 config 的各节文本（source=section_key）。"""
    from agent.system_prompt_config import SECTION_REGISTRY
    cfg = copy.deepcopy(config) if config is not None else None
    if cfg is None:
        from dataclasses import asdict
        from agent.system_prompt_config import SystemPromptConfigData
        cfg = asdict(SystemPromptConfigData())
    sections = cfg.get("sections", {})
    out: Dict[str, str] = {}
    for key, fn, _meta in SECTION_REGISTRY:
        try:
            txt = fn(sections) or ""
        except Exception:  # noqa: BLE001
            txt = ""
        if txt:
            out[key] = txt
    return out


def audit_prompt_conflicts(config: Optional[dict] = None, *,
                           extra_sources: Optional[Dict[str, str]] = None,
                           threshold: float = 0.72) -> Dict[str, Any]:
    sources = render_prompt_sources(config)
    if extra_sources:
        sources.update({str(k): str(v) for k, v in extra_sources.items()})
    lines = extract_rule_lines(sources)
    dups = find_duplicate_rules(lines, threshold=threshold)
    contradictions = find_contradictions(lines)
    return {
        "ok": not dups and not contradictions,
        "sources": sorted(sources),
        "line_count": len(lines),
        "threshold": threshold,
        "duplicates": dups,
        "contradictions": contradictions,
    }


def main(argv=None) -> int:
    import argparse
    import json
    parser = argparse.ArgumentParser(description="提示词规则冲突检测")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--threshold", type=float, default=0.72)
    parser.add_argument("--extra-file", action="append", default=[],
                        help="额外参与检测的文本文件（可重复）")
    args = parser.parse_args(argv)
    extras: Dict[str, str] = {}
    for path in args.extra_file:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                extras[path] = fh.read()
        except OSError as exc:
            print(f"[warn] 读取失败，跳过 {path}: {exc}")
    res = audit_prompt_conflicts(extra_sources=extras or None, threshold=args.threshold)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(f"提示词冲突检测通过：{res['line_count']} 条规则行，0 重复 / 0 矛盾")
        else:
            print(f"提示词冲突检测未通过：重复 {len(res['duplicates'])} 对 / 矛盾 {len(res['contradictions'])} 组")
            for d in res["duplicates"]:
                print(f"  [重复 {d['similarity']}] {d['source_a']} ↔ {d['source_b']}: {d['line_a'][:60]}")
            for c in res["contradictions"]:
                print(f"  [矛盾:{c['topic']}] {c['positive'][0]['line'][:50]} ↔ {c['negative'][0]['line'][:50]}")
    return 1 if (args.check and not res["ok"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
