# -*- coding: utf-8 -*-
"""会话收件箱（this_session 计划任务投递，B3 收尾，2026-12-25）

对标 DSH Schedule 的 `this_session` 目标：到点不是新建会话，而是把 prompt 投进**目标会话的收件箱**；
会话空闲后由后台 drainer 以同一套工作台回合入口（plugins/chat.py::run_workbench_turn）执行。

【边界 / 设计】
1. 收件箱落 `data/session_inbox/<session_id>.json`（运行期，不入库）；每会话 FIFO、最多 100 条。
2. 空闲判定靠本模块的 turn 计数：workbench_turn_stream 与 /api/chat 的 LLM 调用期间 begin/end；
   计划任务 drainer 只在空闲时 pop 下一条，同一会话同时最多一条在跑（_draining 去重）。
3. 不抢手工轮次的锁：手工回合开始时 drainer 会等它结束；但云枢没有 DSH 的中途 steer，
   手工回合若在投递已开始后才到达，两者仍会像今天两个并发请求一样并行（已如实写在文档）。
4. drainer 的 runner 由 plugins/chat.py 注入（agent 层不反向 import plugins），与 task_scheduler 同款。
5. 结果按 item_id 回传：调度器工作线程 wait_result 等到真实回合结果，任务历史才写最终态；
   等不到（超时）→ 调度器记 inbox_timeout 并尝试撤下仍在队列里的条目（已开始的撤不回）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import contextvars
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 运行期目录（测试用 monkeypatch 替换）
INBOX_DIR = Path(__file__).resolve().parent.parent / "data" / "session_inbox"
MAX_PENDING_PER_SESSION = 100
MAX_PROMPT_LEN = 8000
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,160}$")

_lock = threading.RLock()
_active: Dict[str, int] = {}          # session_id -> 进行中的回合数（含手工与计划）
_draining: set = set()                 # 正在 drain 的会话
_results: Dict[str, Dict[str, Any]] = {}
_events: Dict[str, threading.Event] = {}
#: 当前正在执行的收件箱条目 hop 数（跨会话消息防无限流转；由 drainer 设置）
_HOP: contextvars.ContextVar[int] = contextvars.ContextVar("session_inbox_hop", default=0)
_runner = None
_worker: Optional[threading.Thread] = None
_worker_lock = threading.Lock()


def valid_session_id(session_id: str) -> bool:
    sid = str(session_id or "")
    return bool(_SESSION_ID_RE.match(sid)) and ".." not in sid


def _task_ledger():
    """任务台账服务模块（CP_TASK_LEDGER_ENABLED 关闭或导入失败时返回 None）；fail-soft。"""
    try:
        from agent.tasks import service as task_service
        if not task_service.enabled():
            return None
        return task_service
    except Exception:  # noqa: BLE001
        return None


def _path(session_id: str) -> Path:
    return Path(INBOX_DIR) / (session_id + ".json")


def _load(session_id: str) -> List[Dict[str, Any]]:
    try:
        raw = json.loads(_path(session_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as e:  # noqa: BLE001 坏文件按空处理（下一次写会覆盖）
        logger.warning("[session_inbox] 读取失败（按空处理）%s: %s", session_id, e)
        return []
    return raw if isinstance(raw, list) else []


def _save(session_id: str, items: List[Dict[str, Any]]) -> None:
    d = Path(INBOX_DIR)
    d.mkdir(parents=True, exist_ok=True)
    p = _path(session_id)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def enqueue(session_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
    """入队一条投递；返回带 id 的条目（写盘失败会抛异常，由调用方决定失败口径）。"""
    sid = str(session_id or "").strip()
    if not valid_session_id(sid):
        raise ValueError("invalid session_id")
    item = dict(item or {})
    prompt = str(item.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt required")
    if len(prompt) > MAX_PROMPT_LEN:
        raise ValueError("prompt too long")
    with _lock:
        items = _load(sid)
        if len(items) >= MAX_PENDING_PER_SESSION:
            raise ValueError("inbox full")
        entry: Dict[str, Any] = {
            "id": "inbox_%d_%s" % (int(time.time() * 1000), uuid.uuid4().hex[:8]),
            "session_id": sid,
            "prompt": prompt,
            "mode": str(item.get("mode") or "auto"),
            "raw_perm": str(item.get("raw_perm") or ""),
            "timeout_sec": int(item.get("timeout_sec") or 900),
            "task_id": str(item.get("task_id") or ""),
            "task_name": str(item.get("task_name") or ""),
            "hop": int(item.get("hop") or 0),
            "sender_session_id": str(item.get("sender_session_id") or ""),
            "created_at": time.time(),
        }
        # 【2027-01-01 任务台账 Phase 3】收件箱排队可见：入队即建 queued 任务（kind=inbox），
        # 条目通过 ledger_task_id 关联；台账故障 fail-soft，不阻断入队。
        ledger_task_id = ""
        ledger_svc = None
        try:
            task_mod = _task_ledger()
            if task_mod is not None:
                ledger_svc = task_mod.get_service()
                created = ledger_svc.create(
                    session_id=sid, prompt=prompt, kind="inbox",
                    title=entry["task_name"] or entry["prompt"],
                    cmd_id="inbox-create:" + entry["id"], actor="system")
                if created.get("ok"):
                    ledger_task_id = str(created.get("task_id") or "")
        except Exception:  # noqa: BLE001 台账故障不阻断入队
            ledger_task_id = ""
            ledger_svc = None
        entry["ledger_task_id"] = ledger_task_id
        items.append(entry)
        try:
            _save(sid, items)
        except Exception:
            if ledger_task_id and ledger_svc is not None:
                try:
                    ledger_svc.cancel(ledger_task_id, reason="inbox_enqueue_failed", actor="system")
                except Exception:  # noqa: BLE001
                    pass
            raise
        _events[entry["id"]] = threading.Event()
    ensure_worker()
    return dict(entry)


def pending(session_id: str) -> List[Dict[str, Any]]:
    with _lock:
        return [dict(x) for x in _load(str(session_id or "")) if isinstance(x, dict)]


def count(session_id: str) -> int:
    return len(pending(session_id))


def pending_sessions() -> List[str]:
    d = Path(INBOX_DIR)
    with _lock:
        if not d.exists():
            return []
        out = []
        for p in d.glob("*.json"):
            sid = p.stem
            if valid_session_id(sid) and _load(sid):
                out.append(sid)
        return sorted(out)


def pop(session_id: str) -> Optional[Dict[str, Any]]:
    """取队首并从收件箱移除（原子）。"""
    sid = str(session_id or "")
    with _lock:
        items = _load(sid)
        if not items:
            return None
        item = items.pop(0)
        _save(sid, items)
        return item


def cancel(session_id: str, item_id: str) -> bool:
    """撤下仍在队列里的条目（已 pop 开始执行的不受影响）；给等待方一个确定失败。"""
    sid = str(session_id or "")
    iid = str(item_id or "")
    removed: List[Dict[str, Any]] = []
    with _lock:
        items = _load(sid)
        remain = []
        for x in items:
            if str(x.get("id") or "") == iid:
                removed.append(x)
            else:
                remain.append(x)
        if not removed:
            return False
        _save(sid, remain)
        _results[iid] = {"ok": False, "error": "inbox_cancelled", "session_id": sid}
        ev = _events.get(iid)
        if ev is not None:
            ev.set()
    # 【2027-01-01 任务台账 Phase 3】撤下条目时同步取消对应 queued 任务（fail-soft）。
    for entry in removed:
        tid = str(entry.get("ledger_task_id") or "")
        if not tid:
            continue
        task_mod = _task_ledger()
        if task_mod is None:
            continue
        try:
            task_mod.get_service().cancel(tid, reason="inbox_cancelled", actor="user")
        except Exception:  # noqa: BLE001
            pass
    return True


def discard_by_task(session_id: str, ledger_task_id: str, reason: str = "task_cancelled") -> int:
    """任务被取消时撤下仍对应的收件箱条目（反向同步：先 start 后 pop 的排队项不再被投递）。

    只触碰该会话的收件箱文件；给等待方一个确定的 inbox_cancelled 结果。返回撤下条数。
    """
    sid = str(session_id or "")
    tid = str(ledger_task_id or "")
    if not tid or not valid_session_id(sid):
        return 0
    with _lock:
        items = _load(sid)
        removed = [x for x in items if str(x.get("ledger_task_id") or "") == tid]
        if not removed:
            return 0
        keep = [x for x in items if str(x.get("ledger_task_id") or "") != tid]
        _save(sid, keep)
        for x in removed:
            iid = str(x.get("id") or "")
            _results[iid] = {"ok": False, "error": "inbox_cancelled", "session_id": sid}
            ev = _events.get(iid)
            if ev is not None:
                ev.set()
    return len(removed)


def begin_turn(session_id: str) -> None:
    sid = str(session_id or "")
    if not sid:
        return
    with _lock:
        _active[sid] = int(_active.get(sid, 0)) + 1


def end_turn(session_id: str) -> None:
    sid = str(session_id or "")
    if not sid:
        return
    with _lock:
        n = int(_active.get(sid, 0)) - 1
        if n <= 0:
            _active.pop(sid, None)
        else:
            _active[sid] = n


def is_active(session_id: str) -> bool:
    with _lock:
        return int(_active.get(str(session_id or ""), 0)) > 0


def current_hop() -> int:
    """当前收件箱回合的 hop（手工回合/普通工具调用为 0）。"""
    try:
        return int(_HOP.get() or 0)
    except Exception:  # noqa: BLE001
        return 0


def record_result(item_id: str, result: Dict[str, Any]) -> None:
    iid = str(item_id or "")
    if not iid:
        return
    with _lock:
        _results[iid] = dict(result or {})
        ev = _events.get(iid)
        if ev is not None:
            ev.set()
        if len(_results) > 1000:
            for k in list(_results.keys())[:500]:
                _results.pop(k, None)
                _events.pop(k, None)


def wait_result(item_id: str, timeout: float) -> Optional[Dict[str, Any]]:
    iid = str(item_id or "")
    with _lock:
        ev = _events.get(iid)
        if ev is None:
            if iid in _results:
                return dict(_results[iid])
            ev = threading.Event()
            _events[iid] = ev
    try:
        got = ev.wait(max(0.05, float(timeout or 0)))
    except Exception:  # noqa: BLE001
        got = False
    if not got:
        return None
    with _lock:
        return dict(_results.get(iid) or {"ok": False, "error": "no_result", "session_id": ""})


def register_runner(fn) -> None:
    global _runner
    _runner = fn if callable(fn) else None


def ensure_worker() -> bool:
    global _worker
    with _worker_lock:
        if _runner is None:
            return False
        if _worker is not None and _worker.is_alive():
            return True
        _worker = threading.Thread(target=_loop, name="session-inbox", daemon=True)
        _worker.start()
        return True


def _loop() -> None:
    while True:
        try:
            if _runner is not None:
                for sid in pending_sessions():
                    with _lock:
                        if sid in _draining or int(_active.get(sid, 0)) > 0:
                            continue
                        _draining.add(sid)
                    threading.Thread(target=_drain_session, args=(sid,),
                                     name="session-inbox-" + sid[:8], daemon=True).start()
        except Exception as e:  # noqa: BLE001 drainer 任何异常都不得杀线程
            logger.warning("[session_inbox] 扫描异常: %s", e)
        time.sleep(0.5)


def _claim_next(session_id: str):
    """drainer 取队首：台账开启且有预建任务时，先 start 任务再 pop 条目（设计 §2.1/§4.4）。

    返回 (item, outcome)：outcome == "ok" 时 item 为已出队条目；"busy" 表示同会话已有
    运行中任务（CP_TASK_SESSION_SERIAL 开启时），条目留在队列稍后重试；"skip"/"empty"
    表示没有可执行条目（不可启动/已终态的任务条目被撤下并给等待方确定失败）。
    """
    sid = str(session_id or "")
    with _lock:
        items = _load(sid)
        if not items:
            return None, "empty"
        head = dict(items[0])
        iid = str(head.get("id") or "")
        tid = str(head.get("ledger_task_id") or "")
        svc = None
        if tid:
            task_mod = _task_ledger()
            if task_mod is not None:
                try:
                    svc = task_mod.get_service()
                except Exception:  # noqa: BLE001 台账故障 fail-soft：照常执行
                    svc = None
        if tid and svc is not None:
            try:
                res = svc.start(tid)
            except Exception:  # noqa: BLE001
                res = {"ok": False, "code": "ledger_error"}
            if not res.get("ok"):
                code = str(res.get("code") or "")
                cur = str(res.get("current_status") or "")
                if code == "session_busy":
                    return None, "busy"
                if cur == "running":
                    pass  # 已启动（如上次 pop 落盘失败遗留）→ 绑定既有任务继续执行
                elif cur in ("cancelled", "failed", "succeeded", "partial"):
                    # 任务已被取消/终结（例如经由任务接口取消）：撤下条目并给等待方确定失败
                    items.pop(0)
                    _save(sid, items)
                    _results[iid] = {"ok": False, "session_id": sid,
                                     "error": "inbox_task_" + cur}
                    ev = _events.get(iid)
                    if ev is not None:
                        ev.set()
                    return None, "skip"
                else:
                    # 其它启动失败（如 blocked/not_found）：不自动执行，撤下条目并报确定失败
                    items.pop(0)
                    _save(sid, items)
                    _results[iid] = {"ok": False, "session_id": sid,
                                     "error": "inbox_task_unavailable"}
                    ev = _events.get(iid)
                    if ev is not None:
                        ev.set()
                    return None, "skip"
        items.pop(0)
        _save(sid, items)
        return head, "ok"


def _drain_session(session_id: str) -> None:
    try:
        while True:
            if is_active(session_id):
                time.sleep(0.3)
                continue
            item, outcome = _claim_next(session_id)
            if item is None:
                if outcome == "busy":
                    time.sleep(0.3)
                    continue
                return
            begin_turn(session_id)
            _hop_token = _HOP.set(int(item.get("hop") or 0))
            try:
                res = _runner(item)  # type: ignore[misc]
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": "session_inbox_error:" + type(e).__name__,
                       "session_id": session_id}
            finally:
                _HOP.reset(_hop_token)
                end_turn(session_id)
            if not isinstance(res, dict):
                res = {"ok": False, "error": "session_inbox_bad_result",
                       "session_id": session_id}
            record_result(str(item.get("id") or ""), res)
    finally:
        with _lock:
            _draining.discard(session_id)
