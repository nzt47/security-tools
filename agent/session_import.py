"""E4-5 第四批：会话导入的**纯解析层**（外部导出 / 本机来源 → 统一形状；不碰 Flask、零写入）

【不易·只认白名单格式】本模块解析白名单格式（FORMATS）与本机来源（LOCAL_SOURCES）：
  · `yunshu.session.v1` —— 云枢自己的会话导出形状（`{format, session, messages}`），用于往返；
  · `deepseek.export.v1` —— DeepSeek 会话导出（`[{id,title,messages:[{role,content}]}]`，
    也接受 `{conversations|chats|data|items: [...]}` 与"单会话"即顶层带 `messages`）。
  · `dsh.session.v1` —— DeepSeek Harness 会话日志（`session.v4.jsonl` / `session.v4.jsonl.zstd`，
    JSONL 首行是 `{"type":"session",...}`）：取 source.kind=user 的 user/message 与 assistant/message 的 text 块。
  · `claude.session.v1` —— Claude Code 会话日志（`~/.claude/projects/**.jsonl`）：取 user/assistant 的 text 块，
    跳过 tool_result / thinking / tool_use / sidechain 行，并剥离 IDE 注入的 `<ide_opened_file>` / `<system-reminder>`。
  · `trae.export.v1` —— Trae（TRAE SOLO CN）多程序对话导出工具生成的 Markdown（`.md`）：取 user 正文与
    助手最终回答（`finish.summary`；旧格式 summary 为空时取最后一个工具块之后的尾部正文）；工具调用/工具
    结果/思考详情<b>不进消息流</b>。
  本机来源（扫描本机而非上传）：见 LOCAL_SOURCES；DSH 读 `~/.dsh/sessions` 顶层，Claude 读 `~/.claude/projects` 顶层，
  Trae 复用 `agent.memory_import.readers.trae`（本地只有用户提问轨迹）；扫描结果与上传格式共用同一套去重/上限/写入路径。
    字段别名：title|name|chat_name、role|message_role（ai→assistant / human→user）、
    content|text、timestamp|created_at|inserted_at|create_time。
  其它形状一律 `ImportFormatError("unsupported_format")` —— **不猜**、不"尽力解析"：
  静默把别家的字段错读成空会话，比直接拒收更坏。

【变易·预览与写入分离】parse_upload / preview 都是纯函数、零写入；
只有 `routes_session_import` 的 apply 分支才建会话 + 写消息（另有写开关）。

【简易·上限是硬的】20MiB 上传、ZIP 内 20 个 .json、50 个会话、每会话 5000 条、
单条正文 100k 字符、标题 120 字符；越界**截断并计数**（stats.truncated_*），绝不悄悄丢。
role 不在白名单（system/tool/function）与空正文只计数后跳过 —— 导入的是"人看过的对话"，
不是把内部提示词与工具原始输出一起搬进来。
"""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import trae_markdown as _trae_md

#: 白名单格式（顺序即展示顺序；新增格式必须同批加解析 + 夹具 + 文档）
FORMATS: Tuple[str, ...] = ("yunshu.session.v1", "deepseek.export.v1", "dsh.session.v1", "claude.session.v1",
                            "trae.export.v1")

#: 允许的上传后缀（只解析，不落盘）
ALLOWED_EXTS: Tuple[str, ...] = (".json", ".zip", ".jsonl", ".jsonl.zstd", ".jsonl.zst", ".md")

#: 本机来源（自动扫描本机数据；顺序即展示顺序）
LOCAL_SOURCES: Tuple[str, ...] = ("dsh", "claude", "trae")
_LOCAL_LABELS: Dict[str, str] = {"dsh": "DeepSeek Harness", "claude": "Claude Code", "trae": "Trae（仅用户提问轨迹）"}
_LOCAL_NOTES: Dict[str, str] = {
    "dsh": "读取 ~/.dsh/sessions 下的顶层会话（不含子代理）",
    "claude": "读取 ~/.claude/projects 下的顶层会话（不含子代理）",
    "trae": "Trae 本地只能读到用户提问轨迹（无助手回复）",
}
_LOCAL_FORMATS: Dict[str, str] = {"dsh": "dsh.session.v1", "claude": "claude.session.v1", "trae": "trae.session.v1"}

