# -*- coding: utf-8 -*-
"""交接快照：把「交接文档里那些手写数字」变成**跑出来的**一份状态。

【为什么需要】云枢的交接文档已经 3,500+ 行，每次换会话都要先读 §11.4x 的七八个小节，
其中的版本号/条数/告警数大多是**人手抄**的：写的时候对，几小时后就漂（本轮实测：
审计条数 82,348 → 82,408、调度 15 → 16）。DeepSeek Harness 的做法相反 —— 会话状态由
session log 与插件在运行时**派生**，文档只描述契约与意图。

【产出】
- data/handoff_state.json：机器可读快照（版本/计数/看板/告警/未完成项）
- stdout：一段 Markdown「交接卡」，直接贴到交接文档最前面

【口径】只读：不重启服务、不改任何文件（除了写快照 JSON）；令牌只进请求头，不打印。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
# 仓库根必须在 sys.path 首位：本机 site-packages 里也有一个 agent 包，
# 不插就会 import 到它（P5 窗口读数实际踩到：ImportError: cannot import name 'session_events'）。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
STATE_PATH = ROOT / "data" / "handoff_state.json"
TOKEN_ENV = "FLASK_API_TOKEN"
BASE_URL = os.environ.get("YUNSHU_BASE_URL", "http://127.0.0.1:5678")

#: 身份告警标记（agent/build_info.py::record_boot_identity 写；AdminWT 启动时自愈删除）
IDENTITY_ALERT_PATH = ROOT / "data" / "maintenance" / "service_identity_alert.json"


def _token() -> str:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if token:
        return token
    try:
        text = (ROOT / ".env").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if line.startswith(TOKEN_ENV + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _get(path: str) -> Optional[Dict[str, Any]]:
    req = urllib.request.Request(BASE_URL.rstrip("/") + path)
    token = _token()
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 服务没起也要能出快照
        return None


def _git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                             text=True, timeout=20)
        return (out.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _skills() -> Dict[str, int]:
    repo = ROOT / "data" / "skills_repo"
    ids: List[Path] = []
    if repo.is_dir():
        ids = [p for p in repo.iterdir()
               if p.is_dir() and not p.name.startswith(".") and (p / "skill.md").is_file()]
    cards = sum(1 for p in ids if (p / "CARD.md").is_file())
    return {"file_track": len(ids), "cards": cards}


def _scheduler() -> Dict[str, Any]:
    data = _get("/api/scheduler/overview")
    tasks = ((data or {}).get("data") or {}).get("tasks") or []
    return {"total": len(tasks), "enabled": sum(1 for t in tasks if t.get("enabled"))}


def _score_text(units: Dict[str, Any]) -> str:
    """健康分文案：无数据（never）不计分 ⇒ 可计分单位为 0 时**不显示 0 分**。"""
    score = units.get("score")
    if score in (None, ""):
        return "无数据（不计分）"
    no_data = units.get("no_data") or 0
    if no_data:
        return "%s（%s 项无数据不计分）" % (score, no_data)
    return str(score)


def _units() -> Dict[str, Any]:
    data = _get("/api/system/units")
    if not data:
        return {}
    summary = data.get("summary") or {}
    return {"ok": summary.get("ok"), "warn": summary.get("warn"),
            "never": summary.get("never"), "score": data.get("health_score"),
            "scored": data.get("scored_units"), "no_data": data.get("no_data_units")}


def _tools() -> Dict[str, Any]:
    data = _get("/api/tools/config")
    rows = ((data or {}).get("data") or [])
    if isinstance(rows, dict):
        rows = rows.get("tools") or []
    disabled = sorted(r.get("name") for r in rows if r.get("enabled") is False)
    return {"total": len(rows), "disabled": disabled}


def _coverage_gaps() -> Dict[str, Any]:
    """覆盖缺口自检读数（/api/alarms/coverage.gaps；2026-11-12，monitoring-gap-detector）。

    【为什么进卡片】"未覆盖 N"是"全域监控还差哪些"的唯一机器读数 —— 它不该只活在页面里
    （交接的人第一眼看卡片就要知道还有几条，以及各自属于哪个面）。
    """
    data = _get("/api/alarms/coverage")
    gaps = ((data or {}).get("data") or {}).get("gaps") or {}
    if not isinstance(gaps, dict):
        return {}
    return {"count": gaps.get("count"), "by_kind": gaps.get("by_kind") or {},
            "available": gaps.get("available"), "detail": gaps.get("detail") or "",
            "degraded": bool(gaps.get("degraded")),
            "ids": [str(g.get("id") or "") for g in (gaps.get("gaps") or [])][:5]}


def _version() -> Dict[str, Any]:
    data = _get("/api/version")
    if not data:
        return {}
    d = data.get("data") or {}
    backend = d.get("backend") or {}
    frontend = d.get("frontend") or {}
    proc = d.get("process") or {}
    return {
        "backend": str(backend.get("commit") or "")[:9],
        "frontend": str(frontend.get("build_commit") or "")[:9],
        "bundle": frontend.get("bundle") or "",
        "pid": proc.get("pid"),
        # 运行身份（口径 §18）：SYSTEM 实例的 commit/bundle 可以与目标完全一致，
        # "身份错了"只能靠读面看到，不能靠三处一致推断。
        "user": proc.get("user") or "",
        "service_account": bool(proc.get("service_account")),
    }


def _audit_rows() -> Optional[int]:
    units = _get("/api/system/units")
    if not units:
        return None
    for unit in units.get("units") or []:
        if unit.get("id") == "runtime.audit":
            return (unit.get("metrics") or {}).get("rows")
    return None


#: 【⑤ 自检进快照】四个常跑的仓库自检脚本：(键, 相对路径)。
#: 为什么进快照：交接文档里这些数字此前都是手抄的（审计 82,348 → 82,408 就是实例），
#: 而它们本来就有脚本、几秒出结果 —— 让卡片直接带出来，人就不用"抄 + 核"。
_SELF_CHECKS = (
    ("dual_track", "scripts/check_skills_dual_track.py"),
    ("skill_md", "scripts/validate_skill_md.py"),
    ("audit_chain", "scripts/verify_audit_chain.py"),
    ("layer_coverage", "scripts/audit/skill_layer_coverage.py"),
)


def _self_check(key: str, rel: str) -> Dict[str, Any]:
    """跑一个自检脚本并把**关键数字**抽出来（脚本本身不改任何文件）。

    【为什么强制子进程说 UTF-8】子进程的 stdout 是**管道**，Windows 上 Python 据此退回
    本地码页（简中 = cp936）输出，而父进程按 utf-8 解码 ⇒ 中文全成替换符、正则一条也
    匹配不上，卡片就只能写「自检：（未跑）」——2026-11-07 交接卡的实际症状。
    显式给子进程 PYTHONIOENCODING=utf-8，两端编码才一致。
    """
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        proc = subprocess.run([sys.executable, str(ROOT / rel)], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180, env=env)
    except Exception as exc:  # noqa: BLE001 自检失败不能让快照整体失败
        return {"ok": False, "error": type(exc).__name__}
    out = (proc.stdout or "") + (proc.stderr or "")
    data: Dict[str, Any] = {"ok": proc.returncode == 0}
    if key == "dual_track":
        m = re.search(r"文件轨\s*(\d+)\s*条\s*/\s*主轨\s*(\d+)\s*条", out)
        if m:
            data["file_track"], data["main_track"] = int(m.group(1)), int(m.group(2))
        data["orphans_ok"] = ("无孤儿" in out)
    elif key == "skill_md":
        m = re.search(r"(\d+)\s*份\s*·\s*error\s*(\d+)\s*·\s*带 warning\s*(\d+)", out)
        if m:
            data["files"], data["errors"], data["warnings"] = (
                int(m.group(1)), int(m.group(2)), int(m.group(3)))
    elif key == "audit_chain":
        m = re.search(r"已校验\s*(\d+)\s*条", out)
        if m:
            data["rows"] = int(m.group(1))
        data["breaks"] = 0 if ("0 断点" in out or "链完整" in out) else -1
    elif key == "layer_coverage":
        m = re.search(r"有步骤[^（]*（(\d+(?:\.\d+)?)%）.*?有触发面[^（]*（(\d+(?:\.\d+)?)%）",
                      out, re.S)
        if m:
            data["steps_pct"], data["trigger_pct"] = float(m.group(1)), float(m.group(2))
        m2 = re.search(r"平均省\s*(\d+(?:\.\d+)?)%", out)
        if m2:
            data["saved_pct"] = float(m2.group(1))
    return data


def _self_checks() -> Dict[str, Any]:
    return {key: _self_check(key, rel) for key, rel in _SELF_CHECKS}


#: 下一步清单（机器可读）：文档只描述判据，具体条目放这里，卡片直接读。
NEXT_PATH = ROOT / "data" / "handoff_next.json"


P5_WINDOW_DAYS = 30


def _p5_window() -> Dict[str, Any]:
    """P5 / E5-1 的 30 天零差异窗口（读 agent.session_events.shadow_daily，只读）

    【为什么不只看天数】天数够了但中间有差异日 ⇒ 同样不能放行，所以卡片同时给
    「天数 / 对拍 / 差异 / 连续干净天数」；读数失败要显式上屏，**不写成 0**（L5 口径）。
    """
    try:
        from agent import session_events as se

        summary = se.shadow_daily(days=P5_WINDOW_DAYS)
    except Exception as e:  # noqa: BLE001 读数失败不影响整张卡
        return {"error": "%s: %s" % (type(e).__name__, e)}
    if summary.get("corrupt"):
        # 文件在但坏了 ≠ 还没开始计时：必须上屏，不能印成 0/30。
        return {"error": summary.get("error") or "P5 日桶文件损坏"}
    rows = summary.get("days") or []
    span_days = len(rows)
    if rows:
        try:
            first = date.fromisoformat(str(rows[0].get("date") or ""))
            last = date.fromisoformat(str(rows[-1].get("date") or ""))
            span_days = (last - first).days + 1
        except ValueError:
            span_days = len(rows)
    return {
        "window": summary.get("window") or P5_WINDOW_DAYS,
        "span_days": span_days,
        "first_date": (rows[0] or {}).get("date") if rows else None,
        "total_days": summary.get("total_days") or 0,
        "compared": sum(int(row.get("compared") or 0) for row in rows),
        "diff_days_note": "日桶只在有对话的日子出现，缺的日子没有证据",
        "diff": sum(int(row.get("diff") or 0) for row in rows),
        "diff_days": summary.get("diff_days") or 0,
        "consecutive": summary.get("consecutive_clean_days") or 0,
        "last_date": (rows[-1] or {}).get("date") if rows else None,
        "ready": bool((summary.get("total_days") or 0) >= P5_WINDOW_DAYS
                      and not summary.get("diff_days")),
    }


LAST_BOOT_PATH = ROOT / "data" / "maintenance" / "last_boot.json"


_SHUTDOWN_LABEL = {"intentional": "主动", "marked": "计划内", "unexpected": "非预期", "unknown": "未知"}


def _last_shutdown() -> Dict[str, Any]:
    """上次停机性质（scripts/boot_report.py 落的 last_boot.json）。

    读不到 ⇒ 明确写「未记录」而不是编一个"正常"；超过 7 天 ⇒ 标注"记录偏旧"。
    为什么卡片上要有这一行：夜里停机后，第二天满屏"数据没更新"分不清是**人去关机**
    还是**崩了**；有了这一行，接手的人第一眼就知道该不该排查（口径 §37）。
    """
    try:
        doc = json.loads(LAST_BOOT_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"missing": True}
    except (OSError, ValueError) as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}
    if not isinstance(doc, dict):
        return {"error": "last_boot.json 不是对象"}
    out = dict(doc)
    try:
        ts = datetime.fromisoformat(str(doc.get("checked_at") or ""))
        out["age_days"] = (datetime.now() - ts).days
    except ValueError:
        out["age_days"] = None
    return out


def _render_last_shutdown(info: Dict[str, Any]) -> str:
    if info.get("missing"):
        return "未记录（开机后跑一次 python scripts/boot_report.py）"
    if info.get("error"):
        return "⚠ 读数不可用：%s" % info["error"]
    label = _SHUTDOWN_LABEL.get(str(info.get("kind")), str(info.get("kind") or "未知"))
    text = "%s（%s）" % (label, info.get("reason") or "无说明")
    if info.get("boot_at"):
        text += " · 开机 %s" % info["boot_at"]
    age = info.get("age_days")
    if isinstance(age, int) and age > 7:
        text += " · 记录偏旧（%d 天前），建议重跑 boot_report" % age
    return text


def _identity_alert() -> Dict[str, Any]:
    """读「上次启动是服务账号」的落盘标记。

    【为什么进卡片】服务挂掉时 /api/version 读不到，服务那一行只能写「（未起）」——但
    "上次是谁把它拉起来的"仍可判：标记文件就是为这一刻留的（2026-12-13 22:21 事故）。
    """
    try:
        doc = json.loads(IDENTITY_ALERT_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"present": False}
    except (OSError, ValueError) as e:
        return {"present": True, "error": "%s: %s" % (type(e).__name__, e)}
    if not isinstance(doc, dict):
        return {"present": True, "error": "标记不是 JSON 对象"}
    return {"present": True, "at": doc.get("at") or "", "pid": doc.get("pid"),
            "user": doc.get("user") or "", "account": doc.get("account") or "",
            "severity": doc.get("severity") or ""}


def _render_identity_alert(info: Dict[str, Any]) -> str:
    if not info.get("present"):
        return "无告警（最近一次自检身份正常）"
    if info.get("error"):
        return "⚠ 标记读不动：%s（请人工看 data/maintenance/）" % info["error"]
    return "**⚠ 上次启动是服务账号 %s**（pid %s，%s）—— 按口径 §18 应重启为 AdminWT" % (
        info.get("user") or "?", info.get("pid") or "-", info.get("at") or "-")


def _next_actions() -> Dict[str, Any]:
    """读下一步清单。

    【为什么坏 JSON 要**响亮**报错】此前任何解析失败都返回 {} ⇒ 卡片显示「下一步：（无）」，
    读起来像「活都干完了」，实际是文件坏了（2026-11-09 实测：一条没转义的引号让 6 条 open
    从卡上消失）。这里把错误原样带上，交给 _render_next 显式上屏。
    """
    try:
        doc = json.loads(NEXT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}
    items = doc.get("items") if isinstance(doc, dict) else None
    if not isinstance(items, list):
        return {"error": "items 不是列表（文件结构不对）"}
    open_items = [i for i in items if isinstance(i, dict)
                  and str(i.get("status") or "open") == "open"]
    return {"total": len(items), "open": open_items}


def collect() -> Dict[str, Any]:
    head = _git("rev-parse", "--short", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    upstream = _git("rev-parse", "--short", "origin/master")
    return {
        "generated_at": datetime.now().astimezone().replace(microsecond=0).isoformat(),
        "repo": {"branch": branch, "head": head, "origin_master": upstream,
                 "tracked_dirty_lines": len([x for x in dirty.splitlines() if x.strip()])},
        "service": _version(),
        "identity_alert": _identity_alert(),
        "last_shutdown": _last_shutdown(),
        "skills": _skills(),
        "scheduler": _scheduler(),
        "units": _units(),
        "tools": _tools(),
        "audit_rows": _audit_rows(),
        "coverage_gaps": _coverage_gaps(),
        "p5": _p5_window(),
        "selfcheck": _self_checks(),
        "next": _next_actions(),
        "collab": _collab(),
    }


def _render_selfcheck(sc: Dict[str, Any]) -> str:
    """把四项自检压成一行（失败只标注，不让卡片变噪音）。"""
    parts: List[str] = []
    dt = sc.get("dual_track") or {}
    if dt.get("file_track") is not None:
        parts.append("双轨 %s/%s%s" % (dt.get("file_track"), dt.get("main_track"),
                                       "" if dt.get("orphans_ok") else " ⚠孤儿"))
    sm = sc.get("skill_md") or {}
    if sm.get("files") is not None:
        parts.append("skill.md %s 份 %s error / %s warning" % (
            sm.get("files"), sm.get("errors"), sm.get("warnings")))
    ac = sc.get("audit_chain") or {}
    if ac.get("rows") is not None:
        parts.append("审计 %s 条 / %s 断点" % (
            ac.get("rows"), 0 if ac.get("breaks") == 0 else "**有**"))
    lc = sc.get("layer_coverage") or {}
    if lc.get("steps_pct") is not None:
        parts.append("分层 步骤 %g%% / 触发 %g%%（省 %g%%）" % (
            lc.get("steps_pct"), lc.get("trigger_pct") or 0, lc.get("saved_pct") or 0))
    bad = [k for k, v in sc.items() if isinstance(v, dict) and not v.get("ok", True)]
    if bad:
        parts.append("⚠ 未通过: " + "、".join(bad))
    return "；".join(parts) or "（未跑）"


def _render_gaps(gaps: Dict[str, Any]) -> str:
    """把覆盖缺口压成一行：未覆盖 N（各面）+ 前几条 id。

    口径：读不到 ⇒ 显式写「读数不可用」，**不写 0**（L5：没测到不等于 0 条）。
    """
    if not gaps or gaps.get("count") is None:
        return "未覆盖：读数不可用（%s）" % (gaps.get("detail") or "自检还没跑过")
    count = gaps.get("count")
    by_kind = gaps.get("by_kind") or {}
    parts = ["未覆盖 %s" % count]
    if by_kind:
        parts.append("（%s）" % " / ".join("%s %s" % (k, v) for k, v in sorted(by_kind.items())))
    if count and gaps.get("ids"):
        parts.append("：" + "、".join(gaps["ids"]))
    if gaps.get("degraded"):
        parts.append(" ⚠ 有输入面读不到")
    return "".join(parts)


def _render_next(nxt: Dict[str, Any]) -> str:
    # 坏文件必须显式上屏：显示「（无）」会被读成「没有未完成项」
    if nxt.get("error"):
        return "⚠ handoff_next.json 解析失败：%s（下一步不可知）" % nxt["error"]
    open_items = nxt.get("open") or []
    if not open_items:
        return "（无）"
    # 卡片上只列 id（一眼能对上 data/handoff_next.json），标题留给 JSON
    head = [str(i.get("id") or i.get("title") or "") for i in open_items[:5]]
    more = len(open_items) - len(head)
    return "未完成 %d 项：%s%s" % (len(nxt.get("items") or open_items),
                                 "；".join(head), "；…" if more > 0 else "")


def _render_p5(p5: Dict[str, Any]) -> str:
    if p5.get("error"):
        return "⚠ 读数不可用：%s" % p5["error"]
    text = "%s/%s 天 · 对拍 %s / 差异 %s · 连续干净 %s 天" % (
        p5.get("total_days"), P5_WINDOW_DAYS, p5.get("compared"), p5.get("diff"),
        p5.get("consecutive"))
    if p5.get("first_date") and p5.get("last_date"):
        # 日桶只在有对话的日子出现 ⇒ 同时给"有数据的天数"和"覆盖的自然日跨度"
        text += " · 覆盖 %s..%s（%s 天）" % (p5["first_date"], p5["last_date"],
                                          p5.get("span_days"))
    elif p5.get("last_date"):
        text += " · 最近 %s" % p5["last_date"]
    return text if p5.get("ready") else text + " · 未达放行"


def _collab() -> Dict[str, Any]:
    """DSH ↔ 云枢 共享协作台账的未读读数（读不到不伪造 0 条）。"""
    try:
        from agent.collab import ledger
        rows = ledger.all_messages()
        recent = rows[-1] if rows else None
        return {
            "ok": True,
            "total": len(rows),
            "unread_dsh": len(ledger.unread_for("dsh")),
            "unread_yunshu": len(ledger.unread_for("yunshu")),
            "last": ({"id": recent.get("id"), "author": recent.get("author"),
                      "title": recent.get("title"), "ts": recent.get("ts")}
                     if recent else None),
        }
    except Exception as exc:  # noqa: BLE001 协作台账读不到不影响交接卡
        return {"ok": False, "error": type(exc).__name__}


def _render_collab(info: Dict[str, Any]) -> str:
    if not info or not info.get("ok"):
        return "台账不可用（%s）" % ((info or {}).get("error") or "读数失败")
    text = "台账 %s 条 · 未读 dsh %s / yunshu %s" % (
        info.get("total"), info.get("unread_dsh"), info.get("unread_yunshu"))
    last = info.get("last") or {}
    if last:
        text += " · 最近 [%s] %s（%s）" % (
            last.get("author") or "?", str(last.get("title") or "（无标题）")[:30],
            last.get("ts") or "")
    return text


def render_card(state: Dict[str, Any]) -> str:
    svc = state.get("service") or {}
    skills = state.get("skills") or {}
    sched = state.get("scheduler") or {}
    units = state.get("units") or {}
    tools = state.get("tools") or {}
    repo = state.get("repo") or {}
    same = bool(svc.get("backend")) and svc.get("backend") == svc.get("frontend")
    lines = [
        "<!-- 由 python scripts/handoff_snapshot.py 生成，勿手改 -->",
        "**交接卡（%s）**" % state.get("generated_at", ""),
        "",
        "- 仓库：%s · HEAD %s · origin/master %s · tracked 改动 %d 行" % (
            repo.get("branch"), repo.get("head"), repo.get("origin_master"),
            repo.get("tracked_dirty_lines") or 0),
        "- 服务：%s / %s（%s）· bundle %s · pid %s · 身份 %s%s" % (
            svc.get("backend") or "（未起）", svc.get("frontend") or "-",
            "三处一致" if same else "**不一致**", svc.get("bundle") or "-", svc.get("pid") or "-",
            svc.get("user") or "-",
            "（**服务账号：缺用户凭据，口径 §18**）" if svc.get("service_account") else ""),
        "- 身份守卫：%s" % _render_identity_alert(state.get("identity_alert") or {}),
        "- 上次停机：%s" % _render_last_shutdown(state.get("last_shutdown") or {}),
        "- 技能：文件轨 %s · 能力卡 %s" % (skills.get("file_track", "-"), skills.get("cards", "-")),
        "- 调度：%s 个 / 启用 %s" % (sched.get("total", "-"), sched.get("enabled", "-")),
        "- 工具：%s 条 · 停用 %s" % (tools.get("total", "-"),
                                    "、".join(tools.get("disabled") or []) or "（无）"),
        "- 单位看板：%s ok / %s warn / %s never · %s" % (
            units.get("ok", "-"), units.get("warn", "-"), units.get("never", "-"),
            _score_text(units)),
        "- 审计：%s 条" % (state.get("audit_rows") if state.get("audit_rows") is not None else "-"),
        "- 覆盖：%s" % _render_gaps(state.get("coverage_gaps") or {}),
        "- P5 窗口：%s" % _render_p5(state.get("p5") or {}),
        "- 自检：%s" % _render_selfcheck(state.get("selfcheck") or {}),
        "- 协作：%s" % _render_collab(state.get("collab") or {}),
        "- 下一步：%s" % _render_next(state.get("next") or {}),
        "",
        "> 口径与未完成项见 docs/handoff/口径.md 与 data/handoff_next.json；数字以本卡为准（脚本可重跑）。",
    ]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    argv = argv or sys.argv[1:]
    state = collect()
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    card = render_card(state)
    if "--json" in argv:
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        print(card)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
