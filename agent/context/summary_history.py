"""摘要版本历史（落盘快照）：让"每次压缩后的摘要"可以回看，而不是只剩最新一份。

【为什么需要】2026-11-29 Owner 问「摘要有没有版本历史」。此前存储只保留**最新一份**
摘要 + 版本号（见 memory/storage.py），写新版即覆盖旧版 ⇒ 界面只能看到"压缩了几次"，
看不到"每次摘要长什么样、怎么变的"。本模块把每次落盘留一份快照。

【口径】
  · 写入点 = Storage.save_summary（摘要**真正落盘**的唯一入口）：压缩链路与
    PUT /api/memory/summary 的手工编辑都经过它 ⇒ 历史天然覆盖两条写路径，不靠调用方各记一份；
  · 一个版本一个文件：<data_dir>/summary_versions/<token>/v<N>.txt + index.json
    （token = 摘要文件名后缀：会话 sha256 前 16 位 / "global"，与 summary_<token>.txt 对得上）；
  · 只留最近 MAX_VERSIONS 个版本（默认 20）：超出删最旧的文件与索引条目；
  · 写历史失败**绝不影响摘要落盘**（只记 debug 日志，不抛）；
  · 清空摘要时历史一并清空 —— 版本号会从 1 重计，留着旧条目就会与"当前版本"对不上；
  · 目录在摘要 data_dir 下（本机现场 data/；运行期状态，不进版本库），与摘要正文同生命周期。

【与压缩事件环的区别】agent/context/compaction_log.py 是**进程内**的"这次压成没成"
（重启即清空、只存计数）；这里存的是**摘要正文的历史**（持久化、可回看）。两者互补，
界面一张卡片里并列：上面是最近压缩结果，下面入口进版本历史。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 每个摘要（全局 / 每个会话）保留多少个版本快照
MAX_VERSIONS = 20
#: 列表里每条只回多长的预览（正文按需单独读，避免一次回几十 KB）
PREVIEW_CHARS = 200
#: 单次读取正文的上限（正常摘要 < 4k；防异常大文件把响应撑爆）
MAX_TEXT_CHARS = 20_000
#: data/ 下的目录名（与 summary_<token>.txt 同后缀，便于人工对照）
DIR_NAME = "summary_versions"

#: 合法 token："global" 或 sha256 前 16 位十六进制（memory/storage.py 的 _SESSION_SUMMARY_HEX）。
#: 【为什么先校验】token 由存储层派生，但这里仍按"常量键 + 已校验值"落路径（口径 §4 路径三铁律）：
#: 用未校验值拼路径就是把命名交给外部输入。
_TOKEN_RE = re.compile(r"^(?:global|[0-9a-f]{16})$")

_lock = threading.Lock()


def _safe_token(token: Any) -> str:
    """校验 token；非法返回空串（调用方据此跳过，绝不用未校验值拼路径）。"""
    value = str(token or "").strip()
    return value if _TOKEN_RE.match(value) else ""


def _base_dir(data_dir: Any, token: Any) -> Optional[Path]:
    tok = _safe_token(token)
    if not tok:
        return None
    return Path(str(data_dir)) / DIR_NAME / tok


def _index_path(base: Path) -> Path:
    return base / "index.json"


def _version_path(base: Path, version: int) -> Path:
    return base / ("v%d.txt" % int(version))


def _atomic_write(path: Path, text: str) -> None:
    """原子写：先写 .tmp 再 os.replace（读到半截索引会让整段历史不可读）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:  # fsync 失败不影响 replace 的原子性
            pass
    os.replace(tmp, path)


def _rebuild_index(base: Path) -> List[Dict[str, Any]]:
    """index 丢了/坏了：按 v<N>.txt 重建（正文是事实；元数据缺失就如实空着，不编）。"""
    rows: List[Dict[str, Any]] = []
    try:
        files = sorted(base.glob("v*.txt"))
    except OSError:
        return []
    for path in files:
        match = re.match(r"^v(\d+)\.txt$", path.name)
        if not match:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            stat = path.stat()
        except OSError:
            continue
        # chars 与 record() 同口径 = **字符数**（不是文件字节数：中文一个字符 3 字节，
        # 用 st_size 会让重建出来的"字数"凭空变三倍，增量曲线全错）。
        rows.append({
            "version": int(match.group(1)),
            "ts": stat.st_mtime,
            "chars": len(text),
            "messages": None,
            "trigger": "",
            "source": "",
            "used_prefix": None,
            "preview": text[:PREVIEW_CHARS],
        })
    rows.sort(key=lambda r: int(r["version"]))
    return rows


