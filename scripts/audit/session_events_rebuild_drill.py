#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P5 / E5-1 Phase D 放行演练：兼容副本重建 + 回滚可执行性（只读，不碰生产）

设计稿：docs/plan/2026-11-30-p5-phase-d-设计.md §6 放行判据里的第 3、4 条：

  3. 重建演练：删副本 → 导出 → 与备份逐行 diff 为 0（在副本备份上做，不在生产上演练）；
  4. 回滚演练：COMPAT 回 append、READ 回 shadow，对话与面板无感。

为什么现在就能做：这两条不依赖 30 天时间锁，而且能提前把「看起来一样、其实行序不同」
那类问题暴露出来（shadow 报告只在会话被加载时才累进数据，冷会话永远不出现在里面）。

做法（全程沙盒，生产副本只读）：

  备份 → 从事件派生（与读者同序：seq 升序）→ 写重建副本 → 与备份逐行比
  然后：READ / WRITE / COMPAT 三个开关的回退路径逐条断言（纯函数级，不改后端进程）

沙盒目录默认 data/session_events/_drills/<时间戳>/（运行期，不进 git）。
每一个写路径都登记下来，跑完核对「全部落在沙盒内」；跑到沙盒外 ⇒ isolation.ok = false。

用法::

    python scripts/audit/session_events_rebuild_drill.py              # 全量演练，给人看
    python scripts/audit/session_events_rebuild_drill.py --json       # 机器可读
    python scripts/audit/session_events_rebuild_drill.py --sid sess_x # 只演练一个会话
    python scripts/audit/session_events_rebuild_drill.py --soft       # 永远退出 0（观察用）

退出码：0 = 演练通过（可比会话全 clean 且回滚检查全过）；1 = 有差异/有检查未过；2 = 环境错误。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:  # 允许从任意目录直接运行
    sys.path.insert(0, ROOT)

# 差异分类（与设计稿 §5「可解释差异」一一对应）
KIND_COUNT = "count"            # 行数不一致（事件少写/多写）
KIND_ORDER = "order_same_ts"    # 内容同批、顺序不同（历史投影按 (ts,id) 排序所致）
KIND_CONTENT = "content"        # role/content/timestamp 有实质差异
KIND_FIELDS = "fields"          # 三要素一致、其余字段不同（工具步骤等被丢）

