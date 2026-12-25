# -*- coding: utf-8 -*-
"""会话回合台账（P3 会话重启恢复，2026-12-25/26）

【目标】把工作台会话回合的「开始 / 结束」落到 data/session_turns.jsonl，进程重启后能
只读列出「上次已经 started 但没有结束」的会话回合（interrupted 候选），并提供**显式**
的 resume / dismiss 动作与崩溃循环保护；**绝不自动续跑**。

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
   session.turns.interrupted.list（只记数量/session_id，不记 prompt 正文）；显式恢复
   写 session.turns.resume / .denied / .completed / .failed；丢弃写 session.turns.dismissed。

【P3 P1：显式 resume / dismiss】
- resume：只对当前中断候选（或同一旧 turn 的幂等重放）生效；新 turn_id 由本模块分配，
  旧 turn 记为 status=resumed + resumed_to=新 id；新 turn 的执行由 plugins/chat.py 注入
  的 runner 在后台完成（agent 层不反向 import plugins）；当前权限/审批/主线/工具集
  全部按当前环境重算，不继承旧授权；旧会话已删除则拒绝。
- dismiss：把候选记为 status=dismissed（不再列出；幂等）。
- 崩溃循环保护：同一 session 最近一轮中断之前，若紧接着的上一轮也是中断（status 为
  started 或 resumed）⇒ 连续中断 >=2，resume 必须带 confirm_crash_loop=true；否则拒绝
  并回 crash_loop_confirm_required。dismiss 不受此限。
- 每会话只保留最近 MAX_TURNS_PER_SESSION 轮（用于最近一轮/崩溃循环/turn_id 回查）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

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
#: 每会话保留的最近回合数（崩溃循环判定 / turn_id 幂等回查）
MAX_TURNS_PER_SESSION = 8

_lock = threading.RLock()
#: 本进程正在执行的 turn_id（区分「真的在跑」与「上次进程遗留」）
_active: set = set()
#: 从台账折叠出来的状态：
#: {"path": str|None, "loaded": bool, "turns": {turn_id: rec},
#:  "sessions": {session_id: [turn_id, ...]}, "seen": set, "seq": int}
_state: Dict[str, Any] = {"path": None, "loaded": False, "turns": {},
                          "sessions": {}, "seen": set(), "seq": 0}
#: 启动扫描只审计/记录一次（按台账路径；测试换路径自动重来）
_scan_state: Dict[str, Any] = {"path": None, "done": False, "result": None}
#: resume 执行器（由 plugins/chat.py 在启动期注入；agent 层不反向 import plugins）
_runner: Optional[Callable[..., Any]] = None


def enabled() -> bool:
    """回合台账开关（CP_SESSION_TURNS_ENABLED=1/true/on 才开；缺省关）。"""
    raw = str(os.environ.get(TURNS_ENV, "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _audit(action: str, payload: Dict[str, Any], status: str) -> None:
    """审计（best-effort；失败不影响台账与阅读）。"""
    try:
        from agent.audit.facade import audit as _audit_facade
        _audit_facade.record(action, subject="session_turns",
                             payload=dict(payload), status=status)
    except Exception:  # noqa: BLE001
        pass


def audit_event(action: str, payload: Dict[str, Any], status: str) -> None:
    """给路由层用的审计入口（与内部 _audit 同口径；不记 prompt 正文）。"""
    _audit(action, payload, status)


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


def _trim_session(turns: Dict[str, Dict[str, Any]], tids: List[str]) -> None:
    """每会话只保留最近 MAX_TURNS_PER_SESSION 轮（调用方持 _lock）。"""
    while len(tids) > MAX_TURNS_PER_SESSION:
        old = tids.pop(0)
        turns.pop(old, None)


def _sort_session(turns: Dict[str, Dict[str, Any]], tids: List[str]) -> None:
    tids.sort(key=lambda x: (str((turns.get(x) or {}).get("started_at") or ""),
                             int((turns.get(x) or {}).get("seq") or 0)))


def _ensure_loaded() -> None:
    """按当前 TURNS_PATH 重新折叠台账（路径变化即重载；调用方持 _lock）。"""
    path = str(TURNS_PATH)
    if _state.get("loaded") and _state.get("path") == path:
        return
    turns: Dict[str, Dict[str, Any]] = {}
    sessions: Dict[str, List[str]] = {}
    seen: set = set()
    seq = 0
    for rec in _iter_records(path):
        tid = str(rec.get("turn_id") or "").strip()
        if not tid:
            continue
        event = str(rec.get("event") or "").strip().lower()
        status = str(rec.get("status") or "").strip().lower()
        is_end = event == "end" or (
            not event and status in ("finished", "failed", "interrupted", "resumed", "dismissed"))
        if is_end:
            seen.add(tid)
            current = turns.get(tid)
            if current is not None:
                current["status"] = status or "finished"
                current["ended_at"] = str(rec.get("ended_at") or rec.get("at") or "")
                current["error"] = str(rec.get("error") or "")
                current["resumed_to"] = str(rec.get("resumed_to") or "")
            continue
        # start 记录：重复 start 只认第一条（turn_id 幂等）
        if tid in seen:
            continue
        seen.add(tid)
        if status in ("", "started", "running"):
            sid = str(rec.get("session_id") or "")
            seq += 1
            turns[tid] = {
                "turn_id": tid,
                "session_id": sid,
                "started_at": str(rec.get("started_at") or ""),
                "prompt_preview": str(rec.get("prompt_preview") or ""),
                "mode": str(rec.get("mode") or ""),
                "line_id": str(rec.get("line_id") or ""),
                "status": "started",
                "ended_at": "",
                "error": "",
                "resumed_to": "",
                "seq": seq,
            }
            if sid:
                tids = sessions.setdefault(sid, [])
                tids.append(tid)
                _sort_session(turns, tids)
                _trim_session(turns, tids)
                if not tids:
                    sessions.pop(sid, None)
    _state.update(path=path, loaded=True, turns=turns, sessions=sessions,
                  seen=seen, seq=seq)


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


def _last_turn_locked(session_id: str) -> Optional[Dict[str, Any]]:
    tids = _state["sessions"].get(str(session_id or "")) or []
    if not tids:
        return None
    return _state["turns"].get(tids[-1])


def _find_candidate_locked(session_id: str, turn_id: str = "") -> Optional[Dict[str, Any]]:
    """当前会话的唯一候选：最近一轮仍为 started 且不在本进程 active。"""
    last = _last_turn_locked(session_id)
    if last is None or last.get("status") != "started":
        return None
    if last.get("turn_id") in _active:
        return None
    if turn_id and str(last.get("turn_id") or "") != str(turn_id):
        return None
    return last


def _interrupted_chain_locked(session_id: str) -> int:
    """末尾连续「中断链」长度：status 为 started（仍未结束）或 resumed（曾被中断并恢复）。"""
    tids = _state["sessions"].get(str(session_id or "")) or []
    chain = 0
    for tid in reversed(tids):
        cur = _state["turns"].get(tid)
        if cur is None:
            break
        if str(cur.get("status") or "") in ("started", "resumed"):
            chain += 1
        else:
            break
    return chain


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
        _state["seq"] = int(_state.get("seq") or 0) + 1
        _state["turns"][tid] = {
            "turn_id": tid, "session_id": sid,
            "started_at": rec["started_at"],
            "prompt_preview": rec["prompt_preview"],
            "mode": rec["mode"], "line_id": rec["line_id"],
            "status": "started", "ended_at": "", "error": "",
            "resumed_to": "", "seq": _state["seq"],
        }
        tids = _state["sessions"].setdefault(sid, [])
        tids.append(tid)
        _sort_session(_state["turns"], tids)
        _trim_session(_state["turns"], tids)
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
        current = _state["turns"].get(tid)
        _active.discard(tid)
        if current is None or current.get("status") != "started":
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
        current["status"] = final
        current["ended_at"] = rec["ended_at"]
        current["error"] = rec["error"]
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
    额外返回 crash_loop / consecutive_interrupted（P3 P1 崩溃循环保护）。
    """
    if not enabled():
        return []
    lim = _clamp_limit(limit)
    out: List[Dict[str, Any]] = []
    with _lock:
        _ensure_loaded()
        for sid, tids in _state["sessions"].items():
            if not tids:
                continue
            last = _state["turns"].get(tids[-1])
            if last is None or last.get("status") != "started":
                continue
            if last.get("turn_id") in _active:
                continue
            chain = _interrupted_chain_locked(sid)
            out.append({
                "session_id": str(last.get("session_id") or sid),
                "turn_id": str(last.get("turn_id") or ""),
                "started_at": str(last.get("started_at") or ""),
                "prompt_preview": str(last.get("prompt_preview") or ""),
                "mode": str(last.get("mode") or ""),
                "line_id": str(last.get("line_id") or ""),
                "status": "interrupted",
                "crash_loop": chain >= 2,
                "consecutive_interrupted": chain,
            })
    out.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
    return out[:lim]


