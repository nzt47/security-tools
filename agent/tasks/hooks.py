"""任务台账与既有执行链路的挂接助手（Phase 1/2）。

全部函数对台账故障 fail-soft：任何台账异常都不改变工具返回值、对话流或任务原行为。
只在 CP_TASK_LEDGER_ENABLED=1 且当前线程绑定了任务 id 时记录步骤。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Callable, Dict, Optional

from . import model
from . import service as tasks


def _safe_preview(value: Any, limit: int = model.MAX_STEP_PREVIEW) -> str:
    try:
        from agent.audit.facade import redact_payload
        red = redact_payload(value if isinstance(value, (dict, list)) else {"value": value})
        return model.preview(red, limit)
    except Exception:  # noqa: BLE001
        try:
            return model.preview(value, limit)
        except Exception:  # noqa: BLE001
            return ""


def _safe_hash(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001
        text = str(value)
    return model.hash_text(text)


def _result_outcome(result: Any):
    """工具返回值 -> (ok, error_code, error_message, error_class)。"""
    if not isinstance(result, dict):
        return True, "", "", ""
    raw_ok = result.get("ok", True)
    if isinstance(raw_ok, str):
        ok = raw_ok.strip().lower() in ("1", "true", "yes", "ok", "success")
    else:
        ok = bool(raw_ok)
    if ok:
        return True, "", "", ""
    code = str(result.get("error_code") or result.get("code")
               or ("blocked" if result.get("blocked") else "") or "tool_error")[:64]
    message = str(result.get("error") or result.get("message")
                  or result.get("reason") or "")[:model.MAX_ERROR_MESSAGE]
    ecls = str(result.get("error_class") or "").strip().lower()
    if ecls not in model.ERROR_CLASSES:
        ecls = model.classify_error_code(code, message)
    return False, code, message, ecls


def tool_step_wrapper(impl: Callable[..., Any], args: tuple, params: dict) -> Any:
    """tools.call 的步骤挂钩包装：台账关闭/无当前任务时直通。"""
    if not tasks.enabled():
        return impl(*args, **params)
    task_id = tasks.current_task_id()
    if not task_id:
        return impl(*args, **params)
    svc = None
    step_id = ""
    started = time.monotonic()
    try:
        svc = tasks.get_service()
        name = str(args[0]) if args else str((params or {}).get("name") or "")
        clean = {k: v for k, v in (params or {}).items() if k != "name"}
        begin = svc.step_begin(
            task_id, kind="tool", name=name,
            step_key=model.step_key_for(name, clean),
            input_hash=_safe_hash(clean), input_preview=_safe_preview(clean),
            idempotency_key=task_id + ":" + model.step_key_for(name, clean),
        )
        if begin.get("ok"):
            step_id = str(begin.get("step_id") or "")
    except Exception:  # noqa: BLE001 台账故障不影响工具执行
        svc = None
        step_id = ""
    try:
        result = impl(*args, **params)
    except BaseException as exc:
        if svc is not None and step_id:
            try:
                info = model.classify_exception(exc)
                svc.step_finish(
                    task_id, step_id, status="failed",
                    error_code=info["error_code"], error_message=str(exc)[:model.MAX_ERROR_MESSAGE],
                    error_class=info["error_class"],
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
            except Exception:  # noqa: BLE001
                pass
        raise
    if svc is not None and step_id:
        try:
            ok, code, message, ecls = _result_outcome(result)
            dur = int((time.monotonic() - started) * 1000)
            if ok:
                svc.step_finish(
                    task_id, step_id, status="succeeded",
                    output_hash=_safe_hash(result), output_preview=_safe_preview(result),
                    duration_ms=dur,
                )
            else:
                svc.step_finish(
                    task_id, step_id, status="failed", error_code=code,
                    error_message=message, error_class=ecls,
                    output_hash=_safe_hash(result), output_preview=_safe_preview(result),
                    duration_ms=dur,
                )
        except Exception:  # noqa: BLE001
            pass
    return result


def register_run_abort(fn: Callable[[], Any]) -> Optional[Callable]:
    """把当前 run 的中止函数挂到当前任务（tool_calling 的 _RunControl.abort）。"""
    try:
        if not tasks.enabled():
            return None
        task_id = tasks.current_task_id()
        if not task_id or not callable(fn):
            return None
        return fn if tasks.register_abort(task_id, fn) else None
    except Exception:  # noqa: BLE001
        return None


def unregister_run_abort(token: Optional[Callable]) -> None:
    try:
        if token is None:
            return
        task_id = tasks.current_task_id()
        if task_id:
            tasks.unregister_abort(task_id, token)
    except Exception:  # noqa: BLE001
        pass


def llm_step_begin(round_idx: int, attempt: int = 1, model_name: str = "") -> str:
    """每次 LLM 调用一个步骤（同一轮重试复用 step_id、attempt 递增）。"""
    if not tasks.enabled():
        return ""
    task_id = tasks.current_task_id()
    if not task_id:
        return ""
    step_id = "llm-r%s" % int(round_idx)
    try:
        svc = tasks.get_service()
        res = svc.step_begin(
            task_id, step_id=step_id, kind="llm", name="llm", step_key="",
            input_hash="", input_preview=model.clip(str(model_name or ""), 120),
            attempt=max(1, int(attempt or 1)),
        )
        return step_id if res.get("ok") else ""
    except Exception:  # noqa: BLE001
        return ""


def llm_step_finish(step_id: str, *, ok: bool = True, error_code: str = "",
                    error_message: str = "", error_class: str = "") -> None:
    if not step_id or not tasks.enabled():
        return
    task_id = tasks.current_task_id()
    if not task_id:
        return
    try:
        svc = tasks.get_service()
        if ok:
            svc.step_finish(task_id, step_id, status="succeeded")
        else:
            svc.step_finish(
                task_id, step_id, status="failed",
                error_code=error_code or "llm_error",
                error_message=str(error_message or "")[:model.MAX_ERROR_MESSAGE],
                error_class=error_class or "fatal",
            )
    except Exception:  # noqa: BLE001
        pass


def write_llm_checkpoint(round_idx: int, messages: Any) -> bool:
    """每批工具执行完写消息检查点（data/tasks/ckpt/<task>.json；<=4MB 原子写）。"""
    if not tasks.enabled():
        return False
    task_id = tasks.current_task_id()
    if not task_id:
        return False
    try:
        return bool(tasks.get_service().write_checkpoint(
            task_id, {"round_idx": int(round_idx), "messages": list(messages or [])}))
    except Exception:  # noqa: BLE001
        return False


def _llm_step_fail(step_id: str, exc: BaseException) -> None:
    try:
        if not step_id:
            return
        info = model.classify_exception(exc)
        llm_step_finish(step_id, ok=False, error_code=info["error_code"],
                        error_message=str(exc), error_class=info["error_class"])
    except Exception:  # noqa: BLE001
        pass


def trace_llm_stream(pieces_factory: Callable[[], Any], round_idx: int, model_name: str = ""):
    """包装 LLM 流式迭代器：开始记为 llm 步骤，正常耗尽成功，异常失败，提前关闭按成功收敛。"""
    if not tasks.enabled() or not tasks.current_task_id():
        return pieces_factory()
    sid = ""
    try:
        sid = llm_step_begin(round_idx, 1, model_name)
    except Exception:  # noqa: BLE001
        sid = ""
    if not sid:
        return pieces_factory()

    def _gen():
        try:
            it = pieces_factory()
        except BaseException as exc:  # noqa: BLE001
            _llm_step_fail(sid, exc)
            raise
        try:
            for piece in it:
                yield piece
        except GeneratorExit:
            try:
                llm_step_finish(sid, ok=True)
            except Exception:  # noqa: BLE001
                pass
            raise
        except BaseException as exc:  # noqa: BLE001
            _llm_step_fail(sid, exc)
            raise
        else:
            try:
                llm_step_finish(sid, ok=True)
            except Exception:  # noqa: BLE001
                pass

    return _gen()


def attach_workbench_task(task_id: str, session_id: str = "") -> Dict[str, Any]:
    """显式恢复：不新建任务，只把上下文绑定到已被 resume 唤醒的既有任务。"""
    out = {"ok": False, "task_id": "", "trace_id": "", "token": None,
           "service": None, "kind": "resume"}
    if not tasks.enabled():
        return out
    try:
        svc = tasks.get_service()
        task = svc.get_task(str(task_id))
        if not task:
            return out
        if str(task.get("status") or "") != "running":
            out["task_id"] = str(task_id)
            out["start_error"] = "not_running"
            return out
        sid = str(session_id or task.get("session_id") or "")
        trace_id = _start_trace(str(task_id), sid)
        token = tasks.bind_task(str(task_id), trace_id)
        out.update({"ok": True, "task_id": str(task_id), "trace_id": trace_id,
                    "token": token, "service": svc, "kind": str(task.get("kind") or "resume")})
        return out
    except Exception:  # noqa: BLE001
        return out


def _start_trace(task_id: str, session_id: str) -> str:
    """为任务启动根 TraceContext（复用 trace_v2/tool_trace.db）；失败返回空串。"""
    try:
        from agent.observability.trace_v2 import TraceFacade, derive_workspace_id
        workspace_id = ""
        try:
            from app_server import _session_mgr as _sm
            workspace_id = str(_sm.workspace_id_for(str(session_id or "")) or "")
        except Exception:  # noqa: BLE001
            workspace_id = ""
        if not workspace_id:
            try:
                workspace_id = str(derive_workspace_id(os.getcwd()) or "")
            except Exception:  # noqa: BLE001
                workspace_id = ""
        if not workspace_id:
            workspace_id = "default"
        return str(TraceFacade.instance().start(
            task_id=str(task_id), tenant_id=workspace_id,
            workspace_id=workspace_id, subject_id=str(session_id or ""),
        ) or "")
    except Exception:  # noqa: BLE001
        return ""


def record_subagent_outcome(ctx: Any, outcome: Any, subagent: str = "",
                            source: str = "") -> bool:
    """把一次委派结果记为当前任务的子任务（kind=subagent，parent_task_id=当前任务）。

    只在任务台账开启且当前线程绑定了任务时生效；fail-soft，不影响委派/看板/历史记录。
    子任务在委派结束时写入（已终态），失败子任务会在父任务收口时计入 failed_children，
    使父任务至多为 partial（除非父任务本来就无交付 -> failed）。
    """
    try:
        if not tasks.enabled():
            return False
        parent = tasks.current_task_id()
        if not parent:
            return False
        svc = tasks.get_service()
        ptask = svc.get_task(parent)
        if not ptask:
            return False
        ok = bool(getattr(outcome, "ok", False))
        delegation_id = str(getattr(outcome, "delegation_id", "")
                            or getattr(ctx, "delegation_id", "") or "")
        ext = str(getattr(ctx, "task_id", "") or delegation_id or uuid.uuid4().hex[:12])
        goal = str(getattr(ctx, "goal", "") or "")[:500]
        name = str(subagent or "subagent")
        created = svc.create(
            session_id=str(ptask.get("session_id") or ""),
            prompt=goal or name, turn_id=str(ptask.get("turn_id") or ""),
            kind="subagent", parent_task_id=parent, title=name[:120],
            trace_id=str(getattr(outcome, "trace_id", "") or ""),
            cmd_id="subtask-create:%s" % ext,
        )
        if not created.get("ok"):
            return False
        child = str(created.get("task_id") or "")
        started = svc.start(child, cmd_id="subtask-start:%s" % ext)
        if not started.get("ok"):
            svc.fail(child, code="subtask_start_failed",
                     message=str(started.get("error") or "")[:300],
                     cmd_id="subtask-startfail:%s" % ext, actor="system")
            return False
        if ok:
            summary = str(getattr(outcome, "summary", "") or getattr(outcome, "text", "")
                          or getattr(outcome, "answer", "") or "")
            svc.complete(child, delivered=True, summary=summary[:500],
                         cmd_id="subtask-done:%s" % ext, actor="subagent")
        else:
            svc.fail(
                child,
                code=str(getattr(outcome, "error_code", "") or "subagent_failed")[:64],
                message=str(getattr(outcome, "error", "") or "")[:300],
                cmd_id="subtask-fail:%s" % ext, actor="subagent",
            )
        return True
    except Exception:  # noqa: BLE001
        return False


def begin_workbench_task(session_id: str, turn_id: str, prompt: str,
                         kind: str = "user") -> Dict[str, Any]:
    """工作台回合入口：create -> 根 Trace -> 绑定任务上下文 -> start（全程 fail-soft）。"""
    kind_value = str(kind or "").strip() or tasks.current_kind() or "user"
    empty = {"ok": False, "task_id": "", "trace_id": "", "token": None,
             "service": None, "kind": kind_value}
    if not tasks.enabled():
        return empty
    sid = str(session_id or "").strip()
    if not sid:
        return empty
    try:
        svc = tasks.get_service()
        created = svc.create(
            session_id=sid, prompt=str(prompt or ""), turn_id=str(turn_id or ""),
            kind=kind_value,
        )
        if not created.get("ok"):
            return empty
        task_id = str(created.get("task_id") or "")
        trace_id = _start_trace(task_id, sid)
        token = tasks.bind_task(task_id, trace_id)
        started = svc.start(task_id)
        out = {"ok": True, "task_id": task_id, "trace_id": trace_id, "token": token,
               "service": svc, "kind": kind_value}
        if not started.get("ok"):
            out["start_error"] = str(started.get("code") or "start_failed")
        return out
    except Exception:  # noqa: BLE001
        return empty


def end_workbench_task(ctx: Optional[Dict[str, Any]], *, completed: bool,
                       error: str = "", answer: str = "") -> None:
    """工作台回合收口：complete / cancel / fail，然后结束根 Trace 并复位上下文。"""
    if not ctx:
        return
    task_id = str(ctx.get("task_id") or "")
    svc = ctx.get("service")
    token = ctx.get("token")
    trace_id = str(ctx.get("trace_id") or "")
    status = ""
    try:
        if task_id and svc is not None:
            cur = svc.get_task(task_id) or {}
            cur_status = str(cur.get("status") or "")
            start_error = str(ctx.get("start_error") or "")
            text = str(answer or "")
            if start_error:
                if start_error == "session_busy" and cur_status == "queued":
                    svc.cancel(task_id, reason="session_busy", actor="system")
                status = cur_status
            elif cur_status == "cancelling":
                # 取消请求已落账：执行器退到这里即确认取消完成（保留已产生部分结果）
                res = svc.finish_cancel(task_id, summary=text[:500], actor="runner")
                status = str(res.get("status") or "cancelled")
            elif cur_status != "running":
                # 已被外部取消/终态：不再改终态
                status = cur_status
            elif completed and not error:
                res = svc.complete(task_id, delivered=bool(text.strip()), summary=text[:500])
                status = str(res.get("status") or res.get("current_status") or "")
            elif error == "client_disconnected" or (not completed and not error):
                res = svc.cancel(task_id, reason="client_disconnected", actor="user")
                if res.get("ok") and res.get("status") == "cancelling":
                    res2 = svc.finish_cancel(task_id, summary=text[:500], actor="runner")
                    status = str(res2.get("status") or "cancelled")
                else:
                    status = str(res.get("status") or res.get("current_status") or "cancelled")
            else:
                res = svc.fail(task_id, code=str(error or "failed")[:64],
                               message=str(error or "failed")[:model.MAX_ERROR_MESSAGE],
                               actor="runner")
                status = str(res.get("status") or res.get("current_status") or "failed")
    except Exception:  # noqa: BLE001
        pass
    finally:
        if trace_id:
            try:
                from agent.observability.trace_v2 import TraceFacade
                tstatus = "success" if status == "succeeded" else "error"
                TraceFacade.instance().finish(
                    trace_id=trace_id, status=tstatus,
                    error_code="" if status == "succeeded" else (str(status or "error")),
                )
            except Exception:  # noqa: BLE001
                pass
        if task_id:
            try:
                tasks.unregister_abort(task_id)
            except Exception:  # noqa: BLE001
                pass
        if task_id and status in ("succeeded", "partial", "failed", "cancelled"):
            try:
                if svc is not None:
                    svc.delete_checkpoint(task_id)
            except Exception:  # noqa: BLE001
                pass
        try:
            tasks.reset_task(token)
        except Exception:  # noqa: BLE001
            pass
