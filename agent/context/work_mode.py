# -*- coding: utf-8 -*-
"""工作模式（自动）—— 会话级「自动推进」状态（2026-12-27 Owner QuickNote #149）。

【是什么】会话页输入区「计划」旁的开关。默认 manual（关）；开启后进入自动工作模式：
  · 系统提示注入自动模式指令（梳理待办与计划、自主决策并同步告知、新任务入规划）；
  · 每轮收尾由 driver 判断是否自动续跑：todo 清单有未完成项 ⇒ 续跑；全部完成 ⇒ 停
    （tasks_completed）；没有可见计划且无 active 目标 ⇒ 停（no_plan，fail-closed）；
  · 轮次上限 MAX_AUTO_ROUNDS，防止失控烧 token；
  · 运行期上下文策略照常自动判断压缩（L1/L2）还是换会话（L3）；L3 换会话时把自动
    模式与 todo 清单继承到新会话，前端在切会话后自动发一条续跑提示；
  · 与计划模式互斥（计划模式要求「批准后才执行」，自动模式要求「无需等待确认」——
    两者同时开关会让安全边界自相矛盾）：计划模式开启时拒绝开启自动模式，进入计划
    模式时自动关闭自动模式。

【存储】data/logs/work_mode/<sha256(session)[:32]>.json（原子写）。
  - data/logs/ 已在 .gitignore 与 takeaway DATA_NEVER 中，不新增 data/ 顶层名；
  - 目录用模块级 set_root() 重定向（测试/探针），不新增 env 读取点；
  - 会话删除时调用 delete_work_mode() 清掉状态。

【默认关】从未开启过自动模式的会话读到默认态 mode=manual；状态文件只在该会话被
显式切换时才会写盘。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Optional

#: 状态目录（set_root 覆盖，供单测重定向）
_ROOT_OVERRIDE: Optional[str] = None

#: 并发保护（多会话/多线程读写状态文件必须整体动作）
_LOCK = threading.RLock()

#: 派生键形态（全 hex；sha256 前 32 位）
_KEY_RE = re.compile(r"^(?P<key>[0-9a-f]{32})$")

#: 合法工作模式
MODES = ("manual", "auto")

#: 自动模式单次开启最多自动续跑的轮数（防失控；切换开关/计划模式会重置）
MAX_AUTO_ROUNDS = 32

#: 停止原因（稳定 code，便于诊断与测试）
STOP_REASONS = (
    "", "tasks_completed", "no_plan", "max_rounds", "toggled_off", "plan_mode",
)

#: 自动工作模式系统提示（稳定块：跨轮不变，不进易变尾簇）
AUTO_DIRECTIVE = (
    "[工作模式：自动] 当前会话处于「自动」工作模式。请严格按以下方式工作：\n"
    "- 先用 todo_write 把当前所有待办事项与已规划的任务序列整理成清单（整体替换式写入），"
    "逐项标注 pending / in_progress / completed；\n"
    "- 无需等待用户确认或询问意见，按清单顺序持续推进并执行每一轮任务；"
    "每轮结束前更新 todo_write（至少把当前在做项标为 in_progress、完成项标为 completed）；\n"
    "- 遇需要决策确认的节点，基于当前上下文、最优实践与合理逻辑自主分析并做出最合理的决策，"
    "并在回复中同步告知决策内容与理由，无需暂停等待用户回复；\n"
    "- 如有新任务加入，立即列入 todo_write 清单；\n"
    "- 上下文压缩或换会话由运行期策略自动判断，你不需要询问用户；\n"
    "- 全部任务完成后，把 todo_write 清单各项标为 completed（或清空），并在回复中明确说明"
    "「自动模式任务全部完成」。\n"
    "自动模式下不要停下来向用户提问；只有涉及安全/不可逆破坏或缺少必要凭据时才停下说明阻塞原因。"
)


class WorkModeError(ValueError):
    """状态机拒绝的操作（routes 层据此返回 4xx，而不是 500）"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ════════════════════════════════════════════════════════════
#  路径与基础工具
# ════════════════════════════════════════════════════════════

def _repo_root() -> str:
    # agent/context/work_mode.py → 上溯三级 = 仓库根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def set_root(path: Optional[str]) -> None:
    """重定向状态目录（None 恢复默认；仅供测试/探针）"""
    global _ROOT_OVERRIDE
    _ROOT_OVERRIDE = str(path) if path else None


def get_root() -> str:
    if _ROOT_OVERRIDE:
        return _ROOT_OVERRIDE
    return os.path.join(_repo_root(), "data", "logs", "work_mode")


def session_key(session_id: str) -> str:
    """会话 ID → 文件名（sha256 前 32 位；用户串不进路径表达式，CodeQL 三铁律）"""
    sid = str(session_id or "").strip()
    if not sid:
        raise WorkModeError("invalid_session", "session_id 不能为空")
    digest = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:32]
    match = _KEY_RE.match(digest)
    if not match:  # pragma: no cover 纯 static 兜底
        raise WorkModeError("invalid_key", "会话键派生失败")
    return match.group("key")


