# -*- coding: utf-8 -*-
"""Trae（TRAE SOLO CN）会话导出 Markdown 解析（多程序对话导出工具生成的 .md）。

实测（2026-12-30，桌面「trae会话」1265 个文件 / 1.23GB）：
  - 首部：`# <标题>` + `- **来源程序**: TRAE SOLO CN` / `创建时间` / `更新时间` 等；
  - 消息边界：`## 👤 用户 · YYYY-MM-DD HH:MM:SS` 与 `## 🤖 AI助手 · ...`（可带 ` · 模型名` 后缀）；
  - 助手正文里的工具调用：`> 🔧 **调用工具**: `ToolName`` + 块引用 json 参数；
  - 工具结果：`<details><summary>📎 工具返回结果</summary>` 内 `~~~` json `~~~`；
  - 另有 `<details><summary>💭 思考过程</summary>`（内部推理，不进消息流也不进经验）。

本模块纯解析、零写入、零第三方依赖；只依赖标准库。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

_SEP_RE = re.compile(
    r"^##\s+(👤 用户|🤖 AI助手)\s*·\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\s*·\s*.*?)?\s*$",
    re.M,
)
_META_RE = re.compile(r"^- \*\*(来源程序|创建时间|更新时间|消息数量|对话轮次)\*\*:\s*(.*?)\s*$", re.M)
_TITLE_RE = re.compile(r"^#\s+(.+?)\s*$", re.M)
_CALL_HEAD_RE = re.compile(r"^>\s*🔧\s*\*\*调用工具\*\*:\s*`([^`]+)`[ \t]*$", re.M)
_FENCE_OPEN_RE = re.compile(r"^>\s*```json[ \t]*$", re.M)
_FENCE_CLOSE_RE = re.compile(r"^>\s*```[ \t]*$", re.M)
_RESULT_DETAILS_RE = re.compile(r"<details>\s*<summary>📎 工具返回结果</summary>(.*?)</details>", re.S)
_TILDE_JSON_RE = re.compile(r"~~~\s*(\{.*?\})\s*~~~", re.S)
_DETAILS_RE = re.compile(r"<details>.*?</details>", re.S)
_WRAPPER_RE = re.compile(
    r"<(ide_opened_file|system-reminder|command-name|command-message|command-args|"
    r"local-command-stdout|command-caveat)[^>]*>.*?</\1>",
    re.S,
)


def is_trae_export(text: str) -> bool:
    """首部带 `**来源程序**` 且是 Markdown 会话导出（用于排除普通 .md）。"""
    return "**来源程序**" in (text or "")[:4000] and "**创建时间**" in (text or "")[:4000]


def parse_header(text: str) -> Dict[str, str]:
    preface = (text or "").split("\n## ", 1)[0]
    meta = dict(_META_RE.findall(preface))
    tm = _TITLE_RE.search(preface)
    title = (tm.group(1).strip() if tm else "")[:120]
    created = (meta.get("创建时间") or "").strip()
    return {
        "title": title,
        "created_at": created.replace(" ", "T", 1) if created else "",
        "updated_at": (meta.get("更新时间") or "").strip(),
        "source": (meta.get("来源程序") or "").strip(),
    }


def _clean_raw(raw: str) -> str:
    lines = raw.splitlines()
    while lines and lines[-1].strip() in ("", "---"):
        lines.pop()
    if lines and lines[-1].strip().startswith("*导出时间:"):
        lines.pop()
        while lines and lines[-1].strip() in ("", "---"):
            lines.pop()
    while lines and lines[0].strip() in ("", "---"):
        lines.pop(0)
    return "\n".join(lines).strip()


def parse_messages(text: str) -> List[Dict[str, str]]:
    """按消息分隔标题切出 [{role, timestamp, content(raw)}]。"""
    matches = list(_SEP_RE.finditer(text or ""))
    out: List[Dict[str, str]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        role = "user" if "用户" in m.group(1) else "assistant"
        out.append({"role": role, "timestamp": m.group(2), "content": _clean_raw(text[m.end():end])})
    return out


def _parse_args(text: str, start: int, limit: int) -> Dict[str, Any]:
    m = _FENCE_OPEN_RE.search(text, start, limit)
    if not m:
        return {}
    e = _FENCE_CLOSE_RE.search(text, m.end(), limit)
    if not e:
        return {}
    body = "\n".join(re.sub(r"^>\s?", "", ln) for ln in text[m.end():e.start()].splitlines()).strip()
    try:
        obj = json.loads(body)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        a, b = body.find("{"), body.rfind("}")
        if a >= 0 and b > a:
            try:
                obj = json.loads(body[a:b + 1])
                return obj if isinstance(obj, dict) else {}
            except Exception:
                pass
    return {}


def parse_tools(raw_text: str) -> List[Dict[str, Any]]:
    """解析助手消息中的工具调用（按出现顺序），每个调用配对紧随其后、下一个调用之前的结果。"""
    text = raw_text or ""
    calls: List[Dict[str, Any]] = []
    for m in _CALL_HEAD_RE.finditer(text):
        calls.append({"name": m.group(1), "args": {}, "result": None, "pos": m.start(), "_after": m.end()})
    results: List[Tuple[int, Dict[str, Any]]] = []
    for m in _RESULT_DETAILS_RE.finditer(text):
        fm = _TILDE_JSON_RE.search(m.group(1))
        if not fm:
            continue
        try:
            obj = json.loads(fm.group(1))
        except Exception:
            continue
        if isinstance(obj, dict):
            results.append((m.start(), obj))
    for i, c in enumerate(calls):
        limit = calls[i + 1]["pos"] if i + 1 < len(calls) else len(text)
        c["args"] = _parse_args(text, c["_after"], limit)
        for pos, obj in results:
            if c["pos"] < pos < limit:
                c["result"] = obj
                break
        c.pop("_after", None)
    return calls


def _strip_tool_blocks(text: str) -> str:
    lines = text.splitlines()
    out: List[str] = []
    in_call = False
    for ln in lines:
        if _CALL_HEAD_RE.match(ln):
            in_call = True
            continue
        if in_call:
            if ln.startswith(">") or not ln.strip():
                continue
            in_call = False
        out.append(ln)
    return "\n".join(out)


def _strip_details(text: str) -> str:
    prev = None
    while prev != text:
        prev = text
        text = _DETAILS_RE.sub("", text)
    return text


def visible_text(role: str, raw: str) -> str:
    """会话导入用的“人看过的对话”：保留正文；助手去掉工具调用/结果/思考详情。"""
    text = raw or ""
    if role == "assistant":
        text = _strip_details(text)
        text = _strip_tool_blocks(text)
    text = _WRAPPER_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def assistant_reply(raw: str) -> str:
    """助手对用户可见的回答：最后一个 finish.summary；没有 finish 才退回可见正文。

    【为什么】TRAE SOLO 的导出里助手消息正文大量是内部推理，真正的最终回答在
    `finish` 工具参数 summary 中（实测样本 92KB 消息里可见正文多为思考，summary 才是答案）。
    """
    for tool in reversed(parse_tools(raw)):
        if str(tool.get("name") or "").lower() == "finish":
            summary = (tool.get("args") or {}).get("summary")
            if isinstance(summary, str) and summary.strip():
                return summary.strip()
    # 旧格式 finish 的 summary 可能是空串：最终回答是最后一个工具块之后的尾部正文
    text = raw or ""
    ends: List[int] = []
    for m in _DETAILS_RE.finditer(text):
        ends.append(m.end())
    for m in _CALL_HEAD_RE.finditer(text):
        ends.append(m.end())
    if ends:
        tail = text[max(ends):]
        tail = _strip_details(tail)
        tail = "\n".join(ln for ln in tail.splitlines() if not ln.startswith(">"))
        tail = _WRAPPER_RE.sub("", tail)
        lines = tail.splitlines()
        while lines and lines[0].strip() in ("", "---"):
            lines.pop(0)
        while lines and lines[-1].strip() in ("", "---"):
            lines.pop()
        tail = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if tail:
            return tail
        return ""
    return visible_text("assistant", raw)


def to_conversation(text: str, filename: str = "") -> Optional[Dict[str, Any]]:
    """转为 session_import 的会话形状 {title, created_at, messages}；无正文返回 None。"""
    head = parse_header(text)
    messages: List[Dict[str, str]] = []
    for msg in parse_messages(text):
        body = visible_text(msg["role"], msg["content"])
        if msg["role"] == "assistant":
            body = assistant_reply(msg["content"])
        if body:
            messages.append({"role": msg["role"], "content": body, "timestamp": msg["timestamp"]})
    if not messages:
        return None
    title = head["title"] or os.path.splitext(os.path.basename(filename or ""))[0] or "Trae 会话"
    return {"title": title, "created_at": head["created_at"], "messages": messages}


def iter_exports(root: str) -> Iterator[str]:
    """递归找 Trae 导出 .md（按文件头 gating，普通 md 跳过）。"""
    if os.path.isfile(root):
        paths = [root]
    else:
        paths = []
        for dp, _dn, fn in os.walk(root):
            for name in fn:
                if name.lower().endswith(".md"):
                    paths.append(os.path.join(dp, name))
    for path in sorted(paths):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                head = fh.read(4000)
        except OSError:
            continue
        if is_trae_export(head):
            yield path


def timestamp_ms(stamp: str) -> Optional[int]:
    """`YYYY-MM-DD HH:MM:SS`（本地时间）-> epoch 毫秒；解析失败返回 None。"""
    import datetime as _dt
    try:
        dt = _dt.datetime.strptime(str(stamp or "").strip()[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return int(dt.timestamp() * 1000)


__all__ = ["is_trae_export", "parse_header", "parse_messages", "parse_tools",
           "visible_text", "assistant_reply", "to_conversation", "iter_exports", "timestamp_ms"]
