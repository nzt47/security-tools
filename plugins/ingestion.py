# plugins/ingestion.py
"""吞噬（ingestion）HTTP 薄层：只做鉴权 / 信封 / 参数校验，调域模块。

端点（P0）：

- `POST /api/ingestion/preview`：来源 → 适配器 → 三级判定 → 可预览计划（dry-run）；
- `POST /api/ingestion/commit`：按已预览的 `plan_id` + 显式 `confirm=true` 落库。

约定（与 plugins/skills.py 的 PLAN-1 §4 同源）：

- 本模块顶层只 import flask / plugin_api / 轻量模型；`agent.ingestion.service`
  在视图函数内延迟 import（重依赖都在 service 内部懒加载）；
- 业务判定、归一化、安装全部在 `agent.ingestion` 域模块里，本文件不写第二套口径；
- 变更型接口一律 `@require_auth`（与 experience.py 同款），未确认/未预览不写文件。

【为什么 commit 不接收 plan 对象】服务端不保存计划（无状态）。commit 只收
`plan_id`，由域模块重算预览并比对 —— 这样重启不失效，也不会"按旧计划装新内容"。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from flask import Blueprint, request

from agent.api_envelope import ok as _ok, problem as _problem
from agent.ingestion.models import IngestionError, IngestSource, InvalidSource

from .plugin_api import Plugin, register_plugin, require_auth as _require_token

logger = logging.getLogger(__name__)

bp = Blueprint("ingestion", __name__)


def _job_step(draft_id: str, status: str, *, form: str = "", title: str = "",
              artifacts: str = "", target: Optional[Dict[str, str]] = None,
              note: str = "") -> None:
    """S1：推进**统一转化作业台账**（best-effort —— 台账坏了不许影响登记）。

    新作业直接落在目标状态（导入既有草稿的路径）；已有作业按状态机前进。

    【2026-12-19 修】草稿评审的「登记/登记并启用」绕过了 normalized/reviewed：
    状态机里 candidate→registered 非法（只能 candidate→reviewed→registered→enabled），
    旧代码的 transition 抛 JobError 被 except 吞掉 ⇒ 台账一直停在 candidate
    （实测 53 条 candidate 里 47 条的草稿早已 registered+enabled）。现在补齐合法中间态；
    register_failed 映射到合法终态 failed（失败后可退候选重试）。
    """
    try:
        from agent.skills_mgmt.transform import jobs as _jobs

        jid = _jobs.job_id("ingestion", draft_id)
        if status == "register_failed":
            status = "failed"
        if _jobs.get_job(jid) is None:
            _jobs.upsert_job(source="ingestion", source_ref=draft_id, form=form,
                             title=title, artifacts=artifacts, target=target,
                             status=status, note=note)
            return
        cur = str((_jobs.get_job(jid) or {}).get("status") or "candidate")
        if status in ("registered", "enabled") and cur in ("candidate", "reviewed"):
            if cur == "candidate":
                _jobs.transition(jid, "reviewed", note=note)
            _jobs.transition(jid, "registered", note=note)
            cur = "registered"
        if status == "enabled" and cur == "registered":
            _jobs.transition(jid, "enabled", target=target, note=note)
            return
        _jobs.transition(jid, status, target=target, note=note)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[ingestion] 作业台账推进失败 draft=%s status=%s: %s",
                       draft_id, status, exc)

#: 单个请求体上限（防止把超大 JSON 读进内存；正文上限另由 service 的 TEXT 限制兜底）
_MAX_REQUEST_BYTES = 1_000_000


def _fail(exc: IngestionError):
    """领域错误 → RFC 9457 problem（状态码/类型/标题由域模型单点定义）。"""
    detail = exc.detail
    scores = getattr(exc, "scores", None)
    if scores:
        detail = (detail + "；打分：" if detail else "打分：") + "、".join(
            f"{name}={score}" for name, score in sorted(scores.items()))
    return _problem(int(exc.status), title=exc.title, detail=detail, type_slug=exc.code)


def _json_body() -> Dict[str, Any]:
    if request.content_length and request.content_length > _MAX_REQUEST_BYTES:
        from agent.ingestion.models import SourceTooLarge
        raise SourceTooLarge(
            f"请求体超过 {_MAX_REQUEST_BYTES} 字节上限",
            detail="请改用本机路径（source.path），不要通过 HTTP 上传超大正文。",
        )
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise InvalidSource("请求体必须是 JSON 对象")
    return body


def _source_from_body(body: Dict[str, Any]) -> IngestSource:
    """接受 `{"source": ...}`，也接受顶层 `path` / `text`（便于 CLI 直接调）。"""
    raw = body.get("source")
    if raw is None:
        if "path" in body or "text" in body:
            raw = {"path": body.get("path"), "text": body.get("text"),
                   "label": body.get("label"),
                   "ecosystem": body.get("ecosystem") or body.get("ecosystem_hint")}
        else:
            raise InvalidSource("缺少 source（或顶层 path / text）")
    return IngestSource.from_mapping(raw)


def _plan_payload(plan: Any) -> Dict[str, Any]:
    payload = {"plan": plan.to_dict()}
    # 步骤数随预览一起回给前端：form=workflow 时若为 0，提交会被拒（工作流需要可绑定步骤），
    # 与其等用户点完"生成草稿"才 400，不如在预览卡片上先说清。
    try:
        from agent.ingestion import drafts as _drafts
        body = getattr(getattr(plan, "skill", None), "body", "") or ""
        payload["steps_count"] = len(_drafts.extract_steps(body))
    except Exception:  # noqa: BLE001 步骤数只是提示，取不到不影响预览
        payload["steps_count"] = None
    return payload


def _resolve_llm_client() -> Any:
    """运行时 LLM 客户端（P2）。

    【为什么在插件层解析】app_server 的 `_Yunshu._llm` 是进程内真实实例；
    域模块不应 import app_server（循环/分层红线）。插件层允许**首次请求时**
    延迟 import app_server（与 plugin_api 的 require_token 回退同一做法），
    取不到再回退域模块的 `default_llm_client()`；两者都取不到 = None，
    preview(rewrite=true) 会如实失败并写存档，绝不伪造。
    """
    try:
        import app_server  # noqa: PLC0415 首次请求时 app_server 已加载
        yunshu = getattr(app_server, "_Yunshu", None)
        for attr in ("_llm", "llm", "llm_service"):
            client = getattr(yunshu, attr, None) if yunshu is not None else None
            if client is not None:
                return client
    except Exception:  # noqa: BLE001 app_server 未加载/未就绪不致命
        pass
    try:
        from agent.ingestion import service
        return service._default_llm_client()  # noqa: SLF001 同包域入口
    except Exception:  # noqa: BLE001
        return None


@bp.route("/api/ingestion/preview", methods=["POST"])
@_require_token
def api_ingestion_preview():
    """吞噬预览：识别来源并生成 L0/L1/L2 计划；rewrite=true 时额外生成重写草稿与存档。"""
    try:
        body = _json_body()
        source = _source_from_body(body)
        rewrite = body.get("rewrite") is True
        from agent.ingestion import service
        plan = service.preview(source, rewrite=rewrite, dedupe=True,
                               llm_client=_resolve_llm_client() if rewrite else None)
    except IngestionError as exc:
        return _fail(exc)
    if rewrite and plan.archive_id:
        message = ("重写草稿已生成并写存档（请人工预览后带 archive_id 提交）"
                   if plan.rewritten else
                   "重写未通过校验，原文/输出已存档（见 rewrite_errors）")
    elif rewrite:
        message = "来源已是 L0/L1，已忽略 rewrite（未调用 LLM、未写存档）"
    else:
        message = "预览已生成（未写任何文件）"
    return _ok(_plan_payload(plan), message=message)


@bp.route("/api/ingestion/sources", methods=["GET"])
@_require_token
def api_ingestion_sources():
    """吞噬源探测：列出配置根（默认 claude/openclaw/trae）下的可预览候选，只读不写。"""
    from agent.ingestion import sources
    data = sources.discover_sources()
    return _ok({"sources": data}, message="已探测本机吞噬源（只读）")


@bp.route("/api/ingestion/store/search", methods=["GET"])
@_require_token
def api_ingestion_store_search():
    """商店发现：ClawHub / GitHub 搜索 → 只读结果（每条带可进 URL 来源的 download_url）。"""
    from agent.ingestion import store_search
    q = str(request.args.get("q") or "").strip()
    source = str(request.args.get("source") or "all").strip().lower()
    try:
        limit = int(request.args.get("limit") or 8)
    except (TypeError, ValueError):
        return _problem(400, title="limit 非法", detail="limit 必须是整数", type_slug="store-limit-invalid")
    try:
        data = store_search.search_store(q, source=source, limit=limit)
    except store_search.StoreSearchError as exc:
        return _problem(400, title="商店搜索参数错误", detail=str(exc), type_slug="store-search-invalid")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[ingestion] 商店搜索失败: %s", exc)
        return _problem(500, title="商店搜索失败", detail=type(exc).__name__, type_slug="store-search-failed")
    return _ok(data, message="商店搜索结果（只读；确认后填 URL 来源 preview）")


@bp.route("/api/ingestion/commit", methods=["POST"])
@_require_token
def api_ingestion_commit():
    """吞噬落库：按 plan_id 安装；L2 需带 preview(rewrite=true) 生成的 archive_id。"""
    try:
        body = _json_body()
        source = _source_from_body(body)
        plan_id = str(body.get("plan_id") or "").strip()
        if not plan_id:
            raise InvalidSource("缺少 plan_id（先调用 /api/ingestion/preview）")
        from agent.ingestion import service
        result = service.commit(
            source,
            plan_id=plan_id,
            confirm=body.get("confirm") is True,
            archive_id=str(body.get("archive_id") or "").strip(),
            rewrite=body.get("rewrite") is True,
            merge_into=str(body.get("merge_into") or "").strip(),
            form=str(body.get("form") or "skill").strip().lower(),
            draft_only=body.get("draft_only") is True,
        )
    except IngestionError as exc:
        return _fail(exc)
    message = "已生成草稿（未安装/未启用）" if result.draft else "已安装为云枢技能"
    return _ok({"result": result.to_dict()}, message=message)


@bp.route("/api/ingestion/direct", methods=["POST"])
@_require_token
def api_ingestion_direct():
    """直通：一段文本 → 一份草稿（一次调用，跳过分级/确认两道闸）

    来源本来就是文本时，适配器探测与 L0/L1/L2 判定只有「去重提示」有用；
    本端点把 preview + commit 合成一步，**仍只产出草稿**（不安装/不注册/不启用）。
    L2 文本默认拒绝（needs_rewrite），除非 allow_rewrite=true 才代跑一次 LLM 重写。
    """
    try:
        body = _json_body()
        if body.get("confirm") is not True:
            from agent.ingestion.models import ConfirmationRequired
            raise ConfirmationRequired(
                "直通需要显式 confirm=true",
                detail="未确认的请求不会写任何文件；确认后只落草稿。",
            )
        allow_rewrite = body.get("allow_rewrite") is True
        from agent.ingestion import service
        result, plan = service.direct(
            str(body.get("text") or ""),
            form=str(body.get("form") or "skill").strip().lower(),
            label=str(body.get("label") or ""),
            allow_rewrite=allow_rewrite,
            llm_client=_resolve_llm_client() if allow_rewrite else None,
        )
    except IngestionError as exc:
        return _fail(exc)
    return _ok({
        "result": result.to_dict(),
        "plan": {
            "plan_id": plan.plan_id,
            "level": plan.conformance.level,
            "adapter": plan.adapter,
            "rewritten": plan.rewritten,
            "dedupe": list(plan.dedupe),
            "warnings": list(plan.warnings),
            "merge_suggestion": plan.merge_suggestion,
        },
    }, message="已直通生成草稿（未安装/未注册/未启用）")


@bp.route("/api/ingestion/drafts", methods=["GET"])
@_require_token
def api_ingestion_drafts():
    """列出吞噬生成的骨架草稿（隔离区）。

    Why 单独一个端点：tool/workflow 草稿**不注册、不进 /api/skills-mgmt/queue**，
    用户生成后去「草稿评审」看不到任何东西。评审页据此展示真实产物 + 目录 + 警告。
    """
    from agent.ingestion import drafts
    try:
        items = drafts.list_drafts()
    except Exception as exc:  # noqa: BLE001 读取失败要如实报错，不静默返回空列表
        return _problem(500, title="读取草稿失败", detail=type(exc).__name__,
                        type_slug="draft-list-failed")
    return _ok({"items": items, "total": len(items)})


@bp.route("/api/ingestion/drafts/<draft_id>/text", methods=["GET"])
@_require_token
def api_ingestion_draft_text(draft_id: str):
    """只读预览草稿的正文文件（详情抽屉用；SKILL.md / CARD.md / README.md 白名单）。"""
    from agent.ingestion import drafts
    name = str(request.args.get("file") or "SKILL.md")
    try:
        result = drafts.read_draft_text(draft_id, name)
    except FileNotFoundError as exc:
        return _problem(404, title="草稿正文不存在", detail=str(exc), type_slug="draft-text-not-found")
    except ValueError as exc:
        return _problem(400, title="非法草稿文件", detail=str(exc), type_slug="draft-text-invalid")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[ingestion] 读取草稿正文失败 draft=%s: %s", draft_id, exc)
        return _problem(500, title="读取草稿正文失败", detail=type(exc).__name__,
                        type_slug="draft-text-failed")
    return _ok({"text": result})


@bp.route("/api/ingestion/drafts/<draft_id>", methods=["DELETE"])
@_require_token
def api_ingestion_draft_delete(draft_id: str):
    """删除一个骨架草稿目录（不可恢复；只删隔离区，按目录 listing 等值匹配）。"""
    from agent.audit.facade import audit
    from agent.ingestion import drafts
    try:
        ok = drafts.delete_draft(draft_id)
    except Exception as exc:  # noqa: BLE001
        return _problem(500, title="删除草稿失败", detail=type(exc).__name__,
                        type_slug="draft-delete-failed")
    if not ok:
        return _problem(404, title="草稿不存在", detail="按 draft_id 未找到可删除的草稿目录",
                        type_slug="draft-not-found")
    try:
        audit.record("ingestion.draft_delete", subject=draft_id,
                     payload={"draft_id": draft_id})
    except Exception:  # noqa: BLE001 删除已生效，审计失败不回滚（只丢失一条记录）
        pass
    return _ok({"deleted": draft_id})



@bp.route("/api/ingestion/drafts/<draft_id>/register", methods=["POST"])
@_require_token
def api_ingestion_draft_register(draft_id: str):
    """把隔离草稿登记成真实能力（技能/工具/工作流）；enable=true 时一并启用。

    【为什么不做成自动】草稿期的价值就是"人看一眼再进台账"：登记默认**不启用**，
    启用要额外的 confirm=true —— 与「新工具默认 enabled:false 先观察」同源。
    """
    from agent.audit.facade import audit
    from agent.ingestion import register_draft as register_mod
    try:
        body = _json_body()
    except IngestionError as exc:
        return _fail(exc)
    enable = body.get("enable") is True
    if enable and body.get("confirm") is not True:
        return _problem(400, title="需要显式确认",
                        detail="登记本身不改状态；一并启用要 confirm=true",
                        type_slug="confirm-required")
    try:
        result = register_mod.register_draft(draft_id, enable=enable)
    except FileNotFoundError as exc:
        logger.warning("[ingestion] 登记时草稿不存在 draft=%s: %s", draft_id, exc)
        return _problem(404, title="草稿不存在",
                        detail="草稿 %s 不存在（详见服务日志）" % draft_id,
                        type_slug="draft-not-found")
    except register_mod.RegisterError as exc:
        logger.warning("[ingestion] 登记失败 draft=%s: %s", draft_id, exc)
        # 失败也要在队列里留痕（否则第二次点「登记」时，人只看到同一个 400，
        # 却不知道上次卡在哪一步）。状态用 register_failed，note 存**固定文案**。
        _job_step(draft_id, "register_failed", form="",
                  note="登记失败（详见服务日志）：" + (exc.message or "")[:120])
        return _problem(400, title="登记失败", detail=exc.message,
                        type_slug="draft-register-failed")
    try:
        audit.record("ingestion.draft_register", subject=draft_id,
                     payload={"draft_id": draft_id, "form": result.get("form"),
                              "enabled": bool(enable),
                              "target": str(result.get("target") or "")})
    except Exception:  # noqa: BLE001 登记已生效，审计失败不回滚
        pass
    _job_step(draft_id, "enabled" if enable else "registered", form=str(result.get("form") or "skill"),
              title=str(result.get("skill_id") or result.get("tool_name") or result.get("workflow_id") or draft_id),
              note="已登记" + ("并启用" if enable else "（未启用）"))
    return _ok({"result": result}, message="已登记" + ("并启用" if enable else "（未启用，去技能中心/工具页启用）"))

@bp.route("/api/ingestion/drafts/<draft_id>/merge", methods=["POST"])
@_require_token
def api_ingestion_draft_merge(draft_id: str):
    """草稿评审「合并到建议目标」：skill 草稿先登记 → merge_duplicate_skills → 清 file track → manifest merged。"""
    from agent.audit.facade import audit
    body = _json_body()
    if body.get("confirm") is not True:
        return _problem(400, title="需要显式确认",
                        detail="合并会删除被并方（并入目标）—— confirm=true",
                        type_slug="confirm-required")
    from agent.ingestion import register_draft as register_mod
    try:
        result = register_mod.merge_draft(draft_id, target_id=str(body.get("target_id") or "").strip())
    except FileNotFoundError as exc:
        return _problem(404, title="草稿不存在", detail=str(exc), type_slug="draft-not-found")
    except register_mod.RegisterError as exc:
        return _problem(400, title="合并失败", detail=exc.message, type_slug="draft-merge-failed")
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    try:
        audit.record("ingestion.draft_merge", subject=draft_id,
                     payload={"draft_id": draft_id, "merged_into": result.get("merged_into"),
                              "removed_id": result.get("removed_id"),
                              "merged_fields": result.get("merged_fields")})
    except Exception:  # noqa: BLE001 审计失败不回滚已成功的合并
        pass
    try:
        _job_step(draft_id, "archived", form="skill",
                  title=str(result.get("merged_into") or ""),
                  note="已合并到 %s（草稿评审）" % (result.get("merged_into") or ""))
    except Exception:  # noqa: BLE001
        pass
    return _ok({"result": result}, message="已合并到 " + str(result.get("merged_into") or ""))

@bp.route("/api/ingestion/drafts/<draft_id>/autobind", methods=["POST"])
@_require_token
def api_ingestion_draft_autobind(draft_id: str):
    """AI 自动绑定：把步骤描述映射到真实工具 + 参数模板（默认 dry-run）。

    - apply=false：只回提议（写盘前先给人看）；
    - apply=true 且 confirm=true：写回草稿 JSON 与 manifest（不注册、不启用）。
    """
    from agent.audit.facade import audit
    from agent.ingestion import autobind, drafts
    try:
        body = _json_body()
    except IngestionError as exc:
        return _fail(exc)
    try:
        data = drafts.load_workflow(draft_id)
    except FileNotFoundError as exc:
        # 【C-6】detail 进响应体：只留请求侧可复述的信息（draft_id），异常原文进日志。
        logger.warning("[ingestion] 工作流草稿不存在 draft=%s: %s", draft_id, exc)
        return _problem(404, title="草稿不存在或不是工作流",
                        detail="草稿 %s 不存在或不是工作流（详见服务日志）" % draft_id,
                        type_slug="draft-not-found")
    except ValueError as exc:
        logger.warning("[ingestion] 工作流草稿内容非法 draft=%s: %s", draft_id, exc)
        return _problem(400, title="草稿内容非法",
                        detail="草稿 %s 内容非法（详见服务日志）" % draft_id,
                        type_slug="draft-invalid")
    try:
        workflow, report = autobind.propose(data["workflow"], _resolve_llm_client())
    except autobind.BindError as exc:
        return _problem(int(exc.status), title="自动绑定失败", detail=exc.detail,
                        type_slug="autobind-failed")
    saved = None
    if body.get("apply") is True:
        if body.get("confirm") is not True:
            return _problem(400, title="需要显式确认",
                            detail="写回绑定结果需要 confirm=true（会改草稿 JSON）",
                            type_slug="confirm-required")
        saved = drafts.save_workflow(draft_id, workflow,
                                     warnings=autobind.binding_warnings(report))
        try:
            audit.record("ingestion.draft_autobind", subject=draft_id,
                         payload={"draft_id": draft_id, "bound": report["bound"],
                                  "total": report["total"], "model": report.get("model", "")})
        except Exception:  # noqa: BLE001
            pass
    return _ok({"report": report, "workflow": workflow, "saved": saved})


@bp.route("/api/ingestion/drafts/<draft_id>/implement", methods=["POST"])
@_require_token
def api_ingestion_draft_implement(draft_id: str):
    """tool 草稿：AI 生成实现 + 静态校验（默认 dry-run，apply 需 confirm）。"""
    from agent.audit.facade import audit
    from agent.ingestion import drafts, toolbuild
    try:
        body = _json_body()
    except IngestionError as exc:
        return _fail(exc)
    try:
        manifest = drafts.load_manifest(draft_id)["manifest"]
    except FileNotFoundError as exc:
        logger.warning("[ingestion] tool 草稿不存在 draft=%s: %s", draft_id, exc)
        return _problem(404, title="草稿不存在",
                        detail="草稿 %s 不存在（详见服务日志）" % draft_id,
                        type_slug="draft-not-found")
    if str(manifest.get("form") or "") != "tool":
        return _problem(400, title="形态不支持",
                        detail="只有 tool 草稿支持 AI 实现；workflow 请用 AI 绑定",
                        type_slug="form-mismatch")
    try:
        result = toolbuild.build(draft_id, _resolve_llm_client())
    except toolbuild.BuildError as exc:
        return _problem(int(exc.status), title="AI 实现失败", detail=exc.detail,
                        type_slug="implement-failed")
    saved = None
    if body.get("apply") is True:
        if body.get("confirm") is not True:
            return _problem(400, title="需要显式确认",
                            detail="写回实现需要 confirm=true（会改草稿文件）",
                            type_slug="confirm-required")
        try:
            saved = toolbuild.apply(draft_id, result["code"], result["validation"])
        except toolbuild.BuildError as exc:
            return _problem(int(exc.status), title="写回失败", detail=exc.detail,
                            type_slug="implement-apply-failed")
        try:
            audit.record("ingestion.draft_implement", subject=draft_id,
                         payload={"draft_id": draft_id, "ok": bool(result["validation"].get("ok")),
                                  "model": result.get("model", "")})
        except Exception:  # noqa: BLE001
            pass
        _job_step(draft_id, "normalized", form="tool",
                  title=str(manifest.get("skill_id") or draft_id),
                  note="AI 实现已写回")
    return _ok({"validation": result["validation"], "model": result.get("model", ""),
                "prompt_chars": result.get("prompt_chars", 0),
                "code": result.get("code", ""), "saved": saved})


@bp.route("/api/ingestion/governance/scan", methods=["POST"])
@_require_token
def api_ingestion_governance_scan():
    """存量资产治理盘点（只读）：技能/重复/孤儿/无用 + 结构化问题。"""
    from agent.ingestion import governance
    try:
        body = _json_body()
        try:
            limit = int(body.get("limit") or 500)
        except (TypeError, ValueError):
            limit = 500
        data = governance.scan(limit=max(1, min(limit, 500)))
    except IngestionError as exc:
        return _fail(exc)
    return _ok({"scan": data}, message="治理盘点完成（只读）")


@bp.route("/api/ingestion/governance/plan", methods=["POST"])
@_require_token
def api_ingestion_governance_plan():
    """生成确定性治理计划：merge / archive / split / refactor / delete_orphans。"""
    from agent.ingestion import governance
    try:
        body = _json_body()
        try:
            limit = int(body.get("limit") or 500)
        except (TypeError, ValueError):
            limit = 500
        data = governance.plan(limit=max(1, min(limit, 500)))
    except IngestionError as exc:
        return _fail(exc)
    return _ok({"plan": data}, message="治理计划已生成（未执行）")


@bp.route("/api/ingestion/governance/apply", methods=["POST"])
@_require_token
def api_ingestion_governance_apply():
    """执行一条治理动作：默认 dry-run；真执行必须 confirm=true。"""
    from agent.ingestion import governance
    try:
        body = _json_body()
        plan_id = str(body.get("plan_id") or "").strip()
        action = str(body.get("action") or "").strip()
        target = str(body.get("target") or "").strip()
        if not plan_id or not action or not target:
            raise InvalidSource("缺少 plan_id / action / target（先调用 governance/plan）")
        data = governance.apply(
            plan_id=plan_id, action=action, target=target,
            confirm=body.get("confirm") is True,
            dry_run=body.get("dry_run") is not False,
        )
    except IngestionError as exc:
        return _fail(exc)
    except ValueError as exc:
        # 【C-6】_fail 会把 detail 放进 problem() 的响应体 ⇒ 不得 str(exc)；
        # 请求侧能复述的信息（action / plan_id）留在 detail，异常原文进日志。
        logger.warning("[ingestion] 治理动作失败 plan=%s action=%s: %s",
                       plan_id, action, exc)
        return _fail(InvalidSource(
            "治理动作失败（详见服务日志）",
            detail="治理动作 %s 对计划 %s 执行失败（详见服务日志）" % (action, plan_id),
        ))
    message = "dry-run：未改任何数据" if data.get("dry_run") else "治理动作已执行并审计"
    return _ok({"result": data}, message=message)


PLUGIN = register_plugin(Plugin(
    name="ingestion",
    version="0.6.0",
    description="吞噬：外来资产获取（sources/preview/commit）+ 存量资产治理（governance/scan|plan|apply）",
    blueprint=bp,
))