#: 单次上传字节上限（与附件上传同一量级，导入是低频操作）
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
#: ZIP 里最多读几个 .json
MAX_ZIP_ENTRIES = 20
#: 单次最多导入几个会话
MAX_SESSIONS_PER_IMPORT = 50
#: 单个会话最多导入几条消息
MAX_MESSAGES_PER_SESSION = 5000
#: 单条正文保留字符数
MAX_CONTENT_CHARS = 100_000
#: 标题保留字符数
MAX_TITLE_CHARS = 120
#: 会话时间戳保留字符数
MAX_TS_CHARS = 40
#: 只导入"人与人看过的对话"：系统提示词与工具原始输出不进消息流
ROLE_WHITELIST: Tuple[str, ...] = ("user", "assistant")
#: 旧导出里的角色别名
_ROLE_ALIASES = {"ai": "assistant", "human": "user", "bot": "assistant"}
#: 容器键（DeepSeek 导出外层可能是其中任何一个）
_CONTAINER_KEYS = ("conversations", "chats", "data", "items")
#: 裸 epoch 数字（秒/毫秒）
_EPOCH_RE = re.compile(r"^\d{10,13}$")
#: 形如 2026-08-01 / 2026-08-01 09:00:00 / 2026-08-01T09:00:00Z
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


class ImportFormatError(Exception):
    """格式/体积类错误（`code` 是稳定机器码，`detail` 是可展示的中文短句）。"""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _new_stats() -> Dict[str, int]:
    return {
        "files": 0,
        "conversations": 0,
        "messages": 0,
        "dropped_roles": 0,
        "dropped_empty": 0,
        "truncated_messages": 0,
        "capped_sessions": 0,
        "truncated_sessions": 0,
        "duplicates_in_file": 0,
    }


def _as_text(value: Any) -> str:
    """把导出里的"正文"取成字符串：str 原样；列表拼文本段；dict 取 text/content。"""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        parts = [str(x) for x in value if isinstance(x, str)]
        return "\n".join(parts)
    if isinstance(value, dict):
        for key in ("text", "content"):
            inner = value.get(key)
            if isinstance(inner, str):
                return inner
    return ""


def _iso(value: Any) -> str:
    """时间戳归一：epoch 秒/毫秒 → ISO(UTC)，ISO/日期串原样保留，其它 → 空串。

    【为什么不填 `datetime.now()`】导入的是一条**历史**消息：拿"现在"冒充它的时间，
    会把会话时间轴整体压平。解析不出来就留空，由调用方决定（add_message 才用 now）。
    """
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e12:  # 毫秒
            number = number / 1000.0
        try:
            return datetime.fromtimestamp(number, timezone.utc).isoformat()
        except (OSError, OverflowError, ValueError):
            return ""
    text = str(value or "").strip()
    if not text:
        return ""
    if _EPOCH_RE.match(text):
        return _iso(int(text))
    if _DATE_RE.match(text):
        return text[:MAX_TS_CHARS]
    return ""


def _title(raw: Dict[str, Any]) -> str:
    text = ""
    for key in ("title", "name", "chat_name"):
        text = _as_text(raw.get(key)).strip()
        if text:
            break
    text = " ".join(text.split())
    return text[:MAX_TITLE_CHARS] or "导入会话"


def _created_at(raw: Dict[str, Any]) -> str:
    for key in ("created_at", "inserted_at", "create_time", "updated_at", "update_time"):
        stamp = _iso(raw.get(key))
        if stamp:
            return stamp
    return ""


