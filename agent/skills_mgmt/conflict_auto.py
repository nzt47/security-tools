"""技能冲突 / 无增量技能的自动处置（2026-10-30，Owner 要求「自动替判断处理」）。

此前评估报告只会抛两句提示，处置全靠人工：
  · 「存在交互抢占冲突风险」  ← assessor finding code INT_SHARED_TRIGGER
  · 「原生未覆盖的增量内容仍会保留…若确无增量建议停用或删除」
                              ← absorbed / native-overlap 标签 + OVL_OPERATION_OVERLAP

本模块把它们变成**可预览、可回滚的处置计划**：
  1. 规则优先（零 token）：对 DUP_NATIVE_FUNC（与原生功能重叠）先主动判定是否有增量：
     有脚本/资产或仅正文偶发命中 ⇒ 有增量（absorb：打 absorbed/native-overlap 标保留）；
     名字/ID 直接命中原生能力且无脚本资产 ⇒ 无增量（未使用才建议停用）；
     对**在用**的技能一律 keep（不拿用户正在用的东西冒险）；
     其余冲突只对「近 7 天 0 命中/0 加载/0 执行」且「评分明显偏低」的技能建议停用；
  2. 判据不足时**不动手**，标 escalate（留给人工），或交给可选 judge（LLM）——
     由调用方注入，默认不注入 ⇒ 零 token；
  3. apply 只做「停用 + 打 auto_dormant 标签」或「增量吸收打标（不改变 enabled）」；
     **从不删除**；每次动作写审计 + 决策台账（data/skill_conflict_decisions.jsonl），
     undo 可一键恢复。
  4. 七个内置原生能力技能（BUILTIN_EXTENSIONS['skill']）本身就是原生能力，不算重叠。

为什么不停用「在用」技能：命中台账是唯一的真实使用证据；没有使用 + 分数低，才是可以被
自动收起的候选。删除永远留给人工（破坏性且不可从台账恢复）。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agent.logging_utils import log_dict

logger = __import__("logging").getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
DECISIONS_PATH = _ROOT / "data" / "skill_conflict_decisions.jsonl"

#: 触发「交互抢占冲突」/「操作重叠」/「与原生功能重叠」的评估 finding code
CONFLICT_CODES = frozenset({"INT_SHARED_TRIGGER", "OVL_OPERATION_OVERLAP", "DUP_NATIVE_FUNC"})

#: 低于这个评分才建议「自动收起」（0-100）
AUTO_DISABLE_SCORE = 85.0

#: 近 7 天有任何命中/加载/执行 ⇒ 视为在用，永不自动停用
ACTIVE_ANY_USAGE = 1

#: 原生重叠吸收后打的两个标记（与 service.absorb_overlap 同一口径）
ABSORB_TAGS = ("absorbed", "native-overlap")


def _reset_service_cache() -> None:
    """丢弃技能管理单例缓存，让落盘后的标签/启停在 GET /api/skills-mgmt 立即可见。

    本模块的写路径可能由「新建 SkillsMgmtService()」（每日任务）执行，而路由读的是
    agent.state_manager 单例（SkillStore._cache 是进程内缓存）；与 register_draft 同口径，
    写完必须 reset（只丢引用，不改数据）。无运行期单例（脚本/单测）时忽略。
    """
    try:
        from agent.state_manager import reset_skills_mgmt_service
        reset_skills_mgmt_service()
    except Exception:  # noqa: BLE001 无单例环境忽略
        pass


def _builtin_native_skill_ids() -> set:
    """内置原生能力技能 id（与 assessor 同一事实源；它们本身不是重复）。"""
    try:
        from agent.extensions.base import BUILTIN_EXTENSIONS
        return {str(x.get("id") or "") for x in (BUILTIN_EXTENSIONS.get("skill") or [])
                if isinstance(x, dict) and x.get("id")}
    except Exception:  # noqa: BLE001 扩展表不可用时不豁免
        return set()


def native_increment_verdict(skill: Any, *, has_scripts: bool = False,
                             asset_count: int = 0,
                             hits: Optional[List[Dict[str, Any]]] = None) -> tuple:
    """系统主动判定「与原生功能重叠」的技能是否带增量（零 token，规则判据）。

    判据（强 → 弱）：
      1. 有可执行脚本或 assets/ 资产 ⇒ 有增量（原生能力没有这些可执行/素材面）；
      2. 名字/ID 直接命中原生能力（同 id/名字，或名字含原生强关键词）且无脚本/资产
         ⇒ 无增量（只是把原生能力又写了一遍）；
      3. 仅描述/正文偶发命中 ⇒ 有增量（技能主题不同，词面误伤）。
    Returns: (has_increment: bool, reason: str)
    """
    if hits is None:
        try:
            from .assessor import detect_native_duplicates
            hits = detect_native_duplicates(
                str(getattr(skill, "name", "") or ""),
                str(getattr(skill, "description", "") or ""),
                str(getattr(skill, "content", "") or ""))
        except Exception:  # noqa: BLE001 检测失败按「有增量」——不误停用
            hits = []
    if not hits:
        # 旧发现项可能过期（文本已改/原生目录已变）：不再当作重复
        return True, "当前文本已检测不到原生词重叠（旧发现项可能已过期）"
    if has_scripts or int(asset_count or 0) > 0:
        bits = []
        if has_scripts:
            bits.append("脚本")
        if int(asset_count or 0) > 0:
            bits.append("资产 %d 个" % int(asset_count))
        return True, "附带" + "、".join(bits) + "（原生能力没有）"
    try:
        from .assessor import NATIVE_CAPABILITIES
    except Exception:  # noqa: BLE001
        NATIVE_CAPABILITIES = {}
    name = str(getattr(skill, "name", "") or "").strip().lower()
    sid = str(getattr(skill, "id", "") or "").strip().lower()
    for h in hits:
        cap_id = str(h.get("id") or "").lower()
        cap = NATIVE_CAPABILITIES.get(h.get("id"), {}) or {}
        cap_name = str(cap.get("name") or "").strip().lower()
        strong = [str(k).lower() for k in (cap.get("keywords") or [])
                  if len(str(k)) >= 3]
        if ((name and (name == cap_id or (cap_name and name == cap_name)
                       or any(k in name for k in strong)))
                or (sid and sid == cap_id)):
            return False, ("技能名/ID 直接命中原生能力「%s」，且无脚本/资产"
                           % (cap.get("name") or h.get("id")))
    matched = []
    for h in hits:
        for m in (h.get("matched") or []):
            if str(m) not in matched:
                matched.append(str(m))
    return True, ("仅在描述/正文偶发命中原生词（%s），技能主题不同"
                  % "、".join(matched[:5]))


def _usage_of(stats: Dict[str, Any], skill_id: str) -> Dict[str, int]:
    row = (stats.get("skills") or {}).get(skill_id) or {}
    return {
        "hits": int(row.get("hits") or 0),
        "loads": int(row.get("loads") or 0),
        "execs": int(row.get("execs") or 0),
    }


def _overlap_targets(skill: Any, others: List[Any], *,
                     threshold: float = 0.45) -> List[tuple]:
    """与 assessor 同口径找「操作面重叠」的其他已启用技能（名称+说明 token Jaccard）。"""
    try:
        from .assessor import _jaccard, _tokens
    except Exception:  # noqa: BLE001 评估器不可用时不判定（按「无重叠对象」保守处理）
        return []
    own = _tokens(f"{getattr(skill, 'name', '')} {getattr(skill, 'description', '')}")
    out = []
    for other in (others or []):
        oid = str(getattr(other, "id", "") or "")
        if not oid or oid == str(getattr(skill, "id", "") or ""):
            continue
        if not getattr(other, "enabled", False):
            continue
        sim = _jaccard(own, _tokens(
            f"{getattr(other, 'name', '')} {getattr(other, 'description', '')}"))
        if sim >= threshold:
            out.append((other, sim))
    return out


def operation_increment_verdict(skill: Any, others: List[Any], *,
                                has_scripts: bool = False,
                                asset_count: int = 0) -> tuple:
    """系统主动判定「与已装技能操作面重叠」是否有增量（零 token，规则判据）。

    判据（与原生重叠同口径，2026-12-23）：
      1. 现在已找不到仍启用的重叠对象 ⇒ 旧发现项过期 ⇒ 有增量（不误停用）；
      2. 附带脚本/资产（重叠技能没有） ⇒ 有增量；
      3. 与某个重叠技能说明或正文实质重复（说明归一相同 / 正文 token Jaccard ≥ 0.8）
         ⇒ 无增量（只是把同一个技能又装了一遍）；
      4. 仅名称/说明词面相似、正文主题不同 ⇒ 有增量（可共存）。
    Returns: (has_increment: bool, reason: str)
    """
    targets = _overlap_targets(skill, others)
    if not targets:
        return True, "当前文本已检测不到操作面重叠（旧发现项可能已过期）"
    if has_scripts or int(asset_count or 0) > 0:
        bits = []
        if has_scripts:
            bits.append("脚本")
        if int(asset_count or 0) > 0:
            bits.append("资产 %d 个" % int(asset_count))
        return True, "附带" + "、".join(bits) + "（重叠技能没有）"

    def _norm(text: Any) -> str:
        return " ".join(str(text or "").lower().split())

    my_desc = _norm(getattr(skill, "description", ""))
    my_content = _norm(getattr(skill, "content", ""))
    for other, sim in targets:
        same_desc = bool(my_desc) and my_desc == _norm(getattr(other, "description", ""))
        same_content = bool(my_content) and my_content == _norm(getattr(other, "content", ""))
        if not same_content and my_content:
            try:
                from .assessor import _jaccard, _tokens
                same_content = _jaccard(
                    _tokens(my_content),
                    _tokens(_norm(getattr(other, "content", "")))) >= 0.8
            except Exception:  # noqa: BLE001 相似度算不出来时不判「重复」
                same_content = False
        if same_desc or same_content:
            oid = str(getattr(other, "id", "") or "")
            return False, ("与「%s」(%s) 说明/正文实质重复，且无脚本/资产增量"
                           % (oid, "%.0f%%" % (sim * 100)))
    names = "、".join("%s(%.0f%%)" % (str(getattr(o, "id", "") or ""), sim * 100)
                     for o, sim in targets[:3])
    return True, "与 %s 仅名称/说明词面相似，正文主题不同（可共存）" % names


def _conflict_findings(skill: Any) -> List[Dict[str, Any]]:
    rv = getattr(skill, "review", None)
    findings = getattr(rv, "findings", None) or []
    out = []
    for f in findings:
        code = str(getattr(f, "code", "") or (f.get("code") if isinstance(f, dict) else ""))
        if code in CONFLICT_CODES:
            out.append({
                "code": code,
                "severity": str(getattr(f, "severity", "") or (f.get("severity") if isinstance(f, dict) else "")),
                "message": str(getattr(f, "message", "") or (f.get("message") if isinstance(f, dict) else "")),
            })
    return out


def plan(service: Any, *, usage_days: int = 7,
         judge: Optional[Callable[[Dict[str, Any]], Optional[str]]] = None,
         max_judge_calls: int = 6) -> Dict[str, Any]:
    """产出一份处置计划（只读，不写任何状态）。

    Returns: {"items": [...], "summary": {...}, "judge_calls": n}
    每项 item: {skill_id, name, kind, action, score, usage, reason, evidence, code}
      action ∈ disable | absorb | keep | escalate
      原生重叠项另带 increment=yes/no 与 increment_reason（系统主动判定是否有增量）
    """
    from agent.skills_mgmt import usage_log

    try:
        stats = usage_log.stats(usage_days)
    except Exception:  # noqa: BLE001 台账不可读时按「无使用证据」处理，但只允许 escalate
        stats = {}
    # 哪些技能真有可执行脚本（口径叶子：file_store.skill_ids_with_scripts）
    try:
        scripted_ids = set(service.skill_ids_with_scripts())
    except Exception:  # noqa: BLE001 读不到就按「没有」处理（reason 只会更保守地不提执行）
        scripted_ids = set()
    items: List[Dict[str, Any]] = []
    judge_calls = 0
    seen = set()
    builtin_ids = _builtin_native_skill_ids()
    all_skills = service.list_all()
    for skill in all_skills:
        if not getattr(skill, "enabled", False):
            continue
        findings = _conflict_findings(skill)
        if str(skill.id) in builtin_ids:
            # 内置原生能力技能本身就是原生能力：旧的 DUP_NATIVE_FUNC 发现项不算冲突
            findings = [f for f in findings if f["code"] != "DUP_NATIVE_FUNC"]
        if not findings:
            continue
        sid = str(skill.id)
        if sid in seen:
            continue
        seen.add(sid)
        rv = getattr(skill, "review", None)
        score = float(getattr(rv, "score", 0) or 0)
        usage = _usage_of(stats, sid)
        active = any(usage[k] >= ACTIVE_ANY_USAGE for k in ("hits", "loads", "execs"))
        # 「0 执行」只对**有脚本**的技能是证据（2026-11-09）：正文型技能不存在执行这件事，
        # 把它写成「0 执行」是把「不适用」当成了缺陷证据。
        usage_phrase = ("0 命中/0 加载/0 执行" if sid in scripted_ids
                        else "0 命中/0 加载（该技能无脚本，执行不适用）")
        has_native_dup = any(f["code"] == "DUP_NATIVE_FUNC" for f in findings)
        if has_native_dup:
            kind = "native_overlap"
        else:
            kind = ("trigger_collision"
                    if any(f["code"] == "INT_SHARED_TRIGGER" for f in findings)
                    else "native_overlap")
        base = {
            "skill_id": sid,
            "name": str(getattr(skill, "name", "") or sid),
            "kind": kind,
            "score": round(score, 1),
            "usage": usage,
            "code": findings[0]["code"],
            "evidence": findings[0]["message"][:200],
        }
        if has_native_dup:
            # 2026-12-23（feedback 48263fb6）：系统主动判定是否有增量——
            # 有增量 ⇒ absorb（打标保留）；无增量且未使用 ⇒ disable（不删除）；在用一律 keep。
            try:
                asset_count = len(service.file_store.list_assets(sid))
            except Exception:  # noqa: BLE001 资产读不到按 0 处理（不阻断判定）
                asset_count = 0
            increment, why = native_increment_verdict(
                skill, has_scripts=sid in scripted_ids, asset_count=asset_count)
            base["increment"] = "yes" if increment else "no"
            base["increment_reason"] = why
            # 依据用本次判定的新话术（旧评审里可能还是「系统未判定」的历史文案）
            base["evidence"] = "原生重叠；系统判定：" + why
            tags = {str(t).strip().lower()
                    for t in (getattr(skill, "tags", None) or [])}
            if increment:
                if all(t in tags for t in ABSORB_TAGS):
                    base.update(action="keep",
                                reason="已按「增量吸收」打标保留（%s）" % why)
                else:
                    base.update(action="absorb",
                                reason="系统判定有增量：%s（按「增量吸收」打标保留）" % why)
                items.append(base)
                continue
            if active:
                base.update(action="keep",
                            reason="系统判定无增量：%s；但近 %d 天有使用记录"
                                   "（在用技能不自动停用）" % (why, usage_days))
            else:
                base.update(action="disable",
                            reason="系统判定无增量：%s；近 %d 天 %s ⇒ 建议停用（不删除）"
                                   % (why, usage_days, usage_phrase))
            items.append(base)
            continue
        if any(f["code"] == "OVL_OPERATION_OVERLAP" for f in findings):
            # 2026-12-23：操作面重叠也由系统先判定是否有增量——
            # 说明/正文实质重复 ⇒ 无增量（未使用才建议停用）；正文主题不同 ⇒ 有增量（可共存）。
            try:
                asset_count = len(service.file_store.list_assets(sid))
            except Exception:  # noqa: BLE001 资产读不到按 0 处理（不阻断判定）
                asset_count = 0
            increment, why = operation_increment_verdict(
                skill, all_skills, has_scripts=sid in scripted_ids,
                asset_count=asset_count)
            base["kind"] = "operation_overlap"
            base["increment"] = "yes" if increment else "no"
            base["increment_reason"] = why
            base["evidence"] = "操作面重叠；系统判定：" + why
            if increment:
                base.update(action="keep",
                            reason="系统判定有增量：%s（与重叠技能可共存）" % why)
            elif active:
                base.update(action="keep",
                            reason="系统判定无增量：%s；但近 %d 天有使用记录"
                                   "（在用技能不自动停用）" % (why, usage_days))
            else:
                base.update(action="disable",
                            reason="系统判定无增量：%s；近 %d 天 %s ⇒ 建议停用（不删除）"
                                   % (why, usage_days, usage_phrase))
            items.append(base)
            continue
        if active:
            base.update(action="keep", reason="近 %d 天有使用记录（在用技能不自动停用）" % usage_days)
            items.append(base)
            continue
        if score < AUTO_DISABLE_SCORE:
            base.update(action="disable",
                        reason="近 %d 天 %s，且综合评分 %.1f < %.0f"
                        % (usage_days, usage_phrase, score, AUTO_DISABLE_SCORE))
            items.append(base)
            continue
        # 高分 + 无使用 ⇒ 规则判不了：可选 LLM 裁决，否则交人工
        verdict = None
        if judge is not None and judge_calls < max_judge_calls:
            judge_calls += 1
            try:
                verdict = judge(base)
            except Exception as e:  # noqa: BLE001 judge 失败不影响计划
                logger.warning("[conflict_auto] judge 失败（按 escalate 处理）: %s", e)
                verdict = None
        if verdict in ("disable", "keep"):
            base.update(action=verdict,
                        reason="LLM 裁决：%s（评分 %.1f、近 %d 天无使用）" % (verdict, score, usage_days))
        else:
            base.update(action="escalate",
                        reason="高分（%.1f）且无使用记录，规则判不了：需人工确认是否停用" % score)
        items.append(base)
    disabled = [i for i in items if i["action"] == "disable"]
    absorbed = [i for i in items if i["action"] == "absorb"]
    return {
        "items": items,
        "judge_calls": judge_calls,
        "summary": {
            "scanned": len(seen),
            "disable": len(disabled),
            "absorb": len(absorbed),
            "keep": sum(1 for i in items if i["action"] == "keep"),
            "escalate": sum(1 for i in items if i["action"] == "escalate"),
            "usage_days": usage_days,
        },
    }


def apply(service: Any, items: List[Dict[str, Any]], *, actor: str = "auto_conflict",
          confirm: bool = False) -> Dict[str, Any]:
    """执行计划里的 disable / absorb 项（只停用 + 打标，从不删除）。

    · action=disable：停用 + 打 auto_dormant 标签；
    · action=absorb：按「增量吸收」打 absorbed / native-overlap 标，不改 enabled/正文。
    """
    if not confirm:
        raise ValueError("apply 需要 confirm=True（先看计划再执行）")
    done: List[Dict[str, Any]] = []
    absorbed = 0
    disabled = 0
    for it in items:
        action = str(it.get("action") or "")
        if action not in ("disable", "absorb"):
            continue
        sid = str(it.get("skill_id") or "")
        if not sid:
            continue
        skill = service.get(sid)
        before = {"enabled": bool(skill.enabled), "tags": list(skill.tags or [])}
        if action == "disable":
            if not skill.enabled:
                continue
            service.set_enabled(sid, False)
            try:
                tags = list(skill.tags or [])
                if "auto_dormant" not in tags:
                    tags.append("auto_dormant")
                    service.update(sid, {"tags": tags})
            except Exception as e:  # noqa: BLE001 标签失败不影响停用动作
                logger.warning("[conflict_auto] 打 auto_dormant 标签失败 %s: %s", sid, e)
            decision = {
                "decision_id": uuid.uuid4().hex[:12],
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "skill_id": sid,
                "kind": it.get("kind"),
                "action": "disable",
                "reason": it.get("reason"),
                "evidence": it.get("evidence"),
                "before": before,
                "actor": actor,
            }
            _append(decision)
            _audit(sid, decision, status="ok")
            done.append(decision)
            disabled += 1
            continue
        # absorb：只打「增量吸收」标保留（不改 enabled / 正文，可撤销）
        tags = list(skill.tags or [])
        add = [t for t in ABSORB_TAGS if t not in tags]
        if not add:
            continue
        try:
            service.update(sid, {"tags": tags + add})
        except Exception as e:  # noqa: BLE001
            logger.warning("[conflict_auto] 打吸收标失败 %s: %s", sid, e)
            continue
        decision = {
            "decision_id": uuid.uuid4().hex[:12],
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "skill_id": sid,
            "kind": it.get("kind"),
            "action": "absorb",
            "increment": it.get("increment"),
            "increment_reason": it.get("increment_reason"),
            "reason": it.get("reason"),
            "evidence": it.get("evidence"),
            "before": before,
            "actor": actor,
        }
        _append(decision)
        _audit(sid, decision, status="ok", action="skill.conflict.auto_absorb")
        done.append(decision)
        absorbed += 1
    if done:
        _reset_service_cache()
    return {"ok": True, "applied": done, "count": len(done),
            "absorbed": absorbed, "disabled": disabled}


def undo(service: Any, decision_id: str, *, confirm: bool = False) -> Dict[str, Any]:
    """撤销一次自动处置（停用或吸收打标；恢复 enabled 与标签）。"""
    if not confirm:
        raise ValueError("undo 需要 confirm=True")
    rec = None
    for row in read_decisions(limit=2000):
        if row.get("decision_id") == decision_id:
            rec = row
            break
    if rec is None:
        raise KeyError("找不到 decision_id=%s" % decision_id)
    sid = str(rec["skill_id"])
    service.set_enabled(sid, bool((rec.get("before") or {}).get("enabled", True)))
    try:
        service.update(sid, {"tags": list((rec.get("before") or {}).get("tags") or [])})
    except Exception as e:  # noqa: BLE001
        logger.warning("[conflict_auto] 恢复标签失败 %s: %s", sid, e)
    _reset_service_cache()
    _audit(sid, rec, status="undone", action="skill.conflict.auto_undo")
    return {"ok": True, "skill_id": sid, "restored_enabled": bool((rec.get("before") or {}).get("enabled", True))}


def read_decisions(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        if not DECISIONS_PATH.exists():
            return []
        rows = []
        with DECISIONS_PATH.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        return rows[-max(1, limit):][::-1]
    except OSError:
        return []


def _append(rec: Dict[str, Any]) -> None:
    try:
        DECISIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with DECISIONS_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        logger.warning("[conflict_auto] 决策台账写入失败: %s", e)


def _audit(skill_id: str, rec: Dict[str, Any], *, status: str,
           action: str = "skill.conflict.auto_disable") -> None:
    try:
        from agent.audit import audit as _audit_facade
        _audit_facade.record(action, subject="skill:" + skill_id,
                             payload={"decision_id": rec.get("decision_id"),
                                      "kind": rec.get("kind"),
                                      "reason": rec.get("reason"),
                                      "before": rec.get("before")},
                             source="agent", status=status)
    except Exception as e:  # noqa: BLE001 审计失败不回滚动作
        logger.warning("[conflict_auto] 审计写入失败 %s: %s", skill_id, e)


PLAN_PATH = _ROOT / "data" / "skill_conflict_plan.json"
TASK_NAME = "技能冲突自动处置"


def _service() -> Any:
    from agent.skills_mgmt.service import SkillsMgmtService
    return SkillsMgmtService()


def write_plan(service: Any = None) -> Dict[str, Any]:
    """产一份计划并落盘（供界面直接读，不用每次重算）。"""
    svc = service if service is not None else _service()
    out = plan(svc)
    out["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        PLAN_PATH.parent.mkdir(parents=True, exist_ok=True)
        PLAN_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as e:
        logger.warning("[conflict_auto] 计划落盘失败: %s", e)
    return out


def register_scheduler(interval_hours: float = 24.0) -> Dict[str, Any]:
    """注册每日「技能冲突自动处置」任务。

    每日产计划（data/skill_conflict_plan.json）；对系统判定**有增量**的原生重叠技能
    自动按「增量吸收」打标（absorbed / native-overlap，非破坏、可撤销）；
    停用仍需界面确认（删除永远留给人工，破坏性动作不交给定时任务独自做）。
    """
    from agent.task_scheduler import get_scheduler

    sched = get_scheduler()

    def _tick() -> None:
        try:
            svc = _service()
            first = plan(svc)
            absorb_items = [i for i in first["items"] if i.get("action") == "absorb"]
            applied = 0
            if absorb_items:
                applied = apply(svc, absorb_items, confirm=True,
                                actor="auto_conflict_daily").get("absorbed", 0)
            p = write_plan(svc)
            logger.info("[conflict_auto] 计划已生成 disable=%d escalate=%d（本轮自动吸收打标 %d）",
                        p["summary"]["disable"], p["summary"]["escalate"], applied)
        except Exception as e:  # noqa: BLE001 失败只记日志，不中断调度
            logger.warning("[conflict_auto] 计划生成失败: %s", e)

    sched.add_interval_task(
        TASK_NAME, func=_tick, interval_seconds=int(max(1.0, interval_hours) * 3600),
        zero_token=True, owner="agent/skills_mgmt/conflict_auto.py",
        zero_token_note="规则判据产计划+判定增量（不调 LLM）；有增量自动打 absorbed/native-overlap 标（可撤销），停用动作仍需界面确认",
    )
    return {"task": TASK_NAME, "registered": True, "interval_hours": interval_hours,
            "mode": "plan_with_auto_absorb"}
