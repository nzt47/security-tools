# -*- coding: utf-8 -*-
"""工作流语义检索（Phase 3，2026-12-27）：复用现有 RRF + 精确 hash 优先 + 参数槽位对齐。

候选排序：exact hash（query 与 task_signature/trigger 归一化后 hash 相同）> RRF 融合分
（matcher 排序 + 词面 n-gram 排序 + 槽位覆盖排序 + 触发词排序；复用 agent.knowledge.search.rrf_fuse）
> 词面/槽位覆盖。只读，不执行、不写仓库。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, Iterable, List, Optional

_SLOT_RE = re.compile(r"\$param\.([A-Za-z_][A-Za-z0-9_]*)")


def normalize_text(text: Any) -> str:
    s = str(text or "").strip().lower()
    s = re.sub(r"[^\w\u4e00-\u9fff]+", " ", s)
    return " ".join(s.split())


def exact_hash(text: Any) -> str:
    return hashlib.sha1(normalize_text(text).encode("utf-8")).hexdigest()[:16]


def workflow_slots(wf: Any) -> List[str]:
    slots = set()
    for step in (getattr(wf, "steps", None) or []):
        for attr in ("params_template", "prompt_template", "condition"):
            raw = getattr(step, attr, None)
            if raw is None:
                continue
            text = raw if isinstance(raw, str) else __import__("json").dumps(raw, ensure_ascii=False)
            for m in _SLOT_RE.findall(text):
                slots.add(m)
    return sorted(slots)


def _ngrams(text: str) -> set:
    t = normalize_text(text).replace(" ", "")
    if not t:
        return set()
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def lexical_similarity(query: str, text: str) -> float:
    a = _ngrams(query)
    b = _ngrams(text)
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a | b), 4)


def slot_alignment(wf: Any, query: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    slots = workflow_slots(wf)
    if not slots:
        return {"slots": [], "missing_slots": [], "slot_coverage": 1.0}
    provided = set((params or {}).keys())
    qn = normalize_text(query)
    mentioned = {s for s in slots if s.lower() in qn}
    satisfied = provided | mentioned
    missing = sorted(set(slots) - satisfied)
    return {"slots": slots, "missing_slots": missing,
            "slot_coverage": round((len(slots) - len(missing)) / len(slots), 4)}


def _wf_text(wf: Any) -> str:
    parts = [str(getattr(wf, "name", "") or ""),
             str(getattr(wf, "description", "") or ""),
             str(getattr(wf, "task_signature", "") or "")]
    triggers = getattr(wf, "trigger_patterns", None) or []
    parts.extend(str(t) for t in triggers)
    return " ".join(parts)


def _trigger_signal(wf: Any, qn: str) -> int:
    triggers = getattr(wf, "trigger_patterns", None) or []
    sig = [normalize_text(getattr(wf, "task_signature", "") or "")] + [normalize_text(t) for t in triggers]
    score = 0
    for s in sig:
        if not s:
            continue
        if s == qn:
            score += 3
        elif s and (s in qn or qn in s):
            score += 2
    return score


def _fuse(ranked_lists: List[List[str]]) -> Dict[str, float]:
    try:
        from agent.knowledge.search import rrf_fuse
        return rrf_fuse(ranked_lists, k=60)
    except Exception:  # noqa: BLE001
        out: Dict[str, float] = {}
        for ranking in ranked_lists:
            for i, wid in enumerate(ranking):
                out[wid] = out.get(wid, 0.0) + 1.0 / (60 + i + 1)
        return out


def retrieve_workflows(task_text: str, workflows: Iterable[Any], *,
                       matcher: Any = None, params: Optional[Dict[str, Any]] = None,
                       top_k: int = 5) -> List[Dict[str, Any]]:
    q = str(task_text or "")
    qn = normalize_text(q)
    qh = exact_hash(q)
    wfs = [w for w in workflows if str(getattr(getattr(w, "status", ""), "value", getattr(w, "status", ""))) != "archived"]
    if not wfs or not qn:
        return []
    matcher_rank: List[str] = []
    if matcher is not None:
        try:
            for wf, _sc in matcher.match_scored(q, top_k=max(top_k * 3, 10)):
                matcher_rank.append(str(getattr(wf, "id", "")))
        except Exception:  # noqa: BLE001
            matcher_rank = []
    info: Dict[str, Dict[str, Any]] = {}
    for wf in wfs:
        wid = str(getattr(wf, "id", "") or "")
        sig_hash = exact_hash(getattr(wf, "task_signature", "") or "")
        triggers = getattr(wf, "trigger_patterns", None) or []
        exact = qh == sig_hash or any(qh == exact_hash(t) for t in triggers)
        slot = slot_alignment(wf, q, params)
        lex = lexical_similarity(q, _wf_text(wf))
        trig = _trigger_signal(wf, qn)
        info[wid] = {"workflow": wf, "exact": exact, "lex": lex,
                     "trigger": trig, "slot": slot}
    lex_rank = [wid for wid, _ in sorted(info.items(), key=lambda kv: (-kv[1]["lex"], kv[0]))]
    slot_rank = [wid for wid, _ in sorted(info.items(), key=lambda kv: (-kv[1]["slot"]["slot_coverage"], -kv[1]["lex"], kv[0]))]
    trig_rank = [wid for wid, _ in sorted(info.items(), key=lambda kv: (-kv[1]["trigger"], -kv[1]["lex"], kv[0]))]
    fused = _fuse([matcher_rank, lex_rank, slot_rank, trig_rank])
    rows = []
    for wid, it in info.items():
        rows.append({"workflow_id": wid,
                     "workflow_name": str(getattr(it["workflow"], "name", "") or ""),
                     "task_signature": str(getattr(it["workflow"], "task_signature", "") or ""),
                     "exact": bool(it["exact"]),
                     "rrf_score": round(float(fused.get(wid, 0.0)), 6),
                     "lexical": it["lex"], "trigger_score": it["trigger"],
                     "slot_coverage": it["slot"]["slot_coverage"],
                     "missing_slots": it["slot"]["missing_slots"],
                     "signals": {"matcher_ranked": wid in matcher_rank}})
    rows.sort(key=lambda r: (not r["exact"], -r["rrf_score"], -r["lexical"], r["workflow_id"]))
    return rows[:max(1, int(top_k))]