def lookup_candidate(session_id: str, turn_id: str = "") -> Optional[Dict[str, Any]]:
    """只读查询当前候选（不修改状态）；供路由在真正 resume 前校验会话/提示词。"""
    if not enabled():
        return None
    with _lock:
        _ensure_loaded()
        cand = _find_candidate_locked(session_id, turn_id)
        if cand is None:
            return None
        chain = _interrupted_chain_locked(session_id)
        return {
            "session_id": str(cand.get("session_id") or session_id),
            "turn_id": str(cand.get("turn_id") or ""),
            "started_at": str(cand.get("started_at") or ""),
            "prompt_preview": str(cand.get("prompt_preview") or ""),
            "mode": str(cand.get("mode") or ""),
            "line_id": str(cand.get("line_id") or ""),
            "status": "interrupted",
            "crash_loop": chain >= 2,
            "consecutive_interrupted": chain,
        }


def _turn_view(session_id: str, turn_id: str) -> Optional[Dict[str, Any]]:
    cur = _state["turns"].get(str(turn_id or ""))
    if cur is None or str(cur.get("session_id") or "") != str(session_id or ""):
        return None
    return cur


def dismiss_turn(session_id: str, turn_id: str = "") -> Dict[str, Any]:
    """显式丢弃一个中断回合（append end status=dismissed；幂等）。"""
    if not enabled():
        return {"ok": False, "code": "disabled",
                "error": "会话回合台账未启用（%s=0）" % TURNS_ENV}
    sid = str(session_id or "").strip()
    tid_in = str(turn_id or "").strip()
    with _lock:
        _ensure_loaded()
        cand = _find_candidate_locked(sid, tid_in)
        if cand is not None:
            tid = str(cand.get("turn_id") or "")
            rec = {
                "kind": "session_turn", "event": "end", "turn_id": tid,
                "session_id": sid, "ended_at": _now_iso(),
                "status": "dismissed", "error": "dismissed",
            }
            ok = _append(rec)
            if not ok:
                return {"ok": False, "code": "write_failed",
                        "error": "台账写入失败（详见服务日志）"}
            cand["status"] = "dismissed"
            cand["ended_at"] = rec["ended_at"]
            cand["error"] = "dismissed"
            _audit("session.turns.dismissed",
                   {"session_id": sid, "turn_id": tid}, "dismissed")
            return {"ok": True, "session_id": sid, "turn_id": tid,
                    "status": "dismissed", "already": False}
        if tid_in:
            cur = _turn_view(sid, tid_in)
            if cur is not None:
                st = str(cur.get("status") or "")
                if st == "dismissed":
                    return {"ok": True, "session_id": sid, "turn_id": tid_in,
                            "status": "dismissed", "already": True}
                if st == "resumed":
                    return {"ok": False, "code": "turn_already_resumed",
                            "error": "该中断回合已被恢复（不能丢弃旧记录）",
                            "session_id": sid, "turn_id": tid_in}
                if st == "started" and tid_in in _active:
                    return {"ok": False, "code": "turn_running",
                            "error": "该回合仍在运行中", "session_id": sid,
                            "turn_id": tid_in}
                return {"ok": False, "code": "turn_not_interrupted",
                        "error": "该回合不是中断候选（当前状态 %s）" % (st or "unknown"),
                        "session_id": sid, "turn_id": tid_in, "status": st}
            last = _last_turn_locked(sid)
            if last is not None:
                return {"ok": False, "code": "turn_not_found",
                        "error": "该会话没有这条回合记录（或已超出保留窗口）",
                        "session_id": sid, "turn_id": tid_in}
            return {"ok": False, "code": "session_not_found",
                    "error": "该会话没有中断候选记录", "session_id": sid}
        last = _last_turn_locked(sid)
        if last is not None and last.get("status") == "started" and last.get("turn_id") in _active:
            return {"ok": False, "code": "turn_running",
                    "error": "该会话正在运行一轮，不能丢弃", "session_id": sid}
        return {"ok": False, "code": "turn_not_found",
                "error": "该会话没有待决定的中断回合", "session_id": sid}