def _normalize_message(item: Dict[str, Any], stats: Dict[str, int]) -> Dict[str, Any] | None:
    role = _as_text(item.get("role") or item.get("message_role")).strip().lower()
    role = _ROLE_ALIASES.get(role, role)
    if role not in ROLE_WHITELIST:
        stats["dropped_roles"] += 1
        return None
    body = _as_text(item.get("content") if "content" in item else item.get("text"))
    if not body.strip():
        stats["dropped_empty"] += 1
        return None
    if len(body) > MAX_CONTENT_CHARS:
        body = body[:MAX_CONTENT_CHARS]
        stats["truncated_messages"] += 1
    stamp = ""
    for key in ("timestamp", "created_at", "inserted_at", "create_time"):
        stamp = _iso(item.get(key))
        if stamp:
            break
    return {"role": role, "content": body, "timestamp": stamp}


def _conversation(raw: Any, stats: Dict[str, int]) -> Dict[str, Any] | None:
    """把一个会话对象压成 {title, created_at, messages[]}；无可用消息 → None。"""
    if not isinstance(raw, dict):
        return None
    rows = raw.get("messages")
    if not isinstance(rows, list):
        rows = raw.get("chat_messages")
    if not isinstance(rows, list):
        rows = []
    messages: List[Dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        msg = _normalize_message(item, stats)
        if msg is None:
            continue
        messages.append(msg)
        if len(messages) >= MAX_MESSAGES_PER_SESSION:
            stats["capped_sessions"] += 1
            break
    if not messages:
        return None
    stats["conversations"] += 1
    stats["messages"] += len(messages)
    return {"title": _title(raw), "created_at": _created_at(raw), "messages": messages}


def _yunshu_conversation(obj: Dict[str, Any]) -> Dict[str, Any]:
    """yunshu.session.v1 的会话元数据在 `session` 子对象里（也容忍平铺）。"""
    meta = obj.get("session") if isinstance(obj.get("session"), dict) else {}
    merged: Dict[str, Any] = dict(meta)
    for key in ("title", "name", "created_at", "inserted_at"):
        if key not in merged and key in obj:
            merged[key] = obj.get(key)
    merged["messages"] = obj.get("messages")
    return merged


def _jsonl_objects(text: str) -> List[Any]:
    """按 JSONL 的 LF 分行解析（不用 str.splitlines：U+2028 会在 JSON 字符串内误拆）；坏行跳过。"""
    out: List[Any] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _message_text(content: Any) -> str:
    """提取消息正文中的 text 块（DSH/Claude 的 content 形状通用）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


def _strip_tag_blocks(text: str, tag: str) -> str:
    """线性移除 `<tag>…</tag>` 及其后的空白（替代 `re.sub(r"<tag>.*?</tag>\\s*", ...)`，
    2026-12-31 修 CodeQL py/polynomial-redos：用户上传导出里大量重复标记会触发多项式回溯）。
    """
    open_tag = "<%s>" % tag
    close_tag = "</%s>" % tag
    out = []
    i = 0
    n = len(text)
    while i < n:
        s = text.find(open_tag, i)
        if s < 0:
            out.append(text[i:])
            break
        e = text.find(close_tag, s + len(open_tag))
        if e < 0:
            out.append(text[i:s + len(open_tag)])
            i = s + len(open_tag)
            continue
        out.append(text[i:s])
        i = e + len(close_tag)
        while i < n and text[i].isspace():
            i += 1
    return "".join(out)


def _strip_claude_context(text: str) -> str:
    """剥离 Claude Code 注入的用户角色上下文（IDE 打开文件、system-reminder）。"""
    text = _strip_tag_blocks(text, "ide_opened_file")
    text = _strip_tag_blocks(text, "system-reminder")
    return text.strip()


def _dsh_conversations(records: List[Any], stats: Dict[str, int]) -> List[Dict[str, Any]]:
    header = records[0] if records and isinstance(records[0], dict) else {}
    title = ""
    messages: List[Dict[str, Any]] = []
    for event in records[1:]:
        if not isinstance(event, dict):
            continue
        etype = event.get("type")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        stamp = _iso(event.get("time"))
        if etype == "session/title" and isinstance(data.get("title"), str):
            title = data["title"]
        elif etype == "user/message":
            if (data.get("source") or {}).get("kind") != "user":
                continue
            body = _message_text(data.get("content")).strip()
            if body:
                messages.append({"role": "user", "content": body, "timestamp": stamp})
        elif etype == "assistant/message":
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            body = _message_text(message.get("content")).strip()
            if body:
                messages.append({"role": "assistant", "content": body, "timestamp": stamp})
    conv = _conversation({
        "title": title or ("DSH 会话 " + str(header.get("id") or "")[-8:]),
        "created_at": _iso(header.get("createdAt")),
        "messages": messages,
    }, stats)
    return [conv] if conv else []


def _claude_conversations(records: List[Any], stats: Dict[str, int], filename: str = "") -> List[Dict[str, Any]]:
    custom = ai = summary = session_id = ""
    created = ""
    messages: List[Dict[str, Any]] = []
    for event in records:
        if not isinstance(event, dict):
            continue
        etype = event.get("type")
        sid = event.get("sessionId")
        if isinstance(sid, str) and sid:
            session_id = session_id or sid
        stamp = _iso(event.get("timestamp")) if "timestamp" in event else ""
        if stamp and not created:
            created = stamp
        if event.get("isSidechain") is True:
            continue
        if etype == "custom-title" and isinstance(event.get("customTitle"), str):
            custom = event["customTitle"]
        elif etype == "ai-title" and isinstance(event.get("aiTitle"), str):
            ai = event["aiTitle"]
        elif etype == "summary" and isinstance(event.get("summary"), str):
            summary = event["summary"]
        elif etype == "user":
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            body = _strip_claude_context(_message_text(message.get("content")))
            if body:
                messages.append({"role": "user", "content": body, "timestamp": stamp})
        elif etype == "assistant":
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            body = _message_text(message.get("content")).strip()
            if body:
                messages.append({"role": "assistant", "content": body, "timestamp": stamp})
    title = (custom or ai or summary or "").strip()[:MAX_TITLE_CHARS]
    if not title:
        title = "Claude 会话 " + (session_id or os.path.splitext(os.path.basename(filename))[0] or "unknown")[:8]
    conv = _conversation({"title": title, "created_at": created, "messages": messages}, stats)
    return [conv] if conv else []


def _parse_jsonl_text(text: str, stats: Dict[str, int], filename: str = "") -> Tuple[str, List[Dict[str, Any]]]:
    """识别 DSH / Claude 的 JSONL 会话日志。"""
    records = _jsonl_objects(text)
    if not records:
        raise ImportFormatError("bad_json", "JSONL 会话为空或无法解析")
    first = records[0]
    if isinstance(first, dict) and first.get("type") == "session" and "version" in first:
        return "dsh.session.v1", _dsh_conversations(records, stats)
    claude_types = {"user", "assistant", "summary", "ai-title", "custom-title", "system"}
    if any(isinstance(r, dict) and r.get("type") in claude_types for r in records[:200]):
        return "claude.session.v1", _claude_conversations(records, stats, filename)
    raise ImportFormatError("unsupported_format", "无法识别 JSONL 会话格式（支持 dsh.session.v1 / claude.session.v1）")


def _parse_json_obj(obj: Any, stats: Dict[str, int]) -> Tuple[str, List[Dict[str, Any]]]:
    """识别一份 JSON 属于哪种白名单格式，并抽出会话列表。"""
    if isinstance(obj, list):
        convs = [c for c in (_conversation(x, stats) for x in obj) if c]
        return "deepseek.export.v1", convs
    if not isinstance(obj, dict):
        raise ImportFormatError("unsupported_format", "只接受 JSON 对象或数组")
    fmt = str(obj.get("format") or "").strip()
    if fmt == "yunshu.session.v1":
        conv = _conversation(_yunshu_conversation(obj), stats)
        return fmt, ([conv] if conv else [])
    for key in _CONTAINER_KEYS:
        container = obj.get(key)
        if isinstance(container, list):
            convs = [c for c in (_conversation(x, stats) for x in container) if c]
            return "deepseek.export.v1", convs
    if isinstance(obj.get("messages"), list) or isinstance(obj.get("chat_messages"), list):
        conv = _conversation(obj, stats)
        return "deepseek.export.v1", ([conv] if conv else [])
    raise ImportFormatError(
        "unsupported_format",
        "无法识别导出格式（白名单：%s）" % " / ".join(FORMATS),
    )


def _read_zip(data: bytes, stats: Dict[str, int]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        raise ImportFormatError("bad_zip", "ZIP 无法解析") from None
    with archive:
        infos = [i for i in archive.infolist()
                 if not i.is_dir() and i.filename.lower().endswith((".json", ".jsonl"))]
        if not infos:
            raise ImportFormatError("no_sessions", "ZIP 里没有 .json 会话文件")
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ImportFormatError(
                "too_many_files",
                "ZIP 内 .json 超过 %d 个（请拆分后再导入）" % MAX_ZIP_ENTRIES,
            )
        declared = 0
        for info in infos:
            declared += int(getattr(info, "file_size", 0) or 0)
        if declared > MAX_UPLOAD_BYTES:
            raise ImportFormatError("too_large", "ZIP 解压后超过上限")
        out: List[Tuple[str, List[Dict[str, Any]]]] = []
        for info in infos:
            raw = archive.read(info)[:MAX_UPLOAD_BYTES]
            stats["files"] += 1
            name = os.path.basename(info.filename)
            if name.lower().endswith(".jsonl"):
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    raise ImportFormatError("bad_json", "ZIP 内的 %s 不是 UTF-8 文本" % name) from None
                out.append(_parse_jsonl_text(text, stats, name))
                continue
            try:
                obj = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ImportFormatError("bad_json", "ZIP 内的 %s 不是合法 JSON" % name) from None
            out.append(_parse_json_obj(obj, stats))
        return out


def _check_upload(data: bytes, filename: str) -> str:
    if not data:
        raise ImportFormatError("empty_file", "文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImportFormatError("too_large", "文件超过 %d MB 上限" % (MAX_UPLOAD_BYTES // (1024 * 1024)))
    name = str(filename or "").strip().lower()
    for ext in sorted(ALLOWED_EXTS, key=len, reverse=True):
        if name.endswith(ext):
            return ext
    raise ImportFormatError(
        "unsupported_format",
        "只接受 %s 文件" % " / ".join(ALLOWED_EXTS),
    )


def fingerprint(conversation: Dict[str, Any]) -> str:
    """会话内容指纹（sha256 前 16 位）：**只看角色与正文**，不看标题。

    【为什么不含标题】导入后用户可能改名；改名不该让"同一份导出再导一次"变成重复数据。
    """
    import hashlib

    digest = hashlib.sha256()
    for msg in conversation.get("messages") or ():
        digest.update(str(msg.get("role") or "").encode("utf-8"))
        digest.update(b"\x1f")
        digest.update(str(msg.get("content") or "").encode("utf-8"))
        digest.update(b"\x1e")
    return digest.hexdigest()[:16]


def parse_upload(data: bytes, filename: str) -> Dict[str, Any]:
    """解析上传内容（.json / .zip）→ `{format, sessions, stats}`（纯函数、零写入）。

    Raises:
        ImportFormatError: 体积/后缀/JSON/格式/空会话 各类稳定错误码。
    """
    ext = _check_upload(data, filename)
    stats = _new_stats()
    parsed: List[Tuple[str, List[Dict[str, Any]]]] = []
    if ext == ".zip":
        parsed = _read_zip(data, stats)
    elif ext in (".jsonl", ".jsonl.zstd", ".jsonl.zst"):
        stats["files"] += 1
        raw = data
        if ext != ".jsonl":
            try:
                import zstandard
            except Exception:  # noqa: BLE001
                raise ImportFormatError("missing_dependency", "导入 .jsonl.zstd 需要安装 zstandard") from None
            try:
                raw = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data)).read()
            except Exception:  # noqa: BLE001
                raise ImportFormatError("bad_json", "Zstandard 会话日志无法解压") from None
        try:
            jsonl_text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ImportFormatError("bad_json", "文件不是 UTF-8 文本") from None
        parsed.append(_parse_jsonl_text(jsonl_text, stats, filename))
    elif ext == ".md":
        stats["files"] += 1
        try:
            md_text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ImportFormatError("bad_json", "文件不是 UTF-8 文本") from None
        if not _trae_md.is_trae_export(md_text):
            raise ImportFormatError("unsupported_format",
                                    "无法识别 Markdown 会话导出（目前只支持 Trae 多程序对话导出 .md）")
        conv = _trae_md.to_conversation(md_text, filename)
        conv = _conversation(conv, stats) if conv else None
        parsed.append(("trae.export.v1", [conv] if conv else []))
    else:
        stats["files"] += 1
        try:
            obj = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ImportFormatError("bad_json", "文件不是 UTF-8 JSON") from None
        parsed.append(_parse_json_obj(obj, stats))

    formats = {fmt for fmt, _ in parsed}
    fmt_out = formats.pop() if len(formats) == 1 else "mixed"
    sessions: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for _fmt, convs in parsed:
        for conv in convs:
            key = fingerprint(conv)
            if key in seen:
                stats["duplicates_in_file"] += 1
                continue
            seen.add(key)
            sessions.append(conv)
    if not sessions:
        raise ImportFormatError("no_sessions", "没有解析到可导入的会话（只导入 user/assistant 正文）")
    if len(sessions) > MAX_SESSIONS_PER_IMPORT:
        stats["truncated_sessions"] = len(sessions) - MAX_SESSIONS_PER_IMPORT
        sessions = sessions[:MAX_SESSIONS_PER_IMPORT]
    return {"format": fmt_out, "sessions": sessions, "stats": stats}


def local_source_label(source: str) -> str:
    return _LOCAL_LABELS.get(str(source or "").strip().lower(), "")


def local_source_note(source: str) -> str:
    return _LOCAL_NOTES.get(str(source or "").strip().lower(), "")


def _dsh_local_files(root: Path) -> List[Path]:
    """本机 DSH 顶层会话文件（跳过 .tmp 工作区与子代理目录）。"""
    files: List[Path] = []
    if not root.is_dir():
        return files
    try:
        workspaces = list(root.iterdir())
    except OSError:
        return files
    for ws in workspaces:
        if not ws.is_dir() or ".tmp" in ws.name:
            continue
        try:
            sessions = list(ws.iterdir())
        except OSError:
            continue
        for sess in sessions:
            if not sess.is_dir() or not sess.name.startswith("session-"):
                continue
            chosen: Optional[Path] = None
            for name in ("session.v4.jsonl.zstd", "session.v4.jsonl",
                         "session.jsonl.zstd", "session.jsonl"):
                candidate = sess / name
                if candidate.is_file():
                    chosen = candidate
                    break
            if chosen is None:
                try:
                    candidates = sorted(sess.glob("session*.jsonl*"))
                except OSError:
                    candidates = []
                chosen = candidates[0] if candidates else None
            if chosen is not None:
                files.append(chosen)
    files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    return files


def _claude_local_files(root: Path) -> List[Path]:
    """本机 Claude Code 顶层会话（projects/<project>/<session>.jsonl；不含 subagents）。"""
    if not root.is_dir():
        return []
    try:
        files = [p for p in root.glob("*/*.jsonl") if p.is_file()]
    except OSError:
        return []
    files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    return files


def _read_local_text(path: Path) -> str:
    raw = path.read_bytes()
    if path.name.lower().endswith((".zst", ".zstd")) or raw[:4] == b"\x28\xb5\x2f\xfd":
        try:
            import zstandard
        except Exception:  # noqa: BLE001
            raise ImportFormatError("missing_dependency", "导入 .jsonl.zstd 需要安装 zstandard") from None
        try:
            raw = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)).read()
        except Exception:  # noqa: BLE001
            raise ImportFormatError("bad_json", "Zstandard 会话日志无法解压") from None
    return raw.decode("utf-8", errors="replace")


def _dsh_is_top_level(header: Any) -> bool:
    if not isinstance(header, dict) or header.get("type") != "session":
        return False
    if header.get("parentSession") or header.get("origin") not in (None, "", "top"):
        return False
    try:
        return int(header.get("delegationDepth") or 0) <= 0
    except (TypeError, ValueError):
        return False


def _dsh_local_conversations(root: Path, stats: Dict[str, int]) -> List[Dict[str, Any]]:
    convs: List[Dict[str, Any]] = []
    for path in _dsh_local_files(root):
        try:
            records = _jsonl_objects(_read_local_text(path))
        except Exception:  # noqa: BLE001 单文件读不了就跳过（不拖垮整次扫描）
            continue
        if not records or not _dsh_is_top_level(records[0]):
            continue
        stats["files"] += 1
        convs.extend(_dsh_conversations(records, stats))
    return convs


def _claude_local_conversations(root: Path, stats: Dict[str, int]) -> List[Dict[str, Any]]:
    convs: List[Dict[str, Any]] = []
    for path in _claude_local_files(root):
        try:
            records = _jsonl_objects(_read_local_text(path))
        except Exception:  # noqa: BLE001
            continue
        stats["files"] += 1
        convs.extend(_claude_conversations(records, stats, path.name))
    return convs


def _trae_local_conversations(stats: Dict[str, int], *, appdata: Optional[Path] = None) -> List[Dict[str, Any]]:
    try:
        from agent.memory_import.readers import trae as trae_reader
    except Exception:  # noqa: BLE001
        return []
    try:
        result = trae_reader.read_trae(appdata=appdata)
    except Exception:  # noqa: BLE001
        return []
    grouped: Dict[str, List[Any]] = {}
    for record in getattr(result, "records", []) or []:
        session_id = str(getattr(record, "session_id", "") or "").strip()
        if not session_id:
            continue
        grouped.setdefault(session_id, []).append(record)
    convs: List[Dict[str, Any]] = []
    for session_id in sorted(grouped):
        entries = sorted(grouped[session_id], key=lambda r: str(getattr(r, "ts", "") or ""))
        raw_messages: List[Dict[str, Any]] = []
        for record in entries:
            content = str(getattr(record, "text", "") or "").strip()
            if not content:
                continue
            role = str(getattr(record, "role", "") or "user").strip().lower()
            if role not in ROLE_WHITELIST:
                role = "user"
            raw_messages.append({
                "role": role, "content": content,
                "timestamp": str(getattr(record, "ts", "") or ""),
            })
        if not raw_messages:
            continue
        first_text = " ".join(str(raw_messages[0]["content"]).split())
        conv = _conversation({
            "title": ("Trae · " + first_text[:58]) if first_text else ("Trae 会话 " + session_id),
            "created_at": raw_messages[0].get("timestamp") or "",
            "messages": raw_messages,
        }, stats)
        if conv:
            convs.append(conv)
    return convs


def local_source_availability(*, dsh_root: Optional[Path] = None,
                              claude_root: Optional[Path] = None,
                              appdata: Optional[Path] = None) -> List[Dict[str, Any]]:
    """本机来源探测（只读；只数文件，不解析正文）。"""
    dsh = Path(dsh_root) if dsh_root is not None else Path.home() / ".dsh" / "sessions"
    claude = Path(claude_root) if claude_root is not None else Path.home() / ".claude" / "projects"
    trae_roots: List[str] = []
    try:
        from agent.memory_import.readers import trae as trae_reader
        trae_roots = [str(p) for p in trae_reader.find_trae_roots(appdata)]
    except Exception:  # noqa: BLE001
        trae_roots = []
    return [
        {"id": "dsh", "label": _LOCAL_LABELS["dsh"], "available": dsh.is_dir(),
         "sessions": len(_dsh_local_files(dsh)), "detail": str(dsh),
         "note": _LOCAL_NOTES["dsh"]},
        {"id": "claude", "label": _LOCAL_LABELS["claude"], "available": claude.is_dir(),
         "sessions": len(_claude_local_files(claude)), "detail": str(claude),
         "note": _LOCAL_NOTES["claude"]},
        {"id": "trae", "label": _LOCAL_LABELS["trae"], "available": bool(trae_roots),
         "sessions": 0, "detail": ", ".join(trae_roots), "note": _LOCAL_NOTES["trae"]},
    ]


def parse_local(source: str, *, dsh_root: Optional[Path] = None,
                claude_root: Optional[Path] = None,
                appdata: Optional[Path] = None) -> Dict[str, Any]:
    """扫描本机来源 → 统一形状（纯函数、零写入；不抛出单文件解析错误）。"""
    key = str(source or "").strip().lower()
    if key not in LOCAL_SOURCES:
        raise ImportFormatError("bad_source", "本机来源只支持 dsh / claude / trae")
    stats = _new_stats()
    if key == "dsh":
        root = Path(dsh_root) if dsh_root is not None else Path.home() / ".dsh" / "sessions"
        convs = _dsh_local_conversations(root, stats)
    elif key == "claude":
        root = Path(claude_root) if claude_root is not None else Path.home() / ".claude" / "projects"
        convs = _claude_local_conversations(root, stats)
    else:
        convs = _trae_local_conversations(stats, appdata=appdata)
    return {"format": _LOCAL_FORMATS[key], "sessions": convs, "stats": stats, "source": key}


def preview(doc: Dict[str, Any], known: Sequence[str] | Set[str] = ()) -> Dict[str, Any]:
    """只读预览：每个会话只回标题/条数/字符数/时间范围/指纹与是否重复，**不回正文**。"""
    known_set = set(known or ())
    rows: List[Dict[str, Any]] = []
    duplicates = 0
    for conv in doc.get("sessions") or ():
        msgs = conv.get("messages") or []
        chars = sum(len(str(m.get("content") or "")) for m in msgs)
        stamps = [str(m.get("timestamp") or "") for m in msgs if m.get("timestamp")]
        fp = fingerprint(conv)
        duplicate = fp in known_set
        if duplicate:
            duplicates += 1
        rows.append({
            "title": conv.get("title") or "导入会话",
            "messages": len(msgs),
            "chars": chars,
            "first_ts": stamps[0] if stamps else "",
            "last_ts": stamps[-1] if stamps else "",
            "fingerprint": fp,
            "duplicate": duplicate,
        })
    return {
        "format": doc.get("format") or "",
        "sessions": rows,
        "session_count": len(rows),
        "duplicates": duplicates,
        "stats": dict(doc.get("stats") or {}),
        "allowed_formats": list(FORMATS),
        "limits": {
            "max_upload_bytes": MAX_UPLOAD_BYTES,
            "max_zip_entries": MAX_ZIP_ENTRIES,
            "max_sessions": MAX_SESSIONS_PER_IMPORT,
            "max_messages_per_session": MAX_MESSAGES_PER_SESSION,
            "max_content_chars": MAX_CONTENT_CHARS,
        },
    }


__all__ = [
    "ALLOWED_EXTS", "FORMATS", "ImportFormatError", "LOCAL_SOURCES",
    "MAX_CONTENT_CHARS", "MAX_MESSAGES_PER_SESSION", "MAX_SESSIONS_PER_IMPORT",
    "MAX_TITLE_CHARS", "MAX_UPLOAD_BYTES", "MAX_ZIP_ENTRIES", "ROLE_WHITELIST",
    "fingerprint", "local_source_availability", "local_source_label",
    "local_source_note", "parse_local", "parse_upload", "preview",
]
