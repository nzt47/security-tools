"""工作流学习系统 API 路由"""

from __future__ import annotations
import logging

from flask import request, jsonify

from agent.server_auth import require_token, log_request

# 【P1-front 第二批 · 2026-10-05】统一响应信封（阶段 2 / R3）。
# 为什么可以顶层 import：agent.api_envelope 只依赖 stdlib + flask，不反向依赖 app_server。
from agent.api_envelope import ok as _ok
from agent.server_routes.tracing_decorator import trace_route
from agent.state_manager import get_workflow_learning_service
from agent.workflow_learning import (
    WorkflowLearningError,
    WorkflowNotFoundError,
    LearningRecord,
)
from agent.workflow_learning.skill_converter import WorkflowConvertError

logger = logging.getLogger(__name__)


def _fail(e: Exception, message: str = "操作失败（详见服务日志）", status: int = 500):
    """未预期异常收口：异常原文只进日志，不进响应体（§8 陷阱 15 / py/stack-trace-exposure）。"""
    logger.warning("workflow-learning 路由异常: %s", e, exc_info=True)
    return jsonify({"ok": False, "error": message}), status


#: 业务拒绝的固定文案（B2-b/c，2026-11-03）。口径与 routes_subagent 一致：
#: 4xx 只回「固定文案 + code」，异常原文进日志；前端按 code 分支，不解析文案。
_BIZ_TEXT = {
    "QUALITY_GATE_FAILED": "转换未通过质量门控（结构性准入/相似度等未达标，明细见服务日志）",
    "CONVERT_FAILED": "转换失败（详见服务日志）",
    "VALIDATION_ERROR": "请求参数不合法（明细见服务日志）",
}


def _biz(e: Exception, code: str, status: int = 400, message: str = ""):
    """业务拒绝：固定文案 + code；异常原文只进日志。"""
    logger.info("workflow-learning 业务拒绝 code=%s: %s", code, e)
    return jsonify({
        "ok": False,
        "error": message or _BIZ_TEXT.get(code, "请求无法受理（详见服务日志）"),
        "code": code,
    }), status


def _svc():
    svc = get_workflow_learning_service()
    # 【修复】HTTP 直调 execute 时 service 从未注入 tool_executor →
    # "未配置工具执行器" 执行失败。注入一次 agent.tools.call。
    #
    # 【TASK-06 §3 第 5 步"4 条身份绕过面"之面 3】原先是**裸 lambda**：
    #   `lambda tool_name, params: _tool_call(tool_name, **params)`
    #   本端点有 `@require_token`（管"能不能进来"），但工作流回放**真的会执行工具**，
    #   而裸 lambda **不透传 actor/session** ⇒ 工具侧把一次 HTTP 触发的回放记成
    #   "人从 CLI 调的"（session_source 落到缺省），identity 为空。
    #   现改用 `identity_propagating_executor`：执行器在**被调用的那一线程内**
    #   读出当前身份并如实上报；HTTP 面缺省身份是 `human`（本端点由人/CI 触发），
    #   若上游已声明身份则**继承上游**（不覆盖，避免丢失真实触发者）。
    if svc is not None and not getattr(svc, "_http_tool_executor_injected", False):
        try:
            from agent.capregistry.invoke import (IDENTITY_HUMAN,
                                                  identity_propagating_executor)
            svc.set_tool_executor(identity_propagating_executor(IDENTITY_HUMAN))
            svc._http_tool_executor_injected = True
        except Exception as e:  # noqa: BLE001
            logger.warning("工作流 HTTP tool_executor 注入失败: %s", e)
    return svc


def _err(e: WorkflowLearningError, default_status: int = 400):
    status = default_status
    if isinstance(e, WorkflowNotFoundError):
        status = 404
    return jsonify(e.to_dict()), status


