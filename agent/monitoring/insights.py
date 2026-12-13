"""观测摘要（2026-12-12）：把「和昨天比，什么变了」压成一句话的只读事实。

## 为什么需要
观测组六个叶子各自有读数，但打开时没人回答「和昨天比什么变了、我现在该看哪」。
本模块只做三件事：取同源读数 → 按规则判「有没有变化」→ 输出一条带依据的事实。

## 三条纪律（口径 §34）
1. 只引用同名读面：成本读 cost_brake/utc（事件流）、CI 读 data/ci/status.json、
   shadow 读台账 → 与页面下方卡片同源；不自己算第二套数。
2. 默认静默：没有变化不输出；同一 key 在 suppress_hours 内只出现一次
   （状态落 data/monitoring/insight_state.json，删文件即重置）。
3. 不做自由评价：只允许 事实 / 越阈值 / 反例 三类句式；每条都带 basis 与 link。

## 输出
build(leaf) → {ok, leaf, as_of, snapshot_id,
                  items:[{id, level, kind, text, panel, tab, basis, link, external?}]}
  · panel + tab = 这条读数属于**哪个叶子的哪个页签**（前端显示「治理看板 › 成本 ROI」并跳过去）；
  · link = 由 panel+tab 生成的 app 内深链；external = 外部地址（如 GitHub 那次 run）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "observation_insights.yaml"
STATE_PATH = ROOT / "data" / "monitoring" / "insight_state.json"
LOG_PATH = ROOT / "data" / "monitoring" / "insight_log.jsonl"

#: 规则 → 叶子（判据逻辑在下面的 RULE_FUNCS，配置只管参数）
RULE_LEAF: Dict[str, str] = {
    "cost_daily_change": "governance/board",
    "cost_legacy_calls": "governance/board",
    "shadow_counterexample": "governance/board",
    "shadow_ready": "governance/board",
    "ci_latest_failed": "panorama/health",
    "ci_consecutive_red": "panorama/health",
}


# ── 读数（全部 best-effort：取不到 → 缺键，不臆造 0）────────────────

def _cost_metrics() -> Dict[str, Any]:
    from agent.monitoring.cost_brake import cost_daily_view
    from agent.observability import utc as U
    today = cost_daily_view()
    yday = (date.today() - timedelta(days=1)).isoformat()
    row = U.utc_daily(yday)
    return {
        "today_cents": float(today.get("cost_cents") or 0.0),
        "today_currency": str(today.get("cost_currency") or ""),
        "yesterday_cents": float(row.get("cost_cents") or 0.0),
        "yesterday_currency": str(row.get("cost_currency") or ""),
        "legacy_calls": int(today.get("cost_legacy_calls") or 0),
    }


def _deep_link(panel: str, tab: str) -> str:
    """app 内深链：#/workbench?panel=<叶子>&tab=<页签>（与前端 hubTab / hubNav 同一形状）。

    【为什么在这里生成而不是每条规则自己写】规则里手写链接会漂：
    2026-12-13 之前 CI 两条规则把 link 写成 GitHub URL（点「去看」跳出应用），
    成本两条写死 tab=roi，shadow 两条干脆没有 tab。现在统一由 leaf + rule.tab 生成，
    外部地址另放 external（前端渲染成第二个链接「看 CI」）。
    """
    base = "#/workbench?panel=" + quote(str(panel or ""), safe="")
    t = str(tab or "").strip()
    return base + ("&tab=" + quote(t, safe="") if t else "")


def _ci_metrics() -> Dict[str, Any]:
    path = ROOT / "data" / "ci" / "status.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    runs = [r for r in (data.get("runs") or []) if isinstance(r, Mapping)]
    ci = [r for r in runs if str(r.get("workflow") or "").lower() in ("ci.yml", "ci")]
    picked = ci or runs
    picked = sorted(picked, key=lambda r: str(r.get("created_at") or ""), reverse=True)
    conclusions = [str(r.get("conclusion") or "") for r in picked]
    reds = 0
    for c in conclusions:
        if c == "failure":
            reds += 1
        else:
            break
    return {
        "latest_conclusion": conclusions[0] if conclusions else "",
        "latest_url": str(picked[0].get("url") or "") if picked else "",
        "latest_at": str(picked[0].get("created_at") or "") if picked else "",
        "consecutive_failures": reds,
        "synced_at": str(data.get("synced_at") or ""),
    }


def _shadow_metrics() -> Dict[str, Any]:
    from scripts.audit import toolset_budget_shadow_report as R
    rep = R.build_report(14)
    # 【2026-12-13】报告只说"台账够不够"，不回答"闸门现在还是 shadow 吗"。
    #   置 0 之后台账不再增长，但历史行永远满足 ready ⇒ 不读开关的话，
    #   这条摘要会**每天**催一次"可按 §29 置 SHADOW=0"——提醒一件已经做完的事。
    #   读不到开关（异常）给 None：不冒充"已置 0"，保持旧行为（宁可多提醒一次）。
    enabled = None
    try:
        from agent.capregistry.pruning import shadow_enabled as _shadow_enabled
        enabled = bool(_shadow_enabled())
    except Exception:  # noqa: BLE001 读不到开关不影响其它读数
        enabled = None
    return {
        "observations": int(rep.get("observations") or 0),
        "counterexample": int(rep.get("counterexample") or 0),
        "ready": bool(rep.get("ready")),
        "shadow_enabled": enabled,
    }


# ── 规则（每条返回一条事实，或 None）──────────────────────────────

def _rule_cost_change(rule: Mapping[str, Any], m: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    cur, prev = m.get("today_currency"), m.get("yesterday_currency")
    today, yday = float(m.get("today_cents") or 0.0), float(m.get("yesterday_cents") or 0.0)
    # 币种不同不可比（USD 指数 vs CNY 账单）；昨日为 0 时涨幅无意义 ⇒ 不输出
    if not cur or cur != prev or yday <= 0:
        return None
    pct = (today - yday) / yday * 100.0
    if abs(pct) < float(rule.get("threshold_pct") or 30):
        return None
    symbol = "¥" if cur == "CNY" else "$"
    return {
        "kind": "fact",
        "text": "日成本 %s%.4f，较昨日%s %.0f%%（阈值 %.0f%%）" % (
            symbol, today / 100.0, "上升" if pct > 0 else "下降", abs(pct),
            float(rule.get("threshold_pct") or 30)),
        "basis": {"source": "events/cost_daily_view", "window": "今日 vs 昨日",
                  "currency": cur, "today_cents": today, "yesterday_cents": yday},
        "link": "#/workbench?panel=governance/board&tab=roi",
    }


def _rule_cost_legacy(rule: Mapping[str, Any], m: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    n = int(m.get("legacy_calls") or 0)
    if n <= 0:
        return None
    return {
        "kind": "fact",
        "text": "今日有 %d 条旧口径成本事件未计入账单（金额见 cost.correction 修正事件）" % n,
        "basis": {"source": "events/cost_daily_view.cost_legacy_calls", "window": "今日", "count": n},
        "link": "#/workbench?panel=governance/board&tab=roi",
    }


def _rule_shadow_counterexample(rule: Mapping[str, Any], m: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    n = int(m.get("counterexample") or 0)
    if n <= 0:
        return None
    return {
        "kind": "counterexample",
        "text": "shadow 台账近 14 天出现 %d 条反例：预算会裁掉本轮真在用的工具，不可放行" % n,
        "basis": {"source": "data/monitoring/toolset_budget_shadow.jsonl", "window": "14 天", "counterexample": n},
        "link": "#/workbench?panel=governance/board",
    }


def _rule_shadow_ready(rule: Mapping[str, Any], m: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    if not m.get("ready"):
        return None
    # 已经置 0（正式裁剪）⇒ 这条"可放行"的提示过期了：不再催（口径 §29 退出条件已执行）。
    if m.get("shadow_enabled") is False:
        return None
    return {
        "kind": "threshold",
        "text": "shadow 窗口已攒够 %d 轮且反例 0 ⇒ 可按 §29 置 SHADOW=0（no-op）" % int(m.get("observations") or 0),
        "basis": {"source": "shadow 报告", "window": "14 天", "observations": int(m.get("observations") or 0)},
        "link": "#/workbench?panel=governance/board",
    }


def _rule_ci_failed(rule: Mapping[str, Any], m: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    if m.get("latest_conclusion") != "failure":
        return None
    return {
        "kind": "threshold",
        "text": "最近一次 CI 失败（%s）" % (m.get("latest_at") or "时间未知"),
        "basis": {"source": "data/ci/status.json", "latest_at": m.get("latest_at"),
                  "synced_at": m.get("synced_at")},
        # 外部地址（GitHub 那次 run）；app 内深链由 build() 统一生成
        "external": m.get("latest_url") or "",
    }


def _rule_ci_red(rule: Mapping[str, Any], m: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    n = int(m.get("consecutive_failures") or 0)
    if n < 2:
        return None
    return {
        "kind": "threshold",
        "text": "CI 连续 %d 次失败，先看最近一次日志再提交" % n,
        "basis": {"source": "data/ci/status.json", "consecutive_failures": n},
        "external": m.get("latest_url") or "",
    }


RULE_FUNCS = {
    "cost_daily_change": _rule_cost_change,
    "cost_legacy_calls": _rule_cost_legacy,
    "shadow_counterexample": _rule_shadow_counterexample,
    "shadow_ready": _rule_shadow_ready,
    "ci_latest_failed": _rule_ci_failed,
    "ci_consecutive_red": _rule_ci_red,
}


# ── 配置 / 状态 / 输出 ───────────────────────────────────────────

def _load_rules() -> Dict[str, Dict[str, Any]]:
    try:
        import yaml
        data = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
        rules = data.get("rules") if isinstance(data, Mapping) else None
        if isinstance(rules, Mapping):
            return {str(k): dict(v or {}) for k, v in rules.items()}
    except Exception as e:  # noqa: BLE001 配置坏了 ⇒ 用内置默认（空 = 静默，不臆造）
        logger.warning("[insights] 规则表不可用（保持静默）: %s", e)
    return {}


def _load_state(path: Path) -> Dict[str, float]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, Mapping) else {}
    except Exception:  # noqa: BLE001 状态缺失 ⇒ 空（不抑制）
        return {}


def _save_state(path: Path, state: Mapping[str, float]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(dict(state), ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(path))
    except Exception as e:  # noqa: BLE001 状态写失败只影响抑制
        logger.debug("[insights] 抑制状态写入失败: %s", e)


def _emit_log(path: Path, leaf: str, item: Mapping[str, Any], now: float) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"ts": now, "at": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
                           "leaf": leaf, "panel": item.get("panel") or leaf,
                           "tab": item.get("tab") or "", "id": item.get("id"),
                           "level": item.get("level"), "text": item.get("text"),
                           "basis": item.get("basis"), "link": item.get("link"),
                           "external": item.get("external") or ""},
                          ensure_ascii=False, separators=(",", ":"))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception as e:  # noqa: BLE001 回放日志是旁路
        logger.debug("[insights] 回放日志写入失败: %s", e)


#: 历史读取的字节上限（回放日志是 append-only；只读尾部足够回答"最近 24h"）
HISTORY_MAX_BYTES = 2 * 1024 * 1024


def history(leaf: str = "", hours: float = 24.0, limit: int = 100, *,
            now: Optional[float] = None,
            log_path: Optional[Path] = None) -> Dict[str, Any]:
    """最近 N 小时的观测摘要（**只读回放日志**）。

    【与 build() 的分工】build() 是"判变化 + 写抑制状态"（一次提示只弹一次）；
    本函数只读 LOG_PATH，**不读写抑制状态** —— 所以点开历史既不会把下一次提示吃掉，
    也不会因为"已经弹过了"就查不到（这正是加这个入口的原因）。

    leaf 为空 ⇒ 不限叶子（顶栏是全局入口）；hours/limit 由路由层夹紧。
    """
    ts = float(now if now is not None else time.time())
    hours = max(0.0, float(hours))
    limit = max(1, int(limit))
    cutoff = ts - hours * 3600.0
    path = Path(log_path) if log_path else LOG_PATH
    rows: List[Dict[str, Any]] = []
    if path.exists():
        raw = ""
        try:
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - HISTORY_MAX_BYTES))
                raw = fh.read().decode("utf-8", "replace")
        except OSError as e:  # noqa: BLE001 读不到 ⇒ 空历史（页面显示"没有"而不是报错）
            logger.debug("[insights] 历史日志不可读: %s", e)
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            try:
                rts = float(rec.get("ts") or 0)
            except (TypeError, ValueError):
                continue
            if rts < cutoff:
                continue
            if leaf and str(rec.get("leaf") or "") != leaf:
                continue
            rows.append(rec)
    rows.sort(key=lambda r: float(r.get("ts") or 0), reverse=True)
    return {
        "ok": True,
        "leaf": leaf,
        "hours": hours,
        "total": len(rows),
        "truncated": len(rows) > limit,
        "items": rows[:limit],
    }


def build(leaf: str, *, now: Optional[float] = None,
          metrics: Optional[Mapping[str, Any]] = None,
          config_path: Optional[Path] = None,
          state_path: Optional[Path] = None,
          log_path: Optional[Path] = None) -> Dict[str, Any]:
    """某叶子的观测摘要（只读；无变化 ⇒ items 为空）。

    metrics 只在测试里注入（生产一律从真实读面取，避免两套数）。
    """
    ts = float(now if now is not None else time.time())
    rules = _load_rules()
    state_file = Path(state_path) if state_path else STATE_PATH
    log_file = Path(log_path) if log_path else LOG_PATH
    state = _load_state(state_file)
    if config_path is not None:
        # 用例注入：从指定文件读规则（与生产同一格式）
        try:
            import yaml
            data = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
            rules = {str(k): dict(v or {}) for k, v in (data.get("rules") or {}).items()}
        except Exception:  # noqa: BLE001 用例配置坏了 ⇒ 静默
            rules = {}

    m = dict(metrics) if metrics is not None else {}
    if metrics is None:
        for key, getter in (("cost", _cost_metrics), ("ci", _ci_metrics), ("shadow", _shadow_metrics)):
            try:
                m.update(getter())
            except Exception as e:  # noqa: BLE001 单个读面不可用不影响其它规则
                logger.debug("[insights] %s 读数不可用: %s", key, e)

    items = []
    for rid, rule in rules.items():
        if not rule.get("enabled", True):
            continue
        # 叶子以规则表为准（配置可调）；表里没写才回退到内置映射
        if str(rule.get("leaf") or RULE_LEAF.get(rid) or "") != leaf:
            continue
        fn = RULE_FUNCS.get(rid)
        if fn is None:
            continue
        try:
            item = fn(rule, m)
        except Exception as e:  # noqa: BLE001 单条规则异常不影响整页
            logger.debug("[insights] 规则 %s 判定失败: %s", rid, e)
            continue
        if not item:
            continue
        last = state.get(rid, 0.0)
        if ts - last < float(rule.get("suppress_hours") or 0) * 3600.0:
            continue
        state[rid] = ts
        # 归属：叶子（面板）+ 页签，以及由二者生成的 app 内深链。
        # 页签是"叶子的哪个 TAB 有变化"的唯一来源（前端据此显示「治理看板 › 成本 ROI」并跳转）。
        tab = str(rule.get("tab") or "").strip()
        item.update({
            "id": rid,
            "level": str(rule.get("level") or "info"),
            "panel": leaf,
            "tab": tab,
            "link": _deep_link(leaf, tab),
        })
        items.append(item)
        _emit_log(log_file, leaf, item, ts)

    if items:
        _save_state(state_file, state)

    snap = hashlib.sha256(json.dumps(
        {k: m.get(k) for k in sorted(m)}, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:12]
    return {"ok": True, "leaf": leaf, "as_of": datetime.fromtimestamp(ts).isoformat(timespec="seconds"),
            "snapshot_id": snap, "items": items}
