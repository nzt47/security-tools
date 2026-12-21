# -*- coding: utf-8 -*-
"""技能使用说明的路径适配（2026-12-22）。

云枢文件轨（file_store）布局：
  - 可执行入口：data/skills_repo/<id>/scripts/*.py；
  - 其余资产：  data/skills_repo/<id>/assets/<来源相对路径>（references/、examples/、scripts/*.mjs、顶层说明…）。
外部技能（Claude / Codex / 商店包）的 SKILL.md 常写 {baseDir}/references/x.md、{baseDir}/scripts/x.mjs、
或裸相对路径 references/x.md；原样注入时模型按文中路径找不到文件。这里**只在读取/注入说明时**做确定性
文本适配（不改盘上 skill.md；回滚只需撤掉调用）：
  1. {baseDir} → data/skills_repo/<id>；
  2. 已知资产相对路径（assets 列表）→ assets/<rel>（带技能目录前缀的同步改写）；
  3. references/、examples/ 目录提及 → assets/references/、assets/examples/（URL / 已带前缀的路径不重复加）；
  4. 来源自带 assets/ 目录时 {baseDir}/assets/ → {baseDir}/assets/assets/。
不猜资产表之外的路径；没有资产表的技能只做第 1 条。
"""
from __future__ import annotations

import re
from typing import Iterable, List

_BOUND = r"(?<![A-Za-z0-9_./\\-])"
_END = r"(?![A-Za-z0-9_./\\-])"
_DIR_PREFIXES = ("references/", "examples/")


def _clean_rels(asset_rels: Iterable[str]) -> List[str]:
    rels = []
    for raw in asset_rels or ():
        rel = str(raw or "").replace("\\", "/").strip()
        if rel.startswith("./"):
            rel = rel[2:]
        if not rel or rel.startswith("/"):
            continue
        parts = rel.split("/")
        if any(p in ("", ".", "..") or ":" in p for p in parts):
            continue
        rels.append(rel)
    return sorted(set(rels), key=lambda r: (-len(r), r))


def adapt_instruction_paths(body: str, skill_id: str, asset_rels: Iterable[str] = ()) -> str:
    """按云枢技能目录布局改写正文里的相对路径（插入模型的说明用）。"""
    if not body:
        return body if isinstance(body, str) else ""
    text = str(body)
    skill_dir = "data/skills_repo/" + str(skill_id or "").strip()
    rels = _clean_rels(asset_rels)
    has_assets_dir = any(r.startswith("assets/") for r in rels)
    # 先处理 {baseDir}/ 目录形式（在 {baseDir} 替换之前，避免之后被词界判断挡住）
    if has_assets_dir:
        text = text.replace("{baseDir}/assets/", "{baseDir}/assets/assets/")
    for d in _DIR_PREFIXES:
        if any(r.startswith(d) for r in rels):
            text = text.replace("{baseDir}/" + d, "{baseDir}/assets/" + d)
    text = text.replace("{baseDir}/", skill_dir + "/").replace("{baseDir}", skill_dir)
    for rel in rels:
        full_old = skill_dir + "/" + rel
        full_new = skill_dir + "/assets/" + rel
        text = re.sub(_BOUND + re.escape(full_old) + _END, lambda _m, v=full_new: v, text)
        if "/" in rel:
            text = re.sub(_BOUND + re.escape(rel) + _END,
                          lambda _m, v="assets/" + rel: v, text)
    for d in _DIR_PREFIXES:
        if any(r.startswith(d) for r in rels):
            text = re.sub(_BOUND + re.escape(d), lambda _m, v="assets/" + d: v, text)
    return text


__all__ = ["adapt_instruction_paths"]
