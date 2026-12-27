# -*- coding: utf-8 -*-
"""会话级 LLM usage 的**持久日志 + 投影**（2026-12-21；对齐 DSH session projection 思路）。

上下文监视器的速度 / token / 缓存 / 费用此前读 `LLMMonitor._records`（进程内环形缓冲）——
记录转出环或服务重启后，历史会话的这些读数全部变成「—」。这里把每次 LLM 交互的 usage
落成**会话目录下只追加的 llm_usage.jsonl**（与 messages.jsonl 同生命周期：删会话即删，
不提交 git），统计一律由「完整日志折叠」得到：重开旧会话 / 翻历史 / 重启后都能重算。

口径（对齐 DSH）：
  · 日志是唯一权威；本模块不做权威派生表，统计每次从日志纯函数折叠（带进程内小缓存，
    以文件 mtime/size + PROJECTION_VERSION 校验，失效即重读）。
  · 价格/节假日不写进日志：折叠时用当前 `utc.bill_cost()` 按事件时间重新计价，
    价目/节假日表更新后历史自动按新口径重算（与 dsh-window-cost 的 stateVersion 重建同义）。
  · 写失败只记日志（best-effort），绝不阻断 LLM 主链路；会话目录不存在 / sid 非法直接跳过
    （避免测试里的合成 session id 在 data/sessions 下建孤儿目录）。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SESSIONS_DIR = _ROOT / "data" / "sessions"
USAGE_FILE_NAME = "llm_usage.jsonl"
# 【2026-12-27 #151】每会话的最近完整 LLM 调用记录（「查看完整请求」的持久回查源）
MONITOR_RECORDS_FILE_NAME = "llm_monitor.jsonl"
EVENT_TYPE = "llm.usage"
EVENT_VERSION = 1
PROJECTION_VERSION = 1

_SID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_CACHE_LOCK = threading.Lock()
_APPEND_LOCK = threading.Lock()
#: path_str -> (mtime_ns, size, version, events)
_EVENT_CACHE: Dict[str, tuple] = {}


def session_file(session_id: str, file_name: str,
                 sessions_dir: Optional[Any] = None) -> Optional[Path]:
    """会话目录下的文件路径；sid 非法返回 None（防 path traversal）。"""
    sid = str(session_id or "").strip()
    if not sid or not _SID_RE.match(sid):
        return None
    base = Path(sessions_dir) if sessions_dir is not None else DEFAULT_SESSIONS_DIR
    return base / sid / str(file_name)


def usage_path(session_id: str, sessions_dir: Optional[Any] = None) -> Optional[Path]:
    """会话 usage 日志路径；sid 非法返回 None（防 path traversal）。"""
    return session_file(session_id, USAGE_FILE_NAME, sessions_dir)


def monitor_records_path(session_id: str, sessions_dir: Optional[Any] = None) -> Optional[Path]:
    """会话完整 LLM 调用记录（最近 N 条）路径；sid 非法返回 None。"""
    return session_file(session_id, MONITOR_RECORDS_FILE_NAME, sessions_dir)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """LLMInteraction（对象）与持久化记录（dict）统一取字段。"""
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def record_from_interaction(interaction: Any) -> Dict[str, Any]:
    """把一条 LLMInteraction 归一成日志事件的数据体（字段名与 LLMInteraction 属性同名）。"""
    return {
        "interaction_id": str(_get(interaction, "id", "") or ""),
        "timestamp": float(_get(interaction, "timestamp", 0.0) or 0.0),
        "source": str(_get(interaction, "source", "") or ""),
        "model": str(_get(interaction, "model", "") or ""),
        "provider": str(_get(interaction, "provider", "") or ""),
        "duration_ms": float(_get(interaction, "duration_ms", 0.0) or 0.0),
        "retries": int(_get(interaction, "retries", 0) or 0),
        "cache_hit": bool(_get(interaction, "cache_hit", False)),
        "usage_available": bool(_get(interaction, "usage_available", False)),
        "usage_prompt_tokens": int(_get(interaction, "usage_prompt_tokens", 0) or 0),
        "usage_completion_tokens": int(_get(interaction, "usage_completion_tokens", 0) or 0),
        "prompt_cache_hit_tokens": int(_get(interaction, "prompt_cache_hit_tokens", 0) or 0),
        "prompt_cache_miss_tokens": int(_get(interaction, "prompt_cache_miss_tokens", 0) or 0),
        "cache_reported": bool(_get(interaction, "cache_reported", False)),
        "reasoning_tokens": int(_get(interaction, "reasoning_tokens", 0) or 0),
        "request_tokens": int(_get(interaction, "request_tokens", 0) or 0),
        "response_tokens": int(_get(interaction, "response_tokens", 0) or 0),
    }


def _invalidate_cache(path: Path) -> None:
    with _CACHE_LOCK:
        _EVENT_CACHE.pop(str(path), None)


def append_record(session_id: str, data: Mapping[str, Any], *,
                  sessions_dir: Optional[Any] = None) -> bool:
    """追加一条 usage 事件（会话目录必须已存在；失败返回 False，不抛）。"""
    try:
        path = usage_path(session_id, sessions_dir)
        if path is None or not path.parent.is_dir():
            return False
        payload = dict(data or {})
        payload.setdefault("interaction_id", "")
        payload["timestamp"] = float(payload.get("timestamp") or 0.0)
        event = {
            "v": EVENT_VERSION,
            "type": EVENT_TYPE,
            "time": payload["timestamp"],
            "time_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(payload["timestamp"])) if payload["timestamp"] > 0 else "",
            "data": payload,
        }
        line = json.dumps(event, ensure_ascii=False, default=str) + "\n"
        with _APPEND_LOCK:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
        _invalidate_cache(path)
        return True
    except Exception as exc:  # noqa: BLE001 持久化旁路不得影响 LLM 主链路
        logger.debug("[session_usage] 追加 usage 失败 sid=%s: %s", session_id, exc)
        return False


def append_interaction(interaction: Any, *, sessions_dir: Optional[Any] = None) -> bool:
    """从 LLMInteraction 持久化一条 usage（best-effort）。"""
    try:
        sid = str(_get(interaction, "session_id", "") or "").strip()
        if not sid:
            return False
        return append_record(sid, record_from_interaction(interaction), sessions_dir=sessions_dir)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[session_usage] 归一/追加失败: %s", exc)
        return False


def read_events(session_id: str, *, sessions_dir: Optional[Any] = None) -> List[Dict[str, Any]]:
    """读会话 usage 事件（坏行跳过；只读缓存按 mtime/size 失效）。"""
    path = usage_path(session_id, sessions_dir)
    if path is None:
        return []
    try:
        st = path.stat()
    except OSError:
        return []
    key = str(path)
    with _CACHE_LOCK:
        cached = _EVENT_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size and cached[2] == PROJECTION_VERSION:
            return list(cached[3])
    events: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("type") == EVENT_TYPE and isinstance(obj.get("data"), dict):
                    events.append(obj)
    except OSError:
        return []
    with _CACHE_LOCK:
        _EVENT_CACHE[key] = (st.st_mtime_ns, st.st_size, PROJECTION_VERSION, list(events))
    return events


def load_records(session_id: str, *, sessions_dir: Optional[Any] = None) -> List[Dict[str, Any]]:
    """把日志事件投影成 record 列表（按 interaction_id 去重；不按时间戳过滤）。"""
    records: List[Dict[str, Any]] = []
    seen = set()
    for event in read_events(session_id, sessions_dir=sessions_dir):
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if not isinstance(data, dict):
            continue
        iid = str(data.get("interaction_id") or "")
        if iid:
            if iid in seen:
                continue
            seen.add(iid)
        records.append(dict(data))
    return records


def import_interactions(interactions: Iterable[Any], *,
                        sessions_dir: Optional[Any] = None) -> int:
    """把已有 LLMInteraction（如重启回填的最近 N 条）补写进会话 usage 日志（幂等）。"""
    grouped: Dict[str, List[Any]] = {}
    for interaction in interactions or ():
        sid = str(_get(interaction, "session_id", "") or "").strip()
        if sid:
            grouped.setdefault(sid, []).append(interaction)
    imported = 0
    for sid, items in grouped.items():
        path = usage_path(sid, sessions_dir)
        if path is None or not path.parent.is_dir():
            continue
        existing = {str(r.get("interaction_id") or "") for r in load_records(sid, sessions_dir=sessions_dir)}
        for interaction in items:
            data = record_from_interaction(interaction)
            iid = str(data.get("interaction_id") or "")
            if iid and iid in existing:
                continue
            if append_record(sid, data, sessions_dir=sessions_dir):
                imported += 1
                if iid:
                    existing.add(iid)
    if imported:
        logger.info("[session_usage] 已回填 %d 条历史 usage 到会话日志", imported)
    return imported


def zero_stats() -> Dict[str, Any]:
    """零样本 stats 的键集（与 compute_usage_stats 非空分支保持兼容）。"""
    return {"total": 0, "total_request_tokens": 0,
            "total_response_tokens": 0, "total_tokens": 0,
            "total_cost_estimate": 0, "estimated_cost_usd": 0.0,
            "estimated_cost": 0.0, "cost_cents": 0.0,
            "cost_by_currency": {},
            "cost_basis": "none", "cost_currency": "",
            "avg_duration_ms": 0, "total_duration_ms": 0, "by_source": {},
            "tok_per_s": 0.0, "cache_hit_tokens": 0,
            "cache_miss_tokens": 0, "cache_reported_calls": 0,
            "cache_hit_ratio": None}


def compute_usage_stats(records: Iterable[Any], since_ts: float = 0.0) -> Dict[str, Any]:
    """从 usage records（LLMInteraction 或日志 dict）折叠出上下文监视器所需的统计。

    语义与原 LLMMonitor.get_stats() 完全一致（键名/口径不改）：
      · token 有 usage 真值用真值（有任一真值记录时全体取 usage 字段）；
      · tok/s = 输出 token / 总耗时；cache_hit_ratio 只按 API 上报过缓存字段的调用；
      · 费用按每条记录的时间戳用当前 utc.bill_cost（含峰谷/节假日）重算，不落盘。
    """
    rows = list(records or ())
    if since_ts and float(since_ts) > 0:
        cutoff = float(since_ts)
        # 取不到时间戳的记录按 0 处理 ⇒ 不计入窗口（原 get_stats 同口径）
        rows = [r for r in rows if float(_get(r, "timestamp", 0.0) or 0.0) >= cutoff]
    total = len(rows)
    if total == 0:
        return zero_stats()
    usage_records = [r for r in rows if _get(r, "usage_available", False)]
    has_usage = bool(usage_records)
    if has_usage:
        total_req_tok = sum(int(_get(r, "usage_prompt_tokens", 0) or 0) for r in rows)
        total_res_tok = sum(int(_get(r, "usage_completion_tokens", 0) or 0) for r in rows)
    else:
        total_req_tok = sum(int(_get(r, "request_tokens", 0) or 0) for r in rows)
        total_res_tok = sum(int(_get(r, "response_tokens", 0) or 0) for r in rows)
    total_dur_ms = sum(float(_get(r, "duration_ms", 0.0) or 0.0) for r in rows)
    avg_dur = total_dur_ms / total
    tok_per_s = (round(total_res_tok / (total_dur_ms / 1000), 1)
                 if total_dur_ms > 0 else 0.0)
    cache_hit_tokens = sum(int(_get(r, "prompt_cache_hit_tokens", 0) or 0) for r in rows)
    cache_miss_tokens = sum(int(_get(r, "prompt_cache_miss_tokens", 0) or 0) for r in rows)
    cache_reported_calls = sum(1 for r in rows if _get(r, "cache_reported", False))
    cache_total = cache_hit_tokens + cache_miss_tokens
    cache_hit_ratio = (round(cache_hit_tokens / cache_total, 4)
                       if cache_total > 0 else None)
    by_source: Dict[str, Dict[str, int]] = {}
    for r in rows:
        s = str(_get(r, "source", "") or "") or "unknown"
        by_source.setdefault(s, {"count": 0, "req_tokens": 0, "res_tokens": 0})
        by_source[s]["count"] += 1
        by_source[s]["req_tokens"] += int(_get(r, "request_tokens", 0) or 0)
        by_source[s]["res_tokens"] += int(_get(r, "response_tokens", 0) or 0)
    cost_by_currency: Dict[str, Dict[str, float]] = {}
    cost_basis = "usage" if has_usage else "estimate"
    try:
        from agent.observability import utc as _utc_cost
    except Exception:  # noqa: BLE001 成本层不可用 → 走估算
        _utc_cost = None
    for _r in rows:
        _usage = bool(_get(_r, "usage_available", False))
        _req = int((_get(_r, "usage_prompt_tokens", 0) if _usage
                    else _get(_r, "request_tokens", 0)) or 0)
        _res = int((_get(_r, "usage_completion_tokens", 0) if _usage
                    else _get(_r, "response_tokens", 0)) or 0)
        _hit = int(_get(_r, "prompt_cache_hit_tokens", 0) or 0) if _usage else 0
        _miss = int(_get(_r, "prompt_cache_miss_tokens", 0) or 0) if _usage else 0
        _model = str(_get(_r, "model", "") or "")
        _ts = float(_get(_r, "timestamp", 0.0) or 0.0)
        _cur, _cents = "", None
        if _utc_cost is not None:
            try:
                _bill = _utc_cost.bill_cost(
                    _model, tokens_in=_req, tokens_out=_res,
                    cache_hit=bool(_get(_r, "cache_hit", False)),
                    prompt_cache_hit_tokens=_hit,
                    prompt_cache_miss_tokens=_miss,
                    ts=_ts if _ts > 0 else None)
                _cur = str(_bill.get("currency") or "USD")
                _cents = float(_bill.get("cost_cents") or 0.0)
            except Exception:  # noqa: BLE001 单条重算失败 → 该条走估算
                _cents = None
        if _cents is None:
            _cur = "USD"
            _cents = (_req * 0.15 + _res * 0.60) / 1_000_000 * 100.0
            if _usage:
                cost_basis = "usage+estimate"
        _bucket = cost_by_currency.setdefault(_cur, {"cost_cents": 0.0, "calls": 0})
        _bucket["cost_cents"] += _cents
        _bucket["calls"] += 1
    primary_currency = ""
    if cost_by_currency:
        primary_currency = max(cost_by_currency.items(),
                               key=lambda _kv: _kv[1]["cost_cents"])[0]
    primary_cents = (cost_by_currency.get(primary_currency, {})
                     .get("cost_cents", 0.0)) if primary_currency else 0.0
    return {
        "total": total,
        "total_request_tokens": total_req_tok,
        "total_response_tokens": total_res_tok,
        "total_tokens": total_req_tok + total_res_tok,
        "avg_duration_ms": round(avg_dur, 1),
        "total_duration_ms": round(total_dur_ms, 1),
        "estimated_cost_usd": round(
            cost_by_currency.get("USD", {}).get("cost_cents", 0.0) / 100.0, 6),
        "estimated_cost": round(primary_cents / 100.0, 6),
        "cost_cents": round(primary_cents, 6),
        "cost_currency": primary_currency or "",
        "cost_by_currency": {
            _k: {"cost_cents": round(_v["cost_cents"], 6),
                 "calls": int(_v["calls"])}
            for _k, _v in sorted(cost_by_currency.items())},
        "cost_basis": cost_basis,
        "by_source": by_source,
        "tok_per_s": tok_per_s,
        "cache_hit_tokens": cache_hit_tokens,
        "cache_miss_tokens": cache_miss_tokens,
        "cache_reported_calls": cache_reported_calls,
        "cache_hit_ratio": cache_hit_ratio,
    }


def session_stats(session_id: str, since_ts: float = 0.0, *,
                  sessions_dir: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """从会话 usage 日志折叠 stats；日志不存在/无有效事件 ⇒ None（调用方回退内存环）。"""
    records = load_records(session_id, sessions_dir=sessions_dir)
    if not records:
        return None
    stats = compute_usage_stats(records, since_ts=since_ts)
    stats["stats_source"] = "session_usage_log"
    stats["log_events"] = len(records)
    return stats


__all__ = [
    "DEFAULT_SESSIONS_DIR", "USAGE_FILE_NAME", "EVENT_TYPE", "EVENT_VERSION",
    "PROJECTION_VERSION", "usage_path", "record_from_interaction",
    "append_record", "append_interaction", "read_events", "load_records",
    "import_interactions", "zero_stats", "compute_usage_stats", "session_stats",
]
