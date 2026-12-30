# -*- coding: utf-8 -*-
"""Claude Code 本地转录（~/.claude/projects/**/*.jsonl）-> DSH 形状记录。

实测（2026-12-30，本机 70 个转录 / 21,473 行）：
  - 真实用户提问：type=user，message.content 为 string 或 [{type:text}]（多数是后者）；
    tool_result 也是 type=user，但 content 是 [{type:tool_result}]，不是任务。
  - 工具调用：type=assistant，message.content 里的 tool_use 块（Write/Edit/Bash/...）；
  - 工具结果：type=user，message.content 里的 tool_result 块，带 is_error 布尔；
  - 每条带 timestamp（ISO）、sessionId、cwd；isSidechain/isMeta 的是子代理/元消息，跳过。

转换后交给 extract() 的同一套规则（同 turn 同文件只留最后一次写/改、工具错误记
pitfalls、Bash 测试命令定 verified、脱敏/去重/样本形状不变），不新造第二套抽取逻辑。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List

from ._common import to_epoch_ms

_PROMPT_NOISE_RE = re.compile(
    r"<(ide_opened_file|system-reminder|command-name|command-message|command-args|"
    r"local-command-stdout|command-caveat|task-notification)[^>]*>.*?</\1>",
    re.S,
)
#: 用户中断工具执行 / 后台任务回执不是新任务（否则会多出 "[Request interrupted ...]" 样本）
_INTERRUPT_RE = re.compile(r"^\[Request interrupted by user[^\]]*\]\s*$")
_TOOL_NAME = {"Write": "write", "Edit": "edit", "Bash": "pwsh"}


def iter_transcripts(root: str) -> List[str]:
    """递归查找 Claude Code 的 *.jsonl 转录。"""
    out: List[str] = []
    for dp, _dn, fn in os.walk(root):
        for name in fn:
            if name.lower().endswith(".jsonl"):
                out.append(os.path.join(dp, name))
    return sorted(out)


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text") or "") for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def _has_text(content: Any) -> bool:
    return isinstance(content, str) or (
        isinstance(content, list)
        and any(isinstance(b, dict) and b.get("type") == "text" for b in content)
    )


def _stamp(o: Dict[str, Any]) -> Dict[str, Any]:
    ms = to_epoch_ms(o.get("timestamp"))
    return {"time": ms} if ms is not None else {}


def claude_records(path: str) -> List[Dict[str, Any]]:
    """读一个 Claude 转录，产出与 DSH 会话同形的记录。"""
    records: List[Dict[str, Any]] = []
    seq = 0
    turn = 0
    cwd = ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            if not isinstance(o, dict) or o.get("isSidechain") or o.get("isMeta"):
                continue
            if not cwd and o.get("cwd"):
                cwd = str(o["cwd"])
            typ, msg = o.get("type"), (o.get("message") or {})
            content = msg.get("content") if isinstance(msg, dict) else None
            if typ == "user":
                # tool_result 属于当前（上一个）turn，必须先于新 turn 处理
                if isinstance(content, list):
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            seq += 1
                            records.append({
                                "type": "tool/result", "seq": seq, **_stamp(o),
                                "data": {"turn": turn, "message": {
                                    "source": {"kind": "tool", "callId": b.get("tool_use_id") or ""},
                                    "content": [{"type": "text", "isError": bool(b.get("is_error"))}],
                                }},
                            })
                if _has_text(content):
                    txt = _PROMPT_NOISE_RE.sub("", _text_of(content)).strip()
                    if txt and not _INTERRUPT_RE.match(txt):
                        turn += 1
                        seq += 1
                        records.append({
                            "type": "user/message", "seq": seq, **_stamp(o),
                            "data": {"content": txt, "source": {"kind": "user"}},
                        })
            elif typ == "assistant" and isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        name = str(b.get("name") or "")
                        seq += 1
                        records.append({
                            "type": "tool/call", "seq": seq, **_stamp(o),
                            "data": {"turn": turn, "callId": b.get("id") or "",
                                     "name": _TOOL_NAME.get(name, name.lower()),
                                     "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)},
                        })
    if cwd:
        records.insert(0, {"type": "session", "cwd": cwd})
    return records
