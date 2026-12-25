"""运行中子代理登记表（E2-1「运行中控制」）

【要解决什么】`delegate` 是同步阻塞的：工具/UI 在委派跑起来之后既发现不了它，
也追加不了指令、打断不了。本模块提供**进程内运行期登记表**：

    run_id → RunHandle(subagent, delegation_id, status, rounds, cancel_event, inbox)

写盘只落只读快照（`data/subagent_runs.json`，运行期状态、不提交）；inbox 落
`data/subagent_runs/<run_id>/inbox.jsonl`（append-only）。进程重启即失效——
运行中的 run 本来就不跨重启，这与「让模型看得见正在跑什么」的目标不冲突。

【send 语义】不打断当前轮：消息进 inbox，执行器在**下一轮开始前** drain 成一条
user 消息（与 DSH 同口径；避免半截工具调用）。
【interrupt 语义】协作式：置 `cancel_event`，内部 LLM 执行器在**每轮之间**检查，
结束本轮、保留已产出，status=interrupted。不硬杀线程/进程（会破坏审计与工作区一致性）。
外部 CLI 通道没有逐轮钩子 ⇒ send/interrupt 对它**不生效**（如实标注，不假装支持）。

【开关】`CP_SUBAGENT_CONTROL_ENABLED=0` ⇒ 工具回 `code="disabled"`、路由 404。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from agent.jsonl_history import append_jsonl

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 运行期目录与快照（都在 data/ 下，属运行期状态，不提交）
DEFAULT_ROOT = os.path.join(_REPO_ROOT, "data", "subagent_runs")
DEFAULT_SNAPSHOT_PATH = os.path.join(_REPO_ROOT, "data", "subagent_runs.json")

#: 开关（默认开；=0 关闭）
ENABLED_ENV = "CP_SUBAGENT_CONTROL_ENABLED"

#: 【2026-12-25 P2-4 P0a】运行记录落盘（默认关闭；开时运行历史跨重启可读，不自动恢复）
PERSIST_ENV = "CP_SUBAGENT_PERSIST_ENABLED"

#: 【2026-12-25 P2-4 P0c】命名树深度上限 / 每树运行中并发上限（env 覆盖；默认对齐 DSH）
#:   深度：lead/<name> = 1，lead/<name>/<child> = 2；默认 1 表示只允许主会话直接委派，
#:         子代理再委派子代理会被拒绝（subagent_tree_limit，不排队）。
#:   并发：同一树（路径首段，默认 lead）同时 running 的 run 数，默认 8；超限直接拒绝。
MAX_DEPTH_ENV = "CP_SUBAGENT_MAX_DEPTH"
MAX_ACTIVE_PER_TREE_ENV = "CP_SUBAGENT_MAX_ACTIVE_PER_TREE"
DEFAULT_MAX_DEPTH = 1
DEFAULT_MAX_ACTIVE_PER_TREE = 8
MAX_DEPTH_LIMIT = 8
MAX_ACTIVE_LIMIT = 128

#: 落盘历史保留（秒）：默认 7 天；进程重启后读回的 running 一律标 interrupted
PERSIST_TTL_SECONDS = 7 * 24 * 3600
#: 【2026-12-26 P2-4 收口】保留策略可配置：TTL 天数 + 每树已结束历史条数上限（默认对齐方案稿 7 天 / 200 条）
PERSIST_TTL_DAYS_ENV = "CP_SUBAGENT_PERSIST_TTL_DAYS"
PERSIST_MAX_PER_TREE_ENV = "CP_SUBAGENT_PERSIST_MAX_PER_TREE"
DEFAULT_PERSIST_TTL_DAYS = 7
DEFAULT_PERSIST_MAX_PER_TREE = 200
PERSIST_TTL_DAYS_LIMIT = 365
PERSIST_MAX_PER_TREE_LIMIT = 2000

#: 状态取值（供工具/路由/用例对拍，防口径漂移）
STATUSES = ("running", "done", "interrupted", "failed")

#: last_output 摘要上限（不要把子代理正文灌回父上下文）
LAST_OUTPUT_MAX = 500

#: 单次 drain 上限（一次最多把多少条追加指令塞进下一轮）
DRAIN_LIMIT = 20

#: 已完成 run 在登记表里保留的秒数（列表默认只看 running；快照保留最近若干条）
FINISHED_TTL_SECONDS = 900.0

#: 【P2-4 P1】transcript 脱敏/截断阈值（只存最后若干条摘要，不存密钥/大工具输出）
TRANSCRIPT_STRING_MAX = 500
TRANSCRIPT_LIST_MAX = 20
TRANSCRIPT_DEPTH_MAX = 4
_SECRET_KEY_MARKERS = (
    "api_key", "apikey", "access_key", "access_token", "token", "secret",
    "password", "passwd", "authorization", "cookie", "credential", "private_key",
)


def _is_secret_key(key: Any) -> bool:
    """键名是否像凭据（脱敏用；宁可多遮不可漏遮）。"""
    norm = str(key or "").strip().lower().replace("-", "_")
    return any(marker in norm for marker in _SECRET_KEY_MARKERS)


def sanitize_transcript(value: Any, *, depth: int = 0) -> Any:
    """把任意值脱敏/截断成可落盘的 transcript 值。

    - 键名命中凭据词（api_key/token/secret/password/authorization/...）→ "[REDACTED]"；
    - 字符串截断到 TRANSCRIPT_STRING_MAX 字；列表最多 TRANSCRIPT_LIST_MAX 项；
    - 嵌套深度上限 TRANSCRIPT_DEPTH_MAX；其余类型转字符串再截断。
    """
    if depth > TRANSCRIPT_DEPTH_MAX:
        return "[truncated:depth]"
    if isinstance(value, Mapping):
        out: Dict[str, Any] = {}
        for k, v in list(value.items())[:TRANSCRIPT_LIST_MAX]:
            key = str(k)
            out[key] = "[REDACTED]" if _is_secret_key(key) else sanitize_transcript(v, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [sanitize_transcript(v, depth=depth + 1) for v in list(value)[:TRANSCRIPT_LIST_MAX]]
    if isinstance(value, str):
        if len(value) > TRANSCRIPT_STRING_MAX:
            return value[:TRANSCRIPT_STRING_MAX] + "…[truncated %d chars]" % (len(value) - TRANSCRIPT_STRING_MAX)
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return sanitize_transcript(str(value), depth=depth + 1)


def enabled() -> bool:
    """运行中控制是否开启（`=0/false/off` 关闭；缺省开）"""
    raw = str(os.environ.get(ENABLED_ENV, "") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def persist_enabled() -> bool:
    """运行记录落盘开关（`CP_SUBAGENT_PERSIST_ENABLED=1/true/on` 才开；缺省关）。"""
    raw = str(os.environ.get(PERSIST_ENV, "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _parse_int(raw: str, default: int, lo: int, hi: int) -> int:
    """解析整数：非法/缺省回落默认，越界夹到 [lo, hi]（不让配置写错把功能锁死/放开）。"""
    text = str(raw or "").strip()
    if not text:
        return default
    try:
        value = int(text)
    except (TypeError, ValueError):
        return default
    return max(lo, min(value, hi))


def max_depth() -> int:
    """子代理树深度上限（默认 1；CP_SUBAGENT_MAX_DEPTH 覆盖，夹在 1..8）。

    读取点直接写字面量常量（同文件场景），开关提取器才能解析出真实 env 名；
    经辅助函数的形参间接读取会被归为 dynamic，导致注册表「幽灵开关」判定。
    """
    raw = os.environ.get(MAX_DEPTH_ENV, "")
    return _parse_int(raw, DEFAULT_MAX_DEPTH, 1, MAX_DEPTH_LIMIT)


def max_active_per_tree() -> int:
    """每树同时 running 的 run 上限（默认 8；CP_SUBAGENT_MAX_ACTIVE_PER_TREE 覆盖，夹在 1..128）。"""
    raw = os.environ.get(MAX_ACTIVE_PER_TREE_ENV, "")
    return _parse_int(raw, DEFAULT_MAX_ACTIVE_PER_TREE, 1, MAX_ACTIVE_LIMIT)


def persist_ttl_seconds() -> float:
    """落盘历史保留秒数（CP_SUBAGENT_PERSIST_TTL_DAYS 覆盖；默认 7 天，夹在 1..365 天）。"""
    raw = os.environ.get(PERSIST_TTL_DAYS_ENV, "")
    days = _parse_int(raw, DEFAULT_PERSIST_TTL_DAYS, 1, PERSIST_TTL_DAYS_LIMIT)
    return float(days) * 24.0 * 3600.0


def persist_max_per_tree() -> int:
    """每棵树保留的已结束落盘历史条数上限（CP_SUBAGENT_PERSIST_MAX_PER_TREE 覆盖；默认 200）。"""
    raw = os.environ.get(PERSIST_MAX_PER_TREE_ENV, "")
    return _parse_int(raw, DEFAULT_PERSIST_MAX_PER_TREE, 1, PERSIST_MAX_PER_TREE_LIMIT)


def path_depth(path: str) -> int:
    """命名路径的深度：lead/<name> = 1，lead/<name>/<child> = 2（空路径 0）。"""
    parts = [p for p in str(path or "").split("/") if p]
    return max(0, len(parts) - 1)


def tree_key(path: str) -> str:
    """路径所属的树（首段；默认 lead）——每树并发上限的计数键。"""
    parts = [p for p in str(path or "").split("/") if p]
    return parts[0] if parts else ""


class SubagentTreeLimitError(ValueError):
    """子代理树深度 / 每树并发超限（`code=subagent_tree_limit`；不排队、直接拒绝）。

    kind: "depth" | "concurrency"；current / limit 如实回显，供工具/界面展示。
    """

    code = "subagent_tree_limit"

    def __init__(self, message: str, *, kind: str = "", current: int = 0,
                 limit: int = 0) -> None:
        super().__init__(message)
        self.message = str(message)
        self.kind = str(kind)
        self.current = int(current)
        self.limit = int(limit)


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


@dataclass
class RunHandle:
    """一次正在执行的委派（运行期句柄；不跨进程、不跨重启）"""

    run_id: str
    subagent: str = ""
    delegation_id: str = ""
    started_at: float = field(default_factory=_now)
    status: str = "running"
    rounds: int = 0
    last_output: str = ""
    reason: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)
    inbox_path: str = ""
    persisted: bool = False
    name: str = ""
    path: str = ""
    parent_run_id: str = ""
    depth: int = 0
    #: 【P2-4 P1】冷恢复：本 run 由哪条历史 run 恢复而来；resume_input 仅随 meta 落盘
    resumed_from: str = ""
    resume_input: Dict[str, Any] = field(default_factory=dict)
    transcript_path: str = ""
    _cursor: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def elapsed_s(self) -> float:
        return round(max(0.0, _now() - float(self.started_at)), 1)

    def set_output(self, text: str) -> None:
        """记录最后输出摘要（截断；绝不整段回传）"""
        value = str(text or "").strip()
        self.last_output = value[:LAST_OUTPUT_MAX]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "subagent": self.subagent,
            "delegation_id": self.delegation_id,
            "status": self.status,
            "rounds": int(self.rounds),
            "elapsed_s": self.elapsed_s,
            "started_at": _iso(self.started_at),
            "last_output": self.last_output,
            "reason": self.reason,
            "cancelled": bool(self.cancel_event.is_set()),
            "persisted": bool(self.persisted),
            "name": self.name,
            "path": self.path,
            "parent_run_id": self.parent_run_id,
            "depth": int(self.depth),
            "resumed_from": self.resumed_from,
            "has_resume_input": bool(self.resume_input),
        }


class RunRegistry:
    """进程内运行期登记表（线程安全；写盘只落快照）"""

    def __init__(self, root: str = "", snapshot_path: str = "") -> None:
        self._root = str(root or DEFAULT_ROOT)
        self._snapshot_path = str(snapshot_path or DEFAULT_SNAPSHOT_PATH)
        self._runs: Dict[str, RunHandle] = {}
        self._lock = threading.Lock()
        self._local = threading.local()
        self.load_persisted()

    # ── 生命周期 ──

    def _meta_path(self, run_id: str) -> str:
        return os.path.join(self._root, str(run_id), "meta.json")

    def _write_meta_safe(self, handle: RunHandle) -> None:
        """落盘单条 run meta（失败只告警，不影响委派）；persisted=True 的记录不回写。"""
        if not persist_enabled() or handle.persisted:
            return
        try:
            path = self._meta_path(handle.run_id)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            payload = {"version": 1, "started_at": handle.started_at,
                       "persisted_at": _now(), "record": handle.to_dict()}
            # resume_input 是恢复所需的八要素副本（goal/constraints/… + line/role/model 标识），
            # 只进 meta，不进 list/snapshot 的 record（避免把目标/约束等在列表里扩散）。
            if handle.resume_input:
                payload["resume_input"] = dict(handle.resume_input)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception as e:  # noqa: BLE001
            logger.debug("[RunRegistry] meta 落盘失败（不影响委派）: %s", e)

    def _remove_meta_safe(self, run_id: str) -> None:
        try:
            os.remove(self._meta_path(run_id))
        except OSError:
            pass

    def load_persisted(self) -> int:
        """启动时读回历史 meta（P2-4 P0a；默认关）。

        只恢复**只读历史**：上次进程遗留 running → interrupted，绝不自动重跑；
        读回的 handle 不参与 send/interrupt（工具侧按 persisted 拒绝），inbox 可只读。"""
        if not persist_enabled() or not os.path.isdir(self._root):
            return 0
        count = 0
        try:
            names = sorted(os.listdir(self._root))
        except OSError:
            return 0
        for run_id in names:
            path = self._meta_path(run_id)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                record = raw.get("record") if isinstance(raw, dict) else None
                if not isinstance(record, dict):
                    continue
                status = str(record.get("status") or "done")
                if status == "running":
                    status = "interrupted"
                    record["reason"] = "进程重启：运行中的 run 已标记 interrupted（不自动恢复）"
                started = raw.get("started_at")
                try:
                    started_f = float(started)
                except (TypeError, ValueError):
                    try:
                        started_f = datetime.fromisoformat(str(record.get("started_at") or "")).timestamp()
                    except Exception:  # noqa: BLE001
                        started_f = _now()
                handle = RunHandle(
                    run_id=str(record.get("run_id") or run_id),
                    subagent=str(record.get("subagent") or ""),
                    delegation_id=str(record.get("delegation_id") or ""),
                    started_at=started_f, status=status,
                    rounds=int(record.get("rounds") or 0),
                    last_output=str(record.get("last_output") or ""),
                    reason=str(record.get("reason") or ""),
                    inbox_path=os.path.join(self._root, str(record.get("run_id") or run_id), "inbox.jsonl"),
                    persisted=True,
                    name=str(record.get("name") or record.get("subagent") or ""),
                    path=str(record.get("path") or ""),
                    parent_run_id=str(record.get("parent_run_id") or ""),
                    depth=int(record.get("depth") or 0),
                    resumed_from=str(record.get("resumed_from") or ""),
                    resume_input=(dict(raw.get("resume_input") or {})
                                  if isinstance(raw.get("resume_input"), dict) else {}),
                    transcript_path=os.path.join(self._root, str(record.get("run_id") or run_id),
                                                 "transcript.jsonl"),
                )
                if not handle.path:
                    handle.path = ("lead/" + (handle.name or handle.subagent or handle.run_id))
                if not handle.depth:
                    handle.depth = path_depth(handle.path)
                with self._lock:
                    if handle.run_id not in self._runs:
                        self._runs[handle.run_id] = handle
                        count += 1
            except Exception as e:  # noqa: BLE001 单条损坏跳过，不影响其余历史
                logger.debug("[RunRegistry] 读取历史 meta 失败 %s: %s", run_id, e)
        if count:
            logger.info("[RunRegistry] 已读回 %d 条子代理历史（只读；running 已标 interrupted）", count)
        return count

    def register(self, subagent: str = "", delegation_id: str = "",
                 run_id: str = "", name: str = "",
                 parent_run_id: str = "", resumed_from: str = "",
                 resume_input: Optional[Dict[str, Any]] = None) -> RunHandle:
        """登记一个 run（返回句柄；同名 delegation 已存在则复用）"""
        rid = str(run_id or "").strip() or ("r-" + uuid.uuid4().hex[:12])
        with self._lock:
            existing = self._by_delegation_locked(delegation_id)
            if existing is not None:
                return existing
            parent = self._runs.get(str(parent_run_id or "")) if parent_run_id else None
            if parent is None and not parent_run_id:
                parent = getattr(self._local, "handle", None)
            base = str(name or subagent or "worker").strip() or "worker"
            parent_path = str(getattr(parent, "path", "") or "") if parent is not None else ""
            if parent_path:
                path = parent_path.rstrip("/") + "/" + base
            elif parent is not None:
                path = base
            else:
                path = "lead/" + base
            taken = {str(h.path) for h in self._runs.values() if h.path}
            if path in taken:
                n = 2
                while f"{path}-{n}" in taken:
                    n += 1
                path = f"{path}-{n}"
            depth = path_depth(path)
            # 【P2-4 P0c】深度 / 每树并发上限：超限直接拒绝（不排队）；这里是硬闸，
            # delegate 工具会在创建分身之前用 precheck() 先拦一次（快速失败 + 明确错误码）。
            self._check_limits_locked(path, depth)
            handle = RunHandle(
                run_id=rid,
                subagent=str(subagent or ""),
                delegation_id=str(delegation_id or ""),
                inbox_path=os.path.join(self._root, rid, "inbox.jsonl"),
                name=base,
                path=path,
                parent_run_id=(parent.run_id if parent is not None else ""),
                depth=depth,
                resumed_from=str(resumed_from or ""),
                resume_input=dict(resume_input or {}) if isinstance(resume_input, Mapping) else {},
                transcript_path=os.path.join(self._root, rid, "transcript.jsonl"),
            )
            self._runs[rid] = handle
        self._snapshot_safe()
        self._write_meta_safe(handle)
        return handle

    def ensure(self, delegation_id: str, subagent: str = "",
               name: str = "", parent_run_id: str = "", resumed_from: str = "",
               resume_input: Optional[Dict[str, Any]] = None) -> RunHandle:
        """按 delegation_id 取句柄；没有就登记（执行器咽喉调用这一支）"""
        with self._lock:
            handle = self._by_delegation_locked(delegation_id)
            if handle is not None:
                return handle
        return self.register(subagent=subagent, delegation_id=delegation_id,
                             name=name, parent_run_id=parent_run_id,
                             resumed_from=resumed_from, resume_input=resume_input)

    def get(self, run_id: str) -> Optional[RunHandle]:
        with self._lock:
            return self._runs.get(str(run_id or ""))

    def by_delegation(self, delegation_id: str) -> Optional[RunHandle]:
        with self._lock:
            return self._by_delegation_locked(delegation_id)

    def _check_limits_locked(self, path: str, depth: int) -> None:
        """深度 / 每树并发检查（调用方已持 self._lock）。超限抛 SubagentTreeLimitError。"""
        limit_depth = max_depth()
        if depth > limit_depth:
            raise SubagentTreeLimitError(
                "子代理树深度超限：路径 %s 深度 %d，上限 %d（%s，默认 %d）"
                % (path, depth, limit_depth, MAX_DEPTH_ENV, DEFAULT_MAX_DEPTH),
                kind="depth", current=depth, limit=limit_depth)
        limit_active = max_active_per_tree()
        tree = tree_key(path)
        active = sum(
            1 for h in self._runs.values()
            if h.status == "running" and not h.persisted and tree_key(h.path) == tree
        )
        if active >= limit_active:
            raise SubagentTreeLimitError(
                "子代理树并发超限：树 %s 已有 %d 个运行中，上限 %d（%s，默认 %d）；不排队，请等运行中的结束"
                % (tree, active, limit_active, MAX_ACTIVE_PER_TREE_ENV, DEFAULT_MAX_ACTIVE_PER_TREE),
                kind="concurrency", current=active, limit=limit_active)

    def precheck(self, name: str = "worker", *, parent_run_id: str = "") -> None:
        """按「即将登记的路径」预检深度 / 并发上限（**不登记**；超限抛 SubagentTreeLimitError）。

        给 delegate 工具在创建分身之前调用：配置/上下文都还不该产生副作用时就能拒绝。
        父 run 取显式 parent_run_id，或当前线程绑定（子代理内部再调 delegate）。
        与 register() 共用 _check_limits_locked，口径不会漂。
        """
        with self._lock:
            parent = self._runs.get(str(parent_run_id or "")) if parent_run_id else None
            if parent is None and not parent_run_id:
                parent = getattr(self._local, "handle", None)
            base = str(name or "worker").strip() or "worker"
            parent_path = str(getattr(parent, "path", "") or "") if parent is not None else ""
            if parent_path:
                path = parent_path.rstrip("/") + "/" + base
            elif parent is not None:
                path = base
            else:
                path = "lead/" + base
            self._check_limits_locked(path, path_depth(path))

    def count_resumed_from(self, run_id: str) -> int:
        """以 run_id 为来源的恢复次数（显式 resume 配额；含只读持久历史）。"""
        target = str(run_id or "")
        if not target:
            return 0
        with self._lock:
            return sum(1 for h in self._runs.values() if h.resumed_from == target)

    def by_path(self, path: str) -> Optional[RunHandle]:
        target = str(path or "").strip()
        if not target:
            return None
        with self._lock:
            for handle in self._runs.values():
                if handle.path == target:
                    return handle
        return None

    def _by_delegation_locked(self, delegation_id: str) -> Optional[RunHandle]:
        target = str(delegation_id or "")
        if not target:
            return None
        for handle in self._runs.values():
            if handle.delegation_id == target:
                return handle
        return None

    def finish(self, handle: Optional[RunHandle], status: str = "done",
               reason: str = "") -> None:
        """标记结束（保留在登记表里一段时间供查询；不硬删即不丢证据）"""
        if handle is None:
            return
        handle.status = status if status in STATUSES else "failed"
        handle.reason = str(reason or "")
        self._snapshot_safe()
        self._write_meta_safe(handle)

    def remove(self, run_id: str) -> bool:
        with self._lock:
            removed = self._runs.pop(str(run_id or ""), None) is not None
        if removed and persist_enabled():
            self._remove_meta_safe(str(run_id or ""))
        return removed

    def prune(self, ttl_seconds: float = FINISHED_TTL_SECONDS) -> int:
        """清掉过期或进程重启前遗留的已结束 run（只清已结束的）。

        持久化历史（persisted=True）按 `CP_SUBAGENT_PERSIST_TTL_DAYS`（默认 7 天）过期，
        并按 `CP_SUBAGENT_PERSIST_MAX_PER_TREE`（默认 200）限制每树保留条数（超出的淘汰最旧）。
        """
        now = _now()
        persisted_ttl = persist_ttl_seconds()
        max_per_tree = persist_max_per_tree()
        removed = 0
        with self._lock:
            for rid in list(self._runs):
                handle = self._runs[rid]
                ttl = persisted_ttl if handle.persisted else ttl_seconds
                if handle.status != "running" and now - handle.started_at > ttl:
                    self._runs.pop(rid, None)
                    if handle.persisted:
                        self._remove_meta_safe(rid)
                    removed += 1
            # 每树条数上限：只计已结束的持久化历史；保留最新的 max_per_tree 条
            by_tree: Dict[str, List[RunHandle]] = {}
            for handle in self._runs.values():
                if handle.persisted and handle.status != "running":
                    by_tree.setdefault(tree_key(handle.path), []).append(handle)
            for rows in by_tree.values():
                if len(rows) <= max_per_tree:
                    continue
                rows.sort(key=lambda h: h.started_at, reverse=True)
                for old in rows[max_per_tree:]:
                    self._runs.pop(old.run_id, None)
                    self._remove_meta_safe(old.run_id)
                    removed += 1
        return removed

    # ── 读 ──

    def list_runs(self, status: str = "running", limit: int = 50) -> List[Dict[str, Any]]:
        """列表（最新在前）：status='all' 看全部，否则只留该状态"""
        want = str(status or "running").strip().lower()
        try:
            limit = max(1, min(int(limit), 200))
        except (TypeError, ValueError):
            limit = 50
        with self._lock:
            runs = list(self._runs.values())
        if want not in ("all", "*", ""):
            runs = [h for h in runs if h.status == want]
        runs.sort(key=lambda h: h.started_at, reverse=True)
        return [h.to_dict() for h in runs[:limit]]

    def snapshot(self) -> Dict[str, Any]:
        runs = self.list_runs(status="all", limit=50)
        return {
            "count": len(runs),
            "running": sum(1 for r in runs if r.get("status") == "running"),
            "enabled": enabled(),
            "runs": runs,
            "generated_at": _iso(_now()),
        }

    def _snapshot_safe(self) -> None:
        """落只读快照（失败只告警：登记失败绝不影响委派本身）"""
        try:
            payload = self.snapshot()
            tmp = self._snapshot_path + ".tmp"
            os.makedirs(os.path.dirname(self._snapshot_path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self._snapshot_path)
        except Exception as e:  # noqa: BLE001
            logger.debug("[RunRegistry] 快照写入失败（不影响委派）: %s", e)

    # ── inbox ──

    def append_inbox(self, run_id: str, text: str, *, kind: str = "user",
                     source: str = "") -> Optional[Dict[str, Any]]:
        """追加一条运行中指令（append-only JSONL；失败返回 None，不抛出）"""
        handle = self.get(run_id)
        body = str(text or "").strip()
        if handle is None or not body:
            return None
        row = {
            "run_id": handle.run_id,
            "kind": str(kind or "user"),
            "text": body[:4000],
            "source": str(source or ""),
            "at": _iso(_now()),
        }
        try:
            os.makedirs(os.path.dirname(handle.inbox_path), exist_ok=True)
            ok = append_jsonl(handle.inbox_path, row)
        except Exception as e:  # noqa: BLE001
            logger.warning("[RunRegistry] inbox 写入失败: %s", e)
            ok = False
        return row if ok else None

    def drain_inbox(self, handle: Optional[RunHandle],
                    limit: int = DRAIN_LIMIT) -> List[Dict[str, Any]]:
        """取走尚未消费的指令（游标在进程内；读到多少消费多少）"""
        if handle is None:
            return []
        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = DRAIN_LIMIT
        path = handle.inbox_path
        if not path or not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        except OSError as e:
            logger.debug("[RunRegistry] inbox 读取失败: %s", e)
            return []
        with handle._lock:
            start = handle._cursor
            chunk = lines[start:start + limit]
            handle._cursor = start + len(chunk)
        out: List[Dict[str, Any]] = []
        for line in chunk:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    def inbox(self, run_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """只读查看 inbox 最近 N 条（用于工具/UI 的 inbox 动作，不消费）"""
        handle = self.get(run_id)
        if handle is None or not handle.inbox_path:
            return []
        try:
            with open(handle.inbox_path, "r", encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            return []
        rows: List[Dict[str, Any]] = []
        for line in lines[-max(1, int(limit or 10)):]:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    # ── transcript（【P2-4 P1】脱敏落盘；persist 开关关闭时零写入）──

    def write_transcript(self, handle: Optional[RunHandle],
                         entries: List[Dict[str, Any]]) -> str:
        """把本次委派的 transcript 条目脱敏后原子写盘（persist 关 = 不写）。

        Returns: 写入的路径；未写/失败返回 ""（失败只告警，绝不影响委派）。
        """
        if handle is None or not entries or not persist_enabled():
            return ""
        try:
            path = handle.transcript_path or os.path.join(self._root, handle.run_id, "transcript.jsonl")
            handle.transcript_path = path
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                for entry in entries:
                    row = sanitize_transcript(entry)
                    if not isinstance(row, dict):
                        row = {"value": row}
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            os.replace(tmp, path)
            return path
        except Exception as e:  # noqa: BLE001
            logger.debug("[RunRegistry] transcript 落盘失败（不影响委派）: %s", e)
            return ""

    def read_transcript(self, run_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        """读回某 run 的 transcript 最近 limit 条（没有/损坏返回 []）。"""
        handle = self.get(run_id)
        path = (handle.transcript_path if handle else "") or os.path.join(
            self._root, str(run_id), "transcript.jsonl")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            return []
        try:
            limit = max(1, min(int(limit or 30), 200))
        except (TypeError, ValueError):
            limit = 30
        rows: List[Dict[str, Any]] = []
        for line in lines[-limit:]:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    # ── 线程绑定（执行器在通道调用期间绑定；LLM 循环据此取句柄）──

    def bind_thread(self, handle: Optional[RunHandle]) -> None:
        self._local.handle = handle

    def current(self) -> Optional[RunHandle]:
        return getattr(self._local, "handle", None)

    @contextmanager
    def bound(self, handle: Optional[RunHandle]) -> Iterator[None]:
        previous = self.current()
        self.bind_thread(handle)
        try:
            yield
        finally:
            self.bind_thread(previous)


#: 进程级单例（执行器绑定、工具与路由读写同一份）
run_registry = RunRegistry()


def current_run() -> Optional[RunHandle]:
    """当前线程正在执行的 run（无则 None）"""
    try:
        return run_registry.current()
    except Exception:  # noqa: BLE001
        return None


__all__ = [
    "RunHandle", "RunRegistry", "run_registry", "current_run",
    "STATUSES", "ENABLED_ENV", "LAST_OUTPUT_MAX", "DRAIN_LIMIT", "enabled",
    "PERSIST_ENV", "persist_enabled", "MAX_DEPTH_ENV", "MAX_ACTIVE_PER_TREE_ENV",
    "SubagentTreeLimitError", "max_depth", "max_active_per_tree", "path_depth", "tree_key",
    "sanitize_transcript",
]
