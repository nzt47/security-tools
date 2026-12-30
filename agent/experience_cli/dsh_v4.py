# -*- coding: utf-8 -*-
"""DSH v4 会话（session.v4.jsonl.zstd）-> v3 同形工具记录。

v4 实测（2026-12-30，本机 295 个会话 / 615MB 压缩）：
  - 外层 tool/call 全是 run_code；真正的内部工具记录在 tool/ptc-dispatch 事件：
    {name, arguments(dict), isError, content, subCallId}；
  - 内部工具名有 pwsh / write / edit / apply_patch / read / grep 等；
  - apply_patch 的参数是 {"input": "*** Begin Patch\\n*** Update File: ..."}，
    一个 patch 可包含多个文件段落（Update/Add/Delete File）。

规范化只产出 tool/call + tool/result 两类伪记录（seq/time/turn 保留），其余事件原样保留给
extract() 的既有规则（任务/last-write-wins/错误/verified/脱敏/去重全部复用）。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

_HEADER_RE = re.compile(r"^\*\*\* (Update|Add|Delete) File: (.+?)\s*$")
_MOVE_RE = re.compile(r"^\*\*\* Move to: (.+?)\s*$")
_TOOL_NAME = {"Write": "write", "Edit": "edit", "MultiEdit": "edit"}


def parse_apply_patch(text: str) -> List[Dict[str, Any]]:
    """把 apply_patch 文本拆成 [{op, path, lines}]；认不出的行只留在段落文本里。"""
    sections: List[Dict[str, Any]] = []
    cur: Dict[str, Any] | None = None
    for line in (text or "").splitlines():
        m = _HEADER_RE.match(line)
        if m:
            cur = {"op": m.group(1).lower(), "path": m.group(2).strip(), "lines": []}
            sections.append(cur)
            continue
        mv = _MOVE_RE.match(line)
        if mv and cur is not None:
            cur["path"] = mv.group(1).strip()
            continue
        if cur is not None and not line.startswith(("*** Begin Patch", "*** End Patch")):
            cur["lines"].append(line)
    return sections


def normalize(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """v4 原始记录 -> extract() 可消费的 DSH 形状记录（丢弃外层 run_code）。"""
    out: List[Dict[str, Any]] = []
    cur_turn = 0
    for o in records:
        if not isinstance(o, dict):
            continue
        t, d = o.get("type"), o.get("data")
        if t in ("session", "user/message"):
            out.append(o)
            continue
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("turn"), int):
            cur_turn = d["turn"]
        if t != "tool/ptc-dispatch":
            continue
        nm = str(d.get("name") or "")
        args = d.get("arguments") if isinstance(d.get("arguments"), dict) else {}
        sub = str(d.get("subCallId") or d.get("parentCallId") or "")
        seq = o.get("seq", 0)
        base = {"time": o["time"]} if o.get("time") is not None else {}
        if nm == "apply_patch":
            sections = parse_apply_patch(str(args.get("input") or ""))
            for i, sec in enumerate(sections):
                out.append({"type": "tool/call", "seq": seq, **base, "data": {
                    "turn": cur_turn, "callId": "%s:ptc:%d" % (sub, i), "name": "apply_patch",
                    "arguments": json.dumps({"file_path": sec["path"], "op": sec["op"],
                                             "diff": "\n".join(sec["lines"])}, ensure_ascii=False),
                }})
            if not sections:
                out.append({"type": "tool/call", "seq": seq, **base, "data": {
                    "turn": cur_turn, "callId": sub, "name": "apply_patch",
                    "arguments": json.dumps(args, ensure_ascii=False)}})
        else:
            name = _TOOL_NAME.get(nm, nm.lower())
            out.append({"type": "tool/call", "seq": seq, **base, "data": {
                "turn": cur_turn, "callId": sub, "name": name,
                "arguments": json.dumps(args, ensure_ascii=False)}})
        out.append({"type": "tool/result", "seq": seq, **base, "data": {
            "turn": cur_turn, "message": {
                "source": {"kind": "tool", "callId": sub},
                "content": [{"type": "text", "isError": bool(d.get("isError"))}],
            }}})
    return out
