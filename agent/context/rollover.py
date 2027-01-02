# -*- coding: utf-8 -*-
"""L3 Rollover 编排：把窗口策略的 l3_rollover 判定接成可执行的换会话链路。

链路：window_policy.decide ⇒ l3_rollover
      → 结构化交接（session_handoff.build_handoff / validate / save / render）
      → 新会话（SessionManager.create_session，沿用 line/agent/project 等元数据）
      → 首条消息注入（user 角色，渲染后的交接文档）
      → 旧会话标记 rollover_to / rollover_at（不删消息、不改历史）

【为什么】2026-12-14 Phase 2/3 只交付了 session_handoff 的 schema/CLI + window_policy
的 L3 判定；「判定 → 换会话」没人接。本模块把两者接起来（2026-12-19 授权代裁重开）。
【边界】
  · 不调 LLM：只做确定性提取，提取不到的字段照旧写进 unknowns，绝不编造；
  · 失败抛 RolloverError；调用方捕获后绝不让主对话链路断掉；
  · 重换会话（2026-12-29）：旧续接会话只有交接种子时允许再次生成新交接；\n    原续接会话已有内容 ⇒ 抛 RolloverError（旧会话锁定，应由输入口提示去续会话）；
  · 审计 action=context.rollover，只写结构化字段（无消息正文）。
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone as _tz
from typing import Any, Dict, Optional

from . import session_handoff as H

ROLLOVER_ENV = "CP_CONTEXT_ROLLOVER"

_TRUE = ("1", "true", "yes", "on", "enable", "enabled")

_SEED_PREFIX = (
    "【交接文档 · 续接】\n\n"
    "以下是上一段会话的自动交接文档（L3 换会话），请据此继续；"
    "需要时可先用工具核实现状再动手。\n\n"
)
_COPY_OPTIONAL_META_KEYS = ("llm_instance_id", "reasoning_effort", "workspace_root")


class RolloverError(Exception):
    """无法执行换会话（会话不存在 / 无消息 / 交接校验失败 …）。"""


def rollover_mode() -> str:
    """是否允许自动换会话：off（默认，仍只出判定）/ on。拼错一律 off。"""
    raw = str(os.environ.get(ROLLOVER_ENV, "") or "").strip().lower()
    return "on" if raw in _TRUE else "off"


def _now_iso() -> str:
    return datetime.now(_tz.utc).isoformat()


def _get_mgr(session_mgr=None):
    if session_mgr is not None:
        return session_mgr
    from app_server import _session_mgr
    return _session_mgr


def _default_summary(session_id: str) -> str:
    """最近一份压缩摘要（有就带上；没有就是空串，不编造）。"""
    try:
        from app_server import _Yunshu
        mem = getattr(_Yunshu, "_memory", None)
        if mem is not None:
            got = mem.load_summary(session_id)
            if got and got[0]:
                return str(got[0])
    except Exception:  # noqa: BLE001 读不到摘要不影响交接
        pass
    return ""


def _default_goal_state(session_id: str):
    try:
        from agent.context import goal as _goal
        return _goal.get_state(session_id)
    except Exception:  # noqa: BLE001 读不到目标就按未知
        return None


def continuation_has_input(session_id: str, *, session_mgr=None) -> bool:
    """续接会话是否已产生“种子交接”之外的内容（2026-12-29）。

    云枢消息没有 source 字段（与 DSH 的 source.kind 不同），无法区分真人/自动提示；
    这里把**除交接种子外的任何消息**都视为“新会话已有输入内容”。
    读取失败按“没有内容”处理（不因读盘异常误锁旧会话）。
    """
    sid = str(session_id or "").strip()
    if not sid:
        return False
    try:
        mgr = _get_mgr(session_mgr)
        msgs = mgr.get_messages(sid, limit=0) or []
    except Exception:  # noqa: BLE001 读不到按无内容
        return False
    for m in msgs:
        if not isinstance(m, dict):
            return True
        role = str(m.get("role") or "")
        content = str(m.get("content") or "")
        if role == "user" and content.startswith(_SEED_PREFIX):
            continue
        return True
    return False


def rollover_info(session_id: str, *, session_mgr=None) -> Dict[str, Any]:
    """旧会话的 rollover 状态（给会话列表 / 输入锁用；只读、fail-soft）。

    返回 rollover_to / rollover_target_title / rollover_blocked / rollover_block_message。
    rollover_blocked=True ⇒ 续接会话已有内容，旧会话不允许再输入新内容。
    """
    empty = {"rollover_to": "", "rollover_target_title": "",
             "rollover_blocked": False, "rollover_block_message": ""}
    sid = str(session_id or "").strip()
    if not sid:
        return empty
    try:
        mgr = _get_mgr(session_mgr)
        meta = mgr.get_session_metadata(sid) or {}
        to = str(meta.get("rollover_to") or "").strip()
        if not to:
            return empty
        target = mgr.get_session(to)
        if not target:
            return {**empty, "rollover_to": to}
        title = str(target.get("title") or to)
        blocked = continuation_has_input(to, session_mgr=mgr)
        msg = ""
        if blocked:
            msg = ("本会话已换到续会话「%s」，且续会话已有新内容；"
                   "当前会话已锁定，请到续会话继续。" % title)
        return {"rollover_to": to, "rollover_target_title": title,
                "rollover_blocked": blocked, "rollover_block_message": msg}
    except Exception:  # noqa: BLE001 状态读不到不锁会话
        return empty


def input_block_message(session_id: str, *, session_mgr=None) -> str:
    """旧会话已锁定时的中文提示；空串 = 可以接收新输入。"""
    try:
        return str(rollover_info(session_id, session_mgr=session_mgr).get("rollover_block_message") or "")
    except Exception:  # noqa: BLE001
        return ""


def rollover_session(
    session_id: str,
    *,
    session_mgr=None,
    root=None,
    reason: str = "manual",
    summary: Optional[str] = None,
    goal_state: Any = None,
    todos: Any = None,
    usage_tokens: Optional[int] = None,
    trigger_reasons: Any = None,
    force: bool = False,
) -> Dict[str, Any]:
    """执行一次换会话：交接 → 新会话 → 注入首条消息 → 旧会话标记。

    返回 {ok, from_session_id, to_session_id, session, handoff_version,
          handoff_path, seeded_chars, deduped}. 失败抛 RolloverError。
    """
    sid = str(session_id or "").strip()
    if not sid:
        raise RolloverError("session_id 为空")
    mgr = _get_mgr(session_mgr)
    old = mgr.get_session(sid)
    if not old:
        raise RolloverError("会话不存在: %s" % sid)

    meta = mgr.get_session_metadata(sid) or {}
    prev_to = str(meta.get("rollover_to") or "").strip()
    if prev_to:
        prev_sess = mgr.get_session(prev_to)
        if prev_sess and continuation_has_input(prev_to, session_mgr=mgr):
            # 【2026-12-29】续接会话已有内容 ⇒ 旧会话锁定，不生成新交接（调用方/输入口同时拦截）
            raise RolloverError(
                "续接会话已有内容，请在续会话继续：%s"
                % (prev_sess.get("title") or prev_to))
        # 原续接会话不存在 / 仍只有交接种子 ⇒ 允许再次生成新交接（2026-12-29）

    messages = mgr.get_messages(sid, limit=0) or []
    if not messages:
        raise RolloverError("会话没有消息，无法交接: %s" % sid)
    if summary is None:
        summary = _default_summary(sid)
    if goal_state is None:
        goal_state = _default_goal_state(sid)
    # 【2026-12-27 #149】自动工作模式：把该会话的 todo 清单带进交接文档
    if todos is None:
        try:
            from agent.context import work_mode as _wm_todos
            if _wm_todos.is_auto(sid):
                from agent.tools import plan_tools as _pt_todos
                todos = _pt_todos.load_todos(session_key=sid)
        except Exception:  # noqa: BLE001 读待办失败不影响交接
            pass

    old_title = str(old.get("title") or "上一会话")
    doc = H.build_handoff(sid, messages, summary=str(summary or ""),
                          goal_state=goal_state, todos=todos, title=old_title)
    errs = H.validate_handoff(doc)
    if errs:
        raise RolloverError("交接校验失败: %s" % "; ".join(errs))
    saved = H.save_handoff(doc, root=root)
    if not saved.get("ok"):
        raise RolloverError("交接写入失败: %s" % (saved.get("errors") or ""))
    text = H.render_handoff_text(doc)

    base_title = re.sub(r"^(续\s*·\s*)+", "", old_title).strip() or old_title
    new_title = ("续 · " + base_title)[:100]
    new_sess = mgr.create_session(
        title=new_title,
        timezone=meta.get("timezone"),
        device_type=meta.get("device_type"),
        locale=meta.get("locale"),
        project_id=meta.get("project_id"),
        agent=meta.get("agent"),
        line=meta.get("line"),
    )
    new_id = str((new_sess or {}).get("id") or "")
    if not new_id:
        raise RolloverError("新会话创建失败（无 id）")

    extras = {k: meta.get(k) for k in _COPY_OPTIONAL_META_KEYS if meta.get(k)}
    try:
        if extras:
            mgr.update_session_metadata(new_id, **extras)
        mgr.update_session_metadata(new_id, parent_session_id=sid, rollover_from=sid)
    except Exception:  # noqa: BLE001 元数据复制失败不阻断交接
        pass

    mgr.add_message(new_id, "user", _SEED_PREFIX + text)
    # 【2026-12-27 #149】自动工作模式：换会话后继承自动模式与待办清单，自动流程不中断
    try:
        from agent.context import work_mode as _wm_copy
        if _wm_copy.is_auto(sid):
            _wm_copy.set_mode(new_id, "auto", reason="rollover")
            if isinstance(todos, list) and todos:
                from agent.tools import plan_tools as _pt_copy
                _pt_copy.write_todos(todos, session_key=new_id)
    except Exception:  # noqa: BLE001 继承失败不影响新会话可用
        pass
    try:
        mgr.update_session_metadata(
            sid, rollover_to=new_id, rollover_at=_now_iso(),
            rollover_handoff_version=saved.get("version"),
            rollover_handoff_path=str(saved.get("path") or ""),
            rollover_seeded_chars=len(text),
        )
    except Exception:  # noqa: BLE001 标记失败不影响新会话可用
        pass

    try:
        from agent.audit.facade import audit as _audit
        _audit.record(
            "context.rollover", actor="agent.context.rollover", subject=sid,
            payload={
                "from_session_id": sid, "to_session_id": new_id,
                "reason": str(reason or ""),
                "trigger_reasons": [str(x) for x in (trigger_reasons or [])],
                "usage_tokens": usage_tokens,
                "handoff_version": saved.get("version"),
                "messages": len(messages),
                "seeded_chars": len(text),
                "unknowns": len(doc.get("unknowns") or []),
            },
            status="ok",
        )
    except Exception:  # noqa: BLE001 审计失败不影响换会话
        pass

    return {
        "ok": True, "deduped": False,
        "from_session_id": sid, "to_session_id": new_id,
        "session": mgr.get_session(new_id) or new_sess,
        "handoff_version": saved.get("version"),
        "handoff_path": str(saved.get("path") or ""),
        "seeded_chars": len(text),
    }


def maybe_auto_rollover(session_id: str, trigger_detail: Any, *, session_mgr=None, root=None):
    """工作台一轮收尾后调用：仅当 switch=on（或会话处于自动工作模式）且 window_policy 判 l3_rollover 才执行。

    返回 rollover_session 的结果；不满足条件返回 None（绝不在非 L3 时建会话）。
    trigger_detail 取 MemoryManager.last_compression_trigger()（_should_compress_now 写入）。
    """
    _auto_mode = False
    try:
        from agent.context import work_mode as _wm_r
        _auto_mode = _wm_r.is_auto(session_id)
    except Exception:  # noqa: BLE001 读工作模式失败按非自动
        _auto_mode = False
    if rollover_mode() != "on" and not _auto_mode:
        return None
    d = trigger_detail if isinstance(trigger_detail, dict) else {}
    if str(d.get("source") or "") != "window_policy":
        return None
    if str(d.get("action") or "") != "l3_rollover":
        return None
    if str(d.get("mode") or "") != "on":
        return None
    d_sid = str(d.get("session_id") or "")
    if d_sid and d_sid != str(session_id):
        return None
    return rollover_session(
        session_id, session_mgr=session_mgr, root=root,
        reason="l3_rollover", usage_tokens=d.get("usage_tokens"),
        trigger_reasons=d.get("reasons") or [],
    )


__all__ = ["ROLLOVER_ENV", "RolloverError", "rollover_mode", "rollover_session",
           "maybe_auto_rollover", "continuation_has_input", "rollover_info",
           "input_block_message"]
