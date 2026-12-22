"""技能管理系统 v1 API 路由

设计原则:
    - 边界显性化: 业务异常 → 4xx + 业务错误码；系统异常 → 5xx
    - 健康检查: /api/skills-mgmt/health 返回存储 + 模块依赖状态
    - 防连点: 写操作前端需配合 loading/disabled，后端用 SkillCreator 的锁
    - 后端权威原则: 写操作返回最新数据，前端不本地推导
"""

from __future__ import annotations
import logging
from typing import Any, Dict

from flask import request, jsonify

from agent.server_auth import require_token, log_request
from agent.server_routes.tracing_decorator import trace_route
from agent.state_manager import get_skills_mgmt_service
from agent.skills_mgmt import (
    SkillMgmtError,
    SkillNotFoundError,
    SkillSearchParams,
)
# SkillFileError 不在 agent.skills_mgmt 的惰性导出表里（只有包内直接引用），
# 「没有文件轨」要映射 409 而不是 500，故显式从 exceptions 引入。
from agent.skills_mgmt.exceptions import SkillFileError
from agent.skills_mgmt.reviewer import ReviewThresholds

# S2-02 审计平权：关键写路由的语义化审计装饰器（不可用时退化为 no-op，不阻断路由注册）
try:
    from agent.audit.ui_middleware import audit_action
except Exception:  # noqa: BLE001 审计模块不可用 → 路由功能不受影响
    def audit_action(*_a, **_kw):  # type: ignore[misc]
        def _decorator(func):
            return func
        return _decorator

logger = logging.getLogger(__name__)

#: 入轨助手（界面 / REST）**默认不改能力面基线**。
#:
#: 【为什么默认关（2026-11-08 Owner 决定，R-1）】基线（`tests/unit/test_capregistry_core.py`
#: 的 `== 142` / `by_kind` / `envelope` …）是**派生面的哨兵**：它们必须等于"干净
#: worktree 重派生"的结果，人才能靠它们发现清单被手改。入轨助手顺手改这些数字，等于
#: 在没人 review 的情况下把哨兵挪到新位置 —— 2026-11-07 23:49 那次 UI 入轨就因此把
#: capability_manifest / 盘点表 / 3 个测试基线一起改了（R-1 事故，事后按口径还原）。
#: 现在要刷新基线必须**显式传** `fix_baselines: true`（CLI 同理：`--fix-baselines`）。
DEFAULT_FIX_BASELINES = False


def _svc():
    """懒加载服务 (避免启动时即初始化)"""
    return get_skills_mgmt_service()


def _err(e: SkillMgmtError, default_status: int = 400):
    """统一异常 → HTTP 响应"""
    status = default_status
    if isinstance(e, SkillNotFoundError):
        status = 404
    return jsonify(e.to_dict()), status


def _fail(e: Exception, message: str = "操作失败（详见服务日志）", status: int = 500,
          log: str = "skills-mgmt 路由异常"):
    """未预期异常收口：**异常原文只进日志，不进响应体**。

    §8 陷阱 15 / CodeQL py/stack-trace-exposure：把 str(e) 写进 data 就算泄漏
    （哪怕只是 ValueError: xxx）。2026-11-02 B2 批次：本文件 78 条告警全部来自这种写法，
    统一走这里；前端的 error 文案因此变成固定句子，细节看服务日志。
    """
    logger.warning("%s: %s", log, e, exc_info=True)
    return jsonify({"ok": False, "error": message}), status


