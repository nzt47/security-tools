# -*- coding: utf-8 -*-
"""压缩 / 换会话多信号的纯函数提取（Owner QuickNote #145，2026-12-26）

【依据】Owner 提供的《压缩 vs 换新会话：决策逻辑》：触发信号不能只看 token；
工具失败/污染度与任务边界命中时应优先换会话，连续调试同一报错/刚拿到检索结果时应推迟压缩。
本模块只做**纯函数**提取，不读环境/不写盘/不调模型；判定与执行在 window_policy / memory_manager / rollover。

【口径】
- 只认工作台回合 steps 中 `tool-real-<tool>` 的工具步骤（与 _persist_turn_side_effects 的 tool_steps 同源）；
- 失败 = 结构化结果 ok=false / blocked / error_code / error，或 detail 文本里出现 ok=false；
- 检索命中 = steps 中有 id=retrieval 且 detail 含「命中并注入」（未命中不计）；
- 不解析/不保存任何密钥或原始结果正文，只返回计数、工具名与错误码。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

TOOL_PREFIX = "tool-real-"
_MARKER = "结果: "
_ERR_CODE_RE = re.compile(r'"error_code"\s*:\s*"([^"]+)"')


def _detail_result(detail: Any) -> Dict[str, Any] | None:
    text = str(detail or "")
    idx = text.find(_MARKER)
    raw = (text[idx + len(_MARKER):] if idx >= 0 else text).strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
    except Exception:  # noqa: BLE001 截断/非 JSON 的 detail 只走文本启发式
        return None
    return obj if isinstance(obj, dict) else None


def _is_failed(detail: Any) -> tuple[bool, str]:
    """返回 (是否失败, 错误码)；错误码只取稳定短串，不带原始错误正文。"""
    obj = _detail_result(detail)
    if isinstance(obj, dict):
        failed = (obj.get("ok") is False or bool(obj.get("blocked"))
                  or bool(obj.get("error_code")) or bool(obj.get("error")))
        code = str(obj.get("error_code") or obj.get("code") or "")
        if not code and failed:
            code = "error"
        return bool(failed), code[:80]
    text = str(detail or "")
    failed = ('"ok": false' in text or '"ok":false' in text
              or '"blocked": true' in text or '"blocked":true' in text)
    if not failed:
        return False, ""
    m = _ERR_CODE_RE.search(text)
    return True, (m.group(1)[:80] if m else "error")


def summarize_turn(steps: Any) -> Dict[str, Any]:
    """把一轮结束后的 steps 归纳成多信号（确定性、只读、无副作用）。

    返回：
      {
        "tool_calls": int,
        "outcomes": [{"tool": str, "failed": bool, "error_code": str}, ...],  # 按出现顺序
        "failures": [{"tool": str, "error_code": str}, ...],
        "retrieval": bool,
      }
    """
    items = [s for s in (steps or []) if isinstance(s, dict)]
    outcomes: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []
    retrieval = False
    for step in items:
        sid = str(step.get("id") or "")
        detail = step.get("detail")
        if sid == "retrieval" and "命中并注入" in str(detail or ""):
            retrieval = True
            continue
        if not sid.startswith(TOOL_PREFIX):
            continue
        tool = sid[len(TOOL_PREFIX):][:80] or "tool"
        failed, code = _is_failed(detail)
        outcomes.append({"tool": tool, "failed": bool(failed), "error_code": code})
        if failed:
            failures.append({"tool": tool, "error_code": code or "error"})
    return {"tool_calls": len(outcomes), "outcomes": outcomes,
            "failures": failures, "retrieval": bool(retrieval)}


__all__ = ["TOOL_PREFIX", "summarize_turn"]
