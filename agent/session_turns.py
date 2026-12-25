# -*- coding: utf-8 -*-
"""会话回合台账（P3 会话重启恢复 P0，2026-12-25）

【目标】把工作台会话回合的「开始 / 结束」落到 data/session_turns.jsonl，进程重启后能
只读列出「上次已经 started 但没有结束」的会话回合（interrupted 候选），供后续
「中断会话待决定卡片」（P3 P1）使用。**本阶段不提供恢复/丢弃动作，也绝不自动续跑。**

【边界（与 docs/plan/2026-12-25-P2子代理持久化与P3会话恢复方案.md §4 一致）】
1. 默认关闭：CP_SESSION_TURNS_ENABLED=1/true/on 才写台账；关时 begin/end 为空操作、
   候选列表为空、端点 404（逐字旧行为，零写入）。
2. 只处理工作台会话回合（plugins/chat.py::workbench_turn_stream，/api/chat/stream 与
   run_workbench_turn 共用这一份入口）；不处理计划任务/子代理内部回合。
3. 台账是 append-only JSONL：一行一个事件（event=start / event=end，带 status）；
   本模块只追加，不重写旧行。turn_id 幂等：重复 start / 重复 end 都不写第二行。
4. 「中断」判定 = 台账里 started 且没有对应 end，**不在本进程 _active 里**，并且是
   该会话当前最近一轮（started_at 最大）的回合：进程重启后 _active 为空，上次遗留的
   开放回合就是候选；同一进程里正在跑的回合不会被误报为中断。若该会话之后已经起了
   更新的一轮（无论该轮结束与否），旧的未结束记录不再作为候选出现。
5. 当日志坏行/缺字段时跳过该行（不影响其余回合）；写盘失败只告警，不阻断对话。
6. 审计：启动扫描发现候选写 session.turns.interrupted；只读列表端点每次写
   session.turns.interrupted.list（只记数量/session_id，不记 prompt 正文）。

【不易】active 集合是进程内事实，台账是跨重启事实；两者都不做任何自动恢复。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[1]
#: 台账文件（运行期状态，不进 git；测试可 monkeypatch）
TURNS_PATH = _ROOT / "data" / "session_turns.jsonl"
#: 开关（默认关）
TURNS_ENV = "CP_SESSION_TURNS_ENABLED"
#: prompt 预览上限（只存摘要，不存完整正文）
MAX_PROMPT_PREVIEW = 200
#: 错误文本上限
MAX_ERROR_LEN = 300
#: 单次列表上限
MAX_LIMIT = 100
_DEFAULT_LIMIT = 50

_lock = threading.RLock()
#: 本进程正在执行的 turn_id（区分「真的在跑」与「上次进程遗留」）
_active: set = set()
#: 从台账折叠出来的状态：{"path": str|None, "loaded": bool, "open": {turn_id: rec},
#:                        "seen": set, "latest": {session_id: {turn_id, started_at, open}}}
_state: Dict[str, Any] = {"path": None, "loaded": False, "open": {}, "seen": set(),
                          "latest": {}}
#: 启动扫描只审计/记录一次（按台账路径；测试换路径自动重来）
_scan_state: Dict[str, Any] = {"path": None, "done": False, "result": None}


def enabled() -> bool:
    """回合台账开关（CP_SESSION_TURNS_ENABLED=1/true/on 才开；缺省关）。"""
    raw = str(os.environ.get(TURNS_ENV, "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _audit(action: str, payload: Dict[str, Any], status: str) -> None:
    """审计（best-effort；失败不影响台账与阅读）。"""
    try:
        from agent.audit.facade import audit as _audit_facade
        _audit_facade.record(action, subject="session_turns",
                             payload=dict(payload), status=status)
    except Exception:  # noqa: BLE001
        pass


def _iter_records(path: str) -> Iterator[Dict[str, Any]]:
    """逐行读台账（坏行跳过；文件不存在按空读）。"""
    try:
        fh = open(path, "r", encoding="utf-8")
    except FileNotFoundError:
        return
    except OSError as exc:  # noqa: BLE001 读失败按空（不让阅读端点 500）
        logger.warning("[session_turns] 读取台账失败（按空处理）: %s", exc)
        return
    with fh:
        for line in fh:
            text = line.strip()
            if not text:
                continue
            try:
                rec = json.loads(text)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(rec, dict):
                yield rec


def _ensure_loaded() -> None:
    """按当前 TURNS_PATH 重新折叠台账（路径变化即重载；调用方持 _lock）。"""
    path = str(TURNS_PATH)
    if _state.get("loaded") and _state.get("path") == path:
        return
    open_turns: Dict[str, Dict[str, Any]] = {}
    seen: set = set()
    latest: Dict[str, Dict[str, Any]] = {}
    for rec in _iter_records(path):
        tid = str(rec.get("turn_id") or "").strip()
        if not tid:
            continue
        event = str(rec.get("event") or "").strip().lower()
        status = str(rec.get("status") or "").strip().lower()
        is_end = event == "end" or (not event and status in ("finished", "failed", "interrupted"))
        if is_end:
            seen.add(tid)
            current = open_turns.pop(tid, None)
            if current is not None:
                current["ended_at"] = str(rec.get("ended_at") or rec.get("at") or "")
                current["status"] = status or "finished"
                current["error"] = str(rec.get("error") or "")
                sid = str(current.get("session_id") or "")
                if str((latest.get(sid) or {}).get("turn_id") or "") == tid:
                    latest[sid]["open"] = False
            continue
        # start 记录：重复 start 只认第一条（turn_id 幂等）
        if tid in seen:
            continue
        seen.add(tid)
        if status in ("", "started", "running"):
            open_turns[tid] = {
                "turn_id": tid,
                "session_id": str(rec.get("session_id") or ""),
                "started_at": str(rec.get("started_at") or ""),
                "prompt_preview": str(rec.get("prompt_preview") or ""),
                "mode": str(rec.get("mode") or ""),
                "line_id": str(rec.get("line_id") or ""),
            }
            _mark_latest(latest, open_turns[tid]["session_id"], tid,
                         open_turns[tid]["started_at"])
        # 非 started 的 start 记录（理论上不会出现）：仅记 seen，不建开放项
    _state.update(path=path, loaded=True, open=open_turns, seen=seen, latest=latest)


def _mark_latest(latest: Dict[str, Dict[str, Any]], session_id: str,
                 turn_id: str, started_at: str) -> None:
    """把一轮记为会话当前最近一轮（started_at 更大才覆盖；调用方持 _lock）。"""
    sid = str(session_id or "")
    if not sid:
        return
    cur = latest.get(sid)
    if cur is None or str(started_at or "") >= str(cur.get("started_at") or ""):
        latest[sid] = {"turn_id": turn_id, "started_at": str(started_at or ""),
                       "open": True}


def _append(rec: Dict[str, Any]) -> bool:
    """追加一行（原子追加；失败只告警返回 False）。调用方持 _lock。"""
    try:
        path = Path(TURNS_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
        return True
    except Exception as exc:  # noqa: BLE001 落盘失败不得击穿对话
        logger.warning("[session_turns] 写台账失败（不影响本轮对话）: %s", exc)
        return False


def begin_turn(session_id: str, turn_id: str = "", prompt: str = "",
               mode: str = "", line_id: str = "") -> str:
    """记录一轮开始；返回实际使用的 turn_id（未启用/无会话/写失败返回 ""）。

    Args:
        session_id: 会话 id（空 ⇒ 不记；工作台回合一定有会话）。
        turn_id: 可选（缺省生成 uuid4 hex）；已出现过的 turn_id 幂等忽略。
        prompt: 用户提问（只存前 MAX_PROMPT_PREVIEW 字符）。
        mode: 对话档位（plain/retrieval/full_stream/auto 等）。
        line_id: 本轮生效主线 id（可为空）。
    """
    if not enabled():
        return ""
    sid = str(session_id or "").strip()
    if not sid:
        return ""
    tid = str(turn_id or "").strip() or uuid.uuid4().hex
    with _lock:
        _ensure_loaded()
        if tid in _state["seen"]:
            return ""
        rec = {
            "kind": "session_turn",
            "event": "start",
            "turn_id": tid,
            "session_id": sid,
            "started_at": _now_iso(),
            "status": "started",
            "prompt_preview": str(prompt or "")[:MAX_PROMPT_PREVIEW],
            "mode": str(mode or "")[:40],
            "line_id": str(line_id or "")[:80],
        }
        if not _append(rec):
            return ""
        _state["seen"].add(tid)
        _state["open"][tid] = {
            "turn_id": tid, "session_id": sid,
            "started_at": rec["started_at"],
            "prompt_preview": rec["prompt_preview"],
            "mode": rec["mode"], "line_id": rec["line_id"],
        }
        _mark_latest(_state["latest"], sid, tid, rec["started_at"])
        _active.add(tid)
        return tid


def end_turn(session_id: str, turn_id: str, status: str = "finished",
             error: str = "") -> bool:
    """记录一轮结束（status=finished|failed）；未知/重复 end 幂等返回 False。"""
    if not enabled():
        return False
    tid = str(turn_id or "").strip()
    if not tid:
        return False
    final = "finished" if str(status or "").strip().lower() == "finished" else "failed"
    with _lock:
        _ensure_loaded()
        current = _state["open"].get(tid)
        _active.discard(tid)
        if current is None:
            return False
        rec = {
            "kind": "session_turn",
            "event": "end",
            "turn_id": tid,
            "session_id": str(current.get("session_id") or session_id or ""),
            "ended_at": _now_iso(),
            "status": final,
            "error": str(error or "")[:MAX_ERROR_LEN],
        }
        ok = _append(rec)
        _state["open"].pop(tid, None)
        latest = _state.get("latest") or {}
        sid = str(current.get("session_id") or session_id or "")
        if str((latest.get(sid) or {}).get("turn_id") or "") == tid:
            latest[sid]["open"] = False
        return ok


def _clamp_limit(value: Any, default: int = _DEFAULT_LIMIT) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_LIMIT, n))


def interrupted_candidates(limit: Any = _DEFAULT_LIMIT) -> List[Dict[str, Any]]:
    """上次进程遗留的未结束回合（只读；不自动续跑）。

    判定：台账里 started 且无 end，且不在本进程 _active 里，并且是该会话当前最近
    一轮（started_at 最大）的回合；按 started_at 倒序；开关关时恒空。
    """
    if not enabled():
        return []
    lim = _clamp_limit(limit)
    with _lock:
        _ensure_loaded()
        latest = _state.get("latest") or {}
        rows = []
        for tid, r in _state["open"].items():
            if tid in _active:
                continue
            sid = str(r.get("session_id") or "")
            cur = latest.get(sid) or {}
            if str(cur.get("turn_id") or "") != tid or not cur.get("open"):
                continue
            rows.append(dict(r))
    best: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        sid = str(row.get("session_id") or "")
        if not sid:
            continue
        prev = best.get(sid)
        if prev is None or str(row.get("started_at") or "") > str(prev.get("started_at") or ""):
            best[sid] = row
    out = [{
        "session_id": str(r.get("session_id") or ""),
        "turn_id": str(r.get("turn_id") or ""),
        "started_at": str(r.get("started_at") or ""),
        "prompt_preview": str(r.get("prompt_preview") or ""),
        "mode": str(r.get("mode") or ""),
        "line_id": str(r.get("line_id") or ""),
        "status": "interrupted",
    } for r in best.values()]
    out.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
    return out[:lim]


def startup_scan(force: bool = False) -> Dict[str, Any]:
    """启动扫描：找出上次遗留的未结束回合（只读候选；每个台账路径只审计一次）。

    返回 {"enabled": bool, "interrupted": int, "sessions": [...]}。
    不写台账、不改任何会话、不自动续跑。
    """
    if not enabled():
        return {"enabled": False, "interrupted": 0, "sessions": []}
    with _lock:
        _ensure_loaded()
        rows = interrupted_candidates(limit=MAX_LIMIT)
        path = str(TURNS_PATH)
        already = bool(_scan_state.get("done")) and _scan_state.get("path") == path
        if not already or force:
            result = {
                "enabled": True,
                "interrupted": len(rows),
                "sessions": [r["session_id"] for r in rows],
                "turn_ids": [r["turn_id"] for r in rows],
            }
            _scan_state.update(path=path, done=True, result=result)
            if rows:
                _audit("session.turns.interrupted",
                       {"count": len(rows), "sessions": result["sessions"],
                        "turn_ids": result["turn_ids"]}, "detected")
                logger.info("[session_turns] 启动扫描发现 %d 个中断回合候选（只读，不自动续跑）",
                            len(rows))
            return dict(result)
        return dict(_scan_state.get("result") or {"enabled": True, "interrupted": 0,
                                                  "sessions": []})


def audit_list(rows: List[Dict[str, Any]]) -> None:
    """只读列表端点的审计（只记数量与 session_id，不记 prompt 正文）。"""
    rows = list(rows or [])
    _audit("session.turns.interrupted.list",
           {"count": len(rows),
            "sessions": [str(r.get("session_id") or "") for r in rows][:MAX_LIMIT]},
           "ok")


def reset_for_tests() -> None:
    """测试专用：清空进程内状态（模拟重启；不动台账文件）。"""
    with _lock:
        _active.clear()
        _state.update(path=None, loaded=False, open={}, seen=set(), latest={})
        _scan_state.update(path=None, done=False, result=None)
