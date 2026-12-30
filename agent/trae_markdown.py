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
# 【2026-12-31 CodeQL py/polynomial-redos】元信息/标题不再用「\s*…(.*?)…\s*$」这类可回溯正则，
# 改为逐行 startswith / partition 的线性解析（见 _parse_meta / _parse_title）。
_META_KEYS = ("来源程序", "创建时间", "更新时间", "消息数量", "对话轮次")
_CALL_HEAD_RE = re.compile(r"^>\s*🔧\s*\*\*调用工具\*\*:\s*`([^`]+)`[ \t]*$", re.M)
_FENCE_OPEN_RE = re.compile(r"^>\s*```json[ \t]*$", re.M)
_FENCE_CLOSE_RE = re.compile(r"^>\s*```[ \t]*$", re.M)
_RESULT_MARKER = "<summary>📎 工具返回结果</summary>"


def _find_tilde_json(text: str):
    """等价于原 `_TILDE_JSON_RE.search`（~~~ {json} ~~~ 取 group(1)），线性扫描无回溯。

    两遍线性扫描：① 先收集所有「`}` + 可选空白 + `~~~`」的候选闭标记；② 再按出现顺序找
    「`~~~` + 可选空白 + `{`」的开标记，取其后第一个候选闭标记。避免对每个开标记重扫
    全文（对抗输入如 `~~~{` 重复 N 次时为 O(n²)）。
    """
    n = len(text)
    closers = []
    e = text.find("~~~")
    while e >= 0:
        k = e - 1
        while k >= 0 and text[k].isspace():
            k -= 1
        if k >= 0 and text[k] == "}":
            closers.append((e, k))
        e = text.find("~~~", e + 1)
    if not closers:
        return None
    ci = 0
    s = text.find("~~~")
    while s >= 0:
        p = s + 3
        while p < n and text[p].isspace():
            p += 1
        if p < n and text[p] == "{":
            while ci < len(closers) and (closers[ci][0] <= p or closers[ci][1] <= p):
                ci += 1
            if ci < len(closers):
                return text[p:closers[ci][1] + 1]
        s = text.find("~~~", s + 1)
    return None

# 【2026-12-31 CodeQL py/polynomial-redos】分块剥离/查找原来是
#   `<details>.*?</details>` / `<details>\s*<summary>…</summary>(.*?)</details>` /
#   `<tag...>.*?</\1>` 正则 —— 面对用户上传的 .md（上限 20MiB）在大量重复标记下有
#   多项式回溯风险。改为 str.find 线性扫描（非贪婪、非重叠，语义与原正则一致）。
def _iter_block_spans(text: str, open_tag: str, close_tag: str):
    """按出现顺序产出 `<open_tag>...</close_tag>` 的非重叠区间 [start, end)。"""
    i = 0
    n = len(text)
    olen = len(open_tag)
    while i < n:
        s = text.find(open_tag, i)
        if s < 0:
            return
        e = text.find(close_tag, s + olen)
        if e < 0:
            return
        yield s, e + len(close_tag)
        i = e + len(close_tag)


def _remove_blocks(text: str, open_tag: str, close_tag: str) -> str:
    parts = []
    last = 0
    for s, e in _iter_block_spans(text, open_tag, close_tag):
        parts.append(text[last:s])
        last = e
    if not parts:
        return text
    parts.append(text[last:])
    return "".join(parts)


def _iter_result_blocks(text: str):
    """产出 `<details>` + 可选空白 + 已知结果 summary 的 (block_start, content_start, content_end)。"""
    i = 0
    n = len(text)
    while i < n:
        s = text.find("<details>", i)
        if s < 0:
            return
        p = s + len("<details>")
        while p < n and text[p].isspace():
            p += 1
        if text.startswith(_RESULT_MARKER, p):
            e = text.find("</details>", p + len(_RESULT_MARKER))
            if e < 0:
                return
            yield s, p + len(_RESULT_MARKER), e
            i = e + len("</details>")
        else:
            i = s + 1


_WRAPPER_TAGS = ("ide_opened_file", "system-reminder", "command-name", "command-message",
                 "command-args", "local-command-stdout", "command-caveat")
_WRAPPER_OPEN_RE = re.compile(
    r"<(?P<name>" + "|".join(_WRAPPER_TAGS) + r")(?=[\s>])[^>]*>")


def _strip_wrapper_blocks(text: str) -> str:
    """移除已知包裹标签及其内容（<tag ...>…</tag>）；没有闭合标签的开放标签保留为文本。"""
    out = []
    i = 0
    n = len(text)
    while i < n:
        m = _WRAPPER_OPEN_RE.search(text, i)
        if not m:
            out.append(text[i:])
            break
        close = "</%s>" % m.group("name")
        e = text.find(close, m.end())
        if e < 0:
            out.append(text[i:m.end()])
            i = m.end()
            continue
        out.append(text[i:m.start()])
        i = e + len(close)
    return "".join(out)


def is_trae_export(text: str) -> bool:
    """首部带 `**来源程序**` 且是 Markdown 会话导出（用于排除普通 .md）。"""
    return "**来源程序**" in (text or "")[:4000] and "**创建时间**" in (text or "")[:4000]


def _parse_meta(preface: str) -> Dict[str, str]:
    """线性解析首部 `- **键**: 值` 行（替代原 _META_RE；语义等价，无回溯风险）。"""
    out: Dict[str, str] = {}
    for line in (preface or "").splitlines():
        if not line.startswith("- **") or "**:" not in line:
            continue
        key, _sep, rest = line[4:].partition("**:")
        key = key.strip()
        if key in _META_KEYS:
            out[key] = rest.strip()
    return out


def _parse_title(preface: str) -> str:
    """取首部第一个 `# 标题` 行（替代原 _TITLE_RE；语义等价，无回溯风险）。"""
    for line in (preface or "").splitlines():
        if len(line) > 1 and line[0] == "#" and line[1].isspace():
            return line[1:].strip()
    return ""


def parse_header(text: str) -> Dict[str, str]:
    preface = (text or "").split("\n## ", 1)[0]
    meta = _parse_meta(preface)
    title = _parse_title(preface)[:120]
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
    for block_start, cs, ce in _iter_result_blocks(text):
        blob = _find_tilde_json(text[cs:ce])
        if not blob:
            continue
        try:
            obj = json.loads(blob)
        except Exception:
            continue
        if isinstance(obj, dict):
            results.append((block_start, obj))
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
        text = _remove_blocks(text, "<details>", "</details>")
    return text


def visible_text(role: str, raw: str) -> str:
    """会话导入用的“人看过的对话”：保留正文；助手去掉工具调用/结果/思考详情。"""
    text = raw or ""
    if role == "assistant":
        text = _strip_details(text)
        text = _strip_tool_blocks(text)
    text = _strip_wrapper_blocks(text)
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
    for _s, _e in _iter_block_spans(text, "<details>", "</details>"):
        ends.append(_e)
    for m in _CALL_HEAD_RE.finditer(text):
        ends.append(m.end())
    if ends:
        tail = text[max(ends):]
        tail = _strip_details(tail)
        tail = "\n".join(ln for ln in tail.splitlines() if not ln.startswith(">"))
        tail = _strip_wrapper_blocks(tail)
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