def _state_path(key: str) -> str:
    """状态文件 = 根 + 派生键.json（key 已由 session_key 校验）"""
    return os.path.join(get_root(), key + ".json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:  # noqa: BLE001 fsync 失败不影响 replace 原子性
            pass
    os.replace(tmp, path)


def _default_state() -> dict:
    return {
        "mode": "manual",
        "round": 0,
        "max_rounds": MAX_AUTO_ROUNDS,
        "last_turn_id": "",
        "stop_reason": "",
        "updated_at": "",
    }


def _load_raw(key: str) -> dict:
    """读状态；不存在/损坏按默认态（绝不抛异常）"""
    path = _state_path(key)
    if not os.path.isfile(path):
        return _default_state()
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError):
        return _default_state()
    if not isinstance(doc, dict):
        return _default_state()
    state = _default_state()
    state.update({k: doc[k] for k in state if k in doc})
    if state["mode"] not in MODES:
        state["mode"] = "manual"
    try:
        state["round"] = max(0, int(state.get("round") or 0))
    except (TypeError, ValueError):
        state["round"] = 0
    try:
        state["max_rounds"] = max(1, int(state.get("max_rounds") or MAX_AUTO_ROUNDS))
    except (TypeError, ValueError):
        state["max_rounds"] = MAX_AUTO_ROUNDS
    if state["stop_reason"] not in STOP_REASONS:
        state["stop_reason"] = ""
    state["last_turn_id"] = str(state.get("last_turn_id") or "")
    return state


def _save_raw(key: str, state: dict) -> None:
    state["updated_at"] = _now()
    _atomic_write(_state_path(key), json.dumps(state, ensure_ascii=False, indent=2))


# ════════════════════════════════════════════════════════════
#  公开 API
# ════════════════════════════════════════════════════════════

def get_state(session_id: str) -> dict:
    """读状态（从未切换过自动模式的会话返回 manual 默认态）"""
    key = session_key(session_id)
    with _LOCK:
        state = _load_raw(key)
        state["session_id"] = str(session_id)
        state["key"] = key
        return state


def is_auto(session_id: str) -> bool:
    """该会话当前是否处于自动工作模式（默认关）"""
    try:
        return get_state(session_id).get("mode") == "auto"
    except Exception:  # noqa: BLE001 查询失败按默认关
        return False


def set_mode(session_id: str, mode: str, reason: str = "") -> dict:
    """切换工作模式 manual / auto（默认关；幂等）。

    - 切到 auto：重置轮次计数与停止原因；计划模式开启时拒绝（互斥，fail-closed）。
    - 切到 manual：停止自动续跑，记 stop_reason（reason 或 toggled_off）。
    """
    m = str(mode or "").strip().lower()
    if m not in MODES:
        raise WorkModeError("invalid_mode", "mode 必须是 manual/auto 之一")
    sid = str(session_id or "").strip()
    if not sid:
        raise WorkModeError("invalid_session", "session_id 不能为空")
    if m == "auto":
        try:
            from agent.context import plan_mode as _pm
            if _pm.get_state(sid).get("plan_mode"):
                raise WorkModeError(
                    "plan_mode_active",
                    "计划模式已开启（要求批准后才执行）；自动模式与计划模式互斥，请先退出计划模式",
                )
        except WorkModeError:
            raise
        except Exception:  # noqa: BLE001 计划状态读失败不阻断（无计划即放行）
            pass
    key = session_key(sid)
    with _LOCK:
        state = _load_raw(key)
        prev = state["mode"]
        state["mode"] = m
        if m == "auto":
            if prev != "auto":
                state["round"] = 0
                state["last_turn_id"] = ""
            state["stop_reason"] = ""
        else:
            state["round"] = 0
            state["last_turn_id"] = ""
            state["stop_reason"] = str(reason or "toggled_off")[:50]
        _save_raw(key, state)
        state["session_id"] = sid
        state["key"] = key
        return state


def record_turn(session_id: str, turn_id: str = "") -> dict:
    """记一轮自动模式回合（幂等；到上限写 stop_reason=max_rounds）。"""
    key = session_key(session_id)
    with _LOCK:
        state = _load_raw(key)
        if state["mode"] != "auto":
            state["session_id"] = str(session_id)
            state["key"] = key
            return state
        tid = str(turn_id or "").strip()
        if tid and tid == state.get("last_turn_id"):
            state["session_id"] = str(session_id)
            state["key"] = key
            return state
        state["round"] = int(state.get("round") or 0) + 1
        state["last_turn_id"] = tid[:80]
        if state["round"] >= int(state.get("max_rounds") or MAX_AUTO_ROUNDS):
            state["stop_reason"] = "max_rounds"
        _save_raw(key, state)
        state["session_id"] = str(session_id)
        state["key"] = key
        return state


