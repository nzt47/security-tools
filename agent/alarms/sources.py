"""消息中心 · 平台来源（A 档四类 + B 档四类）—— 只读，产出"候选告警行"

【为什么需要这一层】消息中心此前只接"安全/规则"类告警（rule./health./unit./ci./scheduler./
channel./probe.），而**平台自己跑的事**（自主运行收尾、后台任务失败、零 token 作业待处理、
P5 每日零差异报告）只能靠人去翻日志。本轮把四类已有落盘接进来，统一走 alarms store：

  notify        logs/notifications.jsonl                       notify 工具的本地台账（warn/error）
  background    data/async_tasks.jsonl                         后台任务的最终态（failed）
  zero_token    data/maintenance/zero_token_pending.json        零 token 维护作业的待处理项
  p5            data/session_events/_shadow_daily.json          P5 逐日报告的"有差异/缺报"

B 档（2026-12-03）再补四类**告知型**来源（只提醒，不做裁决）：
  approval      data/approval_records.jsonl                     待审批（24h 内新挂、排除对话内弹窗）
  feedback      data/feedback/feedback.db                       反馈中心 status=pending（只读打开）
  subagent      data/subagent_runs.json                         子代理 run 失败（近 6 小时启动）
  compression   agent/context/compaction_log.py（进程内事件环）  压缩失败（每会话最新一条）

【不易】四条硬约束：
1. **只读、不埋点**：四类都是既有文件，读不到就"没有候选"，绝不因为读失败而编一条告警
   （读失败与"没问题"必须分开：本模块返回 None 表示"源不可用"，由 collector 走 keep 语义）。
2. **不加新 env**：开关与最小严重度落 data/alarms_sources.json（运行期文件，gitignored）。
   默认全开 + 最小 warning（info 级噪音默认不进铃铛）。
3. **裁决动作不进消息中心**（口径 §3.6/§11.45.4）：这里只做"告知"，审批/认领/解除类动作不在此列。
4. **去重键稳定**：同一件事重复出现必须折叠成一条（notify 用内容 sha1 前 12 位；后台任务用
   task_id；P5 用日期），否则采集线程每轮都会把同一条再报一次。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

#: 仓库根：本文件在 agent/alarms/ 下 ⇒ 上溯三层
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 开关与最小严重度（运行期文件；不进 git）
CONFIG_PATH = os.path.join(_REPO_ROOT, "data", "alarms_sources.json")

#: 各来源的落盘位置（只读）
NOTIFY_LOG = os.path.join(_REPO_ROOT, "logs", "notifications.jsonl")
ASYNC_TASKS = os.path.join(_REPO_ROOT, "data", "async_tasks.jsonl")
ZERO_TOKEN = os.path.join(_REPO_ROOT, "data", "maintenance", "zero_token_pending.json")
P5_DAILY = os.path.join(_REPO_ROOT, "data", "session_events", "_shadow_daily.json")
#: B 档（2026-12-03）新增的四类既有落盘
APPROVAL_RECORDS = os.path.join(_REPO_ROOT, "data", "approval_records.jsonl")
#: 内置默认（用于判定 APPROVAL_RECORDS 是否被显式覆盖）
_DEFAULT_APPROVAL_RECORDS = APPROVAL_RECORDS


def _display_path(path: str) -> str:
    """给告警 detail 用的路径：仓库内用相对路径，仓外保留绝对路径。"""
    try:
        rel = os.path.relpath(path, _REPO_ROOT)
    except (TypeError, ValueError):
        return str(path)
    return rel.replace(chr(92), "/") if not rel.startswith("..") else str(path).replace(chr(92), "/")


def _approval_records_path() -> str:
    """审批台账路径 —— 与审批流同一解析（APPROVAL_RECORDS_PATH 优先）。

    【为什么不能写死 data/approval_records.jsonl】2026-12-12 实伤：本机 .env 把
    APPROVAL_RECORDS_PATH 指到 agent/data/approval_records.jsonl，服务端（含审批收件箱 /
    工具闸门）读写的是那一份；而本模块写死仓库默认路径 ⇒ 消息中心报「有 1 条待审批」，
    收件箱里永远看不到（写侧与读侧不是同一个文件）。

    提醒必须与收件箱同一个真源：提醒没有可执行对象就是幽灵待办。
    未配置该 env 时保持旧行为（也兼容单测 monkeypatch APPROVAL_RECORDS）。
    """
    if APPROVAL_RECORDS != _DEFAULT_APPROVAL_RECORDS:
        return APPROVAL_RECORDS  # 显式覆盖优先（单测隔离 / 调用方指定）
    raw = str(os.environ.get("APPROVAL_RECORDS_PATH", "") or "").strip()
    if not raw:
        return APPROVAL_RECORDS
    try:
        from agent.skills_mgmt.approval import _env_records_path
        return str(_env_records_path())
    except Exception as e:  # noqa: BLE001 解析失败 ⇒ 退回默认（旧行为）
        logger.debug("[alarms] 审批台账路径解析失败，按默认: %s", e)
        return APPROVAL_RECORDS
FEEDBACK_DB = os.path.join(_REPO_ROOT, "data", "feedback", "feedback.db")
SUBAGENT_RUNS = os.path.join(_REPO_ROOT, "data", "subagent_runs.json")

#: 审批提醒只看最近多少秒内新挂的单（更早的去审批收件箱看，消息中心不重复提醒）
APPROVAL_FRESH_SEC = 24 * 3600
#: 审批台账只扫尾部多少行（提醒只关心最近，历史待办不在本读面）
APPROVAL_SCAN_LINES = 800
#: 反馈待处理最多报多少条（更早的仍在反馈中心里）
FEEDBACK_MAX_ROWS = 50
#: 反馈库只读打开的等待上限（秒）：写锁瞬时，等不到就按源不可用 keep）
FEEDBACK_OPEN_TIMEOUT_SEC = 2.0
#: 子代理失败只看最近多少秒内启动的 run（快照不跨进程，太旧的不再报）
SUBAGENT_LOOKBACK_SEC = 6 * 3600
#: 压缩失败只看最近多少秒内的事件（进程内事件环，重启即空）
COMPRESSION_LOOKBACK_SEC = 6 * 3600
#: 压缩失败最多报多少个会话
COMPRESSION_MAX_SESSIONS = 20

#: 严重度序（与 store.SEVERITIES 同序；本模块不 import store 以保持叶子依赖）
_SEVERITY_RANK = {"info": 1, "warning": 2, "critical": 3}
SEVERITY_IDS = ("info", "warning", "critical")

#: 候选行 key 前缀（collector 的 keep 语义按前缀对齐）
KEY_PREFIX = "ops."

#: notify 台账只看最近多少行（台账 5000+ 行时不必全读；本轮是"最近发生了什么"）
NOTIFY_SCAN_LINES = 400
#: 只把最近多少条 warn/error 变成候选（更早的历史已经看过，不该每轮重报）
NOTIFY_MAX_ROWS = 30
#: 后台任务只扫尾部多少行
BACKGROUND_SCAN_LINES = 300
#: P5 报告只看最近多少天
P5_LOOKBACK_DAYS = 7


@dataclass(frozen=True)
class SourceSpec:
    """一个来源的元信息（前端"来源开关"直接渲染这张表）"""

    id: str
    label: str
    description: str
    #: 缺省最小严重度（低于它的候选不上报）
    min_severity: str = "warning"


SOURCES: Tuple[SourceSpec, ...] = (
    SourceSpec("notify", "自主运行通知",
               "notify 工具写下的本地台账（logs/notifications.jsonl）；只有 warn/error 进铃铛"),
    SourceSpec("background", "后台任务失败",
               "后台任务（/api/background/tasks）最终态 failed 的条目"),
    SourceSpec("zero_token", "零 token 维护作业",
               "非空闲时排队、空闲自动补跑（18:00 后强制）；排队项见 data/maintenance/zero_token_pending.json"),
    SourceSpec("p5", "P5 每日零差异报告",
               "逐日报告的差异条目；缺失当天的报告也提示（读 data/session_events/_shadow_daily.json）"),
    SourceSpec("approval", "审批待办（只提醒）",
               "审批流里 pending_review 的待办（24 小时内新挂的）；这里只提醒，不提供批准/驳回动作"),
    SourceSpec("feedback", "反馈待处理",
               "反馈中心 status=pending 的条目（读 data/feedback/feedback.db，只读）"),
    SourceSpec("subagent", "子代理运行失败",
               "运行中控制登记表的快照里 status=failed 的 run（近 6 小时启动的）"),
    SourceSpec("compression", "上下文压缩失败",
               "本进程压缩事件环里最近未成功的压缩（进程重启后清空，不伪造历史）"),
)

SOURCE_IDS: Tuple[str, ...] = tuple(s.id for s in SOURCES)


def default_config() -> Dict[str, Dict[str, Any]]:
    return {s.id: {"enabled": True, "min_severity": s.min_severity} for s in SOURCES}


def load_config() -> Dict[str, Dict[str, Any]]:
    """读开关配置（坏文件/缺字段一律回落缺省，绝不让消息中心因为配置坏了而空掉）"""
    cfg = default_config()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError):
        return cfg
    if not isinstance(raw, Mapping):
        return cfg
    for sid in SOURCE_IDS:
        item = raw.get(sid)
        if not isinstance(item, Mapping):
            continue
        enabled = item.get("enabled")
        if isinstance(enabled, bool):
            cfg[sid]["enabled"] = enabled
        sev = str(item.get("min_severity") or "").strip().lower()
        if sev in SEVERITY_IDS:
            cfg[sid]["min_severity"] = sev
    return cfg


def save_config(patch: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """合并写回配置（只认四个已知来源与三个严重度；未知键忽略，不报错）"""
    cfg = load_config()
    for sid in SOURCE_IDS:
        item = patch.get(sid)
        if not isinstance(item, Mapping):
            continue
        enabled = item.get("enabled")
        if isinstance(enabled, bool):
            cfg[sid]["enabled"] = enabled
        sev = str(item.get("min_severity") or "").strip().lower()
        if sev in SEVERITY_IDS:
            cfg[sid]["min_severity"] = sev
    try:
        parent = os.path.dirname(CONFIG_PATH)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(cfg, handle, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, CONFIG_PATH)
    except OSError as exc:
        logger.warning("消息中心：来源配置写失败（仅内存生效）: %s", exc)
    return cfg


def describe() -> List[Dict[str, Any]]:
    """来源清单 + 当前开关（前端"来源"区直接用）"""
    cfg = load_config()
    return [{
        "id": s.id,
        "label": s.label,
        "description": s.description,
        "enabled": bool(cfg[s.id]["enabled"]),
        "min_severity": cfg[s.id]["min_severity"],
        "default_min_severity": s.min_severity,
    } for s in SOURCES]


# ════════════════════════════════════════════════════════════
#  读：四个来源 → 候选行
# ════════════════════════════════════════════════════════════


def _read_tail(path: str, limit: int) -> Optional[List[Dict[str, Any]]]:
    """读 JSONL 尾部（文件不存在 ⇒ 空列表；读失败 ⇒ None 表示"源不可用"）"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return []  # 还没有台账 = 没发生过，不是错误
    if size <= 0:
        return []
    try:
        with open(path, "rb") as handle:
            window = 256 * 1024
            start = max(0, size - window)
            if start:
                handle.seek(start)
            blob = handle.read()
    except OSError as exc:
        logger.warning("消息中心：读 %s 失败: %s", path, exc)
        return None
    lines = blob.decode("utf-8", errors="replace").splitlines()
    if start:
        lines = lines[1:]  # 首行大概率是半行
    rows: List[Dict[str, Any]] = []
    for line in lines[-max(1, int(limit)):]:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _load_json(path: str) -> Optional[Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return None  # 文件不存在 = 该来源还没有产出
    except ValueError as exc:
        logger.warning("消息中心：%s 不是合法 JSON: %s", path, exc)
        return None


def _digest(*parts: str) -> str:
    joined = "\u0001".join(parts)
    return hashlib.sha1(joined.encode("utf-8", errors="replace")).hexdigest()[:12]


def _age_seconds(text: Any) -> Optional[float]:
    """ISO 时间戳 → 距今多少秒（解析失败返回 None，绝不猜）。

    台账里两种写法都有（带 Z / 带偏移 / 本地无时区），无时区按本地解释 —— 与
    replay 的 timestamp 归一同一口径（口径 §7：不把「本地无时区」当成 UTC）。
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.astimezone()
    return max(0.0, datetime.now(timezone.utc).timestamp() - ts.timestamp())


def notify_rows() -> Optional[List[Dict[str, Any]]]:
    rows = _read_tail(NOTIFY_LOG, NOTIFY_SCAN_LINES)
    if rows is None:
        return None
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        level = str(row.get("level") or "info").strip().lower()
        if level not in ("warn", "warning", "error"):
            continue
        title = str(row.get("title") or "").strip()[:160] or "（无标题）"
        message = str(row.get("message") or "").strip()
        tool = str(row.get("tool") or row.get("source") or "").strip()
        digest = _digest(level, title, message)
        out[digest] = {
            "key": KEY_PREFIX + "notify." + digest,
            "kind": "notify",
            "severity": "critical" if level == "error" else "warning",
            "title": "[自主运行] " + title,
            "detail": message[:400],
            "subject": tool[:80],
            "source": NOTIFY_LOG.replace(_REPO_ROOT + os.sep, "").replace(os.sep, "/"),
        }
    # 同一件事重复出现必须折叠成一条（键即内容指纹）
    return list(out.values())[-NOTIFY_MAX_ROWS:]


def background_rows() -> Optional[List[Dict[str, Any]]]:
    rows = _read_tail(ASYNC_TASKS, BACKGROUND_SCAN_LINES)
    if rows is None:
        return None
    latest: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        tid = str(row.get("task_id") or row.get("id") or "").strip()
        if tid:
            latest[tid] = row  # 同 task_id 最新一条胜（任务状态会变）
    out: List[Dict[str, Any]] = []
    for tid, row in latest.items():
        status = str(row.get("status") or row.get("state") or "").strip().lower()
        if status not in ("failed", "error", "timeout"):
            continue
        out.append({
            "key": KEY_PREFIX + "background." + tid,
            "kind": "background",
            "severity": "warning",
            "title": "[后台任务] " + (str(row.get("name") or row.get("kind") or tid))[:120] + " 失败",
            "detail": str(row.get("error") or row.get("message") or "")[:400],
            "subject": tid[:80],
            "source": "data/async_tasks.jsonl",
        })
    return out


def zero_token_rows() -> Optional[List[Dict[str, Any]]]:
    data = _load_json(ZERO_TOKEN)
    if data is None:
        return None
    if not isinstance(data, Mapping):
        return None
    keys = data.get("keys")
    if not isinstance(keys, list) or not keys:
        return []
    date = str(data.get("date") or "").strip()
    return [{
        "key": KEY_PREFIX + "zero_token.pending",
        "kind": "zero_token",
        "severity": "warning",
        # 【口径】这是**排队**，不是"等人救火"：run_job 到点不空闲就排队，drain_pending 每 10 分钟
        # 空闲补跑、18:00（FALLBACK_HOUR）后强制。旧文案「待人工处理」会让人以为必须手动点一下。
        "title": "[维护作业] %d 项零 token 作业排队中（空闲自动补跑，18:00 后强制）" % len(keys),
        "detail": ("作业：" + "、".join(str(k) for k in keys[:12])
                   + "｜要立刻跑：治理与运营 → 调度 → 对应「维护·…」行「立即执行」")[:400],
        "subject": date[:40],
        "source": "data/maintenance/zero_token_pending.json",
    }]


def p5_rows() -> Optional[List[Dict[str, Any]]]:
    data = _load_json(P5_DAILY)
    if data is None:
        return None
    if not isinstance(data, Mapping):
        return None
    days = data.get("days")
    if not isinstance(days, Mapping) or not days:
        return []
    out: List[Dict[str, Any]] = []
    for date in sorted(str(d) for d in days)[-P5_LOOKBACK_DAYS:]:
        entry = days.get(date)
        if not isinstance(entry, Mapping):
            continue
        diff = entry.get("diff")
        if not isinstance(diff, Mapping) or not diff:
            continue
        out.append({
            "key": KEY_PREFIX + "p5." + date,
            "kind": "p5",
            "severity": "critical",
            "title": "[P5 报告] %s 有 %d 个会话对拍不一致" % (date, len(diff)),
            "detail": "、".join(str(k) for k in list(diff)[:12])[:400],
            "subject": date,
            "source": "data/session_events/_shadow_daily.json",
        })
    return out




def approval_rows() -> Optional[List[Dict[str, Any]]]:
    """审批待办（只提醒）：最近 24h 新挂、且不在对话内弹窗里的 pending_review。

    【为什么聚合一条】这是提醒，不是待办列表：逐条上报会让消息中心变成第二个
    审批收件箱（口径 §3.6/§12：裁决动作不进消息中心）。
    【为什么排除 inline_chat】对话内审批已经在对话框里弹过（审批面标记
    payload.origin=inline_chat），再提醒一次等于重复打扰。
    """
    path = _approval_records_path()
    rows = _read_tail(path, APPROVAL_SCAN_LINES)
    if rows is None:
        return []  # 台账还没生成 = 从没有待办
    fresh: List[Dict[str, Any]] = []
    for row in rows:
        if str(row.get("state") or "") != "pending_review":
            continue
        payload = row.get("payload")
        if isinstance(payload, Mapping) and str(payload.get("origin") or "") == "inline_chat":
            continue
        age = _age_seconds(row.get("created_at"))
        if age is None or age > APPROVAL_FRESH_SEC:
            continue
        fresh.append(row)
    if not fresh:
        return []
    kinds: Dict[str, int] = {}
    for row in fresh:
        name = str(row.get("object_type") or "unknown")
        kinds[name] = kinds.get(name, 0) + 1
    oldest = max((_age_seconds(r.get("created_at")) or 0.0) for r in fresh)
    detail = "、".join("%s×%d" % (k, v) for k, v in sorted(kinds.items()))
    detail += "｜最长已等 %.0f 分钟｜去审批收件箱处理（这里只提醒，不做裁决）" % (oldest / 60.0)
    return [{
        "key": KEY_PREFIX + "approval.pending",
        "kind": "approval",
        "severity": "warning",
        "title": "[待审批] %d 条待办（24 小时内新挂）" % len(fresh),
        "detail": detail[:400],
        "subject": "approval",
        # 写真实读面（含 .env 覆盖后的路径），别再让人以为来源恒为 data/...
        "source": _display_path(path),
    }]


def feedback_rows() -> Optional[List[Dict[str, Any]]]:
    """反馈待处理：status=pending 的反馈（只读 sqlite，不建表、不写库）。

    【为什么不复用 FeedbackManager】它会 initialize()（CREATE TABLE IF NOT EXISTS）
    并用可写连接；报警采集每 60s 跑一轮，读面必须是**只读**的：这里用
    file:...?mode=ro 打开，库不在 = 还没人提过反馈（返回空），打不开 = 源不可用。
    """
    if not os.path.exists(FEEDBACK_DB):
        return []
    try:
        uri = Path(FEEDBACK_DB).as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=FEEDBACK_OPEN_TIMEOUT_SEC)
        try:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(
                "SELECT id, feedback_id, feedback_type, comment, created_at "
                "FROM feedback WHERE status = 'pending' "
                "ORDER BY created_at DESC LIMIT ?",
                (FEEDBACK_MAX_ROWS,),
            )
            rows = cur.fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        logger.warning("消息中心：读反馈库失败（%s）", type(exc).__name__)
        return None
    out: List[Dict[str, Any]] = []
    for row in rows:
        fid = str(row["feedback_id"] or row["id"] or "").strip()
        if not fid:
            continue
        comment = str(row["comment"] or "").strip()
        out.append({
            "key": KEY_PREFIX + "feedback." + fid,
            "kind": "feedback",
            "severity": "warning",
            "title": "[反馈待处理] %s #%s" % (str(row["feedback_type"] or "feedback"), fid),
            "detail": (comment or "（无备注）")[:400],
            "subject": fid[:80],
            "source": "data/feedback/feedback.db",
        })
    return out


def subagent_rows() -> Optional[List[Dict[str, Any]]]:
    """子代理运行失败：登记表快照里 status=failed 的 run（近 6 小时启动的）。

    【为什么只看 failed】done / interrupted 是正常终态（interrupted = 人主动打断，
    不是故障）；快照不跨进程，「太旧的 failed」不再每轮重报（否则同一行永远 firing）。
    """
    data = _load_json(SUBAGENT_RUNS)
    if data is None:
        return None
    if not isinstance(data, Mapping):
        return None
    runs = data.get("runs")
    if not isinstance(runs, list):
        return None
    out: List[Dict[str, Any]] = []
    for run in runs:
        if not isinstance(run, Mapping):
            continue
        if str(run.get("status") or "").lower() != "failed":
            continue
        age = _age_seconds(run.get("started_at"))
        if age is None or age > SUBAGENT_LOOKBACK_SEC:
            continue
        rid = str(run.get("run_id") or run.get("delegation_id") or "").strip()
        if not rid:
            continue
        name = str(run.get("subagent") or run.get("delegation_id") or rid)
        reason = str(run.get("reason") or "").strip()
        detail = (reason or str(run.get("last_output") or "").strip())[:400]
        out.append({
            "key": KEY_PREFIX + "subagent." + rid,
            "kind": "subagent",
            "severity": "warning",
            "title": "[子代理] %s 运行失败" % name[:120],
            "detail": detail or "（没有错误文本）",
            "subject": rid[:80],
            "source": "data/subagent_runs.json",
        })
    return out


def compression_rows() -> Optional[List[Dict[str, Any]]]:
    """上下文压缩失败：本进程事件环里最近未成功的压缩（每会话一条）。

    【事件语义】compaction_log 是纯内存环（口径 §7），进程重启即空 —— 这里返回空
    表示「重启后没有新事件」，告警详情必须如实标注，界面不许把它说成「已恢复」。
    """
    try:
        from agent.context import compaction_log  # noqa: PLC0415 只在需要时拉进来
    except Exception:  # noqa: BLE001
        return None
    try:
        events = compaction_log.recent_failures(
            within_sec=COMPRESSION_LOOKBACK_SEC, limit=COMPRESSION_MAX_SESSIONS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("消息中心：读压缩事件环失败（%s）", type(exc).__name__)
        return None
    out: List[Dict[str, Any]] = []
    for event in events:
        sid = str(event.get("session_id") or "").strip() or "unknown"
        reason = str(event.get("reason") or "error")
        label = compaction_log.REASONS.get(reason, reason)
        out.append({
            "key": KEY_PREFIX + "compression." + sid,
            "kind": "compression",
            "severity": "warning",
            "title": "[压缩失败] 会话 %s 最近一次压缩未成功" % sid[:40],
            "detail": ("%s｜触发=%s｜消息 %s 条｜事件型：进程重启后不再显示"
                       % (label, event.get("trigger") or "auto", event.get("messages") or 0))[:400],
            "subject": sid[:80],
            "source": "agent/context/compaction_log.py",
        })
    return out


#: 来源 id → 读取函数（顺序即 describe() 的顺序）
_READERS = {
    "notify": notify_rows,
    "background": background_rows,
    "zero_token": zero_token_rows,
    "p5": p5_rows,
    "approval": approval_rows,
    "feedback": feedback_rows,
    "subagent": subagent_rows,
    "compression": compression_rows,
}


def read_rows(cfg: Optional[Mapping[str, Mapping[str, Any]]] = None
              ) -> Tuple[List[Dict[str, Any]], List[str]]:
    """跑一轮平台来源：返回 (候选行, 不可用来源 id 列表)

    - 关闭的来源**不读**（省 IO），它的旧告警由 collector 走 keep 语义保留；
    - 读失败（None）的来源也进 unusable，同样走 keep（不能把"读不到"当成"已恢复"）；
    - 低于 min_severity 的候选丢弃（默认 warning ⇒ info 不进铃铛）。
    """
    conf = dict(cfg or load_config())
    rows: List[Dict[str, Any]] = []
    unusable: List[str] = []
    for sid, reader in _READERS.items():
        item = conf.get(sid) or {}
        if not bool(item.get("enabled", True)):
            unusable.append(sid)  # 关闭 = 不读不判恢复
            continue
        try:
            produced = reader()
        except Exception as exc:  # noqa: BLE001 单源异常不中断其它来源
            logger.warning("消息中心：来源 %s 读取失败（%s）", sid, type(exc).__name__)
            unusable.append(sid)
            continue
        if produced is None:
            unusable.append(sid)
            continue
        min_rank = _SEVERITY_RANK.get(str(item.get("min_severity") or "warning"), 2)
        for row in produced:
            if _SEVERITY_RANK.get(str(row.get("severity")), 2) >= min_rank:
                rows.append(row)
    return rows, unusable


def keep_keys(unusable: Iterable[str], firing_keys: Iterable[str]) -> List[str]:
    """不可用/已关闭来源的既有告警键（collector 用它们做 keep）"""
    prefixes = tuple(KEY_PREFIX + str(sid) + "." for sid in unusable)
    if not prefixes:
        return []
    return [k for k in firing_keys if k.startswith(prefixes)]
