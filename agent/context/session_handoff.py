# -*- coding: utf-8 -*-
"""会话任务交接（Rollover Handoff）：结构化、可校验、版本化 —— 与运维交接卡语义分离。

【为什么】云枢只有「压缩」（连续性修补），没有「换会话」（连续性切断）的载体；
运维交接卡（scripts/handoff_snapshot.py / data/handoff_state.json）是部署读数
（版本/pid/bundle/身份），不是会话任务交接。本模块给出会话任务的交接 schema：
覆盖「原始目标/验收/禁止/事实来源/进度/决策/硬约束/待办/实体/坑/下一步首动作」硬清单。

【存储】data/session_handoffs/<sha256(session_id)[:16]>/vN.json + index.json，
复用 agent/context/summary_history 的版本化模式（vN 文件 + 索引、保留 20 版、原子替换），
但**不共用文件**（语义不同）。

【边界】build_handoff 只做确定性提取（不调模型）；提取不到的字段留空并在 unknowns 里明示，
绝不编造。LLM 富化是后续可选项（需开关与审计）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
HANDOFF_DIR_REL = ("data", "session_handoffs")
SCHEMA_VERSION = 1
KEEP_VERSIONS = 20
UNKNOWN_TEXT = "【未知，需确认】"
#: 摘要里用于累积「用户必须保留内容 + 结构化实体」的确定性块（不依赖模型遵守提示）
KEEP_BLOCK_RE = re.compile(r"\n*<!-- ctx-keep\n(.*?)\n-->\n*", re.S)
_KEEP_ENTITY_KEYS = ("paths", "ids", "interfaces", "params", "error_codes")

_MUST_KEEP_KEYWORDS = ("记住", "记一下", "记下", "不要忘", "别忘", "请记得", "一定要记", "remember")
_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:\\[^\s`\"'<>|]+"),
    re.compile(r"(?<![\w.])/(?:[\w.\-]+/)+[\w.\-]+"),
)
_ID_PATTERN = re.compile(r"\b[A-Z]{2,6}[-_]?\d{2,}\b")

#: 系统注入的提示（不是用户真实发言）：不进 must_keep/实体/recent_window，避免交接文档
#: 里出现「## 用户明确要求记住（必须保留）」这类由上一份交接文档回声出来的假条目。
_INJECTED_PREFIXES = (
    "【自动模式 · 续跑】",
    "【自动模式 · 接续】",
    "【自动模式 · 继续】",
    "【交接文档 · 续接】",
)
_TRIM_CHARS = "\"'\u201c\u201d\u2018\u2019" + chr(96)


def _is_injected_prompt(text: Any) -> bool:
    s = str(text or "").lstrip()
    return any(s.startswith(p) for p in _INJECTED_PREFIXES)


def _clean_path(value: Any) -> str:
    """路径实体归一：双反斜杠 → 单、去引号/尾随标点与多余尾部反斜杠（保留盘符根）。"""
    s = str(value or "").strip().replace("\\\\", "\\")
    s = s.strip(_TRIM_CHARS).rstrip(";；,，。")
    if len(s) > 3:
        s = s.rstrip("\\")
    return s.strip()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def session_token(session_id: Any) -> str:
    sid = str(session_id or "")
    if not sid:
        return ""
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16]


def extract_must_keep(messages: Sequence[Dict[str, Any]]) -> List[str]:
    """扫描用户消息里「明确说记住」的句子（确定性、可复现）。"""
    out: List[str] = []
    seen = set()
    for msg in messages or ():
        if not isinstance(msg, dict) or str(msg.get("role") or "") != "user":
            continue
        text = str(msg.get("content") or "")
        if _is_injected_prompt(text):
            continue
        for chunk in re.split(r"[\n。！？!?；;]", text):
            line = " ".join(chunk.split()).strip()
            if not line or line.startswith("#"):
                continue
            low = line.lower()
            if any(k in low for k in _MUST_KEEP_KEYWORDS):
                if line not in seen:
                    seen.add(line)
                    out.append(line[:500])
    return out


def extract_entities(texts: Iterable[str]) -> Dict[str, List[str]]:
    """从文本里确定性抽取路径/ID（best-effort；其余实体待 LLM/人工补）。"""
    paths: List[str] = []
    ids: List[str] = []
    seen_paths = set()
    for text in texts or ():
        s = str(text or "")
        for pat in _PATH_PATTERNS:
            for m in pat.findall(s):
                p = _clean_path(m)
                if p and p not in seen_paths:
                    seen_paths.add(p)
                    paths.append(p)
        for m in _ID_PATTERN.findall(s):
            if m not in ids:
                ids.append(m)
    return {
        "paths": paths[:50],
        "ids": ids[:50],
        "interfaces": [],
        "params": [],
        "error_codes": [],
    }


def _dedupe(items: Iterable[Any]) -> List[str]:
    out: List[str] = []
    seen = set()
    for x in items or ():
        s = str(x)
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def parse_keep_block(summary: Any) -> Dict[str, Any]:
    """解析摘要里的确定性保留块（<!-- ctx-keep ... -->）；没有/坏 JSON ⇒ 空结构。"""
    m = KEEP_BLOCK_RE.search(str(summary or ""))
    empty = {"must_keep": [], "entities": {k: [] for k in _KEEP_ENTITY_KEYS}}
    if not m:
        return empty
    try:
        doc = json.loads(m.group(1))
    except ValueError:
        return empty
    if not isinstance(doc, dict):
        return empty
    mk = _dedupe(doc.get("must_keep") or ())
    src = doc.get("entities") if isinstance(doc.get("entities"), dict) else {}
    ents = {k: _dedupe(src.get(k) or ()) for k in _KEEP_ENTITY_KEYS}
    return {"must_keep": mk, "entities": ents}


def apply_keep_block(summary: Any, *, must_keep: Iterable[Any] = (),
                     entities: Optional[Dict[str, Any]] = None) -> str:
    """把确定性保留块并入摘要（与已有块**累积去重**，替换旧块后追加；不依赖模型输出）。

    【为什么】真机实测（2026-12-14）：合并摘要时模型会把「任务状态卡/实体」丢掉 ——
    指南要求关键细节（路径/错误码/ID/用户说记住的内容）必须可靠保留，不能只靠自然语言摘要；
    因此由代码在保存前强制写入并跨次累积。
    """
    text = str(summary or "")
    old = parse_keep_block(text)
    base = KEEP_BLOCK_RE.sub("", text).rstrip()
    merged_mk = _dedupe(list(old["must_keep"]) + list(must_keep or ()))
    new_ents = entities if isinstance(entities, dict) else {}
    merged_ents = {
        k: _dedupe(list((old.get("entities") or {}).get(k) or []) + list(new_ents.get(k) or ()))
        for k in _KEEP_ENTITY_KEYS
    }
    block = "<!-- ctx-keep\n" + json.dumps(
        {"must_keep": merged_mk, "entities": merged_ents},
        ensure_ascii=False) + "\n-->"
    return ((base + "\n\n" + block) if base else block).strip()


def _goal_text(goal_state: Any) -> str:
    if isinstance(goal_state, str):
        return goal_state.strip() or UNKNOWN_TEXT
    if isinstance(goal_state, dict):
        for key in ("goal", "objective", "title", "text", "summary"):
            v = goal_state.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
        inner = goal_state.get("state")
        if isinstance(inner, dict):
            return _goal_text(inner)
    return UNKNOWN_TEXT


def _open_items(todos: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for item in todos or ():
        if isinstance(item, str):
            out.append({"item": item[:200], "blocker": ""})
        elif isinstance(item, dict):
            status = str(item.get("status") or "").lower()
            if status in ("done", "completed", "cancelled"):
                continue
            text = item.get("content") or item.get("item") or item.get("text") or ""
            if text:
                out.append({"item": str(text)[:200],
                            "blocker": str(item.get("blocker") or "")})
    return out


def build_handoff(session_id: Any, messages: Sequence[Dict[str, Any]], *,
                  summary: str = "", goal_state: Any = None, todos: Any = None,
                  now: Optional[float] = None, recent_window_rounds: int = 6,
                  title: str = "") -> Dict[str, Any]:
    """确定性构建一份会话交接（不调模型；提取不到 ⇒ 空 + unknowns 明示）。

    title 仅作为「目标未知」时的兜底（剥掉 rollover 叠出来的「续 · 」前缀）；
    【自动模式 · 续跑】/【交接文档 · 续接】等系统注入消息会被过滤，避免污染保留项/实体/最近窗口。
    """
    sid = str(session_id or "")
    all_msgs = [m for m in (messages or ()) if isinstance(m, dict)]
    msgs = [m for m in all_msgs
            if not _is_injected_prompt(m.get("content"))] or all_msgs
    must_keep = extract_must_keep(msgs)
    texts = [str(m.get("content") or "") for m in msgs[-40:]] + [str(summary or "")]
    entities = extract_entities(texts)
    recent: List[Dict[str, str]] = []
    for m in msgs[-(2 * max(1, int(recent_window_rounds or 6))):]:
        role = str(m.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        content = str(m.get("content") or "")
        if _is_injected_prompt(content):
            continue
        recent.append({"role": role, "content": content[:240]})
    goal_text = _goal_text(goal_state)
    if goal_text == UNKNOWN_TEXT and title:
        base_title = re.sub(r"^(续\s*·\s*)+", "", str(title or "")).strip()
        if base_title and base_title not in ("新会话", "上一会话"):
            goal_text = base_title[:200]
    doc: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "session_id": sid,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now or time.time())),
        "source": "session_handoff.build",
        "goal": goal_text,
        "acceptance": [],
        "forbidden": [],
        "facts": [],
        "progress": {"done": [], "modified": [], "tests": []},
        "open_items": _open_items(todos),
        "decisions": [],
        "hard_constraints": [],
        "must_keep": must_keep,
        "entities": entities,
        "pitfalls": [],
        "next_actions": [],
        "pointers": {
            "session_id": sid,
            "messages": "data/sessions/%s/messages.jsonl" % sid,
            "summary_version": None,
            "spill_locators": [],
            "goal_events": bool(goal_state),
        },
        "recent_window": recent,
        "unknowns": [],
    }
    unknowns: List[str] = []
    for key in ("acceptance", "forbidden", "facts", "decisions", "hard_constraints",
                "pitfalls", "next_actions"):
        if not doc[key]:
            unknowns.append(key)
    if doc["goal"] == UNKNOWN_TEXT:
        unknowns.append("goal")
    if not doc["progress"]["done"] and not doc["progress"]["modified"] and not doc["progress"]["tests"]:
        unknowns.append("progress")
    doc["unknowns"] = unknowns
    return doc


def validate_handoff(doc: Any) -> List[str]:
    """严格校验；返回错误列表（空 = 合法）。"""
    errs: List[str] = []
    if not isinstance(doc, dict):
        return ["handoff 不是对象"]
    if not isinstance(doc.get("schema_version"), int) or int(doc["schema_version"]) < 1:
        errs.append("schema_version 必须是正整数")
    for key in ("session_id", "created_at", "goal"):
        if not isinstance(doc.get(key), str) or not str(doc.get(key)).strip():
            errs.append("%s 必须是非空字符串" % key)
    for key in ("acceptance", "forbidden", "must_keep", "pitfalls", "next_actions", "unknowns"):
        if not isinstance(doc.get(key), list):
            errs.append("%s 必须是列表" % key)
        elif any(not isinstance(x, str) for x in doc.get(key) or ()):
            errs.append("%s 只能包含字符串" % key)
    if not isinstance(doc.get("facts"), list):
        errs.append("facts 必须是列表")
    else:
        for i, f in enumerate(doc["facts"]):
            if not isinstance(f, dict) or not isinstance(f.get("claim"), str) or not isinstance(f.get("source"), str):
                errs.append("facts[%d] 必须是 {claim,source}" % i)
    prog = doc.get("progress")
    if not isinstance(prog, dict) or any(not isinstance(prog.get(k), list) for k in ("done", "modified", "tests")):
        errs.append("progress 必须是 {done[],modified[],tests[]}")
    if not isinstance(doc.get("open_items"), list):
        errs.append("open_items 必须是列表")
    else:
        for i, it in enumerate(doc["open_items"]):
            if (not isinstance(it, dict) or not isinstance(it.get("item"), str)
                    or not isinstance(it.get("blocker"), str)):
                errs.append("open_items[%d] 必须是 {item,blocker}" % i)
    if not isinstance(doc.get("decisions"), list):
        errs.append("decisions 必须是列表")
    else:
        for i, d in enumerate(doc["decisions"]):
            if (not isinstance(d, dict) or not isinstance(d.get("decision"), str)
                    or not isinstance(d.get("why"), str)
                    or not isinstance(d.get("rejected"), list)):
                errs.append("decisions[%d] 必须是 {decision,why,rejected[]}" % i)
    if not isinstance(doc.get("hard_constraints"), list):
        errs.append("hard_constraints 必须是列表")
    else:
        for i, c in enumerate(doc["hard_constraints"]):
            if (not isinstance(c, dict) or not isinstance(c.get("type"), str)
                    or not isinstance(c.get("value"), str)
                    or not isinstance(c.get("source"), str)):
                errs.append("hard_constraints[%d] 必须是 {type,value,source}" % i)
    ent = doc.get("entities")
    if (not isinstance(ent, dict)
            or any(not isinstance(ent.get(k), list)
                   for k in ("paths", "ids", "interfaces", "params", "error_codes"))):
        errs.append("entities 必须是 {paths[],ids[],interfaces[],params[],error_codes[]}")
    if not isinstance(doc.get("pointers"), dict):
        errs.append("pointers 必须是对象")
    return errs


def _dir(session_id: Any, root: Optional[Path] = None) -> Optional[Path]:
    token = session_token(session_id)
    if not token:
        return None
    base = Path(root) if root is not None else ROOT
    return base.joinpath(*HANDOFF_DIR_REL, token)


def list_versions(session_id: Any, root: Optional[Path] = None) -> List[Dict[str, Any]]:
    d = _dir(session_id, root)
    if d is None:
        return []
    try:
        idx = json.loads((d / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = idx.get("versions") if isinstance(idx, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def load_handoff(session_id: Any, version: Optional[int] = None,
                 root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    d = _dir(session_id, root)
    if d is None:
        return None
    if version is None:
        rows = list_versions(session_id, root)
        if not rows:
            return None
        version = int(rows[-1].get("version") or 0)
    try:
        doc = json.loads((d / ("v%d.json" % int(version))).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return doc if isinstance(doc, dict) else None


def save_handoff(doc: Dict[str, Any], *, root: Optional[Path] = None,
                 keep: int = KEEP_VERSIONS) -> Dict[str, Any]:
    """校验通过后写入版本化存储；返回 {ok, token, version, path} 或 {ok:False, errors}。"""
    errs = validate_handoff(doc)
    if errs:
        return {"ok": False, "errors": errs}
    sid = str(doc.get("session_id") or "")
    d = _dir(sid, root)
    if d is None:
        return {"ok": False, "errors": ["session_id 为空"]}
    rows = list_versions(sid, root)
    version = (max((int(r.get("version") or 0) for r in rows), default=0)) + 1
    try:
        _atomic_write(d / ("v%d.json" % version), json.dumps(doc, ensure_ascii=False, indent=1))
        rows.append({
            "version": version,
            "ts": time.time(),
            "goal_preview": str(doc.get("goal") or "")[:120],
            "open_items": len(doc.get("open_items") or []),
            "must_keep": len(doc.get("must_keep") or []),
            "unknowns": len(doc.get("unknowns") or []),
            "session_id": sid,
        })
        rows = rows[-int(keep):] if int(keep) > 0 else rows
        _atomic_write(d / "index.json", json.dumps({"versions": rows}, ensure_ascii=False, indent=1))
        for stale in range(1, version - len(rows) + 1):
            try:
                (d / ("v%d.json" % stale)).unlink(missing_ok=True)
            except OSError:
                pass
    except OSError as e:
        return {"ok": False, "errors": ["%s: %s" % (type(e).__name__, e)]}
    return {"ok": True, "token": session_token(sid), "version": version,
            "path": str(d / ("v%d.json" % version))}


def render_handoff_text(doc: Dict[str, Any]) -> str:
    """把交接渲染成新会话首条消息（人读 Markdown；不再内嵌整份 JSON 机器块）。

    【2027-01-02】旧版每段空也印「（无）」、未知项 9 个键全列、末尾还内嵌整份 JSON
    （含 recent_window 全文）⇒ 首条消息又长又乱、反复换会话还会嵌套回声。现在只打印
    有内容的段落；空的可选段不出现；未记录目标时给一句可执行的说明；机器数据以
    data/session_handoffs 下的 vN.json 为准，不再从聊天正文解析。
    """
    if validate_handoff(doc):
        raise ValueError("handoff 不合法: %s" % "; ".join(validate_handoff(doc)))
    lines: List[str] = ["# 会话交接（Rollover Handoff）", "",
                        "- 来源会话：%s" % doc["session_id"],
                        "- 生成时间：%s" % doc["created_at"], ""]
    goal = str(doc.get("goal") or "").strip()
    lines.append("## 原始目标")
    lines.append(goal if goal and goal != UNKNOWN_TEXT
                 else "（未记录明确目标；请按「未完成与阻塞」与 todo 清单继续）")
    lines.append("")
    must_keep = [str(v) for v in (doc.get("must_keep") or []) if str(v).strip()]
    if must_keep:
        lines.append("## 用户明确要求记住（必须保留）")
        lines.extend("- " + v for v in must_keep)
        lines.append("")
    for title, key in (("验收标准", "acceptance"), ("禁止事项", "forbidden")):
        vals = doc.get(key) or []
        if vals:
            lines.append("## %s" % title)
            lines.extend("- " + str(v) for v in vals)
            lines.append("")
    if doc.get("facts"):
        lines.append("## 已确认事实与来源")
        lines.extend("- %s（来源：%s）" % (f["claim"], f["source"]) for f in doc["facts"])
        lines.append("")
    pg = doc.get("progress") or {}
    prog = []
    for label, key in (("已完成", "done"), ("已修改", "modified"), ("测试结果", "tests")):
        vals = pg.get(key) or []
        if vals:
            prog.append("- %s：%s" % (label, "; ".join(str(v) for v in vals)))
    if prog:
        lines.append("## 进度")
        lines.extend(prog)
        lines.append("")
    lines.append("## 未完成与阻塞")
    if doc.get("open_items"):
        for it in doc["open_items"]:
            suffix = ("（阻塞：" + it["blocker"] + "）") if it.get("blocker") else ""
            lines.append("- %s%s" % (it["item"], suffix))
    else:
        lines.append("- （无）")
    lines.append("")
    if doc.get("decisions"):
        lines.append("## 已定决策")
        for d in doc["decisions"]:
            lines.append("- %s（理由：%s；被否：%s）" % (
                d["decision"], d["why"], ", ".join(d.get("rejected") or []) or "无"))
        lines.append("")
    if doc.get("hard_constraints"):
        lines.append("## 硬约束")
        lines.extend("- [%s] %s（来源：%s）" % (c["type"], c["value"], c["source"])
                     for c in doc["hard_constraints"])
        lines.append("")
    ent = doc.get("entities") or {}
    ent_lines: List[str] = []
    if ent.get("paths"):
        ent_lines.append("- 路径：" + "; ".join(str(x) for x in ent["paths"]))
    if ent.get("ids"):
        ent_lines.append("- ID：" + "; ".join(str(x) for x in ent["ids"]))
    for label, key in (("接口", "interfaces"), ("参数", "params"), ("错误码", "error_codes")):
        if ent.get(key):
            ent_lines.append("- %s：%s" % (label, "; ".join(str(x) for x in ent[key])))
    if ent_lines:
        lines.append("## 关键实体")
        lines.extend(ent_lines)
        lines.append("")
    if doc.get("pitfalls"):
        lines.append("## 坑")
        lines.extend("- " + str(p) for p in doc["pitfalls"])
        lines.append("")
    lines.append("## 下一步首动作")
    if doc.get("next_actions"):
        lines.extend("- " + str(a) for a in doc["next_actions"])
    else:
        lines.append("- 未给出；接手先核对「未完成与阻塞」与 todo 清单，再继续。")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "ROOT", "HANDOFF_DIR_REL", "SCHEMA_VERSION", "KEEP_VERSIONS", "UNKNOWN_TEXT",
    "KEEP_BLOCK_RE", "session_token", "extract_must_keep", "extract_entities",
    "parse_keep_block", "apply_keep_block", "build_handoff",
    "validate_handoff", "list_versions", "load_handoff", "save_handoff", "render_handoff_text",
]
