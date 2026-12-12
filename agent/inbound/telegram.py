# -*- coding: utf-8 -*-
"""Telegram 长轮询入站（2026-12-12 inbound-message-channel，最小切片）。

【它是什么】外部的人可以用 Telegram 主动发消息进来，拿到**只读问答**的回复。
没有公网入口：用 Bot API 的 getUpdates 长轮询（出站 HTTPS），不需要 webhook。

【为什么是"只读"】入口不在本机、身份只有 Telegram user_id ⇒ 只能"问"。
本条通道**不允许**触发写动作 / 审批 / 交互式提问，执行层由
`agent/inbound/readonly.py` 的 ContextVar + `agent.tools.call()` 闸门强制
（不是靠提示词"请勿写入"）。

【配置（4 个 env，已登记设置中心，B/C 级）】
  · CP_INBOUND_TELEGRAM_ENABLED    1/true/yes/on 才启动（默认关）
  · CP_INBOUND_TELEGRAM_BOT_TOKEN  Bot API token（C 级密钥；**绝不打印/进日志**）
  · CP_INBOUND_TELEGRAM_ALLOW      白名单：逗号分隔，`user:<id>` / `chat:<id>`
                                   / 裸 `<id>`（裸 id = 同时进两边）。空 = 谁都不许
  · CP_INBOUND_TELEGRAM_RATE       同一 chat 的最小处理间隔（秒，默认 1.0）

【纪律】
  · token 只在构造 URL 时出现；异常只记 `type(exc).__name__`（HTTPError 的
    str 会带完整 URL ⇒ 带 token），绝不 `str(exc)`、绝不 `exc_info`。
  · 白名单为空 ⇒ 一条都不处理（fail-closed），不是"没配就等于全放"。
  · 每条消息都进审计 `inbound.telegram.message`（含被拒/被限流的原因）。
  · 每个 chat_id **固定映射**一个会话 `sess_tg_<chat_id>`（meta.source=telegram），
    不新建会话、不串到别的会话；对话读的是这个会话自己的上下文。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple

from . import readonly as _readonly

logger = logging.getLogger(__name__)

# 【为什么不写 ENV_* 常量】四个键名在 load_config() 里是**字面量**（scripts/scan_settings.py
#   只认 os.environ.get 的字面量/同文件常量），而 ENV_TOKEN = "..." 这种写法会被
#   scripts/scan_sensitive_regex.py 的 HARDCODED_TOKEN 规则判成"硬编码令牌"
#   （2026-12-12 CI 实红：常量名里带令牌字样 + 值是一串大写键名）。键名只写一次，
#   冲突自然消失；要改键名就改 load_config + settings registry 两处。

#: Bot API token 形状（`<bot_id>:<35 位>`）。**只做形状校验**，不联网验活。
_TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")

#: 同一 chat 的最小处理间隔默认值（"每秒 1 条"）
DEFAULT_MIN_INTERVAL_SEC = 1.0

#: 长轮询挂起时长（秒）；Telegram 允许 1-50
DEFAULT_LONG_POLL_SEC = 25

#: Telegram 单条消息上限 4096 字符，留余量
MAX_REPLY_CHARS = 3800

#: 审计动作名（外部可见口径，别改）
AUDIT_ACTION = "inbound.telegram.message"

#: 连续拉取失败时的退避台阶（秒）——网络不可达时别每秒重试刷日志。
#: 真机实测（2026-12-12）：本机 DNS 能解析 api.telegram.org，但 TCP/TLS 连不上
#: （出站被阻断）⇒ 不配代理时每轮都会失败，必须**可见且不刷屏**。
_BACKOFF_STEPS = (5.0, 10.0, 20.0, 30.0, 60.0)


def backoff_delay(consecutive_errors: int) -> float:
    """第 n 次连续失败后的等待秒数（n<=0 取第一档）。"""
    idx = min(max(int(consecutive_errors), 1), len(_BACKOFF_STEPS)) - 1
    return _BACKOFF_STEPS[idx]


def _flag(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _seconds(value: Any, default: float) -> float:
    try:
        got = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    if got != got or got < 0:  # NaN / 负数
        return default
    return got


def parse_allow(raw: Any) -> Tuple[FrozenSet[int], FrozenSet[int]]:
    """解析白名单 ⇒ (user_ids, chat_ids)。

    支持 `user:123` / `u:123` / `chat:-100456` / `c:-100456` / 裸 `123`。
    非法片段跳过（不抛）——一条写错的 id 不该让整条通道起不来，
    但"一个都没解析出来"会让白名单为空 ⇒ 全部拒绝（fail-closed）。
    """
    users: set = set()
    chats: set = set()
    text = str(raw or "")
    for part in re.split(r"[,\s;]+", text):
        item = part.strip()
        if not item:
            continue
        kind = "both"
        body = item
        if ":" in item:
            head, _, tail = item.partition(":")
            head = head.strip().lower()
            body = tail.strip()
            if head in {"user", "u", "from"}:
                kind = "user"
            elif head in {"chat", "c", "group"}:
                kind = "chat"
            else:
                continue  # 未知前缀 ⇒ 丢弃（不猜）
        try:
            ident = int(body)
        except (TypeError, ValueError):
            continue
        if kind in {"user", "both"}:
            users.add(ident)
        if kind in {"chat", "both"}:
            chats.add(ident)
    return frozenset(users), frozenset(chats)


@dataclass(frozen=True)
class TelegramConfig:
    """不可变配置快照（改 env 后要重启才生效，与 settings registry 的 needs_restart 一致）。"""

    enabled: bool = False
    token: str = ""
    allow_users: FrozenSet[int] = frozenset()
    allow_chats: FrozenSet[int] = frozenset()
    min_interval_sec: float = DEFAULT_MIN_INTERVAL_SEC
    long_poll_sec: int = DEFAULT_LONG_POLL_SEC
    #: 未启用的原因（只含**枚举值**，不含任何配置内容）
    reason: str = ""

    @property
    def has_whitelist(self) -> bool:
        return bool(self.allow_users or self.allow_chats)

    def is_allowed(self, user_id: Any, chat_id: Any) -> bool:
        """user 或 chat 任一命中白名单即可（两边都配时是"或"关系，见模块 docstring）。"""
        if not self.has_whitelist:
            return False
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            uid = None
        try:
            cid = int(chat_id)
        except (TypeError, ValueError):
            cid = None
        if uid is not None and uid in self.allow_users:
            return True
        if cid is not None and cid in self.allow_chats:
            return True
        return False

    def public(self) -> Dict[str, Any]:
        """可外传的读数（**不含 token**）。"""
        return {
            "enabled": self.enabled,
            "reason": self.reason,
            "allow_users": len(self.allow_users),
            "allow_chats": len(self.allow_chats),
            "min_interval_sec": self.min_interval_sec,
            "long_poll_sec": self.long_poll_sec,
            "token_configured": bool(self.token),
        }


def _build_config(enabled_raw: Any, token_raw: Any, allow_raw: Any,
                  rate_raw: Any) -> TelegramConfig:
    """由四个原始串构造配置（纯函数，便于用例直接喂值）。"""
    users, chats = parse_allow(allow_raw)
    rate = _seconds(rate_raw, DEFAULT_MIN_INTERVAL_SEC)
    token = str(token_raw or "").strip()
    enabled = _flag(enabled_raw)

    reason = ""
    if not enabled:
        reason = "disabled"
    elif not token:
        reason = "token_missing"
    elif not _TOKEN_RE.match(token):
        # 注意：这里**不能**把 token 拼进 reason/日志
        reason = "token_invalid"
    elif not (users or chats):
        reason = "whitelist_empty"
    return TelegramConfig(
        enabled=(reason == ""),
        token=token if reason == "" else "",
        allow_users=users,
        allow_chats=chats,
        min_interval_sec=rate,
        reason=reason,
    )


def load_config(environ: Optional[Mapping[str, str]] = None) -> TelegramConfig:
    """从环境读配置并**校验**（形状不对 ⇒ 关闭，绝不带病启动）。

    【为什么逐键写 os.environ.get 字面量】scripts/scan_settings.py 只认「os 环境访问」
    与已知读取助手；把四个键塞给一个局部 dict 再 .get() 会被判成动态家族
    （口径 §19 的同类实伤：局部变量叫 env 再 .get() ⇒ 抽出未登记开关名）。
    逐键字面量既让缺口守卫看得见，也让"改了键名忘改注册表"当场红。
    """
    if environ is None:
        enabled_raw = os.environ.get("CP_INBOUND_TELEGRAM_ENABLED", "")
        token_raw = os.environ.get("CP_INBOUND_TELEGRAM_BOT_TOKEN", "")
        allow_raw = os.environ.get("CP_INBOUND_TELEGRAM_ALLOW", "")
        rate_raw = os.environ.get("CP_INBOUND_TELEGRAM_RATE", "")
    else:
        # 测试/调用方显式传映射：参数名叫 environ ⇒ 扫描器按 WSGI environ 排除（不误报开关）
        enabled_raw = environ.get("CP_INBOUND_TELEGRAM_ENABLED", "")
        token_raw = environ.get("CP_INBOUND_TELEGRAM_BOT_TOKEN", "")
        allow_raw = environ.get("CP_INBOUND_TELEGRAM_ALLOW", "")
        rate_raw = environ.get("CP_INBOUND_TELEGRAM_RATE", "")
    return _build_config(enabled_raw, token_raw, allow_raw, rate_raw)


class RateLimiter:
    """按 key 的最小间隔限流（单调时钟，不回拨）。"""

    def __init__(self, min_interval: float, clock: Callable[[], float] = time.monotonic):
        self._min = max(0.0, float(min_interval))
        self._clock = clock
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, key: Any) -> bool:
        k = str(key)
        now = float(self._clock())
        with self._lock:
            last = self._last.get(k)
            if last is not None and 0.0 <= (now - last) < self._min:
                return False
            self._last[k] = now
            return True


def session_id_for_chat(chat_id: Any) -> str:
    """chat_id ⇒ 固定会话 id（负号换成 m，避免看起来像"减法"）。"""
    return "sess_tg_%s" % str(chat_id).strip().replace("-", "m")


class HttpTransport:
    """最小 Bot API 客户端（urllib；无第三方依赖）。异常原文**不外传**。"""

    def __init__(self, token: str, timeout: float = 10.0):
        self._token = token
        self._timeout = timeout

    def __call__(self, method: str, params: Optional[Dict[str, Any]] = None,
                 timeout: Optional[float] = None) -> Dict[str, Any]:
        url = "https://api.telegram.org/bot%s/%s" % (self._token, method)
        data = urllib.parse.urlencode(params or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data)
        # HTTPError 的 str 带完整 URL（含 token）⇒ 绝不 str(exc)
        with urllib.request.urlopen(req, timeout=timeout or self._timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
        try:
            doc = json.loads(body)
        except ValueError:
            return {"ok": False, "description": "bad_json"}
        return doc if isinstance(doc, dict) else {"ok": False, "description": "bad_shape"}


def _audit(status: str, payload: Dict[str, Any]) -> None:
    """写审计（best-effort：审计坏了不影响对话）。"""
    try:
        from agent.audit import audit
        audit.record(
            AUDIT_ACTION,
            actor="telegram:%s" % payload.get("user_id", ""),
            subject="chat:%s" % payload.get("chat_id", ""),
            payload=payload,
            source="agent",
            status=status,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[inbound] 审计写入失败: %s", type(exc).__name__)


class TelegramInbound:
    """一条长轮询通道：拉消息 → 白名单 → 限流 → 只读回合 → 回复。"""

    def __init__(self, config: TelegramConfig,
                 chat_fn: Callable[[str, str], str],
                 *,
                 transport: Optional[Callable[..., Dict[str, Any]]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 audit_fn: Optional[Callable[[str, Dict[str, Any]], None]] = None):
        self._cfg = config
        self._chat = chat_fn
        self._transport = transport or HttpTransport(config.token)
        self._limiter = RateLimiter(config.min_interval_sec, clock=clock)
        self._audit = audit_fn or _audit
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._offset = 0
        self._lock = threading.Lock()
        self.counters: Dict[str, int] = {
            "poll_ok": 0, "poll_err": 0, "handled": 0,
            "blocked": 0, "rate_limited": 0, "replied": 0, "reply_err": 0,
        }

    # ── 单条消息 ────────────────────────────────────────────
    def handle_update(self, update: Any) -> str:
        """处理一条 update，返回结果枚举（测试用）。"""
        msg = (update or {}).get("message") if isinstance(update, dict) else None
        if not isinstance(msg, dict):
            return "ignored"
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        frm = msg.get("from") if isinstance(msg.get("from"), dict) else {}
        chat_id = chat.get("id")
        user_id = frm.get("id")
        text = str(msg.get("text") or "").strip()
        base = {
            "chat_id": chat_id,
            "user_id": user_id,
            "update_id": (update or {}).get("update_id"),
            "text_len": len(text),
            "source": "telegram",
        }

        if not self._cfg.is_allowed(user_id, chat_id):
            with self._lock:
                self.counters["blocked"] += 1
            self._audit("blocked", dict(base, reason="not_in_whitelist"))
            return "blocked"

        if not text:
            self._audit("ignored", dict(base, reason="empty_text"))
            return "ignored"

        if not self._limiter.allow(chat_id):
            with self._lock:
                self.counters["rate_limited"] += 1
            self._audit("blocked", dict(base, reason="rate_limited"))
            return "rate_limited"

        session_id = session_id_for_chat(chat_id)
        with self._lock:
            self.counters["handled"] += 1
        # 【只读上下文在这里挂】不是让 chat_fn 自己记得挂：任何入站回合都必须是只读的，
        # 入口统一挂、finally 统一复位（线程复用，漏复位会串到下一轮/下一条消息）。
        token = _readonly.set_read_only(True)
        try:
            reply = self._chat(session_id, text)
        except Exception as exc:  # noqa: BLE001 回合失败只回固定文案
            logger.error("[inbound] 回合失败: %s", type(exc).__name__)
            self._audit("failed", dict(base, session_id=session_id, reason="chat_failed"))
            self._send(chat_id, "（处理出错，详见服务日志）")
            return "chat_failed"
        finally:
            _readonly.reset_read_only(token)

        reply = str(reply or "").strip() or "（空回复）"
        ok = self._send(chat_id, reply)
        with self._lock:
            self.counters["replied" if ok else "reply_err"] += 1
        self._audit("ok" if ok else "reply_failed",
                    dict(base, session_id=session_id, reply_len=len(reply)))
        return "ok" if ok else "reply_failed"

    def _send(self, chat_id: Any, text: str) -> bool:
        body = text if len(text) <= MAX_REPLY_CHARS else text[:MAX_REPLY_CHARS] + "…（已截断）"
        try:
            resp = self._transport("sendMessage", {"chat_id": chat_id, "text": body})
        except Exception as exc:  # noqa: BLE001 只记类名（异常原文含 token）
            logger.warning("[inbound] sendMessage 失败: %s", type(exc).__name__)
            return False
        if not isinstance(resp, dict) or not resp.get("ok"):
            logger.warning("[inbound] sendMessage 被拒: %s", str((resp or {}).get("description") or "")[:80])
            return False
        return True

    # ── 轮询 ────────────────────────────────────────────────
    def run_once(self) -> int:
        """拉一次 getUpdates（长轮询会阻塞到有新消息/超时），处理其中的消息。"""
        params = {
            "offset": self._offset,
            "timeout": int(self._cfg.long_poll_sec),
            "allowed_updates": json.dumps(["message"]),
        }
        try:
            resp = self._transport("getUpdates", params,
                                   timeout=float(self._cfg.long_poll_sec) + 10.0)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.counters["poll_err"] += 1
            logger.warning("[inbound] getUpdates 失败: %s", type(exc).__name__)
            return 0
        if not isinstance(resp, dict) or not resp.get("ok"):
            with self._lock:
                self.counters["poll_err"] += 1
            logger.warning("[inbound] getUpdates 被拒: %s",
                           str((resp or {}).get("description") or "")[:80])
            return 0
        with self._lock:
            self.counters["poll_ok"] += 1
        handled = 0
        for upd in (resp.get("result") or []):
            if not isinstance(upd, dict):
                continue
            try:
                self._offset = max(self._offset, int(upd.get("update_id") or 0) + 1)
            except (TypeError, ValueError):
                pass
            try:
                self.handle_update(upd)
            except Exception as exc:  # noqa: BLE001 单条失败不影响后续
                logger.warning("[inbound] 单条处理异常: %s", type(exc).__name__)
            handled += 1
        return handled

    def _loop(self) -> None:
        logger.info("[inbound] Telegram 长轮询已启动（chat 白名单 %d / user 白名单 %d）",
                    len(self._cfg.allow_chats), len(self._cfg.allow_users))
        errors = 0
        while not self._stop.is_set():
            before = self.counters.get("poll_err", 0)
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001 线程不能死
                logger.error("[inbound] 轮询循环异常: %s", type(exc).__name__)
            if self.counters.get("poll_err", 0) > before:
                errors += 1
                if errors == 1:
                    # 只提示一次：具体原因在 run_once 的日志里（异常类名），这里给**处置办法**。
                    logger.warning(
                        "[inbound] Telegram 拉取失败：本机可能无法直连 api.telegram.org"
                        "（DNS 通但 TCP 不通时，配 HTTPS_PROXY 即可——urllib 自动读取环境变量）；"
                        "已按 5s→60s 退避重试，不刷屏")
                self._stop.wait(backoff_delay(errors))
            else:
                errors = 0
        logger.info("[inbound] Telegram 长轮询已停止")

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="inbound-telegram",
                                        daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None

    def status(self) -> Dict[str, Any]:
        with self._lock:
            counters = dict(self.counters)
        return {
            "config": self._cfg.public(),
            "running": bool(self._thread is not None and self._thread.is_alive()),
            "counters": counters,
        }


# ── 进程内单例（由 plugins/inbound_telegram.py 的 maybe_start 启动）──────────
_POLLER: Optional[TelegramInbound] = None
_POLLER_LOCK = threading.Lock()


def start(config: Optional[TelegramConfig] = None,
          chat_fn: Optional[Callable[[str, str], str]] = None,
          **kwargs: Any) -> Optional[TelegramInbound]:
    """按配置启动轮询；未启用/配置无效 ⇒ 返回 None（并**只说原因枚举**）。"""
    global _POLLER
    cfg = config or load_config()
    if not cfg.enabled:
        logger.info("[inbound] Telegram 入站未启用：%s", cfg.reason or "disabled")
        return None
    if chat_fn is None:
        logger.warning("[inbound] 缺少 chat_fn，拒绝启动（不做无后端的轮询）")
        return None
    with _POLLER_LOCK:
        if _POLLER is not None and _POLLER.status()["running"]:
            return _POLLER
        _POLLER = TelegramInbound(cfg, chat_fn, **kwargs)
        _POLLER.start()
        return _POLLER


def stop(timeout: float = 5.0) -> None:
    global _POLLER
    with _POLLER_LOCK:
        poller, _POLLER = _POLLER, None
    if poller is not None:
        poller.stop(timeout=timeout)


def status() -> Dict[str, Any]:
    """只读状态（没有启动时也返回配置读数，便于排查"为什么没起来"）。"""
    poller = _POLLER
    if poller is None:
        return {"running": False, "config": load_config().public(), "counters": {}}
    return poller.status()


__all__ = [
    "AUDIT_ACTION",
    "DEFAULT_MIN_INTERVAL_SEC",
    "HttpTransport",
    "RateLimiter",
    "TelegramConfig",
    "TelegramInbound",
    "load_config",
    "parse_allow",
    "session_id_for_chat",
    "start",
    "status",
    "stop",
]