def set_stop_reason(session_id: str, reason: str) -> dict:
    """写入停止原因（空串表示清除）"""
    r = str(reason or "").strip()
    if r not in STOP_REASONS:
        r = ""
    key = session_key(session_id)
    with _LOCK:
        state = _load_raw(key)
        state["stop_reason"] = r
        _save_raw(key, state)
        state["session_id"] = str(session_id)
        state["key"] = key
        return state


def next_prompt(state: dict, remaining: int, total: int) -> str:
    """自动续跑提示（由前端作为普通用户消息发出，复用同一条对话链路）"""
    rnd = int(state.get("round") or 0) + 1
    mx = int(state.get("max_rounds") or MAX_AUTO_ROUNDS)
    return (
        "【自动模式 · 续跑】请继续按 todo 清单推进（第 %d/%d 轮，未完成 %d/%d 项）。\n"
        "无需等待用户确认：按顺序执行剩余任务，每轮用 todo_write 更新清单；"
        "遇需要决策确认的节点，基于当前上下文、最优实践与合理逻辑自主判断，"
        "并在回复中说明决策内容与理由；有新任务立即列入清单。"
        "全部完成后把清单各项标为 completed，并说明「自动模式任务全部完成」。"
        % (rnd, mx, max(0, int(remaining)), max(0, int(total)))
    )


def after_turn(session_id: str, turn_id: str = "", *,
               goal_auto_continue: bool = False,
               todos: Optional[list] = None) -> Optional[dict]:
    """一轮收尾的自动模式 driver（非 auto 返回 None）。

    Args:
        session_id: 会话 id
        turn_id: 本轮幂等 id（同 id 不重复计数）
        goal_auto_continue: 目标 driver 是否已接管续跑（接管则本模式只报状态、不重复续跑）
        todos: 该会话当前 todo 清单（缺省时由本函数只读加载）

    Returns:
        SSE work_mode 事件载荷（含 auto_continue / next_prompt 可选字段）或 None。
    """
    sid = str(session_id or "").strip()
    if not sid:
        return None
    try:
        if not is_auto(sid):
            return None
    except Exception:  # noqa: BLE001 状态读失败不产生事件
        return None

    if todos is None:
        try:
            from agent.tools import plan_tools as _pt
            todos = _pt.load_todos(session_key=sid)
        except Exception:  # noqa: BLE001 清单读失败按空清单（no_plan）
            todos = []
    todo_list = [t for t in (todos or []) if isinstance(t, dict)]
    total = len(todo_list)
    remaining = sum(1 for t in todo_list if str(t.get("status") or "") != "completed")

    state = record_turn(sid, turn_id)
    payload: dict[str, Any] = {
        "session_id": sid,
        "mode": state.get("mode", "auto"),
        "round": int(state.get("round") or 0),
        "max_rounds": int(state.get("max_rounds") or MAX_AUTO_ROUNDS),
        "stop_reason": state.get("stop_reason", ""),
        "todo_total": total,
        "todo_remaining": remaining,
        "auto_continue": False,
    }

    # 目标 driver 已接管续跑 ⇒ 自动模式不重复续跑（避免双发）
    if goal_auto_continue:
        return payload
    if payload["stop_reason"] == "max_rounds":
        return payload

    if total == 0:
        state = set_stop_reason(sid, "no_plan")
        payload["stop_reason"] = "no_plan"
        return payload
    if remaining == 0:
        state = set_stop_reason(sid, "tasks_completed")
        payload["stop_reason"] = "tasks_completed"
        return payload

    # 仍有未完成任务 ⇒ 自动续跑（清掉上一轮遗留的停止原因，如用户追加新任务后）
    if state.get("stop_reason"):
        state = set_stop_reason(sid, "")
        payload["stop_reason"] = ""
    payload["auto_continue"] = True
    payload["next_prompt"] = next_prompt(state, remaining, total)
    return payload


def system_directive(session_id: Optional[str]) -> str:
    """自动模式进 system prompt 的稳定块（仅 auto 注入；否则空串）"""
    if not session_id:
        return ""
    try:
        if not is_auto(str(session_id)):
            return ""
    except Exception:  # noqa: BLE001 状态读失败不得弄坏对话
        return ""
    return AUTO_DIRECTIVE


def delete_work_mode(session_id: str) -> bool:
    """删除某会话的工作模式状态（会话删除时调用；失败返回 False，不抛异常）"""
    try:
        key = session_key(session_id)
        path = _state_path(key)
        with _LOCK:
            try:
                if os.path.isfile(path):
                    os.remove(path)
                return True
            except OSError:
                return False
    except Exception:  # noqa: BLE001
        return False


__all__ = [
    "AUTO_DIRECTIVE", "MAX_AUTO_ROUNDS", "MODES", "STOP_REASONS", "WorkModeError",
    "after_turn", "delete_work_mode", "get_root", "get_state", "is_auto", "next_prompt",
    "record_turn", "session_key", "set_mode", "set_root", "set_stop_reason",
    "system_directive",
]