def resume_turn(session_id: str, turn_id: str = "",
                confirm_crash_loop: Any = False) -> Dict[str, Any]:
    """认领一次显式恢复：关闭旧中断回合（status=resumed, resumed_to=新 id）。

    返回 {"ok": True, "new_turn_id": ..., "already": bool, ...}；
    真正执行新回合由 launch_resume 交给注入的 runner 完成。
    幂等：同一旧 turn_id 已 recovered 时返回 already=True 与同一 new_turn_id。
    """
    if not enabled():
        return {"ok": False, "code": "disabled",
                "error": "会话回合台账未启用（%s=0）" % TURNS_ENV}
    sid = str(session_id or "").strip()
    tid_in = str(turn_id or "").strip()
    with _lock:
        _ensure_loaded()
        cand = _find_candidate_locked(sid, tid_in)
        if cand is None:
            if tid_in:
                cur = _turn_view(sid, tid_in)
                if cur is not None:
                    st = str(cur.get("status") or "")
                    if st == "resumed" and str(cur.get("resumed_to") or ""):
                        return {"ok": True, "already": True, "session_id": sid,
                                "turn_id": tid_in, "resumed_from": tid_in,
                                "new_turn_id": str(cur.get("resumed_to") or ""),
                                "status": "resumed"}
                    if st == "dismissed":
                        return {"ok": False, "code": "turn_dismissed",
                                "error": "该中断回合已被丢弃（不能恢复）",
                                "session_id": sid, "turn_id": tid_in}
                    if st == "started" and tid_in in _active:
                        return {"ok": False, "code": "turn_running",
                                "error": "该回合仍在运行中", "session_id": sid,
                                "turn_id": tid_in}
                    if st in ("finished", "failed"):
                        return {"ok": False, "code": "turn_not_interrupted",
                                "error": "该回合已正常结束，不是中断候选",
                                "session_id": sid, "turn_id": tid_in, "status": st}
                last = _last_turn_locked(sid)
                if last is not None:
                    return {"ok": False, "code": "turn_not_found",
                            "error": "该会话没有这条中断回合（或已超出保留窗口）",
                            "session_id": sid, "turn_id": tid_in}
                return {"ok": False, "code": "session_not_found",
                        "error": "该会话没有中断候选记录", "session_id": sid}
            last = _last_turn_locked(sid)
            if last is not None and last.get("status") == "started" and last.get("turn_id") in _active:
                return {"ok": False, "code": "turn_running",
                        "error": "该会话正在运行一轮", "session_id": sid}
            return {"ok": False, "code": "turn_not_found",
                    "error": "该会话没有待决定的中断回合", "session_id": sid}
        chain = _interrupted_chain_locked(sid)
        crash_loop = chain >= 2
        if crash_loop and not _truthy(confirm_crash_loop):
            _audit("session.turns.resume.denied",
                   {"session_id": sid, "turn_id": str(cand.get("turn_id") or ""),
                    "code": "crash_loop_confirm_required",
                    "consecutive_interrupted": chain}, "denied")
            return {"ok": False, "code": "crash_loop_confirm_required",
                    "error": "该会话已连续中断 %d 次；再次恢复必须传 confirm_crash_loop=true" % chain,
                    "crash_loop": True, "consecutive_interrupted": chain,
                    "session_id": sid, "turn_id": str(cand.get("turn_id") or "")}
        old_id = str(cand.get("turn_id") or "")
        new_id = uuid.uuid4().hex
        rec = {
            "kind": "session_turn", "event": "end", "turn_id": old_id,
            "session_id": sid, "ended_at": _now_iso(), "status": "resumed",
            "error": "resumed", "resumed_to": new_id,
        }
        ok = _append(rec)
        if not ok:
            return {"ok": False, "code": "write_failed",
                    "error": "台账写入失败（详见服务日志）", "session_id": sid}
        cand["status"] = "resumed"
        cand["ended_at"] = rec["ended_at"]
        cand["error"] = "resumed"
        cand["resumed_to"] = new_id
        _audit("session.turns.resume",
               {"session_id": sid, "turn_id": old_id, "new_turn_id": new_id,
                "crash_loop": crash_loop, "consecutive_interrupted": chain}, "resumed")
        return {"ok": True, "already": False, "session_id": sid,
                "turn_id": old_id, "resumed_from": old_id,
                "new_turn_id": new_id, "crash_loop": crash_loop,
                "consecutive_interrupted": chain}