def _review_dry_run(ir: dict, task_text: str, params=None) -> dict:
    """对候选 IR 做 dry-run（只读真执行/写与 LLM 仅预览）；返回精简结果。"""
    from agent.workflow_learning.models import LearnedWorkflow
    wf = LearnedWorkflow(**ir)
    res = _svc().dry_run_candidate(wf, task_text, params=params)
    keys = ("step_id", "tool", "side_effect", "status", "attempts",
            "expect_ok", "backoff_ms", "error")
    steps = []
    for row in (res.step_log or [])[:40]:
        steps.append({k: row.get(k) for k in keys if k in row})
    return {"success": bool(res.success), "dry_run": bool(res.dry_run),
            "steps_executed": int(res.steps_executed or 0),
            "error": res.error, "step_log": steps}


def register_routes(app, state):
    """注册工作流学习系统路由"""

    # ═══════════════════════════════════════════════════
    #  健康检查
    # ═══════════════════════════════════════════════════

    @app.route("/api/workflow-learning/health", methods=["GET"])
    @trace_route("WorkflowLearning")
    @log_request(show_response=False)
    def api_wf_health():
        try:
            return jsonify(_svc().health())
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  学习入口
    # ═══════════════════════════════════════════════════

    @app.route("/api/workflow-learning/learn", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_learn():
        """从一次成功的 LLM 交互中学习方法

        Body: {
            session_id, user_input, tool_calls: [{name, params, output, success}],
            final_output?, success?, duration_ms?
        }
        """
        try:
            data = request.get_json(silent=True) or {}
            record = LearningRecord(
                session_id=data.get("session_id", ""),
                user_input=data.get("user_input", ""),
                tool_calls=data.get("tool_calls", []),
                final_output=data.get("final_output", ""),
                success=data.get("success", True),
                duration_ms=float(data.get("duration_ms", 0)),
            )
            wf = _svc().learn_from_interaction(record)
            return jsonify({"ok": True, "workflow": wf.model_dump()}), 201
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  匹配 / 执行
    # ═══════════════════════════════════════════════════

    @app.route("/api/workflow-learning/match", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request(show_response=False)
    def api_wf_match():
        """模拟匹配 — 返回候选工作流列表 (不执行)

        Body: {task_text, top_k?}
        """
        try:
            data = request.get_json(silent=True) or {}
            task_text = data.get("task_text", "")
            if not task_text:
                return jsonify({"ok": False, "error": "缺少 task_text"}), 400
            top_k = int(data.get("top_k", 5))
            if data.get("hybrid"):
                params = data.get("params") if isinstance(data.get("params"), dict) else None
                candidates = _svc().search_hybrid(task_text, top_k=top_k, params=params)
                return jsonify({"ok": True, "candidates": candidates, "hybrid": True})
            candidates = _svc().search(task_text, top_k=top_k)
            return jsonify({"ok": True, "candidates": candidates})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/try-execute", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_try_execute():
        """尝试匹配并执行本地工作流 (优先于 LLM)

        Body: {task_text, params?}
        Returns: WorkflowExecutionResult — matched=False 时调用方应转 LLM
        """
        try:
            data = request.get_json(silent=True) or {}
            task_text = data.get("task_text", "")
            if not task_text:
                return jsonify({"ok": False, "error": "缺少 task_text"}), 400
            result = _svc().try_execute(task_text, params=data.get("params"),
                                          dry_run=bool(data.get("dry_run")))
            return jsonify({"ok": True, "result": result.model_dump()})
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  编译 / L2 最小重规划（Phase 2；默认关；只返回候选，不执行/不入库）
    # ═══════════════════════════════════════════════════

    @app.route("/api/workflow-learning/compile", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request(show_response=False)
    def api_wf_compile():
        """把意图编译为候选 IR（requires_human_review=True；不保存/不执行）。

        Body: {intent, params?, max_attempts?}；需 CP_WORKFLOW_COMPILER_ENABLED=1。
        """
        try:
            from agent.workflow_learning import compiler
            if not compiler.compiler_enabled():
                return jsonify({"ok": False, "code": "COMPILER_DISABLED",
                                "error": "流程编译器未开启（CP_WORKFLOW_COMPILER_ENABLED 默认关）"}), 403
            data = request.get_json(silent=True) or {}
            intent = str(data.get("intent") or data.get("task_text") or "").strip()
            if not intent:
                return jsonify({"ok": False, "code": "VALIDATION_ERROR", "error": "缺少 intent"}), 400
            params = data.get("params")
            if params is not None and not isinstance(params, dict):
                return jsonify({"ok": False, "code": "VALIDATION_ERROR", "error": "params 必须是对象"}), 400
            try:
                max_attempts = max(1, min(int(data.get("max_attempts", 2)), 3))
            except Exception:  # noqa: BLE001
                return jsonify({"ok": False, "code": "VALIDATION_ERROR",
                                "error": "max_attempts 必须是整数"}), 400
            result = compiler.compile_intent(intent, params=params, max_attempts=max_attempts)
            if not result.get("ok"):
                return jsonify({"ok": False, "code": result.get("code") or "COMPILE_FAILED",
                                "error": "候选 IR 未通过校验（不可发布/执行）",
                                "errors": result.get("errors") or [],
                                "missing_capabilities": result.get("missing_capabilities") or [],
                                "attempts": result.get("attempts")}), 400
            return jsonify({"ok": True, "requires_human_review": True, "candidate": result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/replan", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request(show_response=False)
    def api_wf_replan():
        """围绕失败步骤生成最小重规划候选（requires_human_review=True；不保存/不执行）。

        Body: {workflow_id, failed_step, error?, intent?}；需 CP_WORKFLOW_COMPILER_ENABLED=1。
        """
        try:
            from agent.workflow_learning import compiler
            if not compiler.compiler_enabled():
                return jsonify({"ok": False, "code": "COMPILER_DISABLED",
                                "error": "流程编译器未开启（CP_WORKFLOW_COMPILER_ENABLED 默认关）"}), 403
            data = request.get_json(silent=True) or {}
            workflow_id = str(data.get("workflow_id") or "").strip()
            failed_step = str(data.get("failed_step") or "").strip()
            if not workflow_id or not failed_step:
                return jsonify({"ok": False, "code": "VALIDATION_ERROR",
                                "error": "缺少 workflow_id 或 failed_step"}), 400
            wf = _svc().get(workflow_id)
            from agent.workflow_learning.review import begin_replan
            allowed, attempt = begin_replan(workflow_id)
            if not allowed:
                return jsonify({"ok": False, "code": "L3_ESCALATION_REQUIRED",
                                "error": "该工作流 24h 内自动重规划已达 3 次，升级 L3：仅人工修改",
                                "attempts": attempt}), 409
            base_ir = wf.model_dump()
            intent = str(data.get("intent") or getattr(wf, "source_user_input", "")
                         or getattr(wf, "task_signature", "") or "")
            result = compiler.compile_minimal_replan(
                intent, base_ir, failed_step, str(data.get("error") or ""))
            if not result.get("ok"):
                return jsonify({"ok": False, "code": result.get("code") or "REPLAN_FAILED",
                                "error": "重规划候选未通过校验（不可发布/执行）",
                                "errors": result.get("errors") or [],
                                "missing_capabilities": result.get("missing_capabilities") or []}), 400
            from agent.workflow_learning.review import diff_workflow_ir
            candidate_ir = result.get("ir") or {}
            diff = diff_workflow_ir(base_ir, candidate_ir, failed_step=failed_step)
            params = data.get("params") if isinstance(data.get("params"), dict) else None
            dry = _review_dry_run(candidate_ir, intent, params)
            return jsonify({"ok": True, "requires_human_review": True,
                            "candidate": result,
                            "review": {"diff": diff, "dry_run": dry}})
        except WorkflowNotFoundError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)
    @app.route("/api/workflow-learning/review/accept", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request(show_response=False)
    def api_wf_review_accept():
        """显式人审批准候选 → 校验 → dry-run → 存为 draft/disabled（不执行、不启用）。

        Body: {candidate, approve: true, task_text?, params?, source?}
        """
        try:
            from agent.workflow_learning import compiler
            if not compiler.compiler_enabled():
                return jsonify({"ok": False, "code": "COMPILER_DISABLED",
                                "error": "流程编译器未开启（CP_WORKFLOW_COMPILER_ENABLED 默认关）"}), 403
            data = request.get_json(silent=True) or {}
            if data.get("approve") is not True:
                return jsonify({"ok": False, "code": "NEEDS_HUMAN_APPROVAL",
                                "error": "必须显式 approve=true 才能保存候选"}), 400
            candidate = data.get("candidate")
            if not isinstance(candidate, dict):
                return jsonify({"ok": False, "code": "VALIDATION_ERROR",
                                "error": "缺少 candidate 对象"}), 400
            from agent.workflow_learning.validator import validate_workflow_spec
            check = validate_workflow_spec(candidate)
            if not check.get("ok"):
                return jsonify({"ok": False, "code": "VALIDATION_FAILED",
                                "error": "候选 IR 未通过校验",
                                "errors": check.get("errors") or []}), 400
            task_text = str(data.get("task_text") or candidate.get("task_signature")
                            or candidate.get("name") or "review")
            params = data.get("params") if isinstance(data.get("params"), dict) else None
            dry = _review_dry_run(candidate, task_text, params)
            if not dry.get("success"):
                return jsonify({"ok": False, "code": "DRY_RUN_FAILED",
                                "error": "候选 dry-run 未通过（不保存）",
                                "dry_run": dry}), 400
            from agent.workflow_learning.review import to_draft_workflow
            svc = _svc()
            wf = to_draft_workflow(candidate, svc.repo)
            svc.repo.upsert(wf)
            src_id = str(data.get("source_workflow_id") or "").strip()
            if src_id:
                from agent.workflow_learning.review import reset_replan
                reset_replan(src_id)
            logger.info("[workflow-learning] 人审批准候选 → draft/disabled id=%s source=%s",
                        wf.id, str(data.get("source") or "review")[:32])
            return jsonify({"ok": True, "workflow": wf.model_dump(),
                            "dry_run": dry, "requires_human_review": True}), 201
        except Exception as e:  # noqa: BLE001
            return _fail(e)
    @app.route("/api/workflow-learning/execute/<wf_id>", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_execute_by_id(wf_id: str):
        """按 ID 直接执行工作流 (人工触发)

        Body: {task_text, params?}
        """
        try:
            data = request.get_json(silent=True) or {}
            task_text = data.get("task_text", "")
            if not task_text:
                return jsonify({"ok": False, "error": "缺少 task_text"}), 400
            if data.get("external_backoff"):
                result = _svc().execute_by_id_with_backoff(
                    wf_id, task_text, params=data.get("params"))
            else:
                result = _svc().execute_by_id(wf_id, task_text, params=data.get("params"),
                                              dry_run=bool(data.get("dry_run")),
                                              resume_run_id=data.get("resume_run_id"))
            return jsonify({"ok": True, "result": result.model_dump()})
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  仓库管理
    # ═══════════════════════════════════════════════════

    @app.route("/api/workflow-learning/workflows", methods=["GET"])
    @trace_route("WorkflowLearning")
    @log_request(show_response=False)
    def api_wf_list():
        """列出所有工作流（**已迁移到统一信封**）。

        【P1-front 第二批】载荷**一字未动**（仍是 `{ok, items, total}`），只是装进 `ok()` 的 data。
        消费方只有 `pages/hub/memory/workflow.tsx` 一个文件；它原先用 `pickList(r, items)`，
        那种写法在后端换包法时会**静默返回空数组**（页面显示无数据而不报错）。
        """
        try:
            enabled_only = request.args.get("enabled_only", "").lower() in (
                "1", "true", "yes")
            svc = _svc()
            try:
                if svc is not None:
                    svc.reload_if_changed()
            except Exception:  # noqa: BLE001 热重载失败不阻断列表
                pass
            items = svc.list_workflows(enabled_only=enabled_only)
            payload = {
                "ok": True,
                "items": [w.model_dump() for w in items],
                "total": len(items),
            }
            # total 同时放进 envelope 的 meta：分页/计数是**信封层**的通用信息。
            # 而 data 里那个 ok/total 是**既有业务契约**，两个都留 ——
            # 不删业务键，避免"迁移信封时顺手改契约"（见 P1-front 第一批的两条判断）。
            return _ok(payload, meta={"total": len(items)})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/workflows/<wf_id>", methods=["GET"])
    @trace_route("WorkflowLearning")
    @log_request(show_response=False)
    def api_wf_get(wf_id: str):
        try:
            wf = _svc().get(wf_id)
            return jsonify({"ok": True, "workflow": wf.model_dump()})
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/workflows/<wf_id>", methods=["DELETE"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_delete(wf_id: str):
        try:
            _svc().delete(wf_id)
            return jsonify({"ok": True})
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/workflows/<wf_id>/toggle", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_toggle(wf_id: str):
        try:
            data = request.get_json(silent=True) or {}
            # 【2026-11-19】不带 enabled 时**翻转**而不是一律置 True：
            # 前端的工作流开关就是 hubPost(url)（不带 body）——此前默认 True 会让
            # 「停用」静默变成「再启用一次」，开关点了没反应。显式传值仍以传入为准。
            if "enabled" in data:
                enabled = bool(data["enabled"])
            else:
                enabled = not _svc().get(wf_id).enabled
            wf = _svc().set_enabled(wf_id, enabled)
            return jsonify({"ok": True, "workflow": wf.model_dump()})
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/workflows/<wf_id>/priority", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_priority(wf_id: str):
        try:
            data = request.get_json(silent=True) or {}
            priority = int(data.get("priority", 50))
            wf = _svc().update_priority(wf_id, priority)
            return jsonify({"ok": True, "workflow": wf.model_dump()})
        except WorkflowLearningError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  工作流 → 技能 转换
    # ═══════════════════════════════════════════════════

    @app.route("/api/workflow-learning/workflows/<wf_id>/convert-to-skill",
               methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_convert_to_skill(wf_id: str):
        """把指定工作流抽象为 Skill 并注册到 skills_mgmt

        Body: {force?: bool}

        Returns:
            {ok, workflow_id, skill_id, skill_name, version, action}
            错误码:
                - WORKFLOW_NOT_FOUND (404)
                - QUALITY_GATE_FAILED (400)
        """
        try:
            data = request.get_json(silent=True) or {}
            force = bool(data.get("force", False))
            # 术语纪律（TASK-S0-01）：新参数 auto_review 为主；旧参数 auto_digest
            # 兼容读取（≤1 minor；评审语义，与 v7.2 内化语义无关）
            ar = data.get("auto_review", data.get("auto_digest"))
            auto_review = None if ar is None else bool(ar)
            result = _svc().convert_to_skill(wf_id, force=force,
                                             auto_review=auto_review)
            return jsonify({"ok": True, **result})
        except WorkflowNotFoundError as e:
            return _err(e, 404)
        except WorkflowLearningError as e:
            return _err(e)
        except WorkflowConvertError as e:
            # 【修复】WorkflowConvertError 继承裸 Exception（非
            # WorkflowLearningError/ValueError），此前质量门控失败漏到
            # 末位 except → 500；前端 convert 按钮无法识别。应返回 400。
            return _biz(e, getattr(e, "code", "QUALITY_GATE_FAILED"))
        except ValueError as e:
            return _biz(e, "QUALITY_GATE_FAILED")
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/convertible", methods=["GET"])
    @trace_route("WorkflowLearning")
    @log_request(show_response=False)
    def api_wf_convertible():
        """列出当前可转换为 Skill 的工作流（满足质量门控且未转换过）"""
        try:
            candidates = _svc().list_convertible_workflows()
            return jsonify({"ok": True, "candidates": candidates,
                            "total": len(candidates)})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/convert-external-skill", methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_convert_external():
        """把外部 agent 的技能描述翻译为云枢 SKILL 并注册

        Body: {
            external_data: {name, description, steps/prompt, source_format?},
            llm_enabled?: bool,
            target_id?: str
        }

        Returns:
            {ok, skill_id, skill_name, source_format, action}
        """
        try:
            data = request.get_json(silent=True) or {}
            external_data = data.get("external_data") or {}
            target_id = str(data.get("target_id", "") or "")
            llm_enabled = bool(data.get("llm_enabled", False))

            # 边界显性化
            if not external_data:
                return jsonify({
                    "ok": False,
                    "error": "external_data 不能为空",
                    "code": "VALIDATION_ERROR",
                }), 400

            llm_client = None
            if llm_enabled:
                try:
                    from agent.state_manager import get_llm_client
                    llm_client = get_llm_client()
                except Exception as e:
                    logger.warning("LLM client 不可用，降级规则转换: %s", e)

            result = _svc().convert_external_skill(
                external_data, llm_client=llm_client, target_id=target_id,
            )
            return jsonify({"ok": True, **result})
        except ValueError as e:
            return _biz(e, "VALIDATION_ERROR")
        except WorkflowConvertError as e:
            return _biz(e, getattr(e, "code", "CONVERT_FAILED"))
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/workflow-learning/batch-convert-external-skills",
               methods=["POST"])
    @trace_route("WorkflowLearning")
    @require_token
    @log_request()
    def api_wf_batch_convert_external():
        """批量把外部 agent 的技能转换为本地技能（自动合并/加强/新建）

        Body: {
            external_skills: [{name, description, steps/prompt, source_format?}, ...],
            llm_enabled?: bool,
            merge_threshold?: float (默认 0.85),
            strengthen_threshold?: float (默认 0.7),
            queue_mode?: bool（默认 false；true=仅入草稿审核队列，不自动合并/加强）
        }

        Returns:
            {ok, total_input, converted, merged, strengthened, created, failed}
        """
        try:
            data = request.get_json(silent=True) or {}
            external_skills = data.get("external_skills") or []
            if not isinstance(external_skills, list) or not external_skills:
                return jsonify({
                    "ok": False,
                    "error": "external_skills 必须是非空 list",
                    "code": "VALIDATION_ERROR",
                }), 400

            merge_threshold = float(data.get("merge_threshold", 0.85))
            strengthen_threshold = float(data.get("strengthen_threshold", 0.7))
            # 阈值边界校验
            if not 0 <= strengthen_threshold <= merge_threshold <= 1:
                return jsonify({
                    "ok": False,
                    "error": "需满足 0 ≤ strengthen_threshold ≤ merge_threshold ≤ 1",
                    "code": "VALIDATION_ERROR",
                }), 400

            llm_enabled = bool(data.get("llm_enabled", False))
            queue_mode = bool(data.get("queue_mode", False))
            llm_client = None
            if llm_enabled:
                try:
                    from agent.state_manager import get_llm_client
                    llm_client = get_llm_client()
                except Exception as e:
                    logger.warning("LLM client 不可用，降级规则转换: %s", e)

            summary = _svc().batch_convert_external_skills(
                external_skills,
                llm_client=llm_client,
                merge_threshold=merge_threshold,
                strengthen_threshold=strengthen_threshold,
                queue_mode=queue_mode,
            )
            return jsonify({"ok": True, **summary})
        except ValueError as e:
            return _biz(e, "VALIDATION_ERROR")
        except Exception as e:  # noqa: BLE001
            return _fail(e)
