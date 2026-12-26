"""子代理冷恢复 resume（P2-4 P1）——显式恢复一条已结束/中断的历史 run。

【边界（与方案稿 docs/plan/2026-12-25-P2子代理持久化与P3会话恢复方案.md 一致）】
- 默认关闭：`CP_SUBAGENT_RESUME_ENABLED=1` 才允许；关时动作直接拒绝（resume_disabled）。
- 不自动复活：只有显式调用（subagent_control action=resume / API）才会新建一次委派。
- 新 run：新 delegation_id / 新 RunHandle，`resumed_from=旧 run_id`；旧 run 本身不改。
- 输入 = 原 goal/constraints/prior_artifacts/prohibitions/artifact_format + 旧结果摘要
  （replay=transcript 时再加脱敏 transcript 最近 N 条）。
- 不继承旧授权与凭据：工具子集按**当前**默认子只读白名单重算（line 再收窄）；
  不传旧 credentials/secret_refs；审批不随 transcript 继承（每次调用仍走当前治理）。
- 原 line 不可用 → container 直接 fail-closed（E_SUBAGENT_LINE_UNAVAILABLE），不回退全授。
- 同一 run 最多显式恢复 `MAX_RESUMES_PER_RUN=2` 次（按注册表里 resumed_from 计数）。
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Mapping
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 冷恢复总开关（默认关）
RESUME_ENV = "CP_SUBAGENT_RESUME_ENABLED"
#: 同一 run 最多显式恢复次数
MAX_RESUMES_PER_RUN = 2
#: replay 档：summary（只旧结果摘要）| transcript（+ 最近脱敏 transcript）
REPLAY_MODES = ("summary", "transcript")
#: transcript 档带多少条 / 总字符上限（截断，不整段灌上下文）
TRANSCRIPT_REPLAY_ENTRIES = 10
TRANSCRIPT_REPLAY_CHARS = 4000


def resume_enabled() -> bool:
    """冷恢复开关（`CP_SUBAGENT_RESUME_ENABLED=1/true/on` 才开；缺省关）。"""
    raw = str(os.environ.get(RESUME_ENV, "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _audit(action: str, *, target: str, payload: Dict[str, Any], status: str) -> None:
    """审计（best-effort；失败不影响恢复结果）。"""
    try:
        from agent.audit.facade import audit as _audit_facade
        _audit_facade.record(action, actor="subagent.resume",
                             subject="subagent_run:%s" % (target or ""),
                             payload=dict(payload), status=status)
    except Exception:  # noqa: BLE001
        pass


def _find(registry: Any, target: str) -> Any:
    """按 run_id → delegation_id → path 找句柄（与 subagent_control._find 同口径）。"""
    text = str(target or "").strip()
    if not text:
        return None
    handle = registry.get(text)
    if handle is not None:
        return handle
    handle = registry.by_delegation(text)
    if handle is not None:
        return handle
    by_path = getattr(registry, "by_path", None)
    return by_path(text) if callable(by_path) else None


def _deny(target: str, code: str, error: str, **extra: Any) -> Dict[str, Any]:
    """拒绝恢复：返回统一形状 + 写 `subagent.resume.denied` 审计。"""
    payload = {"code": code, "error": error}
    payload.update({k: v for k, v in extra.items() if v is not None})
    _audit("subagent.resume.denied", target=target, payload=payload, status="denied")
    out: Dict[str, Any] = {"ok": False, "action": "resume", "code": code, "error": error}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def _resume_note(old: Any, registry: Any, replay: str) -> Optional[str]:
    """构造恢复时追加到 constraints 的上下文说明（transcript 档缺 transcript 返回 None）。"""
    summary = str(getattr(old, "last_output", "") or "").strip() or "（上次运行没有记录结果摘要）"
    lines = [
        "【恢复自子代理运行 %s（状态 %s）】" % (getattr(old, "run_id", ""), getattr(old, "status", "")),
        "上次结果摘要：%s" % summary[:1500],
        "本次是显式冷恢复：原授权/凭据/审批不继承，工具与权限按当前治理重算。",
    ]
    if replay == "transcript":
        rows = registry.read_transcript(old.run_id, limit=TRANSCRIPT_REPLAY_ENTRIES)
        if not rows:
            return None
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
        if len(text) > TRANSCRIPT_REPLAY_CHARS:
            text = text[:TRANSCRIPT_REPLAY_CHARS] + "…[transcript 已截断]"
        lines.append("上一轮 transcript 最近 %d 条（已脱敏）：\n%s" % (len(rows), text))
    return "\n".join(lines)


def resume_run(target: str, *, replay: str = "summary", timeout_seconds: Any = None,
               mgr: Any = None, llm: Any = None, dl: Any = None,
               source: str = "tool") -> Dict[str, Any]:
    """冷恢复一条历史/已结束的 run（新委派；不复活旧 handle）。

    Args:
        target: run_id / delegation_id / path（与 subagent_control 同寻址）。
        replay: summary（默认）| transcript。
        timeout_seconds: 覆盖原超时（可不传）。
        mgr / llm: 生命周期管理器与母体 LLM；缺省从 dl（工具注册时的 DigitalLife）取。
        source: 委派来源标注（tool / ui）。
    """
    from agent.subagent import runs as runs_mod

    if not runs_mod.enabled():
        return {"ok": False, "action": "resume", "code": "disabled",
                "error": "运行中子代理控制已关闭（CP_SUBAGENT_CONTROL_ENABLED=0）"}
    if not resume_enabled():
        return _deny(target, "resume_disabled",
                     "子代理冷恢复未开启（%s=1 才允许显式 resume）" % RESUME_ENV)
    mode = str(replay or "summary").strip().lower()
    if mode not in REPLAY_MODES:
        return _deny(target, "resume_invalid_replay",
                     "replay 只支持 %s；收到 %r" % ("/".join(REPLAY_MODES), replay))
    registry = runs_mod.run_registry
    handle = _find(registry, target)
    if handle is None:
        return _deny(target, "run_not_found",
                     "没有这个 run（先 action=list status=all 找历史 run）")
    old_id = str(handle.run_id or "")
    if handle.status == "running":
        return _deny(old_id, "run_not_finished",
                     "该 run 还在运行中：不能冷恢复（要追加指令用 send / 打断用 interrupt）")
    data = handle.resume_input if isinstance(handle.resume_input, dict) else {}
    if not str(data.get("goal") or "").strip() or not str(data.get("artifact_format") or "").strip():
        return _deny(old_id, "resume_data_missing",
                     "该 run 没有可用的恢复输入（旧记录未落 resume_input，或当时持久化未开启）；无法冷恢复")
    used = registry.count_resumed_from(old_id) if hasattr(registry, "count_resumed_from") else 0
    if used >= MAX_RESUMES_PER_RUN:
        return _deny(old_id, "resume_limit_reached",
                     "该 run 已显式恢复 %d 次（上限 %d）" % (used, MAX_RESUMES_PER_RUN),
                     resumed_count=used, max_resumes=MAX_RESUMES_PER_RUN)
    if mgr is None and dl is not None:
        mgr = getattr(dl, "_subagent_mgr", None)
    if llm is None and dl is not None:
        llm = getattr(dl, "_llm", None)
    if mgr is None or not callable(getattr(mgr, "delegate", None)):
        return _deny(old_id, "resume_unavailable",
                     "子代理生命周期管理器不可用（无法执行 resume）")
    # 超时：显式参数优先，其次原契约⑦（先校验参数，再探测执行通道）
    if timeout_seconds in (None, ""):
        raw_timeout = data.get("timeout_seconds")
    else:
        raw_timeout = timeout_seconds
    try:
        timeout = float(raw_timeout or 0)
    except (TypeError, ValueError):
        return _deny(old_id, "resume_invalid_timeout", "timeout_seconds 必须是正数秒")
    if not (timeout > 0):
        return _deny(old_id, "resume_invalid_timeout", "timeout_seconds 必须是正数秒")
    if llm is None:
        try:
            from agent.subagent.channel import default_agent_cli
            local_on = False
            try:
                from agent.subagent.local_inference import local_backend_enabled
                local_on = bool(local_backend_enabled())
            except Exception:  # noqa: BLE001
                local_on = False
            if not default_agent_cli() and not local_on:
                return _deny(old_id, "resume_no_channel",
                             "未配置执行通道（既无 LLM 也无外部 agent CLI）")
        except Exception:  # noqa: BLE001
            pass
    note = _resume_note(handle, registry, mode)
    if note is None:
        return _deny(old_id, "resume_transcript_missing",
                     "该 run 没有可用的 transcript（replay=transcript 需要先有脱敏 transcript 落盘）；"
                     "可改用 replay=summary")
    try:
        constraints = [str(x) for x in (data.get("constraints") or []) if str(x).strip()]
        if not constraints:
            constraints = ["按原委派目标继续（原记录未含约束）"]
        constraints.append(note)
        meta: Dict[str, Any] = {
            "name": str(handle.name or handle.subagent or "resume") or "resume",
            "subagent": str(handle.subagent or handle.name or "resume") or "resume",
            "resumed_from": old_id,
        }
        for key in ("line_id", "role_template", "model_id"):
            val = str(data.get(key) or "")
            if val:
                meta[key] = val
        trace_id = ""
        try:
            from agent.monitoring.tracing import get_trace_id
            trace_id = str(get_trace_id() or "")
        except Exception:  # noqa: BLE001
            trace_id = ""
        from agent.subagent.delegation import DelegationContext
        ctx = DelegationContext(
            goal=str(data["goal"]),
            constraints=constraints,
            prior_artifacts=list(data.get("prior_artifacts") or []),
            prohibitions=list(data.get("prohibitions") or []),
            artifact_format=str(data["artifact_format"]),
            budget_tokens=int(data.get("budget_tokens") or 0) or 20000,
            timeout_seconds=timeout,
            callback_url=str(data.get("callback_url") or "internal://resume"),
            trace_id=trace_id,
            delegation_id="dlg-resume-" + uuid.uuid4().hex[:8],
            metadata=meta,
        )
        config = _build_config(handle, data, llm)
        if config is None:
            return _deny(old_id, "resume_build_failed", "无法重建子代理配置")
        role = _resolve_role(config)
        if role is None:
            return _deny(old_id, "resume_role_unavailable",
                         "原角色模板当前不可用（词表里找不到）；已拒绝恢复，不回退成全授")
        # 依赖纪律：subagent 包内不 import agent.tools（否则 assembly → tools.subagent_tools
        # → container → assembly 成环，被 test_arch_cycle_contracts 拦）。默认工具子集直接从
        # agent.subagent.default_tools 取；结果映射在本模块自备（只做叶子字段搬运）。
        from agent.subagent.default_tools import _default_subagent_tools
        from agent.subagent.readonly_policy import filter_allowed_tools
        granted = filter_allowed_tools(_default_subagent_tools())
        llm_res = None
        run_llm = llm
        try:
            from agent.subagent.llm_factory import (
                host_llm_config, resolve_provider_llm, resolve_subagent_llm)
            model_id = str(data.get("model_id") or "")
            effort = str(data.get("reasoning_effort") or "") or None
            try:
                temp = (float(data["llm_temperature"])
                        if data.get("llm_temperature") is not None else None)
            except (TypeError, ValueError):
                temp = None
            # 【2026-12-25 P2-5】原 run 按次选了宿主实例/推理等级/温度：恢复时按当前宿主
            # 配置重建同一路由（实例已停用/歧义 ⇒ resolver 回退母体并带 error，可见）。
            provider_key = str(data.get("llm_instance_id") or data.get("provider") or "").strip()
            if provider_key:
                llm_res = resolve_provider_llm(
                    provider_key, host_llm_config(), parent_llm=llm, model_id=model_id,
                    temperature=temp, reasoning_effort=effort)
            else:
                llm_res = resolve_subagent_llm(
                    model_id, parent_llm=llm, temperature=temp, reasoning_effort=effort)
            if llm_res is not None and llm_res.llm is not None:
                run_llm = llm_res.llm
        except Exception as exc:  # noqa: BLE001 解析失败回退母体（结果里如实报错）
            logger.warning("[resume] 模型解析失败（回退母体）: %s", type(exc).__name__)
        _audit("subagent.resume", target=old_id,
               payload={"resumed_from": old_id, "replay": mode, "new_delegation_id": ctx.delegation_id,
                        "line_id": meta.get("line_id", ""), "role_template": meta.get("role_template", "")},
               status="started")
        outcome = mgr.delegate(
            config, ctx, llm=run_llm, destroy_after=True,
            tools=granted, authorized_capabilities=granted,
            system_prompt=role.system_prompt, role_tier=role.tier, source=source)
        result = _result_payload(outcome, ctx)
        new_handle = registry.by_delegation(ctx.delegation_id)
        result.update({
            "action": "resume", "resumed_from": old_id, "replay": mode,
            "new_run_id": str(getattr(new_handle, "run_id", "") or ""),
            "new_delegation_id": ctx.delegation_id,
        })
        if llm_res is not None:
            result["llm"] = llm_res.to_dict()
        result["role"] = role.to_dict()
        _audit("subagent.resume", target=old_id,
               payload={"resumed_from": old_id, "replay": mode, "new_run_id": result["new_run_id"],
                        "new_delegation_id": ctx.delegation_id, "ok": bool(result.get("ok")),
                        "error_code": str(result.get("error_code") or "")},
               status="success" if result.get("ok") else "failed")
        return result
    except Exception as exc:  # noqa: BLE001 工具链路绝不外抛
        logger.error("[resume] 冷恢复异常: %s", exc, exc_info=True)
        _audit("subagent.resume", target=old_id,
               payload={"resumed_from": old_id, "replay": mode, "error": type(exc).__name__},
               status="failed")
        return {"ok": False, "action": "resume", "code": "resume_failed",
                "error": "冷恢复异常: %s" % type(exc).__name__}


def _result_payload(outcome: Any, ctx: Any) -> Dict[str, Any]:
    """ExecutionOutcome → 工具结果 dict（与 delegate 工具同口径的叶子字段搬运）。"""
    ok = bool(getattr(outcome, "ok", False))
    result: Dict[str, Any] = {
        "ok": ok,
        "delegation_id": str(getattr(outcome, "delegation_id", "") or
                             getattr(ctx, "delegation_id", "") or ""),
        "tier": str(getattr(outcome, "tier", "") or ""),
        "duration_ms": round(float(getattr(outcome, "duration_ms", 0.0) or 0.0), 2),
    }
    trace_id = str(getattr(outcome, "trace_id", "") or "")
    if trace_id:
        result["trace_id"] = trace_id
    artifacts = getattr(outcome, "artifacts", ()) or ()
    if artifacts:
        result["artifact_count"] = len(artifacts)
        result["artifacts"] = [dict(a) if isinstance(a, Mapping) else {"value": str(a)}
                               for a in list(artifacts)[:20]]
    summary = ""
    payload = getattr(outcome, "payload", None)
    if isinstance(payload, Mapping):
        for key in ("summary", "result", "conclusion"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                summary = val.strip()
                break
    if not summary:
        text = str(getattr(outcome, "output_text", "") or "").strip()
        if text:
            summary = "（以下为子代理原始输出，未经云枢复核，引用前需自行校验）\n" + text
    if summary:
        result["result"] = summary[:2000]
    if not ok:
        result["error_code"] = str(getattr(outcome, "error_code", "") or "")
        result["error"] = str(getattr(outcome, "error", "") or "委派未成功（上游未给出原因）")
        sub_reason = str(getattr(outcome, "sub_reason", "") or "")
        if sub_reason:
            result["sub_reason"] = sub_reason
    return result


def _build_config(handle: Any, data: Dict[str, Any], llm: Any) -> Any:
    """按当前词表重建 SubagentConfig（只复用声明字段；记忆/审批/凭据一律不继承）。"""
    try:
        from agent.subagent.container import SubagentConfig
        from agent.subagent.llm_factory import model_name
        model_id = str(data.get("model_id") or "") or (model_name(llm) if llm is not None else "")
        config = SubagentConfig(
            name=str(handle.name or handle.subagent or "resume") or "resume",
            model_id=model_id,
            role_template=str(data.get("role_template") or ""),
            line_id=str(data.get("line_id") or ""),
        )
        temp = data.get("llm_temperature")
        if temp is not None:
            try:
                config.llm_temperature = float(temp)
            except (TypeError, ValueError):
                pass
        return config
    except Exception as exc:  # noqa: BLE001
        logger.warning("[resume] 重建配置失败: %s", type(exc).__name__)
        return None


def _resolve_role(config: Any) -> Any:
    """按当前词表解析角色；原模板已不可用返回 None（fail-closed）。"""
    try:
        from agent.subagent.role_templates import resolve_subagent_role
        role = resolve_subagent_role(config.role_template, config.role_text, config.role_mode)
        if getattr(role, "error", ""):
            return None
        return role
    except Exception:  # noqa: BLE001
        return None


__all__ = ["resume_enabled", "resume_run", "RESUME_ENV", "REPLAY_MODES",
           "MAX_RESUMES_PER_RUN"]