def register_resume_runner(fn: Optional[Callable[..., Any]]) -> bool:
    """注入 resume 执行器（plugins/chat.py 启动期调用；传 None 清除）。"""
    global _runner
    if fn is not None and not callable(fn):
        return False
    _runner = fn
    return True


def resume_runner_available() -> bool:
    return callable(_runner)


def launch_resume(session_id: str, prompt: str, turn_id: str) -> Dict[str, Any]:
    """在后台线程里用注入的 runner 执行一轮恢复（不阻塞 HTTP 请求）。"""
    if not enabled():
        return {"started": False, "code": "disabled"}
    runner = _runner
    if not callable(runner):
        return {"started": False, "code": "runner_unavailable"}
    if not str(prompt or "").strip():
        return {"started": False, "code": "no_prompt"}
    sid = str(session_id or "")
    tid = str(turn_id or "")

    def _run() -> None:
        try:
            res = runner(sid, prompt, tid)
            ok = isinstance(res, dict) and res.get("ok") is True
            _audit("session.turns.resume.completed" if ok else "session.turns.resume.failed",
                   {"session_id": sid, "turn_id": tid,
                    "error": "" if ok else str((res or {}).get("error") or "")[:200]},
                   "ok" if ok else "error")
        except Exception as exc:  # noqa: BLE001 runner 崩溃不得拖垮服务
            logger.warning("[session_turns] resume runner 异常: %s", exc)
            _audit("session.turns.resume.failed",
                   {"session_id": sid, "turn_id": tid,
                    "error": type(exc).__name__}, "error")

    try:
        thread = threading.Thread(target=_run, daemon=True,
                                  name="session-resume-%s" % (tid[:8] or "turn"))
        thread.start()
    except Exception as exc:  # noqa: BLE001 线程起不来如实返回
        logger.warning("[session_turns] resume 线程启动失败: %s", exc)
        return {"started": False, "code": "thread_start_failed"}
    return {"started": True, "turn_id": tid}


def startup_scan(force: bool = False) -> Dict[str, Any]:
    """启动扫描：找出上次遗留的未结束回合（只读候选；每个台账路径只审计一次）。

    返回 {"enabled": bool, "interrupted": int, "sessions": [...]}。
    不写台账、不改任何会话、不自动续跑（P3 P1 的显式动作也不在此自动触发）。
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
                "crash_loops": [r["session_id"] for r in rows if r.get("crash_loop")],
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
        _state.update(path=None, loaded=False, turns={}, sessions={},
                      seen=set(), seq=0)
        _scan_state.update(path=None, done=False, result=None)