def register_routes(app, state):
    """注册技能管理 v1 路由"""

    # ═══════════════════════════════════════════════════
    #  健康检查
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/health", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_health():
        """技能管理系统健康检查"""
        try:
            return jsonify(_svc().health())
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  清理能力（技能中心：孤儿扫描 / 无用淘汰 / 一键清除）
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/cleanup/report", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_cleanup_report():
        """技能中心清理总览：孤儿残留 + 无用技能候选（只报告不删除）。"""
        try:
            return jsonify(_svc().cleanup_report())
        except Exception as e:  # noqa: BLE001
            return _fail(e, log="cleanup report failed")

    @app.route("/api/skills-mgmt/cleanup/orphans", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_cleanup_orphans():
        """清除孤儿残留技能。

        Body: {dry_run?: bool}（默认 true=只报告不删；传 false 才真正清除）
        """
        try:
            data = request.get_json(silent=True) or {}
            dry_run = bool(data.get("dry_run", True))
            return jsonify(_svc().cleanup_orphans(dry_run=dry_run))
        except Exception as e:  # noqa: BLE001
            return _fail(e, log="cleanup orphans failed")

    @app.route("/api/skills-mgmt/cleanup/unused", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_cleanup_unused():
        """物理删除无用技能（归档超期零使用）。

        Body: {dry_run?: bool（默认 true）, unused_days?, archived_days?}
        """
        try:
            data = request.get_json(silent=True) or {}
            dry_run = bool(data.get("dry_run", True))
            unused_days = data.get("unused_days")
            archived_days = data.get("archived_days")
            kwargs = {}
            if unused_days is not None:
                kwargs["unused_days"] = int(unused_days)
            if archived_days is not None:
                kwargs["archived_days"] = int(archived_days)
            return jsonify(
                _svc().cleanup_unused(dry_run=dry_run, **kwargs))
        except Exception as e:  # noqa: BLE001
            return _fail(e, log="cleanup unused failed")

    # ═══════════════════════════════════════════════════
    #  搜索 / 列表 / 详情
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/search", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_search():
        """高级搜索 — 支持分类/标签/状态/全文/分页/排序

        Query 参数:
            q, categories, tags, statuses, enabled_only,
            min_quality, sort_by, sort_desc, page, page_size
        """
        try:
            params = SkillSearchParams(
                query=request.args.get("q", ""),
                categories=request.args.getlist("categories"),
                tags=request.args.getlist("tags"),
                statuses=request.args.getlist("statuses"),
                enabled_only=request.args.get("enabled_only", "").lower() in ("1", "true", "yes"),
                min_quality_score=float(request.args.get("min_quality", 0)),
                sort_by=request.args.get("sort_by", "updated_at"),
                sort_desc=request.args.get("sort_desc", "1").lower() in ("1", "true", "yes"),
                page=int(request.args.get("page", 1)),
                page_size=int(request.args.get("page_size", 20)),
            )
            result = _svc().search(params)
            return jsonify({
                "ok": True,
                "items": [s.model_dump() for s in result.items],
                "total": result.total,
                "page": result.page,
                "page_size": result.page_size,
                "elapsed_ms": result.elapsed_ms,
            })
        except ValueError as e:
            logger.warning("参数错误: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "参数错误（详见服务日志）"}), 400
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_list():
        """列出所有技能 (不分页)"""
        try:
            items = _svc().list_all()
            # has_file_track：UI 用它把「生成文件轨」置灰（已有文件轨再点只会 409）
            try:
                tracks = _svc().file_track_ids()
            except Exception:  # noqa: BLE001 读不到文件轨不影响主列表
                tracks = set()
            # has_scripts：UI 用它区分「执行 0 次」与「无脚本，不适用」
            # （2026-11-09：51 个文件轨技能里只有 1 个真有 scripts/*.py，
            #   把不适用显示成 0 违反「无数据不许折算成 0」口径）
            try:
                scripted = _svc().skill_ids_with_scripts()
            except Exception:  # noqa: BLE001 读不到脚本目录不影响主列表
                scripted = set()
            rows = []
            for s in items:
                row = s.model_dump()
                row["has_file_track"] = s.id in tracks
                row["has_scripts"] = s.id in scripted
                rows.append(row)
            return jsonify({
                "ok": True,
                "items": rows,
                "total": len(items),
            })
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/materialize", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_materialize(skill_id: str):
        """给「只在主轨」的技能**新建**文件轨（skill.md），默认 dry-run。

        UI：技能中心 · 统一表「更多 → 生成文件轨」。
        边界：只新建缺失的 skill.md；已存在/目录已存在一律 409，不覆盖不移动；
        不写主轨、不改启停、不发布。落盘走 file_store.create（生产写路径）。
        """
        try:
            data = request.get_json(silent=True) or {}
            dry_run = data.get("dry_run", True)
            if isinstance(dry_run, str):  # 容忍 "false"/"0"
                dry_run = dry_run.strip().lower() not in ("0", "false", "no", "")
            return jsonify({"ok": True, **_svc().materialize_file_track(
                skill_id, dry_run=bool(dry_run))})
        except SkillFileError as e:
            # 已有文件轨/目录已存在 ⇒ 409（与 redraft/apply 同一语义：不覆盖、不静默成功）
            return jsonify(e.to_dict()), 409
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════════
    #  入轨（文件轨 → git）：界面「入轨助手」用，2026-10-31
    # ═══════════════════════════════════════════════════════
    #  【为什么要它】§11.32 C · N5 实测：技能文件写进 data/skills_repo 只是"本机可用"，
    #  要进仓库还得 git add + 干净 worktree 重派生 + 刷新能力面基线 —— 全是命令行步骤，
    #  UI 里没有入口，新人不知道有这一步（本机 47 条 vs CI 44 条的漂移就是这么来的）。
    @app.route("/api/skills-mgmt/intake/status", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_intake_status():
        """文件轨里每条技能：是否已提交进 git（tracked）+ 形状告警。只读。"""
        try:
            from scripts.intake_skill import pending_report
            items = pending_report()
            return jsonify({"ok": True, "items": items,
                            "pending": [i["skill_id"] for i in items if not i["tracked"]]})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/intake", methods=["POST"])
    @audit_action("skill.intake", subject_arg="skill_id")
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_intake(skill_id: str):
        """把一条**已有文件轨**的技能入轨：自动补全 → git add → 干净 worktree 重派生 → 基线。

        Body: {execute?, fix_baselines?, fix_meta?, open_pr?, llm_sections?}。
        - 默认干跑；`fix_meta` 默认 true（只在 execute 时真写 front matter）；
        - `fix_baselines` **默认 false**（见 DEFAULT_FIX_BASELINES：基线是派生物哨兵，
          自动改写等于绕过 review 挪哨兵）；
        - `open_pr=true` 才走 commit → push → 建 PR（要求当前在 master、且改动全在白名单内），
          响应里回 `pr.pr_url`；不传就仍然停在「工作区已就绪」，由人 review 后提交。
        不建文件轨的技能（global-core-principles / skill）在这里同样被校验拦下。
        """
        data = request.get_json(silent=True) or {}

        # 注意：helper 名不能叫 _flag/_env_* —— scripts/scan_settings.py 会把它当成
        # 「读环境开关」的辅助函数，把 "execute"/"fix_baselines" 误报成未注册开关。
        def _as_bool(key: str, default: bool) -> bool:
            v = data.get(key, default)
            if isinstance(v, str):
                return v.strip().lower() not in ("0", "false", "no", "")
            return bool(v)

        try:
            from scripts.intake_skill import intake_one, open_pr
            execute = _as_bool("execute", False)
            fix_baselines = _as_bool("fix_baselines", DEFAULT_FIX_BASELINES)
            rep = intake_one(skill_id, execute=execute,
                             fix_baselines=fix_baselines,
                             fix_meta=_as_bool("fix_meta", True),
                             llm_sections=_as_bool("llm_sections", False))
            # 回显生效值：响应里 baseline_changes 为空到底是"没变化"还是"没开"，界面要能分清
            if isinstance(rep, dict):
                rep["fix_baselines"] = fix_baselines
            # 一条龙：commit → push → PR。只在 execute 且没有 needs_human 阻塞项时跑，
            # 且必须显式 open_pr —— 默认仍然停在"工作区已就绪"。
            if rep.get("ok") and execute and _as_bool("open_pr", False):
                rep["pr"] = open_pr(skill_id)
                if not rep["pr"].get("ok"):
                    rep["ok"] = False
                    rep["stage"] = rep["pr"].get("stage") or "pr"
                    rep["error"] = rep["pr"].get("error")
        except Exception as e:  # noqa: BLE001
            return _fail(e)
        if not rep.get("ok"):
            code = 409 if rep.get("stage") == "validate" else 400
            return jsonify(rep), code
        return jsonify(rep)

    @app.route("/api/skills-mgmt/<skill_id>/card", methods=["GET"])
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_card(skill_id: str):
        """**按需分层加载**：L0 摘要 / L1 能力卡 / L2 全文 / L3 脚本清单。

        Query: layer=L0|L1|L2|L3（默认 L1）。
        口径见 docs/rfc/技能转化器_2026-11-01.md §3：有 CARD.md 就只给卡，没有就降级成
        「目录 + 正文前 40 行」；每层都有字符预算，超了截断并回 truncated=true（不许藏内容）。
        """
        layer = str(request.args.get("layer") or "L1").upper()
        if layer not in ("L0", "L1", "L2", "L3"):
            return jsonify({"ok": False, "error": "layer 只支持 L0/L1/L2/L3"}), 400
        try:
            from agent.skills_mgmt.skill_manager import SkillManager
            rep = SkillManager().load_card(skill_id, layer)
        except Exception as e:  # noqa: BLE001
            return _fail(e)
        if not rep.get("ok"):
            return jsonify(rep), 404
        return jsonify(rep)

    @app.route("/api/skills-mgmt/native-functions", methods=["GET"])
    # 顺序有意：require_token 在最外层，REQUIRES_TOKEN_ATTR 才挂到 Flask 最终持有的视图函数上
    # （放里层会被 trace_route 的 wrapper 吞掉，静态鉴权守卫看不见 —— 2026-11-01 实测）。
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_native_functions():
        """云枢**元生功能**：内置工具 + 常驻机制，以及「技能 × 元生功能」的重叠提示。

        【为什么不是「平台能力」】Owner 2026-11-01 澄清：平台能力（服务/审计/调度/监控）是运维对象，
        该单独开叶子；这里要的是**智能体天生就会做的事** —— 它是技能重复的来源，
        所以转化器的对比清单里必须有它（agent/skills_mgmt/native_functions.py）。

        边界：只读；重叠提示用分词 Jaccard（可复现），阈值见 OVERLAP_THRESHOLD。
        """
        try:
            from agent.skills_mgmt.native_functions import native_functions
            payload = native_functions()
        except Exception as e:  # noqa: BLE001
            return _fail(e)
        return jsonify({"ok": True, **payload})

    @app.route("/api/skills-mgmt/cards", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_cards():
        """能力卡总览（L1 层）：每条技能一张卡，界面用来回答「我到底有什么能力」。

        【为什么】统一表只有 id/描述/状态，看不出「怎么用」。转化器方案把加载分成
        L0 摘要 / L1 能力卡 / L2 全文 / L3 资源（docs/rfc/技能转化器_2026-11-01.md §3），
        本接口只吐 L1：有 CARD.md 就用它（layer=card），没有就从 skill.md 按标题派生
        （layer=derived）—— 老技能不必先补文件也能看到卡。

        边界：只读；派生只取正文既有小节，不编造；每面截断 600 字（卡片不是全文）。
        """
        try:
            from agent.skills_mgmt.capability_cards import build_cards
            cards = build_cards()
        except Exception as e:  # noqa: BLE001
            return _fail(e)
        return jsonify({"ok": True, "count": len(cards), "cards": cards})

# ═══════════════════════════════════════════════════
    #  转化队列（P4）：把 data/ingestion/transforms/ 的归档摆到界面上
    #  + 按 transform_id 的反向补丁回滚（全有或全无，先预览再落盘）
    # ═══════════════════════════════════════════════════

    def _mark_missing_skill_targets(jobs):
        """给每条作业标 target_missing：目标技能**两轨都不存在**。

        【为什么在服务端算】队列里留着演示/已删除技能的旧作业（demo-queue、
        algorithmic-art 等），它们的「启用」必然失败。界面要据此把按钮灰掉，
        而不是让人点完再吃一句"两轨都不存在"。一次 list_all() 复用给全部作业。
        """
        from agent.skills_mgmt.transform import register as _reg
        try:
            from pathlib import Path as _Path
            base = _Path(_reg.__file__).resolve().parents[3]
            from agent.state_manager import get_skills_mgmt_service
            known = _reg._skill_id_sets(get_skills_mgmt_service())
        except Exception:  # noqa: BLE001 主轨不可用 ⇒ 不标（宁可多显示按钮，也不误灰）
            return jobs
        out = []
        for job in jobs:
            target = job.get("target") or {}
            item = dict(job)
            if str(target.get("kind") or "") == "skill":
                sid = str(target.get("id") or "").strip()
                item["target_missing"] = bool(sid) and not _reg.skill_target_present(
                    sid, base, known=known)
            else:
                item["target_missing"] = False
            out.append(item)
        return out

    @app.route("/api/skills-mgmt/transforms", methods=["GET"])
    # require_token 放最外层：REQUIRES_TOKEN_ATTR 要挂在 Flask 最终持有的视图函数上
    # （放里层会被 trace_route 的 wrapper 吞掉，静态鉴权守卫看不见 —— 2026-11-01 实测）。
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transforms():
        """转化队列：每条外来技能转化的**判定 / 审核 / 卡片 / 落地目标**。

        【为什么】#1398 的 P2 只把产物写到磁盘（data/ingestion/transforms/<id>/），
        界面上看不见「上一条被判成 duplicate 还是 conflict、审核有没有 block、
        并进了谁」—— 队列就是把这个归档面摊开。只读，不改任何状态。
        """
        try:
            from agent.skills_mgmt.transform.queue import list_transforms
            payload = list_transforms()
        except Exception as e:  # noqa: BLE001
            # 异常原文只进日志（§8 陷阱 15：堆栈/异常文本进响应体 = py/stack-trace-exposure）
            logger.warning("读取转化队列失败: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "读取转化队列失败（详见服务日志）"}), 500
        # S1b：把**统一作业台账**一并吐给界面（三套入口收敛后的同一种作业）。
        # 它是**旁路**信息：台账不可用只降级为空表，不能拖垮转化队列本身。
        try:
            from agent.skills_mgmt.transform.jobs import list_jobs, summary as _jobs_summary
            # 【默认不含已归档】归档 = 从队列消失、台账留证据；要看历史用 ?include_archived=1
            include_archived = str(request.args.get("include_archived") or "").lower() in (
                "1", "true", "yes", "on")
            jobs = list_jobs(limit=200, include_archived=include_archived)
            jobs_sum = _jobs_summary()
            jobs = _mark_missing_skill_targets(jobs)
        except Exception as e:  # noqa: BLE001
            logger.warning("读取转化作业台账失败（降级为空）: %s", e)
            jobs, jobs_sum = [], {"total": 0, "by_status": {}, "by_source": {}}
        return jsonify({"ok": True, **payload, "jobs": jobs, "jobs_summary": jobs_sum,
                        "include_archived": include_archived})

    def _audit_job(action: str, jid: str, *, extra: Dict[str, Any] | None = None) -> None:
        """作业台账操作的审计留痕（失败只记日志，不阻断操作）"""
        try:
            from agent.audit import audit as _audit_facade
            payload = {"job_id": jid}
            payload.update(extra or {})
            _audit_facade.record(action, actor="ui", subject="transform:" + jid,
                                 payload=payload, source="ui", status="success")
        except Exception as e:  # noqa: BLE001 审计失败不阻塞（与配置审计同口径）
            logger.debug("作业台账审计留痕失败: %s", e)

    @app.route("/api/skills-mgmt/transforms/jobs/archive", methods=["POST"])
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_job_archive():
        """把一条作业**归档**：从队列隐藏、台账保留证据（终态，可再彻底删除）。

        只作用于**作业台账**（data/transforms/jobs.json），不动已入库的技能/文件轨。
        """
        body = request.get_json(silent=True) or {}
        jid = str(body.get("job_id") or "").strip()
        if not jid:
            return jsonify({"ok": False, "error": "缺少 job_id"}), 400
        from agent.skills_mgmt.transform import jobs as _jobs
        try:
            job = _jobs.archive(jid, note=str(body.get("note") or ""))
        except _jobs.JobError:  # noqa: BLE001 领域错误：固定文案（原文只进日志）
            logger.warning("作业归档被拒绝 job=%s", jid, exc_info=True)
            return jsonify({"ok": False, "error": "归档被拒绝（作业不存在或状态不允许归档）"}), 409
        except Exception as e:  # noqa: BLE001
            return _fail(e, "归档失败（详见服务日志）", log="作业归档失败")
        _audit_job("transform.job.archive", jid, extra={"status": job.get("status")})
        return jsonify({"ok": True, "job": job})

    @app.route("/api/skills-mgmt/transforms/jobs/unarchive", methods=["POST"])
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_job_unarchive():
        """**取消归档**：把已归档作业退回（默认退回**归档前**的状态）。

        Body: {job_id, status?, note?}。只作用于作业台账，不动任何文件/已入库技能。
        【为什么要有它】归档原先是终态：误点一次就只能「彻底删除」（连台账一起没了）。
        """
        body = request.get_json(silent=True) or {}
        jid = str(body.get("job_id") or "").strip()
        if not jid:
            return jsonify({"ok": False, "error": "缺少 job_id"}), 400
        from agent.skills_mgmt.transform import jobs as _jobs
        try:
            job = _jobs.unarchive(jid, status=str(body.get("status") or "") or None,
                                  note=str(body.get("note") or "取消归档"))
        except _jobs.JobError:  # noqa: BLE001 领域错误：固定文案（原文只进日志）
            logger.warning("取消归档被拒绝 job=%s", jid, exc_info=True)
            return jsonify({"ok": False,
                            "error": "取消归档被拒绝（作业不存在、未归档，或归档前状态未知）"}), 409
        except Exception as e:  # noqa: BLE001
            return _fail(e, "取消归档失败（详见服务日志）", log="作业取消归档失败")
        _audit_job("transform.job.unarchive", jid, extra={"status": job.get("status")})
        return jsonify({"ok": True, "job": job})

    @app.route("/api/skills-mgmt/transforms/jobs/delete", methods=["POST"])
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_job_delete():
        """**彻底删除**一条已归档作业：先预览（dry_run，默认）、再确认（confirm=true）。

        删除范围：台账行 + 该作业的工件目录（仅"仓库内 / 系统临时目录"这两类根，
        其它路径只列不删）。工作流/技能本身**不受影响** —— 这里动的是作业台账。
        """
        body = request.get_json(silent=True) or {}
        jid = str(body.get("job_id") or "").strip()
        if not jid:
            return jsonify({"ok": False, "error": "缺少 job_id"}), 400
        from agent.skills_mgmt.transform import jobs as _jobs
        try:
            job = _jobs.get_job(jid)
            if job is None:
                return jsonify({"ok": False, "error": "作业不存在"}), 404
            if str(job.get("status")) != "archived":
                return jsonify({"ok": False, "error": "只能彻底删除已归档的作业（先归档）",
                                "status": job.get("status")}), 409
            targets = _jobs.artifact_targets(job)
            dry_run = bool(body.get("dry_run", True))
            if dry_run:
                return jsonify({"ok": True, "dry_run": True, "job": job,
                                "targets": targets})
            if not bool(body.get("confirm")):
                return jsonify({"ok": False, "error": "需要 confirm=true 才真正删除"}), 400
            removed = _jobs.remove_job(jid)
            purged = _jobs.purge_artifacts(job)
        except _jobs.JobError:  # noqa: BLE001
            logger.warning("作业彻底删除被拒绝 job=%s", jid, exc_info=True)
            return jsonify({"ok": False, "error": "删除被拒绝（需先归档）"}), 409
        except Exception as e:  # noqa: BLE001
            return _fail(e, "删除失败（详见服务日志）", log="作业删除失败")
        _audit_job("transform.job.delete", jid,
                   extra={"deleted_dirs": purged.get("deleted") or []})
        return jsonify({"ok": True, "dry_run": False, "removed": removed,
                        "deleted": purged.get("deleted") or [],
                        "skipped": purged.get("skipped") or []})

    @app.route("/api/skills-mgmt/transforms/<transform_id>", methods=["GET"])
    @require_token
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_detail(transform_id: str):
        """单条转化详情：审核发现（带行号）、五面对比、卡片正文、将回滚的文件。"""
        try:
            from agent.skills_mgmt.transform.queue import get_transform
            rep = get_transform(transform_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("读取转化详情失败: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "读取转化详情失败（详见服务日志）"}), 500
        if not rep.get("ok"):
            return jsonify(rep), 404
        return jsonify(rep)

    @app.route("/api/skills-mgmt/transforms/<transform_id>/rollback", methods=["POST"])
    @require_token
    @audit_action("skill.transform.rollback", subject_arg="transform_id")
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_rollback(transform_id: str):
        """按 transform_id **反向补丁回滚**：只删 P2 写进 skills_repo 的那几个文件。

        Body: {dry_run: true|false} —— **默认 dry_run**（破坏性操作必须先预览，
        见 §8 陷阱 31：任何"点了就没"的按钮都得先看见"没的是什么"）。
        口径：目标文件内容必须与归档一致（sha256），被人改过就整体拒绝、不半删；
        归档目录本身保留（只写 manifest.rolled_back_at），审核证据链不销毁。
        """
        try:
            data = request.get_json(silent=True) or {}
            dry_run = data.get("dry_run", True)
            if isinstance(dry_run, str):
                dry_run = dry_run.strip().lower() not in ("0", "false", "no", "")
            from agent.skills_mgmt.transform.queue import rollback_transform
            rep = rollback_transform(transform_id, execute=not bool(dry_run))
        except Exception as e:  # noqa: BLE001
            logger.warning("回滚转化失败: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "回滚失败（详见服务日志）"}), 500
        if not rep.get("ok"):
            return jsonify(rep), 409
        return jsonify(rep)

    @app.route("/api/skills-mgmt/transforms/<transform_id>/redraft", methods=["POST"])
    @require_token
    @audit_action("skill.transform.redraft", subject_arg="transform_id")
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_redraft(transform_id: str):
        """P5：LLM 按**原文引用**重写卡片分节（严格引用校验，验不过的整条丢弃）。

        Body: {dry_run?: true} —— 默认只预览；dry_run=false 写同目录 `card_llm.md`
        （**不动 card.md**：回滚的 sha256 口径锚在它上面；也不动 skills_repo）。
        """
        data = request.get_json(silent=True) or {}
        dry_run = data.get("dry_run", True)
        if isinstance(dry_run, str):
            dry_run = dry_run.strip().lower() not in ("0", "false", "no", "")
        try:
            from agent.skills_mgmt.transform.queue import read_raw, write_llm_card
            from agent.skills_mgmt.transform.rewrite import draft_sections
            raw = read_raw(transform_id)
            if raw is None:
                return jsonify({"ok": False, "error": "没有这条转化记录（或缺 raw.md）"}), 404
            drafted = draft_sections(raw, title="")
            if not drafted.get("ok"):
                return jsonify({"ok": False, "reason": drafted.get("reason"),
                                "stats": drafted.get("stats") or {},
                                "dropped": drafted.get("dropped") or []}), 422
            written = None
            if not bool(dry_run):
                written = write_llm_card(transform_id, str(drafted.get("card_md") or ""))
        except Exception as e:  # noqa: BLE001
            logger.warning("LLM 重写失败: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "重写失败（详见服务日志）"}), 500
        return jsonify({"ok": True, "dry_run": bool(dry_run), "written": written,
                        "stats": drafted.get("stats") or {},
                        "sections": drafted.get("sections") or {},
                        "card_md": drafted.get("card_md") or "",
                        "dropped": drafted.get("dropped") or []})

    @app.route("/api/skills-mgmt/transforms/enable", methods=["POST"])
    @require_token
    @audit_action("skill.transform.enable", subject_arg="job_id")
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_enable():
        """S5：把已登记（registered）的技能作业启用 —— 双写文件轨 + 主轨，台账 → enabled。

        Body: {job_id, confirm}。只做启用方向；停用仍在技能中心（避免两个停用入口）。
        """
        from agent.skills_mgmt.transform.register import RegisterError, enable_skill_job

        data = request.get_json(silent=True) or {}
        job_id = str(data.get("job_id") or "").strip()
        if not job_id:
            return jsonify({"ok": False, "error": "缺少 job_id"}), 400
        if data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "启用需要显式 confirm=true"}), 400
        try:
            rep = enable_skill_job(job_id)
        except RegisterError as exc:
            return jsonify({"ok": False, "error": exc.message, "code": exc.code}), exc.status
        except Exception as e:  # noqa: BLE001
            return _fail(e)
        return jsonify(rep)

    @app.route("/api/skills-mgmt/transforms/register", methods=["POST"])
    @require_token
    @audit_action("skill.transform.register", subject_arg="job_id")
    @trace_route("SkillsMgmt")
    @log_request()
    def api_skills_mgmt_transform_register():
        """S5：把「隔离区技能草稿」登记成文件轨技能（转化队列页的显式动作）。

        Body: {job_id, confirm, open_pr?}。
        - 只登记（写 data/skills_repo/<id>/skill.md + CARD.md 并跑 intake 校验），**不启用**；
        - `open_pr=true` 才 commit → push → 建 PR；默认停在工作区等人工 review；
        - 目标已存在 / 形态不是 skill / 状态不对 ⇒ 400/409，不覆盖任何既有技能。
        """
        from agent.skills_mgmt.transform.register import RegisterError, register_draft_job

        data = request.get_json(silent=True) or {}
        job_id = str(data.get("job_id") or "").strip()
        if not job_id:
            return jsonify({"ok": False, "error": "缺少 job_id"}), 400
        if data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "登记需要显式 confirm=true"}), 400
        open_pr = data.get("open_pr", False)
        if isinstance(open_pr, str):
            open_pr = open_pr.strip().lower() not in ("0", "false", "no", "")
        try:
            rep = register_draft_job(job_id, open_pr=bool(open_pr))
        except RegisterError as exc:
            # 用自定义属性而不是 str(exc)：后者会被判 py/stack-trace-exposure
            return jsonify({"ok": False, "error": exc.message, "code": exc.code}), exc.status
        except Exception as e:  # noqa: BLE001
            return _fail(e)
        return jsonify(rep)

    @app.route("/api/skills-mgmt/backfill", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_backfill():
        """把「文件轨有 skill.md、主轨未登记」的技能补登记为资产行（默认 dry-run）

        UI：技能中心 · LLM 统一表工具栏「登记仅运行时技能(N)」。
        边界：只补主轨登记（读 skill.md → 建资产行 + 咨询性评估），
        不写 skills_repo、不改 front matter、不发布、不启停。
        """
        try:
            data = request.get_json(silent=True) or {}
            dry_run = data.get("dry_run", True)
            if isinstance(dry_run, str):  # 容忍 "false"/"0" 这类字符串
                dry_run = dry_run.strip().lower() not in ("0", "false", "no", "")
            result = _svc().backfill_file_track(dry_run=bool(dry_run))
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_get(skill_id: str):
        """获取单个技能详情"""
        try:
            skill = _svc().get(skill_id)
            return jsonify({"ok": True, "skill": skill.model_dump()})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  创建 (AI 辅助 / 手动 / 安装)
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/create/ai", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_create_ai():
        """AI 辅助生成技能

        Body: {name, intent, category?, tags?}
        """
        try:
            data = request.get_json(silent=True) or {}
            name = data.get("name", "").strip()
            intent = data.get("intent", "").strip()
            if not name or not intent:
                return jsonify({"ok": False,
                                "error": "缺少 name 或 intent"}), 400
            skill = _svc().create_via_ai(
                name=name, intent=intent,
                category=data.get("category", "custom"),
                tags=data.get("tags"),
            )
            return jsonify({"ok": True, "skill": skill.model_dump()}), 201
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/create/manual", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_create_manual():
        """手动创建技能 — 直接提交完整字段"""
        try:
            data = request.get_json(silent=True) or {}
            skill = _svc().create_manual(data)
            return jsonify({"ok": True, "skill": skill.model_dump()}), 201
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/install", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_install():
        """从外部来源安装技能

        Body: {source: 'github:user/repo' | 'url:...' | 'local:...' | 'registry:...', force?}
        """
        try:
            data = request.get_json(silent=True) or {}
            source = data.get("source", "").strip()
            if not source:
                return jsonify({"ok": False, "error": "缺少 source"}), 400
            skill = _svc().install(source, force=bool(data.get("force", False)))
            return jsonify({"ok": True, "skill": skill.model_dump()}), 201
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/install/precheck", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_install_precheck():
        """外来安装预检：拉取来源并评估（与云枢自身功能重复/阻断项），不落库。

        Query: ?source=github:user/repo 或 url:… / local:… / registry:…
        """
        try:
            source = request.args.get("source", "").strip()
            if not source:
                return jsonify({"ok": False,
                                "error": "缺少 source 查询参数"}), 400
            return jsonify(_svc().install_precheck(source))
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/queue", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_queue():
        """外部导入·待人工放行队列（外来源草稿，最新在前）"""
        try:
            limit = request.args.get("limit", 200, type=int)
            rows = _svc().import_queue(limit=limit)
            return jsonify({"ok": True, "total": len(rows), "items": rows})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/upload", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_upload():
        """上传 zip 技能包并安装到三层架构文件仓库

        Multipart form-data:
            file: zip 文件
            force: 是否覆盖安装 (可选, 默认 true)
        """
        try:
            if "file" not in request.files:
                return jsonify({"ok": False, "error": "缺少 file 字段",
                                "code": "SKILL_VALIDATION_ERROR"}), 400
            file = request.files["file"]
            if not file.filename or not file.filename.endswith(".zip"):
                return jsonify({"ok": False, "error": "文件必须是 .zip 格式",
                                "code": "SKILL_VALIDATION_ERROR"}), 400

            # 保存到临时文件
            import tempfile, os
            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".zip", prefix="skill_upload_")
            try:
                os.close(tmp_fd)
                file.save(tmp_path)
                result = _svc().install_from_zip(tmp_path)
                logger.info("[SkillsMgmt] 上传安装成功: %s", result.get("skill_id"))
                return jsonify({"ok": True, "skill": result}), 201
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  Claude 技能导入（~/.claude/skills → 技能仓库）
    #
    #  【为什么放在本文件】转换后仍走 `_svc().install_from_zip`（同一个落库链路），
    #  本组只是"读 Claude 目录 → 生成 manifest.json/skill.md → 调 install_from_zip"，
    #  不是第二套安装实现（见 agent/skills_mgmt/claude_import.py 头注释）。
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/import/claude", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_import_claude_preview():
        """扫描 ~/.claude/skills/*/SKILL.md，返回可导入候选（**只读**，不落库）

        【为什么不接受 base_dir 参数】扫描目录**只认** ~/.claude/skills：
        允许请求指定任意目录，等于给「读本机任意路径」开了一个 HTTP 入口
        （CodeQL py/path-injection 实测拦下）。测试要用临时目录时直接调
        agent.skills_mgmt.claude_import.scan_claude_skills(tmp_path)。
        """
        try:
            from agent.skills_mgmt.claude_import import (
                DEFAULT_CLAUDE_SKILLS_DIR, scan_claude_skills,
            )
            items = scan_claude_skills()
            return jsonify({
                "ok": True,
                "base_dir": str(DEFAULT_CLAUDE_SKILLS_DIR),
                "total": len(items),
                "ready": sum(1 for i in items if i.get("ready")),
                "items": items,
            })
        except Exception as e:  # noqa: BLE001 不外泄异常文本（可能含路径/内部细节）
            logger.exception("[SkillsMgmt] 扫描 .claude/skills 失败: %s", e)
            return jsonify({"ok": False, "error": "扫描失败，详见服务端日志"}), 500

    @app.route("/api/skills-mgmt/import/claude", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_import_claude():
        """把 Claude 技能包转成云枢技能资产并落库

        Body: {ids?: string[]}
          · ids 省略/为空 ⇒ 导入全部可导入候选；
          · 逐条返回 imported/failed：某一条格式怪不影响其它条。
          · 扫描目录固定 ~/.claude/skills（理由见上方 GET 的注释）。
        """
        try:
            from agent.skills_mgmt.claude_import import import_claude_skills
            data = request.get_json(silent=True) or {}
            ids = data.get("ids")
            if ids is not None and not isinstance(ids, list):
                return jsonify({"ok": False,
                                "error": "ids 必须是字符串数组"}), 400
            result = import_claude_skills(
                _svc(),
                ids=[str(i) for i in ids] if ids else None,
            )
            # 失败项的 error 原文可能带路径/异常串 ⇒ 只回固定文案（py/stack-trace-exposure）
            for item in result.get("failed") or []:
                if isinstance(item, dict) and item.get("error"):
                    item["error"] = "导入失败（详见服务日志）"
            return jsonify(result)
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001 不外泄异常文本（可能含路径/内部细节）
            logger.exception("[SkillsMgmt] 导入 Claude 技能失败: %s", e)
            return jsonify({"ok": False, "error": "导入失败，详见服务端日志"}), 500

    # ═══════════════════════════════════════════════════
    #  审核
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/<skill_id>/review", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_review(skill_id: str):
        """审核指定技能 (重复检测 + 安全扫描 + 质量评估)

        评审负载键 review_verdict 为主；双发旧兼容键 digest_verdict（≤1 minor）。
        """
        try:
            result = _svc().review(skill_id)
            return jsonify({"ok": True, "review": result.api_payload(),
                            "skill": _svc().get(skill_id).model_dump()})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/review/batch", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_review_batch():
        """批量审核所有 pending_review 状态的技能"""
        try:
            results = _svc().review_all_pending()
            return jsonify({"ok": True, "results": results})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  评审-评估（自动评估钩子路由）——术语纪律（TASK-S0-01）：
    #  路由组新名 /assess/* 为主；旧名 /digest/* 的**双注册已于 2026-10-20 到期移除**
    #  （兼容窗口自 2026-09-09 起 ≥1 minor；评审语义，与 v7.2 七态内化语义无关）。
    #  删除依据：config/route_unreferenced_triage.json 的 deprecate 判定 + 全仓
    #  无调用方实查（前端/脚本/合入测试均无引用）。
    #  - assess/<skill_id>: 对单个技能执行权威「评审」（三审+扩展评估），
    #    扩展评估含：权限校验 / 攻击面 / 数据合规 + 原生冲突 / 操作重叠 /
    #    资源竞争 / 交互冲突 / 重复合并建议；
    #  - assess/run-all: 对尚无审核结果的现有技能批量执行咨询性自动评估。
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/assess/run-all", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_assess_run_all():
        """批量自动评估所有尚无审核结果的技能（不改技能状态）"""
        try:
            result = _svc().assess_all()
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/assess/curate", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_assess_curate():
        """老技能一键体检/整理：补齐说明、归档停用零使用、给出合并/拆分建议。

        Query: dry_run=1（默认，只出计划）; auto_clean=1（执行安全自动动作）
        """
        try:
            dry_run = request.args.get("dry_run", "1", type=str) in ("1", "true", "True")
            auto_clean = request.args.get("auto_clean", "0", type=str) in ("1", "true", "True")
            result = _svc().curate_skills(dry_run=dry_run, auto_clean=auto_clean)
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/assess/merge-safe", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_assess_merge_safe():
        """安全合并：先写两侧快照(merge_id) 再执行合并，可一键撤销"""
        try:
            data = request.get_json(silent=True) or {}
            src_id = str(data.get("src_id", "") or "")
            dst_id = str(data.get("dst_id", "") or "")
            strategy = str(data.get("strategy", "auto") or "auto")
            if not src_id or not dst_id:
                return jsonify({"ok": False, "error": "src_id 与 dst_id 不能为空"}), 400
            result = _svc().merge_with_backup(src_id, dst_id, strategy=strategy)
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e, status=400)

    @app.route("/api/skills-mgmt/assess/merge-backups", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_assess_merge_backups():
        """列出最近的安全合并备份（供可视化/批量撤销选择）"""
        try:
            limit = max(1, min(request.args.get("limit", 50, type=int), 200))
            records = _svc().list_merge_backups(limit=limit)
            return jsonify({"ok": True, "backups": records, "total": len(records)})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/assess/feed", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_assess_feed():
        """“全部动态”聚合流：评估事件 + 人工复核审计（时间倒序，支持分页与按技能过滤）"""
        try:
            limit = max(1, min(request.args.get("limit", 100, type=int), 300))
            offset = max(0, request.args.get("offset", 0, type=int))
            skill_id = request.args.get("skill_id", "").strip()
            # total 是**过滤后的全量行数**（不是本页条数）；与 records 出自同一份过滤
            page = _svc().assessment_feed_page(limit=limit, offset=offset,
                                               skill_id=skill_id)
            return jsonify({"ok": True, "records": page["records"],
                            "total": page["total"],
                            "offset": offset, "limit": limit,
                            "skill_id": skill_id})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/slash-commands", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_slash_commands():
        """斜杠命令注册表：已发布+启用技能 → 会话可输入 /skill:<id> 提示"""
        try:
            result = _svc().slash_commands()
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/classes", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_classes():
        """技能分类视图：自动归类 + 按类分组（同类折叠浏览的数据源）。

        读取即幂等补齐未归类项；返回 {total, groups:[{name,count,auto,skills}]}。
        """
        try:
            result = _svc().skill_classes()
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/classes/run-auto", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_classes_run_auto():
        """全量自动分类：为尚未归类的技能自动判定（可自动新建类；人工移动不受影响）。"""
        try:
            result = _svc().run_auto_classify()
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/classes/move", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_classes_move():
        """人工移动技能到指定分类（后续自动重判不再覆盖人工选择）。

        Body: `{skill_id, class_name}` —— 移动到指定类（写入 manual，钉住）；
              `{skill_id, class_name, create: true}` —— 允许 class_name 是新名字（登记 manual_classes 后钉住）；
              `{skill_id, auto: true}` —— **恢复自动分类**：解除钉住但保留当前归类
              （之后仅在"内容域变化、置信命中不同"时才自动跟随；这是撤销人工干预
               最不意外的语义，见 `SkillClassRegistry.unset_manual` 的说明）。
        """
        try:
            data = request.get_json(silent=True) or {}
            skill_id = str(data.get("skill_id", "") or "")
            class_name = str(data.get("class_name", "") or "")
            if not skill_id:
                return jsonify({"ok": False,
                                "error": "缺少 skill_id"}), 400
            if not class_name and bool(data.get("auto")):
                from agent.skills_mgmt.categorizer import SkillClassRegistry
                reg = SkillClassRegistry()
                released = [k for k in (f"asset:{skill_id}", f"rt:{skill_id}")
                            if reg.unset_manual(k)]
                if not released:
                    return jsonify({"ok": False,
                                    "error": "该技能未被人工钉住，无需恢复自动分类"}), 400
                return jsonify({"ok": True, "skill_id": skill_id, "scope": "auto",
                                "released": released,
                                "note": "已解除人工钉住；归类暂保持不变，"
                                        "内容域变化时按规则自动跟随"})
            if not class_name:
                return jsonify({"ok": False,
                                "error": "缺少 skill_id/class_name"}), 400
            # 2026-12-20：`create: true` = 允许手输的新分类名（首次登记到 manual_classes）。
            create_new = bool(data.get("create"))
            result = _svc().move_class(skill_id, class_name, allow_new=create_new)
            return jsonify(result)
        except Exception as e:  # noqa: BLE001
            return _fail(e, status=400)

    @app.route("/api/skills-mgmt/classes/rename", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_classes_rename():
        """重命名手动新建的分类（Body: {class_name, new_name}）。

        只有 manual_classes 里的名字可改；归类到旧名的技能（asset/rt 两侧）一并迁移。
        种子类与自动建类不可在此改名；新名与任何已知类冲突 → 400。
        """
        try:
            data = request.get_json(silent=True) or {}
            class_name = str(data.get("class_name", "") or "").strip()
            new_name = str(data.get("new_name", "") or "").strip()
            if not class_name or not new_name:
                return jsonify({"ok": False,
                                "error": "缺少 class_name/new_name"}), 400
            result = _svc().rename_class(class_name, new_name)
            return jsonify(result)
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e, status=400)

    @app.route("/api/skills-mgmt/classes/delete", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_classes_delete():
        """删除手动新建的空分类（Body: {class_name}）。

        仍有技能引用 → 400（先把技能移到其它分类）；种子类/自动类不可删。
        """
        try:
            data = request.get_json(silent=True) or {}
            class_name = str(data.get("class_name", "") or "").strip()
            if not class_name:
                return jsonify({"ok": False, "error": "缺少 class_name"}), 400
            result = _svc().delete_class(class_name)
            return jsonify(result)
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e, status=400)

    @app.route("/api/skills-mgmt/assess/merge-undo", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_assess_merge_undo():
        """按 merge_id 撤销安全合并（恢复被删技能 + 回滚保留方）"""
        try:
            data = request.get_json(silent=True) or {}
            merge_id = str(data.get("merge_id", "") or "")
            if not merge_id:
                return jsonify({"ok": False, "error": "缺少 merge_id"}), 400
            result = _svc().undo_merge(merge_id)
            return jsonify(result)
        except Exception as e:  # noqa: BLE001
            return _fail(e, status=400)

    @app.route("/api/skills-mgmt/<skill_id>/redraft", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_redraft(skill_id: str):
        """生成「再定义」草稿（LLM 可选，失败回退确定性）：中文说明/展示名，供确认后应用"""
        try:
            data = request.get_json(silent=True) or {}
            use_llm = bool(data.get("llm", False))
            result = _svc().suggest_redraft(skill_id, use_llm=use_llm)
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/redraft/apply", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_redraft_apply(skill_id: str):
        """把「再定义」草稿写回 skill.md（中文说明/展示名），供 UI 确认后应用。

        Body: {name?, description_zh?|description?, source?} —— 至少一项且与现值不同。

        【为什么不复用 PATCH /api/skills-mgmt/<id>】那条路的白名单自 G1-B/M0
        （2026-09-26）起不含 description / description_zh ⇒ 走它必然「200 但没改」，
        用户看到的就是「应用后说明还是老」。本路由走 file_store.update_meta()。
        没有文件轨的技能返回 409（无处落地），由 UI 明确提示补文件轨。
        """
        try:
            data = request.get_json(silent=True) or {}
            result = _svc().apply_redraft(
                skill_id,
                name=data.get("name"),
                description_zh=data.get("description_zh") or data.get("description"),
                source=str(data.get("source") or "rules"),
            )
            return jsonify({"ok": True, **result})
        except SkillFileError as e:
            return jsonify(e.to_dict()), 409
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/suggest-fix", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_suggest_fix(skill_id: str):
        """评审发现 → 自动修复建议（规则化对策，可手动应用后重新评审）"""
        try:
            result = _svc().suggest_fixes(skill_id)
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/fix-auto", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_fix_auto(skill_id: str):
        """云枢自动完成评审改进（确定性补丁 + 重新评审）：

        - QUAL_NO_SCHEMA → 依 default_params/内容生成 config_schema
        - QUAL_NO_TAGS   → 按分类/内容类型自动补齐 2-5 个标签
        - DATA_COLLECT_SENSITIVE → 自动标记 is_sensitive=true（隔离注入+合规）

        Body: {codes?: [str]} — 缺省自动应用全部可修复项
        """
        try:
            data = request.get_json(silent=True) or {}
            codes = data.get("codes")
            if codes is not None and not isinstance(codes, list):
                return jsonify({"ok": False,
                                "error": "codes 必须是 list"}), 400
            result = _svc().apply_auto_fixes(skill_id, codes=codes)
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/assess/<skill_id>", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_assess(skill_id: str):
        """对单个技能执行权威评审（完整审核链 + 扩展评估）

        术语纪律（TASK-S0-01）：review 负载键 review_verdict 为主，
        双发旧兼容键 digest_verdict（≤1 minor；评审语义，与 v7.2 内化语义无关）。
        """
        try:
            result = _svc().review_skill(skill_id)
            return jsonify({"ok": True, "review": result.api_payload(),
                            "skill": _svc().get(skill_id).model_dump()})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ── 冲突自动处置（2026-10-30）：把「交互抢占冲突 / 原生重叠无增量」两句提示变成可预览、可回滚的动作 ──
    @app.route("/api/skills-mgmt/conflicts/plan", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_conflicts_plan():
        """只读：给出「建议停用 / 保持 / 待人工」清单（不写任何状态、不调 LLM）。"""
        try:
            from agent.skills_mgmt import conflict_auto
            data = request.get_json(silent=True) or {}
            days = int(data.get("usage_days", 7) or 7)
            return jsonify({"ok": True, **conflict_auto.plan(_svc(), usage_days=max(1, min(days, 90)))})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/conflicts/apply", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_conflicts_apply():
        """执行计划里 action=disable 的项：**只停用 + 打 auto_dormant 标签**，从不删除。"""
        try:
            from agent.skills_mgmt import conflict_auto
            data = request.get_json(silent=True) or {}
            if data.get("confirm") is not True:
                return jsonify({"ok": False, "error": "apply 需要 confirm=true（先看计划再执行）"}), 400
            items = data.get("items")
            if not isinstance(items, list):
                items = conflict_auto.plan(_svc())["items"]
            return jsonify(conflict_auto.apply(_svc(), items, confirm=True,
                                              actor=str(data.get("actor") or "ui_conflict_auto")))
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/conflicts/undo", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_conflicts_undo():
        """撤销一次自动停用（恢复 enabled 与标签，写审计）。"""
        try:
            from agent.skills_mgmt import conflict_auto
            data = request.get_json(silent=True) or {}
            decision_id = str(data.get("decision_id") or "").strip()
            if not decision_id:
                return jsonify({"ok": False, "error": "缺少 decision_id"}), 400
            if data.get("confirm") is not True:
                return jsonify({"ok": False, "error": "undo 需要 confirm=true"}), 400
            return jsonify(conflict_auto.undo(_svc(), decision_id, confirm=True))
        except KeyError as e:  # noqa: BLE001
            logger.warning("决策不存在: %s", e)
            return jsonify({"ok": False, "error": "决策不存在或已回滚"}), 404
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/conflicts/decisions", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_conflicts_decisions():
        """最近 N 次自动处置（最新在前，供界面「撤销」用）。"""
        try:
            from agent.skills_mgmt import conflict_auto
            limit = max(1, min(request.args.get("limit", 20, type=int), 500))
            rows = conflict_auto.read_decisions(limit=limit)
            return jsonify({"ok": True, "records": rows, "total": len(rows)})
        except Exception as e:  # noqa: BLE001
            return _fail(e)
    @app.route("/api/skills-mgmt/review/audit", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_review_audit():
        """读取人工复核/强制发布审计记录（技能中心可视化；最新在前）"""
        try:
            limit = request.args.get("limit", 100, type=int)
            limit = max(1, min(limit, 500))
            offset = max(0, request.args.get("offset", 0, type=int))
            skill_id = request.args.get("skill_id", "", type=str).strip()
            since = request.args.get("since", "", type=str).strip()
            page = _svc().audit_log_page(limit=limit, offset=offset,
                                         skill_id=skill_id, since=since)
            return jsonify({"ok": True, "records": page["records"],
                            "total": page["total"]})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/assess/events", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_assess_events():
        """读取最近评估结果事件（轻量推送/通知源；最新在前）"""
        try:
            limit = max(1, min(request.args.get("limit", 50, type=int), 200))
            records = _svc().assessment_events(limit=limit)
            return jsonify({"ok": True, "records": records, "total": len(records)})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/assess/stream", methods=["GET"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_assess_stream():
        """评估事件实时推送（长轮询）：返回 ts > since 的新增事件，超时返回空。

        Query: since (ISO ts), timeout_sec（默认 20，封顶 25）
        前端循环请求即得到“服务端推送”体验（替代定时轮询）。
        """
        try:
            since = request.args.get("since", "", type=str).strip()
            timeout_sec = max(1, min(request.args.get("timeout_sec", 20, type=int), 25))
            records = _svc().assessment_events_since(since=since,
                                                     timeout_ms=timeout_sec * 1000)
            return jsonify({"ok": True, "records": records, "total": len(records)})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/publish", methods=["POST"])
    @audit_action("skill.publish", subject_arg="skill_id")
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_publish(skill_id):
        """发布技能（TASK-04 Step 3 强制审核链；S2-02：显式审计动作 skill.publish）

        force=1 显式豁免强制审核（须写审计日志 review_waiver_publish）；
        reason 为豁免原因（默认 http_waiver）。
        """
        try:
            force = request.args.get("force", "0") in ("1", "true", "True")
            reason = request.args.get("reason", "http_waiver")
            skill = _svc().publish(skill_id, force=force,
                                   actor="api", reason=reason)
            return jsonify({"ok": True, "skill_id": skill.id,
                            "status": skill.status.value})
        except Exception as e:  # noqa: BLE001
            return _fail(e, status=400)

    @app.route("/api/skills-mgmt/queue/publish-batch", methods=["POST"])
    @audit_action("skill.publish.batch", payload_keys=("force", "reason"))
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_queue_publish_batch():
        """批量放行待放行队列（显式 ids；force 豁免必须带原因）

        Body: {ids: [str], force?: bool, reason?: str}

        【为什么没有"全部"入参】队列里有评审阻断项（安全审查未过）；
        本接口只接受**显式 ids**，服务层对空 ids / 超上限 / force 无原因一律 400。
        【为什么部分失败仍回 200】逐条原因要带回 UI 展示；4xx 会被前端 hubPost
        直接丢掉 body，故 4xx 只用于请求本身不合法。
        【为什么错误不 str(e) 回写】新路由遵守本仓 CodeQL 口径：内部异常只进日志，
        对外给固定文案 + 错误码（业务异常走 `_err`，其 message 是给人看的）。
        """
        try:
            data = request.get_json(silent=True) or {}
            result = _svc().publish_batch(
                data.get("ids"),
                force=bool(data.get("force", False)),
                reason=str(data.get("reason") or ""),
                actor="api",
            )
            return jsonify(result)
        except SkillMgmtError as e:
            return _err(e)
        except Exception:  # noqa: BLE001
            logger.exception("批量放行失败")
            return jsonify({"ok": False, "error": "批量放行失败，请查看服务日志",
                            "code": "SKILL_INTERNAL_ERROR"}), 500

    @app.route("/api/skills-mgmt/review/thresholds", methods=["GET", "PUT"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_review_thresholds():
        """获取或更新审核阈值"""
        try:
            svc = _svc()
            if request.method == "GET":
                t = svc.reviewer.thresholds
                return jsonify({"ok": True, "thresholds": {
                    "duplicate_max": t.duplicate_max,
                    "security_min": t.security_min,
                    "quality_min": t.quality_min,
                    "overall_min": t.overall_min,
                }})
            data = request.get_json(silent=True) or {}
            svc.reviewer.thresholds = ReviewThresholds(
                duplicate_max=float(data.get("duplicate_max", 60.0)),
                security_min=float(data.get("security_min", 70.0)),
                quality_min=float(data.get("quality_min", 50.0)),
                overall_min=float(data.get("overall_min", 60.0)),
            )
            svc.reviewer.dup_detector.threshold = (
                svc.reviewer.thresholds.duplicate_max / 100.0)
            return jsonify({"ok": True})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  更新 / 删除 / 启停
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/<skill_id>", methods=["PATCH"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_update(skill_id: str):
        """部分更新技能字段 (白名单: name/description/tags/content/...)"""
        try:
            data = request.get_json(silent=True) or {}
            skill = _svc().update(skill_id, data)
            return jsonify({"ok": True, "skill": skill.model_dump()})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>", methods=["DELETE"])
    @audit_action("skill.delete", subject_arg="skill_id")
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_delete(skill_id: str):
        """删除技能（S2-02：显式审计动作 skill.delete，与 Agent 操作同表）"""
        try:
            _svc().delete(skill_id)
            return jsonify({"ok": True})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/toggle", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_toggle(skill_id: str):
        """切换启用状态 (防连点 — 由后端权威决定)"""
        try:
            data = request.get_json(silent=True) or {}
            enabled = bool(data.get("enabled", True))
            skill = _svc().set_enabled(skill_id, enabled)
            return jsonify({"ok": True, "skill": skill.model_dump()})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  版本管理
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/<skill_id>/versions", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_versions(skill_id: str):
        """列出技能的所有历史版本"""
        try:
            versions = _svc().list_versions(skill_id)
            return jsonify({
                "ok": True,
                "versions": [v.model_dump() for v in versions],
            })
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/versions/bump", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_bump(skill_id: str):
        """升级技能版本

        Body: {kind: 'major'|'minor'|'patch', changelog?, content?}
        """
        try:
            data = request.get_json(silent=True) or {}
            kind = data.get("kind", "patch")
            bump = _svc().bump_version(
                skill_id, kind,
                changelog=data.get("changelog", ""),
                content=data.get("content"),
            )
            return jsonify({
                "ok": True,
                "old_version": bump.old_version,
                "new_version": bump.new_version,
                "skill": _svc().get(skill_id).model_dump(),
            })
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/versions/rollback", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_rollback(skill_id: str):
        """回滚到指定历史版本

        Body: {target_version: 'x.y.z'}
        """
        try:
            data = request.get_json(silent=True) or {}
            target = data.get("target_version", "")
            if not target:
                return jsonify({"ok": False, "error": "缺少 target_version"}), 400
            skill = _svc().rollback_version(skill_id, target)
            return jsonify({"ok": True, "skill": skill.model_dump()})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  参数优化 + 性能追踪
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/<skill_id>/optimize", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_optimize(skill_id: str):
        """基于使用指标推荐参数调整"""
        try:
            result = _svc().optimize_params(skill_id)
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/execution", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_record_execution(skill_id: str):
        """上报一次技能执行结果 (用于性能追踪)

        Body: {success: bool, latency_ms: number,
               feedback_rating?: int(0-5), feedback_id?: str, trace_id?: str,
               params_used?: dict,  # Item 4: 参数级追踪
               input_text?: str, output_text?: str}
               # Dynamic Few-shot: feedback_rating=5 且 success=True 时自动采集
        """
        try:
            data = request.get_json(silent=True) or {}
            params_used = data.get("params_used")
            if params_used is not None and not isinstance(params_used, dict):
                return jsonify({
                    "ok": False,
                    "error": "params_used 必须是 dict",
                }), 400
            _svc().record_execution(
                skill_id,
                success=bool(data.get("success", True)),
                latency_ms=float(data.get("latency_ms", 0)),
                feedback_rating=int(data.get("feedback_rating", 0) or 0),
                feedback_id=str(data.get("feedback_id", "") or ""),
                trace_id=str(data.get("trace_id", "") or ""),
                params_used=params_used,
                input_text=str(data.get("input_text", "") or "") or None,
                output_text=str(data.get("output_text", "") or "") or None,
            )
            return jsonify({"ok": True})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/param-stats", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_param_stats(skill_id: str):
        """获取技能的参数级执行统计 (Item 4)

        Returns:
            {ok, skill_id, param_stats, avoid_params, current_default_hash}
        """
        try:
            skill = _svc().get(skill_id)
            from agent.skills_mgmt.enhancer import SkillEnhancer
            current_hash = SkillEnhancer._hash_params(skill.default_params) \
                if skill.default_params else None
            return jsonify({
                "ok": True,
                "skill_id": skill_id,
                "current_default_params": skill.default_params,
                "current_default_hash": current_hash,
                "param_stats": skill.metrics.param_stats,
                "avoid_params": skill.metrics.avoid_params,
            })
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  技能反馈绑定 (Feedback-Skill Binding)
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/<skill_id>/feedback", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_submit_feedback(skill_id: str):
        """提交针对某技能的用户反馈

        Body: {
            trace_id: str,
            feedback_type: "like"|"dislike"|"report"|"suggestion",
            rating?: int(0-5),
            comment?: str,
            category?: str,
            user_id?: str,
            session_id?: str,
            workflow_id?: str
        }

        Returns:
            {ok, feedback: {...}, summary: {...}}
            错误码:
                - SKILL_NOT_FOUND (404)
                - VALIDATION_ERROR (400)
        """
        try:
            data = request.get_json(silent=True) or {}
            trace_id = str(data.get("trace_id", "") or "")
            feedback_type = str(data.get("feedback_type", "") or "")
            rating = int(data.get("rating", 0) or 0)

            # 边界显性化
            if not trace_id:
                return jsonify({
                    "ok": False,
                    "error": "trace_id 不能为空",
                    "code": "VALIDATION_ERROR",
                }), 400
            if feedback_type not in ("like", "dislike", "report", "suggestion"):
                return jsonify({
                    "ok": False,
                    "error": f"feedback_type 非法: {feedback_type}",
                    "code": "VALIDATION_ERROR",
                }), 400
            if rating < 0 or rating > 5:
                return jsonify({
                    "ok": False,
                    "error": f"rating 必须在 0-5 之间: {rating}",
                    "code": "VALIDATION_ERROR",
                }), 400

            result = _svc().submit_skill_feedback(
                skill_id,
                trace_id=trace_id,
                feedback_type=feedback_type,
                rating=rating,
                comment=str(data.get("comment", "") or ""),
                category=str(data.get("category", "other") or "other"),
                user_id=str(data.get("user_id", "") or ""),
                session_id=str(data.get("session_id", "") or ""),
                workflow_id=str(data.get("workflow_id", "") or ""),
            )
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except ValueError as e:
            logger.warning("参数校验未通过: %s", e, exc_info=True)
            return jsonify({
                "ok": False,
                "error": "参数校验未通过（详见服务日志）",
                "code": "VALIDATION_ERROR",
            }), 400
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/feedback", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_get_feedback(skill_id: str):
        """获取技能反馈聚合统计

        Query: days=30 (统计窗口)

        Returns:
            {ok, summary: {skill_id, total_feedback, like_count,
                            dislike_count, satisfaction_rate_percent,
                            avg_rating, by_category, recommended_action, ...}}
        """
        try:
            days = int(request.args.get("days", 30))
            if days <= 0 or days > 365:
                return jsonify({
                    "ok": False,
                    "error": "days 必须在 1-365 之间",
                    "code": "VALIDATION_ERROR",
                }), 400
            summary = _svc().get_skill_feedback_summary(skill_id, days=days)
            return jsonify({"ok": True, "summary": summary})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/optimize-with-feedback", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_optimize_with_feedback(skill_id: str):
        """一键式：拉取反馈统计 + 触发参数优化

        Query: days=30

        Returns:
            {ok, recommendations, actions_taken, metrics_snapshot, feedback_summary}
        """
        try:
            days = int(request.args.get("days", 30))
            result = _svc().optimize_with_feedback(skill_id, days=days)
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  元数据
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/meta/categories", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_categories():
        """列出所有分类与标签 (供前端过滤面板)"""
        try:
            from agent.skills_mgmt.models import SkillCategory, SkillStatus
            skills = _svc().list_all()
            all_tags = set()
            for s in skills:
                all_tags.update(s.tags)
            return jsonify({
                "ok": True,
                "categories": [c.value for c in SkillCategory],
                "statuses": [s.value for s in SkillStatus],
                "tags": sorted(all_tags),
            })
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  重复技能检测与合并 (Jaccard≥0.7 触发)
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/duplicates", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_duplicates():
        """扫描整个技能库，列出 Jaccard≥阈值的重复对

        Query: min_jaccard=0.7

        Returns:
            {ok, total, duplicates: [{skill_a, skill_b, jaccard,
                                       content_hash_match, recommend_action}]}
        """
        try:
            min_jaccard = float(request.args.get("min_jaccard", 0.7))
            if min_jaccard < 0.0 or min_jaccard > 1.0:
                return jsonify({
                    "ok": False,
                    "error": "min_jaccard 必须在 0.0-1.0 之间",
                    "code": "VALIDATION_ERROR",
                }), 400
            duplicates = _svc().list_duplicates(min_jaccard=min_jaccard)
            return jsonify({
                "ok": True,
                "total": len(duplicates),
                "duplicates": duplicates,
            })
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/duplicates", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_duplicates_for(skill_id: str):
        """找出与指定技能重复的其他技能

        Query: min_jaccard=0.7
        """
        try:
            min_jaccard = float(request.args.get("min_jaccard", 0.7))
            duplicates = _svc().find_duplicates_for(
                skill_id, min_jaccard=min_jaccard,
            )
            return jsonify({
                "ok": True,
                "skill_id": skill_id,
                "total": len(duplicates),
                "duplicates": duplicates,
            })
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/merge", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_merge():
        """合并两个重复技能

        Body: {
            src_id: str,            # 被合并方（将被删除）
            dst_id: str,            # 合并保留方
            strategy?: str,         # auto | keep_dst | keep_src (默认 auto)
            rebind_feedback?: bool  # 是否改绑 feedback 表（默认 true）
        }

        Returns:
            {ok, merged_id, removed_id, merged_fields, version_added,
             feedback_rebound_count}
            错误码:
                - VALIDATION_ERROR (400)
                - SKILL_NOT_FOUND (404)
        """
        try:
            data = request.get_json(silent=True) or {}
            src_id = str(data.get("src_id", "") or "")
            dst_id = str(data.get("dst_id", "") or "")
            strategy = str(data.get("strategy", "auto") or "auto")
            rebind_feedback = bool(data.get("rebind_feedback", True))

            # 边界显性化
            if not src_id or not dst_id:
                return jsonify({
                    "ok": False,
                    "error": "src_id 与 dst_id 不能为空",
                    "code": "VALIDATION_ERROR",
                }), 400
            if strategy not in ("auto", "keep_dst", "keep_src"):
                return jsonify({
                    "ok": False,
                    "error": f"strategy 非法: {strategy}",
                    "code": "VALIDATION_ERROR",
                }), 400

            result = _svc().merge_duplicate_skills(
                src_id, dst_id,
                strategy=strategy,
                rebind_feedback=rebind_feedback,
            )
            return jsonify({"ok": True, **result})
        except SkillMgmtError as e:
            return _err(e)
        except ValueError as e:
            logger.warning("参数校验未通过: %s", e, exc_info=True)
            return jsonify({
                "ok": False,
                "error": "参数校验未通过（详见服务日志）",
                "code": "VALIDATION_ERROR",
            }), 400
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/auto-merge", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request()
    def api_skills_mgmt_auto_merge():
        """自动合并高相似度技能对（Jaccard ≥ 阈值）

        仅合并 recommend_action == "merge" 的对，避免误伤 review 类。

        Body: {min_jaccard?: 0.85, max_merges?: 10}
        """
        try:
            data = request.get_json(silent=True) or {}
            min_jaccard = float(data.get("min_jaccard", 0.85))
            max_merges = int(data.get("max_merges", 10))
            if min_jaccard < 0.5 or min_jaccard > 1.0:
                return jsonify({
                    "ok": False,
                    "error": "min_jaccard 必须在 0.5-1.0 之间",
                    "code": "VALIDATION_ERROR",
                }), 400
            if max_merges < 1 or max_merges > 100:
                return jsonify({
                    "ok": False,
                    "error": "max_merges 必须在 1-100 之间",
                    "code": "VALIDATION_ERROR",
                }), 400

            result = _svc().auto_merge_duplicates(
                min_jaccard=min_jaccard,
                max_merges=max_merges,
            )
            return jsonify({"ok": True, **result})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ═══════════════════════════════════════════════════
    #  三层架构 (Layer 1/2/3) — 分层检索 + 脚本沙箱执行
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/three-layer/summary", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_layer_summary():
        """三层架构统计摘要 — 供前端可视化

        返回:
            {ok, summary: {layer1, layer2, layer3, total_skills, total_scripts}}
        """
        try:
            return jsonify({"ok": True, "summary": _svc().get_layer_summary()})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/match", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_match():
        """Layer 1: 意图匹配 — 在元数据索引上做快速检索

        Body: {intent: str, top_k?: int=5, enabled_only?: bool=true, min_score?: float=0.01}

        Returns:
            {ok, matches: [...], total_scanned, elapsed_ms, estimated_total_tokens}
        """
        try:
            data = request.get_json(silent=True) or {}
            intent = (data.get("intent") or "").strip()
            if not intent:
                return jsonify({"ok": False,
                                "error": "缺少 intent 参数",
                                "code": "SKILL_VALIDATION_ERROR"}), 400
            top_k = int(data.get("top_k", 5))
            enabled_only = bool(data.get("enabled_only", True))
            min_score = float(data.get("min_score", 0.01))
            result = _svc().match_skills(
                intent, top_k=top_k,
                enabled_only=enabled_only, min_score=min_score,
            )
            return jsonify({
                "ok": True,
                "matches": [m.to_dict() for m in result.matches],
                "total_scanned": result.total_scanned,
                "elapsed_ms": result.elapsed_ms,
                "estimated_total_tokens": result.estimated_total_tokens,
            })
        except ValueError as e:
            logger.warning("参数错误: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "参数错误（详见服务日志）"}), 400
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/usage/stats", methods=["GET"])
    @trace_route("SkillsMgmt")
    # 只读聚合，与同一页的 GET /api/skills-mgmt 一致：不加令牌（否则表格列恒定 0）
    @log_request(show_response=False)
    def api_skills_mgmt_usage_stats():
        """技能使用台账聚合（match / load / exec，默认近 7 天）

        台账由 SkillLoader.match / load_instruction / SkillExecutor.execute 写入
        data/skill_usage_events.jsonl（见 agent/skills_mgmt/usage_log.py）；
        本接口只读聚合，供技能中心表格与「工作状况」页消费。
        """
        try:
            days = max(1, min(request.args.get("days", 7, type=int), 90))
            from agent.skills_mgmt import usage_log
            data = usage_log.stats(days)
            return jsonify({"ok": True, **data})
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/instruction", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_instruction(skill_id: str):
        """Layer 2: 按需加载技能使用说明 (skill.md 正文)

        仅在 Layer 1 命中后才应调用，避免无谓加载。
        """
        try:
            # source="ui"：人点开详情读一眼 ≠ 模型取用（台账据此分列，2026-11-09）
            return jsonify({"ok": True,
                            **_svc().load_skill_instruction(skill_id, source="ui")})
        except SkillMgmtError as e:
            return _err(e)

    # ═══════════════════════════════════════════════════
    #  记忆 → 技能自动抽象
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/abstract-from-memory", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_abstract_from_memory():
        """从云枢记忆中自动抽象新技能草稿

        Body:
            days: int = 30        — 回溯最近 N 天的记忆
            max_skills: int = 5   — 最多生成多少个草稿
            auto_register: bool = False — **已废弃**（2026-11-05）：学习一律只产出
                隔离区草稿 + 统一台账（source=learning），不再直接注册；传 True 会被忽略。
            min_cluster_size: int = 3   — 聚类最小大小 (覆盖默认)
            min_success_rate: float = 0.7 — 聚类最小成功率 (覆盖默认)
            cluster_jaccard: float = 0.5  — 聚类合并 Jaccard 阈值 (覆盖默认)
            max_existing_dup_jaccard: float = 0.7 — 与已有技能最大相似度
            enable_signal_scoring: bool = True — 是否启用信号评分过滤

        Returns:
            {ok, total_input_memories, total_clusters,
             passed_clusters, registered_count,
             drafts: [{cluster_id, cluster_size, success_rate,
                       common_tool_names, common_tags,
                       draft_skill_id, draft_name, draft_description,
                       draft_content_preview, draft_default_params,
                       quality_gate_passed, quality_gate_reasons,
                       registered, skill_id, duplicate_of}, ...]}
        """
        try:
            from agent.skills_mgmt.memory_abstractor import MemorySkillAbstractor

            data = request.get_json(silent=True) or {}
            days = int(data.get("days", 30))
            max_skills = int(data.get("max_skills", 5))
            auto_register = bool(data.get("auto_register", False))
            if auto_register:
                # 兼容旧调用：参数保留但不再生效（学习不直接注册，登记/启用进转化队列）
                logger.info("[SkillsMgmt] abstract-from-memory: auto_register 已废弃，按草稿处理")
            min_cluster_size = int(data.get("min_cluster_size",
                                            MemorySkillAbstractor.MIN_CLUSTER_SIZE))
            min_success_rate = float(data.get("min_success_rate",
                                              MemorySkillAbstractor.MIN_SUCCESS_RATE))
            cluster_jaccard = float(data.get("cluster_jaccard",
                                             MemorySkillAbstractor.CLUSTER_JACCARD_THRESHOLD))
            max_existing_dup_jaccard = float(
                data.get("max_existing_dup_jaccard",
                         MemorySkillAbstractor.MAX_EXISTING_DUP_JACCARD),
            )
            enable_signal_scoring = bool(
                data.get("enable_signal_scoring", True),
            )

            # 参数边界校验
            if days < 1:
                return jsonify({"ok": False,
                                "error": "days 必须 >= 1"}), 400
            if max_skills < 1 or max_skills > 50:
                return jsonify({"ok": False,
                                "error": "max_skills 必须在 1..50"}), 400
            if not (0.0 <= min_success_rate <= 1.0):
                return jsonify({"ok": False,
                                "error": "min_success_rate 必须在 0..1"}), 400
            if not (0.0 <= cluster_jaccard <= 1.0):
                return jsonify({"ok": False,
                                "error": "cluster_jaccard 必须在 0..1"}), 400
            if not (0.0 <= max_existing_dup_jaccard <= 1.0):
                return jsonify({"ok": False,
                                "error": "max_existing_dup_jaccard 必须在 0..1"}), 400

            abstractor = MemorySkillAbstractor(
                skills_service=_svc(),
                min_cluster_size=min_cluster_size,
                min_success_rate=min_success_rate,
                max_existing_dup_jaccard=max_existing_dup_jaccard,
                cluster_jaccard=cluster_jaccard,
                enable_signal_scoring=enable_signal_scoring,
            )

            drafts = abstractor.abstract_new_skills(
                days=days,
                max_skills=max_skills,
                auto_register=auto_register,
            )

            passed_count = sum(1 for d in drafts if d["quality_gate_passed"])
            registered_count = sum(1 for d in drafts if d.get("registered"))

            return jsonify({
                "ok": True,
                "total_input_memories": sum(
                    d["cluster_size"] for d in drafts
                ),
                "total_clusters": len(drafts),
                "passed_clusters": passed_count,
                "registered_count": registered_count,
                "drafts": drafts,
            })
        except ValueError as e:
            logger.warning("参数错误: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "参数错误（详见服务日志）"}), 400
        except Exception as e:  # noqa: BLE001
            return _fail(e, log="[SkillsMgmt] abstract-from-memory 失败")

    @app.route("/api/skills-mgmt/<skill_id>/scripts", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_list_scripts(skill_id: str):
        """Layer 3: 列出技能的脚本文件 (元信息，不加载代码)"""
        try:
            scripts = _svc().list_skill_scripts(skill_id)
            return jsonify({"ok": True, "scripts": scripts,
                            "total": len(scripts)})
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    @app.route("/api/skills-mgmt/<skill_id>/execute", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_execute(skill_id: str):
        """Layer 3: 沙箱执行技能脚本

        Body: {script_name?: str="main.py", params?: dict, timeout?: float}

        Returns:
            {ok, success, result?, error?, exit_code, duration_ms, timed_out}
        """
        try:
            data = request.get_json(silent=True) or {}
            script_name = data.get("script_name", "main.py")
            params = data.get("params")
            timeout = data.get("timeout")
            if timeout is not None:
                timeout = float(timeout)
            result = _svc().execute_skill_script(
                skill_id, script_name=script_name,
                params=params, timeout=timeout,
            )
            # 仅暴露 result/error/stderr，不暴露 raw stdout
            return jsonify({
                "ok": result.success,
                "success": result.success,
                "result": result.result,
                "error": result.error,
                "exit_code": result.exit_code,
                "duration_ms": result.duration_ms,
                "timed_out": result.timed_out,
                "stderr": result.stderr,
            })
        except SkillMgmtError as e:
            return _err(e)
        except Exception as e:  # noqa: BLE001
            return _fail(e)

    # ─── Node .mjs 资产受控试运行（2026-12-22 接出）───
    # node_sandbox 的权限模型已在 2026-12-20 落地（assets 白名单 + Node --permission
    # + 临时目录 + 最小 env + 超时/输出上限）；这里只把它接到 UI/HTTP，方便操作者对
    # 技能 assets 里的 .mjs/.cjs/.js 显式确认试运行。**不是** 自动执行入口：
    # POST 必须 confirm=true，且不改技能状态、不注册/不启用。
    def _node_error_text(exc: Exception) -> str:
        """NodeSandboxError → 固定安全文案（异常原文只进日志，不回响应体）。"""
        msg = str(exc)
        if "白名单" in msg:
            return "脚本不在该技能的 assets 白名单里"
        if "只允许" in msg:
            return "只允许试运行 .mjs / .cjs / .js 资产脚本"
        if "Node" in msg:
            return "未找到 Node 运行时（node.exe）"
        if "arg" in msg:
            return "args 非法（必须是字符串数组，最多 32 项、每项 ≤300 字符）"
        return "试运行被拒绝（详见服务日志）"

    @app.route("/api/skills-mgmt/<skill_id>/node-assets", methods=["GET"])
    @trace_route("SkillsMgmt")
    @log_request(show_response=False)
    def api_skills_mgmt_node_assets(skill_id: str):
        """列出技能 assets 里可受控试运行的 Node 脚本（.mjs/.cjs/.js，只读）。"""
        try:
            from agent.skills_mgmt import node_sandbox
            assets = node_sandbox.list_node_assets(skill_id)
            return jsonify({"ok": True, "assets": assets, "total": len(assets)})
        except Exception as e:  # noqa: BLE001
            return _fail(e, log="list node assets failed")

    @app.route("/api/skills-mgmt/<skill_id>/node-run", methods=["POST"])
    @audit_action("skill.node.run", subject_arg="skill_id",
                  payload_keys=("path", "args", "timeout"))
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_node_run(skill_id: str):
        """受控试运行技能 assets 里的 Node 脚本（需 confirm=true）。

        Body: {path, args?: [str], timeout?: int(1..60), confirm: true}
        返回：{ok, exit_code, timed_out, stdout, stderr, script, args, timeout_sec,
               duration_ms, sandbox}；拒绝时 400 + 固定文案。
        """
        data = request.get_json(silent=True) or {}
        confirm = data.get("confirm")
        if isinstance(confirm, str):
            confirm = confirm.strip().lower() in ("1", "true", "yes", "on")
        if not confirm:
            return jsonify({
                "ok": False,
                "error": "未确认：传入 confirm=true 才会试运行（只读白名单 .mjs/.cjs/.js，"
                         "不改技能状态）",
            }), 400
        rel = str(data.get("path") or data.get("rel_path") or "").strip()
        if not rel:
            return jsonify({"ok": False, "error": "缺少 path（assets 下相对路径，如 scripts/foo.mjs）"}), 400
        args = data.get("args")
        if args is not None and not isinstance(args, list):
            return jsonify({"ok": False, "error": "args 必须是字符串数组"}), 400
        timeout = data.get("timeout")
        try:
            timeout = int(timeout) if timeout is not None else 20
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "timeout 必须是整数秒"}), 400
        try:
            from agent.skills_mgmt import node_sandbox
            out = node_sandbox.run_node_asset(
                skill_id, rel, args=args, timeout_sec=timeout)
            return jsonify(out)
        except Exception as e:  # noqa: BLE001 含 NodeSandboxError：原文只进日志
            from agent.skills_mgmt.node_sandbox import NodeSandboxError
            if isinstance(e, NodeSandboxError):
                logger.warning("node trial rejected skill=%s path=%s: %s", skill_id, rel, e)
                return jsonify({"ok": False, "error": _node_error_text(e)}), 400
            return _fail(e, log="node trial failed: skill_id=%s" % skill_id)

    #  P1.5 Slash 命令解析器 — 统一入口
    # ═══════════════════════════════════════════════════

    @app.route("/api/skills-mgmt/slash/<skill_id>", methods=["POST"])
    @trace_route("SkillsMgmt")
    @require_token
    @log_request(show_response=False)
    def api_skills_mgmt_slash(skill_id: str):
        """Slash 命令解析器 — 统一技能操作入口

        Body: {
            command: "info|execute|evolve|params|versions",
            params?: dict,        # execute/params 命令的参数
            script_name?: str,    # execute 命令的脚本名
            timeout?: float,      # execute 命令的超时
            patch?: dict,         # params 命令的更新字段
            strategies?: list,    # evolve 命令的变异策略
        }

        Returns:
            {ok, command, result, ...} — 各命令的统一响应格式
        """
        try:
            data = request.get_json(silent=True) or {}
            command = (data.get("command") or "").strip().lower()
            if not command:
                return jsonify({
                    "ok": False,
                    "error": "缺少 command 参数",
                    "code": "SKILL_VALIDATION_ERROR",
                    "supported_commands": ["info", "execute", "evolve",
                                           "params", "versions"],
                }), 400

            svc = _svc()

            # ─── info: 获取技能详情 ───
            if command == "info":
                skill = svc.get(skill_id)
                return jsonify({
                    "ok": True,
                    "command": "info",
                    "skill": skill.to_dict() if hasattr(skill, "to_dict") else skill.model_dump(),
                })

            # ─── execute: 执行技能脚本 ───
            if command == "execute":
                script_name = data.get("script_name", "main.py")
                params = data.get("params")
                timeout = data.get("timeout")
                if timeout is not None:
                    timeout = float(timeout)
                result = svc.execute_skill_script(
                    skill_id, script_name=script_name,
                    params=params, timeout=timeout,
                )
                return jsonify({
                    "ok": result.success,
                    "command": "execute",
                    "success": result.success,
                    "result": result.result,
                    "error": result.error,
                    "exit_code": result.exit_code,
                    "duration_ms": result.duration_ms,
                    "validation_status": getattr(result, "validation_status", "skipped"),
                })

            # ─── evolve: 触发离线进化 ───
            if command == "evolve":
                from agent.skills_mgmt.offline_evolver import (
                    OfflineEvolver, EvolutionStrategy,
                )
                strategies = None
                if data.get("strategies"):
                    strategies = [EvolutionStrategy(s) for s in data["strategies"]]
                evolver = OfflineEvolver(svc.store, svc.enhancer)
                result = evolver.evolve_once(skill_id, strategies=strategies)
                return jsonify({
                    "ok": not result.skipped and result.error is None,
                    "command": "evolve",
                    "skill_id": result.skill_id,
                    "strategy": result.strategy.value if result.strategy else None,
                    "old_version": result.old_version,
                    "new_version": result.new_version,
                    "improvement": result.improvement,
                    "committed": result.committed,
                    "skipped": result.skipped,
                    "error": result.error,
                })

            # ─── params: 更新参数 ───
            if command == "params":
                patch = data.get("patch") or {}
                if not patch:
                    return jsonify({
                        "ok": False,
                        "error": "params 命令需要 patch 字段",
                        "code": "SKILL_VALIDATION_ERROR",
                    }), 400
                updated = svc.update(skill_id, patch)
                return jsonify({
                    "ok": True,
                    "command": "params",
                    "skill": updated.to_dict() if hasattr(updated, "to_dict") else updated.model_dump(),
                })

            # ─── versions: 获取版本历史 ───
            if command == "versions":
                versions = svc.list_versions(skill_id)
                return jsonify({
                    "ok": True,
                    "command": "versions",
                    "versions": [v.to_dict() if hasattr(v, "to_dict") else v.model_dump()
                                 for v in versions],
                })

            # ─── 未知命令 ───
            return jsonify({
                "ok": False,
                "error": f"不支持的命令: {command}",
                "code": "SKILL_VALIDATION_ERROR",
                "supported_commands": ["info", "execute", "evolve",
                                       "params", "versions"],
            }), 400

        except SkillNotFoundError as e:
            return _err(e)
        except SkillMgmtError as e:
            return _err(e)
        except ValueError as e:
            logger.warning("参数错误: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": "参数错误（详见服务日志）"}), 400
        except Exception as e:  # noqa: BLE001
            return _fail(e, log="slash command failed: skill_id=%s" % skill_id)