def _load_index(base: Path) -> List[Dict[str, Any]]:
    """读索引（按版本号升序）；缺失/损坏 ⇒ 按版本文件重建，绝不返回"看起来像真的"空表。"""
    try:
        doc = json.loads(_index_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return _rebuild_index(base)
    rows = doc.get("versions") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        return _rebuild_index(base)
    out: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            version = int(row.get("version") or 0)
        except (TypeError, ValueError):
            continue
        if version <= 0:
            continue
        item = dict(row)
        item["version"] = version
        out.append(item)
    out.sort(key=lambda r: int(r["version"]))
    return out


def record(data_dir: Any, token: Any, version: Any, text: Any,
           meta: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """记一个摘要版本快照（永不抛；失败返回 None，摘要落盘照常）。

    Args:
        data_dir: 摘要数据目录（production = "data"；测试传 tmp 路径）。
        token: 摘要文件 token（Storage.summary_token 的返回值）。
        version: 摘要版本号（与 summary_<token>.version.txt 同值）。
        text: 该版本摘要正文。
        meta: 可选元数据（messages / trigger / source / used_prefix），只进索引，不改变正文。
    """
    base = _base_dir(data_dir, token)
    try:
        ver = int(version)
    except (TypeError, ValueError):
        return None
    if base is None or ver <= 0:
        return None
    body = str(text or "")
    extra = meta if isinstance(meta, dict) else {}
    entry: Dict[str, Any] = {
        "version": ver,
        "ts": time.time(),
        "chars": len(body),
        "messages": extra.get("messages"),
        "trigger": str(extra.get("trigger") or ""),
        "source": str(extra.get("source") or ""),
        "used_prefix": extra.get("used_prefix"),
        "preview": body[:PREVIEW_CHARS],
    }
    # 【2026-11-30 回滚】恢复出来的那一版要能回答"从哪一版恢复的"：
    #   只在有值时才写，老条目结构不变（索引是给人核对的，不是 schema 校验对象）。
    #   注意：索引坏了按版本文件重建时这个提示会丢（正文仍在），属可接受的降级。
    restored_from = extra.get("restored_from")
    if restored_from is not None:
        try:
            entry["restored_from"] = int(restored_from)
        except (TypeError, ValueError):
            pass
    try:
        with _lock:
            _atomic_write(_version_path(base, ver), body)
            rows = [r for r in _load_index(base) if int(r["version"]) != ver]
            rows.append(entry)
            rows.sort(key=lambda r: int(r["version"]))
            dropped, rows = rows[:-MAX_VERSIONS], rows[-MAX_VERSIONS:]
            for old in dropped:
                try:
                    _version_path(base, int(old["version"])).unlink()
                except OSError:
                    pass
            _atomic_write(_index_path(base),
                          json.dumps({"versions": rows}, ensure_ascii=False, indent=2))
    except Exception as exc:  # noqa: BLE001 历史写失败绝不影响摘要落盘
        logger.debug("[summary-history] 记录失败（不影响摘要）：%s", type(exc).__name__)
        return None
    return entry


def versions(data_dir: Any, token: Any, limit: int = 10) -> List[Dict[str, Any]]:
    """已留存的版本列表（**新→旧**），带 preview 与相邻版本的 delta_chars。

    没有历史返回空表（界面如实写"还没有留存版本"，不伪造）。
    """
    base = _base_dir(data_dir, token)
    if base is None:
        return []
    try:
        with _lock:
            rows = _load_index(base)
    except Exception:  # noqa: BLE001
        return []
    try:
        n = max(1, min(int(limit), MAX_VERSIONS))
    except (TypeError, ValueError):
        n = 10
    # delta 用**完整**列表算（窗口外的上一版也要能对上），再截取最近 n 条
    for idx, row in enumerate(rows):
        chars = int(row.get("chars") or 0)
        if idx == 0:
            row["delta_chars"] = None
        else:
            prev = int(rows[idx - 1].get("chars") or 0)
            row["delta_chars"] = chars - prev
        row["chars"] = chars
    out: List[Dict[str, Any]] = []
    for row in reversed(rows[-n:]):
        item = dict(row)
        if not item.get("preview") and int(item.get("chars") or 0) > 0:
            # 只有索引重建过才会走到这里：按文件补一次预览（历史条目少，代价可忽略）
            try:
                item["preview"] = _version_path(base, int(item["version"])).read_text(
                    encoding="utf-8", errors="replace")[:PREVIEW_CHARS]
            except OSError:
                item["preview"] = ""
        out.append(item)
    return out


def read(data_dir: Any, token: Any, version: Any) -> Optional[Dict[str, Any]]:
    """读某个版本的完整摘要；该版本没留存返回 None（调用方如实显示"未留存"）。"""
    base = _base_dir(data_dir, token)
    try:
        ver = int(version)
    except (TypeError, ValueError):
        return None
    if base is None or ver <= 0:
        return None
    try:
        text = _version_path(base, ver).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        with _lock:
            rows = _load_index(base)
    except Exception:  # noqa: BLE001
        rows = []
    meta = next((r for r in rows if int(r.get("version") or 0) == ver), {})
    return {
        "version": ver,
        "ts": meta.get("ts"),
        "chars": len(text),
        "messages": meta.get("messages"),
        "trigger": meta.get("trigger") or "",
        "source": meta.get("source") or "",
        "used_prefix": meta.get("used_prefix"),
        "text": text[:MAX_TEXT_CHARS],
        "truncated": len(text) > MAX_TEXT_CHARS,
    }


def count(data_dir: Any, token: Any) -> int:
    """已留存的版本数（界面显示"留存 N/20"）。"""
    base = _base_dir(data_dir, token)
    if base is None:
        return 0
    try:
        with _lock:
            return len(_load_index(base))
    except Exception:  # noqa: BLE001
        return 0


def clear(data_dir: Any, token: Any) -> bool:
    """清空某个摘要的全部历史（摘要被清空时调用：版本号会重计，旧条目必须一起走）。"""
    base = _base_dir(data_dir, token)
    if base is None:
        return False
    try:
        with _lock:
            for path in list(base.glob("v*.txt")):
                try:
                    path.unlink()
                except OSError:
                    pass
            try:
                _index_path(base).unlink()
            except OSError:
                pass
        return True
    except Exception:  # noqa: BLE001
        return False


#: 一次对比最多回多少行（20k 字正文也不把响应塞爆；超出标 truncated）
MAX_DIFF_LINES = 400
#: 变化点前后各留几行上下文
DIFF_CONTEXT_LINES = 3


def diff_texts(left: Any, right: Any, max_lines: int = MAX_DIFF_LINES,
               context: int = DIFF_CONTEXT_LINES) -> Dict[str, Any]:
    """两段文本的**行级**差异（纯本地计算：不调 LLM、不读文件、不写盘）

    Returns:
        {"lines": [{"kind", "text", "a", "b"}], "added": n, "removed": n, "truncated": bool}
        kind: ctx = 相同（只保留变化点附近那几行）、add = 新增、del = 删除、gap = 省略了若干相同行；
        a / b 是各自文本里的 **1-based** 行号（gap 行没有行号）。
    """
    import difflib

    a_lines = str(left or "").splitlines()
    b_lines = str(right or "").splitlines()
    matcher = difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False)
    try:
        keep = max(1, int(max_lines))
    except (TypeError, ValueError):
        keep = MAX_DIFF_LINES
    try:
        ctx = max(0, int(context))
    except (TypeError, ValueError):
        ctx = DIFF_CONTEXT_LINES

    if a_lines == b_lines:
        # 两版一模一样：不给满屏 ctx，也不造假差异（界面据此显示「两版相同」）
        return {"lines": [], "added": 0, "removed": 0, "truncated": False}

    changed_a: set = set()
    changed_b: set = set()
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            changed_a.update(range(i1, i2))
        if tag in ("replace", "insert"):
            changed_b.update(range(j1, j2))
    keep_a: set = set()
    for idx in changed_a:
        keep_a.update(range(max(0, idx - ctx), min(len(a_lines), idx + ctx + 1)))
    keep_b: set = set()
    for idx in changed_b:
        keep_b.update(range(max(0, idx - ctx), min(len(b_lines), idx + ctx + 1)))

    candidates: List[Dict[str, Any]] = []

    def _gap(skipped: int) -> None:
        candidates.append({"kind": "gap",
                           "text": "…… 省略 %d 行相同内容 ……" % skipped,
                           "a": None, "b": None})

    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            idx = i1
            while idx < i2:
                if idx in keep_a:
                    candidates.append({"kind": "ctx", "text": a_lines[idx],
                                       "a": idx + 1, "b": None})
                    idx += 1
                    continue
                start = idx
                while idx < i2 and idx not in keep_a:
                    idx += 1
                _gap(idx - start)
            continue
        if tag in ("replace", "delete"):
            for k in range(i1, i2):
                candidates.append({"kind": "del", "text": a_lines[k], "a": k + 1, "b": None})
                removed += 1
        if tag in ("replace", "insert"):
            for k in range(j1, j2):
                candidates.append({"kind": "add", "text": b_lines[k], "a": None, "b": k + 1})
                added += 1

    truncated = len(candidates) > keep
    return {"lines": candidates[:keep], "added": added, "removed": removed,
            "truncated": truncated}


def diff_versions(data_dir: Any, token: Any, from_version: Any, to_version: Any,
                  max_lines: int = MAX_DIFF_LINES,
                  context: int = DIFF_CONTEXT_LINES) -> Dict[str, Any]:
    """两个留存版本之间的行级差异（只读；任一侧没留存就如实说 available=false）"""
    left = read(data_dir, token, from_version)
    right = read(data_dir, token, to_version)
    out: Dict[str, Any] = {"available": bool(left and right),
                           "from": _meta_of(left), "to": _meta_of(right),
                           "missing": []}
    if not left:
        out["missing"].append({"side": "from", "version": from_version})
    if not right:
        out["missing"].append({"side": "to", "version": to_version})
    if not out["available"]:
        return out
    out.update(diff_texts(left["text"], right["text"], max_lines=max_lines, context=context))
    return out


def _meta_of(rec: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rec:
        return None
    return {"version": rec.get("version"), "ts": rec.get("ts"), "chars": rec.get("chars"),
            "source": rec.get("source") or "", "trigger": rec.get("trigger") or "",
            "truncated": bool(rec.get("truncated"))}


__all__ = ["MAX_VERSIONS", "PREVIEW_CHARS", "MAX_TEXT_CHARS", "DIR_NAME",
           "MAX_DIFF_LINES", "DIFF_CONTEXT_LINES", "diff_texts", "diff_versions",
           "record", "versions", "read", "count", "clear"]