SEMANTIC_KEYS: Tuple[str, ...] = ("role", "content", "timestamp")
MAX_SAMPLE = 3
MAX_FIELD_CHARS = 40
DRILL_DIRNAME = "_drills"
REPORT_NAME = "_drill_report.json"
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_ENV = 2


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def fingerprint(path: Path) -> Dict[str, Any]:
    """文件指纹（读不到就是空指纹，不抛）"""
    try:
        st = path.stat()
    except OSError:
        return {"exists": False, "size": 0, "mtime_ns": 0, "sha256": ""}
    return {"exists": True, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
            "sha256": _sha256(path)}


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    """读 jsonl（坏行忽略，与事件读取同一宽容度）"""
    out: List[Dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _sem(rec: Dict[str, Any]) -> Tuple[str, ...]:
    """语义三要素（与 shadow_compare 同判据）"""
    return tuple(str(rec.get(key) or "") for key in SEMANTIC_KEYS)


def _brief(rec: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key in SEMANTIC_KEYS:
        value = str(rec.get(key) or "")
        out[key] = value if len(value) <= MAX_FIELD_CHARS else value[:MAX_FIELD_CHARS] + "..."
    return out


def _full(rec: Dict[str, Any]) -> str:
    """整对象的规范序列化（用来判"三要素相同但其余字段被丢"）"""
    return json.dumps(rec, ensure_ascii=False, sort_keys=True)


def compare_rows(original: List[Dict[str, Any]], derived: List[Dict[str, Any]]) -> Dict[str, Any]:
    """逐行比「备份副本」与「重建副本」，返回分类 + 前几处样本

    【为什么先判行数】行数不同时逐行比没有意义，会误导成「到处都不一样」。
    【为什么用语义多重集区分顺序与内容】同一批内容换了顺序 ⇒ 多重集相等；
    真正的字段差异 ⇒ 多重集不等。这样「同秒对顺序」不会被当成内容损坏。
    """
    if len(original) != len(derived):
        return {
            "kind": KIND_COUNT,
            "mismatched": abs(len(original) - len(derived)),
            "rows_original": len(original),
            "rows_derived": len(derived),
            "first": {"index": min(len(original), len(derived)), "reason": "count"},
            "samples": [],
        }
    diff_indexes = [i for i, (a, b) in enumerate(zip(original, derived)) if _sem(a) != _sem(b)]
    if not diff_indexes:
        # 三要素一致还不够：工具步骤/推理等其余字段被丢也是"副本不等于原文件"，
        # 但只报字段名，不把正文抄进报告。
        field_indexes = [i for i, (a, b) in enumerate(zip(original, derived)) if _full(a) != _full(b)]
        if not field_indexes:
            return {"kind": None, "mismatched": 0, "rows_original": len(original),
                    "rows_derived": len(derived), "first": None, "samples": []}
        keys = sorted({key for i in field_indexes
                       for key in set(original[i]) | set(derived[i])
                       if original[i].get(key) != derived[i].get(key)})
        return {"kind": KIND_FIELDS, "mismatched": len(field_indexes),
                "rows_original": len(original), "rows_derived": len(derived),
                "first": {"index": field_indexes[0], "reason": "、".join(keys)},
                "samples": [{"index": field_indexes[0], "expected": {"字段": "、".join(keys)},
                             "actual": {"字段": "、".join(keys)}}]}
    same_multiset = sorted(_sem(r) for r in original) == sorted(_sem(r) for r in derived)
    same_ts = all(str(original[i].get("timestamp") or "") == str(derived[i].get("timestamp") or "")
                  for i in diff_indexes)
    kind = KIND_ORDER if (same_multiset and same_ts) else KIND_CONTENT
    samples = [{"index": i,
                "expected": _brief(original[i]),
                "actual": _brief(derived[i])} for i in diff_indexes[:MAX_SAMPLE]]
    return {"kind": kind, "mismatched": len(diff_indexes),
            "rows_original": len(original), "rows_derived": len(derived),
            "first": {"index": diff_indexes[0], "reason": kind}, "samples": samples}


def derive_rows(session_id: str, events_dir: Path) -> List[Dict[str, Any]]:
    """从事件派生消息（复用读者的唯一实现，保证演练与线上同序）"""
    from agent import session_events

    return session_events.messages_from_events(session_id, events_dir)


def write_rebuilt(path: Path, rows: List[Dict[str, Any]], writes: List[str]) -> int:
    """写重建副本（原子：先 tmp 再 replace；与线上行格式一致，逐行可 diff）"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.tmp")
    payload = "".join(json.dumps(row, ensure_ascii=False) + chr(10) for row in rows)
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, path)
    writes.append(str(path))
    return len(payload.encode("utf-8"))


def drill_session(session_id: str, events_dir: Path, sessions_dir: Path,
                  out_dir: Path, writes: List[str]) -> Dict[str, Any]:
    """单个会话的重建演练：备份 → 派生 → 重建 → 逐行比（生产副本只读）"""
    source = sessions_dir / session_id / "messages.jsonl"
    rebuilt_path = out_dir / session_id / "messages.jsonl"
    row: Dict[str, Any] = {
        "sid": session_id,
        "status": "clean",
        "events_rows": 0,
        "messages_rows": 0,
        "mismatched": 0,
        "first": None,
        "samples": [],
        "rebuilt_bytes": 0,
        "backup": None,
        "rebuilt": str(rebuilt_path),
    }
    # 【顺序很重要】先读源、再备份、最后才写重建：否则 --out 指到会话目录时会
    # 用派生结果覆盖生产副本，再把它当"原文件"读回来 ⇒ 恒 clean（自证）。
    if _same_path(rebuilt_path, source):
        row["status"] = "sandbox_overlap"
        row["first"] = {"index": 0, "reason": "重建路径与会话副本重合（拒绝演练）"}
        return row
    rows = derive_rows(session_id, events_dir)
    row["events_rows"] = len(rows)
    if not source.exists():
        # 事件在、副本不在：不是差异，是「这条会话现在只能从事件读」
        row["rebuilt_bytes"] = write_rebuilt(rebuilt_path, rows, writes)
        row["status"] = "events_only"
        return row
    original = read_jsonl(source)
    row["messages_rows"] = len(original)
    backup_path = out_dir / session_id / "messages.backup.jsonl"
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_bytes(source.read_bytes())
    writes.append(str(backup_path))
    row["backup"] = str(backup_path)
    row["rebuilt_bytes"] = write_rebuilt(rebuilt_path, rows, writes)
    result = compare_rows(original, rows)
    row.update(result)
    row["status"] = result["kind"] or "clean"
    return row


def _set_env(values: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
    """临时改 env，返回可还原的快照"""
    saved = {key: os.environ.get(key) for key in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    return saved


def _restore_env(saved: Dict[str, Optional[str]]) -> None:
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def rollback_checks() -> Dict[str, Any]:
    """回滚可执行性：READ / WRITE / COMPAT 的回退路径逐条断言（进程内，不改后端、不写文件）"""
    from agent import session_events as se

    checks: List[Dict[str, Any]] = []

    def add(name: str, expected: Any, actual: Any, note: str = "") -> None:
        checks.append({"name": name, "expected": expected, "actual": actual,
                       "ok": expected == actual, "note": note})

    saved = _set_env({se.READ_ENV: None, se.READ_SESSIONS_ENV: None, se.WRITE_ENV: None})
    # 白名单文件（2027-01-02 起存在）会与 env 合并；本检查要验证「无白名单」路径，
    # 临时指向一个不存在的文件，结束还原。
    saved_wl_file = se.READ_SESSIONS_FILE
    se.READ_SESSIONS_FILE = (Path(os.environ.get("TEMP") or ".") / "_no_such_p5_whitelist.txt")
    try:
        add("READ 默认 off", "off", se.read_mode())
        _set_env({se.READ_ENV: "shadow"})
        add("READ=shadow 生效（回滚第一档）", "shadow", se.read_mode())
        add("shadow 档对任意会话生效", "shadow", se.read_mode_for("sess_drill"))
        _set_env({se.READ_ENV: "events", se.READ_SESSIONS_ENV: None})
        add("events 档无白名单 ⇒ 名单外回落 off", "off", se.read_mode_for("sess_drill"))
        _set_env({se.READ_SESSIONS_ENV: "sess_drill"})
        add("events 档白名单内生效", "events", se.read_mode_for("sess_drill"))
        add("events 档白名单外回落 off", "off", se.read_mode_for("sess_other"))
        _set_env({se.READ_ENV: "bogus"})
        add("READ 拼错回落 off（不赌默认）", "off", se.read_mode())
        _set_env({se.WRITE_ENV: None})
        add("WRITE 默认关", False, se.write_enabled())
        _set_env({se.WRITE_ENV: "1"})
        add("WRITE=1 双写", True, se.write_enabled())
        _set_env({se.WRITE_ENV: "0"})
        add("WRITE=0 立刻停双写（事件保留）", False, se.write_enabled())
        add("非法会话 id 不产生事件路径（穿越被拒）", None, se.events_path("../etc/passwd"))
        add("无事件会话派生为空（调用方回落 messages）", [],
            se.messages_from_events("sess_never_had_events", Path(os.environ.get("TEMP") or ".")))
    finally:
        se.READ_SESSIONS_FILE = saved_wl_file
        _restore_env(saved)
    compat = os.environ.get("CP_SESSION_EVENTS_COMPAT")
    checks.append({"name": "COMPAT=append 回旧写入（D2 开关）", "expected": "append",
                   "actual": compat, "ok": None,
                   "note": "D2 未实现：设计稿 §4 D2 才引入 CP_SESSION_EVENTS_COMPAT，这条等 D2 再演练"})
    failed = [c["name"] for c in checks if c["ok"] is False]
    pending = [c["name"] for c in checks if c["ok"] is None]
    return {"checks": checks, "ok": not failed, "failed": failed, "pending": pending}


def collect_sessions(events_dir: Path, sessions_dir: Path,
                     only: Optional[List[str]]) -> Tuple[List[str], List[str]]:
    """列出「有事件的会话」与「有副本的会话」（副本只认 sessions/<sid>/messages.jsonl）"""
    event_ids: List[str] = []
    for path in sorted(events_dir.glob("*.jsonl")):
        sid = path.stem
        if sid and not sid.startswith("_"):
            event_ids.append(sid)
    message_ids: List[str] = []
    if sessions_dir.is_dir():
        for path in sorted(sessions_dir.iterdir()):
            if path.is_dir() and (path / "messages.jsonl").is_file():
                message_ids.append(path.name)
    if only:
        wanted = set(only)
        event_ids = [sid for sid in event_ids if sid in wanted]
        message_ids = [sid for sid in message_ids if sid in wanted]
    return event_ids, message_ids


def _same_path(left: Path, right: Path) -> bool:
    try:
        return left.resolve() == right.resolve()
    except (OSError, ValueError):
        return False


def _in_sandbox(path: str, out_dir: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(out_dir.resolve())
    except (OSError, ValueError):
        return False


def build_report(events_dir: Path, sessions_dir: Path, out_dir: Path,
                 only: Optional[List[str]] = None) -> Dict[str, Any]:
    """跑一次完整演练并返回报告（不打印、不决定退出码）"""
    event_ids, message_ids = collect_sessions(events_dir, sessions_dir, only)
    writes: List[str] = []
    rows: List[Dict[str, Any]] = []
    for sid in event_ids:
        rows.append(drill_session(sid, events_dir, sessions_dir, out_dir, writes))
    drilled = {row["sid"] for row in rows}
    for sid in message_ids:
        if sid in drilled:
            continue
        # 有副本没事件：events 档会回落 messages（不是差异，是 fallback）
        rows.append({"sid": sid, "status": "messages_only", "events_rows": 0,
                     "messages_rows": len(read_jsonl(sessions_dir / sid / "messages.jsonl")),
                     "mismatched": 0, "first": None, "samples": [],
                     "note": "无事件：events 档会回落 messages（events_read_fallback_count +1）"})

    clean = [row["sid"] for row in rows if row["status"] == "clean"]
    diff_rows = [row for row in rows
                 if row["status"] in (KIND_COUNT, KIND_ORDER, KIND_CONTENT, KIND_FIELDS,
                                      "sandbox_overlap")]
    events_only = [row["sid"] for row in rows if row["status"] == "events_only"]
    messages_only = [row["sid"] for row in rows if row["status"] == "messages_only"]

    rollback = rollback_checks()
    outside = [path for path in writes if not _in_sandbox(path, out_dir)]
    isolation = {"sandbox_dir": str(out_dir), "writes": len(writes),
                 "all_writes_in_sandbox": not outside, "outside": outside[:5],
                 "ok": not outside}

    reasons: List[str] = []
    comparable = len(rows) - len(events_only) - len(messages_only)
    if comparable <= 0:
        reasons.append("没有可比会话（演练证明不了任何东西）")
    if diff_rows:
        reasons.append("可比会话里有 %d 个不是逐行相等（共 %d 行）"
                       % (len(diff_rows), sum(row["mismatched"] for row in diff_rows)))
    if not rollback["ok"]:
        reasons.append("回滚检查未过：%s" % "、".join(rollback["failed"]))
    if not isolation["ok"]:
        reasons.append("演练写到了沙盒外（%d 处）" % len(outside))

    return {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "events_dir": str(events_dir),
        "sessions_dir": str(sessions_dir),
        "sandbox": str(out_dir),
        "totals": {
            "event_sessions": len(event_ids),
            "message_sessions": len(message_ids),
            "drilled": len(event_ids) + len(messages_only),
            # 分母 = 真正"两边都有、能逐行比"的会话数（= clean + diff）；
            # 把「仅副本」算进来会让 68/80 看起来比实际更干净。
            "comparable": len(rows) - len(events_only) - len(messages_only),
            "clean": len(clean),
            "diff_sessions": len(diff_rows),
            "diff_rows": sum(row["mismatched"] for row in diff_rows),
            "events_only": len(events_only),
            "messages_only": len(messages_only),
        },
        "sessions": rows,
        "diff": [{"sid": row["sid"], "status": row["status"],
                  "rows_original": row.get("rows_original"),
                  "rows_derived": row.get("rows_derived"),
                  "mismatched": row["mismatched"], "first": row["first"],
                  "samples": row["samples"]} for row in diff_rows],
        "rollback": rollback,
        "isolation": isolation,
        "eligible_sessions": clean,
        "ineligible_sessions": [row["sid"] for row in diff_rows],
        "verdict": {"passed": not reasons, "reasons": reasons,
                    "blocked": list(rollback.get("pending") or [])},
    }


def print_human(report: Dict[str, Any]) -> None:
    totals = report["totals"]
    print("== P5 Phase D 放行演练（重建 + 回滚） ==")
    print("沙盒            : %s" % report["sandbox"])
    print("覆盖            : 事件会话 %d · 有副本 %d · 可比 %d · 仅事件 %d · 仅副本 %d"
          % (totals["event_sessions"], totals["message_sessions"], totals["comparable"],
             totals["events_only"], totals["messages_only"]))
    print("重建逐行相等    : %d / %d 个会话" % (totals["clean"], totals["comparable"]))
    if report["diff"]:
        print("不是逐行相等    : %d 个会话 / %d 行（明细见下）" % (totals["diff_sessions"], totals["diff_rows"]))
        for row in report["diff"]:
            print("  - %-34s %-14s 行 %s→%s 差异 %d 首处 %s"
                  % (row["sid"], row["status"], row["rows_original"], row["rows_derived"],
                     row["mismatched"], (row["first"] or {}).get("index")))
            for sample in row["samples"][:1]:
                print("      期望 %s | 实际 %s"
                      % (sample["expected"].get("role"), sample["actual"].get("role")))
    print("回滚检查        : %d 条通过 / %s"
          % (len([c for c in report["rollback"]["checks"] if c["ok"] is True]),
             ("待 D2：" + "、".join(report["rollback"]["pending"])) if report["rollback"]["pending"] else "无待办"))
    if report["rollback"]["failed"]:
        print("  未过          : %s" % "、".join(report["rollback"]["failed"]))
    print("沙盒隔离        : %s（写入 %d 处）"
          % ("ok" if report["isolation"]["ok"] else "FAIL", report["isolation"]["writes"]))
    verdict = report["verdict"]
    blocked = verdict.get("blocked") or []
    tail = ("（%d 条待 D2 未演练：%s）" % (len(blocked), "、".join(blocked))) if blocked else ""
    print("结论            : %s" % ("演练通过" + tail if verdict["passed"]
                                    else "未通过 —— " + "；".join(verdict["reasons"])))
    if report["eligible_sessions"]:
        print("可进灰度的会话  : %d 个（逐行相等）" % len(report["eligible_sessions"]))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="P5 Phase D 放行演练：兼容副本重建 + 回滚可执行性（只读，不碰生产）")
    parser.add_argument("--events-dir", default="", help="事件根目录（默认 data/session_events）")
    parser.add_argument("--sessions-dir", default="", help="会话根目录（默认 data/sessions）")
    parser.add_argument("--out", default="", help="沙盒输出目录（默认 <events>/_drills/<时间戳>）")
    parser.add_argument("--sid", action="append", default=None, help="只演练指定会话（可重复）")
    parser.add_argument("--json", action="store_true", help="只输出机器可读报告")
    parser.add_argument("--soft", action="store_true", help="永远退出 0（观察用）")
    args = parser.parse_args(argv)

    root = Path(ROOT)
    events_dir = Path(args.events_dir) if args.events_dir else root / "data" / "session_events"
    sessions_dir = Path(args.sessions_dir) if args.sessions_dir else root / "data" / "sessions"
    if not events_dir.is_dir():
        print("事件目录不存在：%s" % events_dir, file=sys.stderr)
        return EXIT_ENV
    if not sessions_dir.is_dir():
        print("会话目录不存在：%s" % sessions_dir, file=sys.stderr)
        return EXIT_ENV
    out_dir = Path(args.out) if args.out else events_dir / DRILL_DIRNAME / time.strftime("%Y%m%d_%H%M%S")
    # 【沙盒不许与会话目录重叠】--out 指到 data/sessions 会用重建结果覆盖生产副本，
    # 之后读回来的"原文件"就是自己刚写的 ⇒ 演练自证通过。
    try:
        inside_sessions = (out_dir.resolve() == sessions_dir.resolve()
                           or sessions_dir.resolve() in out_dir.resolve().parents)
    except (OSError, ValueError):
        inside_sessions = False
    if inside_sessions:
        print("沙盒目录不能落在会话目录里（%s）" % out_dir, file=sys.stderr)
        return EXIT_ENV
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.sid:
        hits, _ = collect_sessions(events_dir, sessions_dir, args.sid)
        if not hits:
            print("--sid 指定的会话在事件目录里一个都没命中：%s" % "、".join(args.sid),
                  file=sys.stderr)
            return EXIT_ENV

    report = build_report(events_dir, sessions_dir, out_dir, args.sid)
    report_path = out_dir / REPORT_NAME
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + chr(10), encoding="utf-8")
    report["report_path"] = str(report_path)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print_human(report)
    if not args.json:
        print("报告            : %s" % report_path)
    if args.soft:
        return EXIT_OK
    return EXIT_OK if report["verdict"]["passed"] else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
