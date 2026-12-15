# -*- coding: utf-8 -*-
"""DSH ↔ 云枢 共享协作台账（append-only JSONL，双方都能读、都能写）。

【为什么不复用 handoff_next / observation daily】
  - handoff_next 是「未完成清单」（待办）；observation daily 是「只读观测快照」；
  - 本台账是**双向消息流**：DSH 写交接/问题，云枢写答复/状态，谁读了谁没读有回执。
  三者分工：待办 / 观测 / 交流。

【存储】
  - data/collab/ledger.jsonl：每行一条消息 {id, ts, author, to, kind, title, body, refs, reply_to}
  - data/collab/acks.jsonl  ：已读回执 {id, side, ts}（append-only，不改原消息）
  - data/collab/ 是运行期数据，不提交（与 data/ 下其它运行期状态同口径）。

【作者/受众】author ∈ dsh | yunshu | owner；to ∈ dsh | yunshu | owner | all。
【纪律】append 用 O_APPEND 单次写入；不改历史行；坏行跳过不抛。
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
AUTHORS = ("dsh", "yunshu", "owner")
TARGETS = ("dsh", "yunshu", "owner", "all")
KINDS = ("note", "handoff", "question", "answer", "status")
MAX_TITLE = 200
MAX_BODY = 4000
_LOCK = threading.RLock()  # append_message 持锁时会调 ack_messages（可重入）


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _base(root: Optional[os.PathLike] = None) -> Path:
    return (Path(root) if root is not None else REPO_ROOT) / "data" / "collab"


def ledger_path(root: Optional[os.PathLike] = None) -> Path:
    return _base(root) / "ledger.jsonl"


def ack_path(root: Optional[os.PathLike] = None) -> Path:
    return _base(root) / "acks.jsonl"


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:  # noqa: BLE001 坏行跳过（不让一行脏数据堵死台账）
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except FileNotFoundError:
        pass
    return rows


def _append_line(path: Path, obj: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(path), flags, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def _clean_refs(refs: Any) -> Any:
    if refs is None or refs == "" or refs == [] or refs == {}:
        return None
    try:
        json.dumps(refs, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(refs)[:1000]
    if isinstance(refs, (str, dict, list)):
        if isinstance(refs, str):
            return refs[:1000]
        return refs
    return str(refs)[:1000]


def _normalize_side(side: str, allowed: Sequence[str], field: str) -> str:
    value = str(side or "").strip().lower()
    if value not in allowed:
        raise ValueError("%s 非法：%r（只允许 %s）" % (field, side, "/".join(allowed)))
    return value


def append_message(
    title: str,
    body: str,
    *,
    author: str = "yunshu",
    to: str = "dsh",
    kind: str = "note",
    refs: Any = None,
    reply_to: str = "",
    root: Optional[os.PathLike] = None,
) -> Dict[str, Any]:
    """追加一条协作消息并返回落盘对象。reply_to 非空时自动为回复方标记原消息已读。"""
    author = _normalize_side(author, AUTHORS, "author")
    to = _normalize_side(to, TARGETS, "to")
    kind = _normalize_side(kind, KINDS, "kind")
    title = str(title or "").strip()[:MAX_TITLE]
    body = str(body or "").strip()[:MAX_BODY]
    if not title and not body:
        raise ValueError("title 与 body 不能同时为空")
    reply_to = str(reply_to or "").strip()[:120]
    now = _now_iso()
    msg = {
        "id": "c-%s-%s" % (datetime.now().strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6]),
        "ts": now,
        "author": author,
        "to": to,
        "kind": kind,
        "title": title,
        "body": body,
    }
    cleaned = _clean_refs(refs)
    if cleaned is not None:
        msg["refs"] = cleaned
    if reply_to:
        msg["reply_to"] = reply_to
    with _LOCK:
        _append_line(ledger_path(root), msg)
        if reply_to and author in ("dsh", "yunshu"):
            try:
                ack_messages(author, [reply_to], root=root)
            except Exception:  # noqa: BLE001 回执失败不影响消息本身
                pass
    return msg


def acks_map(root: Optional[os.PathLike] = None) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for row in _read_jsonl(ack_path(root)):
        mid = str(row.get("id") or "")
        side = str(row.get("side") or "")
        if mid and side and side not in out.setdefault(mid, []):
            out[mid].append(side)
    return out


def ack_messages(side: str, ids: Iterable[str], *,
                 root: Optional[os.PathLike] = None, by: str = "") -> int:
    """为某侧标记已读（幂等）；返回新增回执条数。"""
    side = _normalize_side(side, AUTHORS, "side")
    existing = acks_map(root)
    added = 0
    now = _now_iso()
    with _LOCK:
        for mid in ids or ():
            mid = str(mid or "").strip()
            if not mid or side in (existing.get(mid) or []):
                continue
            _append_line(ack_path(root), {
                "id": mid, "side": side, "ts": now,
                **(({"by": str(by)[:80]}) if by else {}),
            })
            existing.setdefault(mid, []).append(side)
            added += 1
    return added


def all_messages(root: Optional[os.PathLike] = None) -> List[Dict[str, Any]]:
    """按落盘顺序返回全部消息，并附带 read_by（已读侧列表）。"""
    acks = acks_map(root)
    out: List[Dict[str, Any]] = []
    for row in _read_jsonl(ledger_path(root)):
        item = dict(row)
        item["read_by"] = list(acks.get(str(row.get("id") or ""), []))
        out.append(item)
    return out


def unread_for(side: str, *, root: Optional[os.PathLike] = None) -> List[Dict[str, Any]]:
    side = _normalize_side(side, AUTHORS, "side")
    return [m for m in all_messages(root)
            if str(m.get("to") or "") in (side, "all")
            and str(m.get("author") or "") != side
            and side not in (m.get("read_by") or [])]


def read_messages(*, side: Optional[str] = None, limit: int = 50,
                  root: Optional[os.PathLike] = None) -> List[Dict[str, Any]]:
    rows = all_messages(root)
    if side is not None:
        side = _normalize_side(side, AUTHORS, "side")
        rows = [m for m in rows
                if str(m.get("to") or "") in (side, "all")
                or str(m.get("author") or "") == side]
    try:
        n = max(1, int(limit or 50))
    except (TypeError, ValueError):
        n = 50
    return rows[-n:]


def clear(root: Optional[os.PathLike] = None) -> None:
    """测试/重置用：删除台账与回执文件。"""
    for path in (ledger_path(root), ack_path(root)):
        try:
            path.unlink()
        except FileNotFoundError:
            pass


__all__ = [
    "REPO_ROOT", "AUTHORS", "TARGETS", "KINDS", "MAX_TITLE", "MAX_BODY",
    "ledger_path", "ack_path", "append_message", "ack_messages", "acks_map",
    "all_messages", "unread_for", "read_messages", "clear",
]
