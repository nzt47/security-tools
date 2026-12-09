"""「带走包」HTTP 面（2026-12-05）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET  | `/api/takeaway/profiles` | 两种 profile 的元信息（前端卡片；含默认选项） |
| GET  | `/api/takeaway/catalog` | **内容目录**（全部条目 + 本机实测体积 + 两种 profile 的默认集） |
| POST | `/api/takeaway/<profile>/build` | 提交后台构建（detached；单飞） |
| GET  | `/api/takeaway/<profile>/status` | running / done / failed / idle + 阶段 + 日志尾 + backups（full） |
| POST | `/api/takeaway/<profile>/cancel` | 取消在跑的构建（按 pid 树） |
| GET  | `/api/takeaway/<profile>/download` | 下载最近一次产物 tar.gz（受保护） |
| POST | `/api/takeaway/new/apply` | 按规则处理 data/ 顶层新增（noise→DATA_NEVER / baseline→基线；ask_owner 不动） |
| POST | `/api/takeaway/new/decide` | 人工处置 ask_owner：baseline（兜底）/ data_never（永不带走） |
| POST | `/api/takeaway/new/autopilot` | 一键到底：归类 →（需要时）离线包 → 带走包（detached） |
| GET  | `/api/takeaway/new/autopilot/status` | 一键到底进度 / 日志尾 / 终态 |
| POST | `/api/takeaway/new/autopilot/cancel` | 取消在跑的一键到底（按 pid 树） |

口径（与离线包下载同一套）：
  · 只回**确定存在**的产物；找不到 ⇒ 409 + 稳定错误码，不回空文件、不回落别的文件；
  · 响应体不出现异常原文（`safe_error` 只进日志）；预定义错误走常量表 `_TEXT`；
  · 下载走 `send_file(as_attachment=True)`（前端用 hubDownload，不用 <a href>）。
"""
from __future__ import annotations

import json
import logging
import os

from flask import jsonify, request, send_file

from agent.logging_utils import log_dict
from agent.server_auth import require_token
from agent.server_routes._errors import safe_error as _safe
from agent.server_routes.tracing_decorator import trace_route
from agent.subagent import takeaway_catalog as _cat
from agent.subagent.takeaway_build import (
    ENV_TAKEAWAY_PACK_DIR,
    TakeawayBuildError,
    artifact,
    cancel as cancel_build,
    cancel_autopilot,
    offline_packs,
    pack_paths,
    pack_root,
    profiles as profile_meta,
    read_autopilot,
    read_status,
    start as start_build,
    start_autopilot,
)

logger = logging.getLogger(__name__)

#: 预定义错误码 → 文案（**不取 str(e)**；原文只进日志）
_TEXT = {
    "E_TAKEAWAY_BAD_PROFILE": "未知的包类型（只支持 full / clone）",
    "E_TAKEAWAY_RUNNING": "已有构建在跑：等它结束或取消后再试",
    "E_TAKEAWAY_NOT_RUNNING": "当前没有在跑的构建（无需取消）",
    "E_TAKEAWAY_STALE": "构建状态过久（pid 可能已被复用），拒绝按 pid 杀",
    "E_TAKEAWAY_NOT_BUILT": "还没有可下载的产物：先构建",
    "E_TAKEAWAY_IO": "产物不可读（详见服务日志）",
    "E_TAKEAWAY_BAD_ITEM": "未知的内容条目（刷新目录后重选）",
    "E_TAKEAWAY_REQUIRED": "必须项不能取消（代码骨架 / 前端产物 / 启动配置）",
    "E_TAKEAWAY_OFFLINE_REQUIRED": "没有可用离线包（两种包默认都带依赖与运行时）：先在「离线依赖与运行时」里构建一个，或取消这两条再构建",
    "E_TAKEAWAY_OFFLINE_NOT_FOUND": "选中的离线包不存在：先构建或刷新列表",
    "E_TAKEAWAY_OFFLINE_STALE": "离线包的依赖与当前 requirements 不一致：先重建离线包（勾「随包带运行时」）",
    "E_TAKEAWAY_BAD_BUNDLE": "分身 bundle 不可用：换一个分身，或先导出检查",
    "E_TAKEAWAY_SECRET_LEAK": "导出被密钥闸拦下：bundle 含疑似长期密钥（明细见服务日志）",
    # 每日备份（POST /api/takeaway/backup/run；文案与执行层 takeaway_backup 对齐）
    "E_BACKUP_RUNNING": "已有备份在跑：等它结束（结果会在每日备份条上刷新）",
    "E_BACKUP_ENCRYPT_UNSUPPORTED": "备份加密尚未实现（CP_TAKEAWAY_BACKUP_ENCRYPT=true 会失败关闭）：先关掉加密",
    "E_BACKUP_BAD_CONFIG": "备份配置不合法：检查 CP_TAKEAWAY_BACKUP_*（在开关中心按前缀搜索）",
    "E_BACKUP_NO_SPACE": "磁盘空间不足：清理备份目标盘或调小保留份数",
    "E_BACKUP_START_FAILED": "备份未能启动（详见服务日志）",
    # 新增盘点一键处理（POST /api/takeaway/new/apply）
    "E_TAKEAWAY_NEEDS_OWNER": "这些新增规则判不了：需要 Owner 拍板（可走人工/LLM 分析），不会自动处理",
    "E_TAKEAWAY_APPLY_FAILED": "新增处理失败（已回滚；详见服务日志）",
}

#: 错误码 → HTTP 状态
_STATUS = {
    "E_TAKEAWAY_BAD_PROFILE": 400,
    "E_TAKEAWAY_RUNNING": 409,
    "E_TAKEAWAY_NOT_RUNNING": 409,
    "E_TAKEAWAY_STALE": 409,
    "E_TAKEAWAY_NOT_BUILT": 409,
    "E_TAKEAWAY_IO": 500,
    "E_TAKEAWAY_BAD_ITEM": 400,
    "E_TAKEAWAY_REQUIRED": 409,
    "E_TAKEAWAY_OFFLINE_REQUIRED": 400,
    "E_TAKEAWAY_OFFLINE_NOT_FOUND": 404,
    "E_TAKEAWAY_OFFLINE_STALE": 409,
    "E_TAKEAWAY_BAD_BUNDLE": 400,
    "E_TAKEAWAY_SECRET_LEAK": 409,
    "E_BACKUP_RUNNING": 409,
    "E_BACKUP_ENCRYPT_UNSUPPORTED": 400,
    "E_BACKUP_BAD_CONFIG": 400,
    "E_BACKUP_NO_SPACE": 409,
    "E_BACKUP_START_FAILED": 500,
    "E_TAKEAWAY_NEEDS_OWNER": 409,
    "E_TAKEAWAY_APPLY_FAILED": 500,
}


def _fail(code: str, status: int = 0):
    return jsonify({"ok": False, "code": code,
                    "error": _TEXT.get(code, "操作失败（详见服务日志）")}), \
        int(status or _STATUS.get(code, 400))


def register_routes(app, state=None):
    """注册带走包路由

    state 里带 Yunshu 时，catalog 会顺带下发「可选分身列表」（bundle 选择），
    构建时也能按分身导出 bundle；没有 state 时这部分为空（CLI/单测仍可用）。
    """
    Yunshu = getattr(state, "Yunshu", None) if state is not None else None

    def _resources():
        """UI 用资源：已构建的离线包 + 可选分身（名字）"""
        try:
            packs = offline_packs()
        except Exception:  # noqa: BLE001 资源盘点失败不影响目录本身
            packs = []
        bundles = []
        try:
            if Yunshu is not None:
                bundles = [str(sa.get("name")) for sa in (Yunshu.list_subagents() or [])
                           if isinstance(sa, dict) and sa.get("name")]
        except Exception:  # noqa: BLE001 分身列表不可用 ⇒ 只少一个下拉框
            bundles = []
        return {"offline_packs": packs, "bundles": bundles}

    def _build_error(exc: TakeawayBuildError):
        logger.warning(log_dict({"module_name": "routes_takeaway", "action": "build.error",
                                 "code": exc.code, "msg": str(exc), "level": "WARNING"}))
        return _fail(exc.code)

    @app.route("/api/takeaway/profiles", methods=["GET"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_profiles():
        """两种「带走」包的定义（前端渲染两张卡）"""
        try:
            return jsonify({
                "ok": True,
                "profiles": profile_meta(),
                "pack_dir_configured": bool(pack_root()),
                "env_key": ENV_TAKEAWAY_PACK_DIR,
            }), 200
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "profiles",
                                   "msg": _safe(exc, logger, "takeaway.profiles")}))
            return jsonify({"ok": False, "error": _safe(exc, logger, "takeaway.profiles")}), 500

    def _takeaway_alerts(doc: dict, root: str) -> dict:
        """「新开发之后的新增」的机读提醒（2026-12-09 Owner 要求做到界面里）

        只报**有数据可依**的两类新增，其余（已有条目目录内新增的文件）按条目 globs 自动计入，
        在前端用静态说明讲清楚 —— 不在这里编一个"看起来像检测"的数字。
        """
        gate = doc.get("data_top_level") or {}
        try:
            packs = offline_packs()
        except Exception:  # noqa: BLE001 离线包清单异常 ⇒ 只少这一块，不拖垮目录
            packs = []
        latest = packs[0] if packs else None
        # 【2026-12-09】不能只看"最新"：最新可能只是某个分身的小包（缺 six），
        # 而仓库级 fresh 包就在列表里。有一个不 stale 的就按"新鲜"报，构建默认也选它。
        fresh = next((p for p in packs if not p.get("stale")), None)
        dependency = fresh or latest
        # 规则建议（无 LLM）：只有真的有新增时才走文件系统算影响面
        rows = []
        if int(gate.get("new_count") or 0) > 0:
            try:
                rows = list(_cat.new_top_level_report(root).get("rows") or [])[:20]
            except Exception:  # noqa: BLE001 建议算不出来 ⇒ 仍有红标与名字
                rows = []
        return {
            "data_top_level": {
                "ok": bool(gate.get("ok")),
                "new_count": int(gate.get("new_count") or 0),
                "unclassified": list(gate.get("unclassified") or [])[:20],
                "hint": str(gate.get("hint") or ""),
                "rows": rows,
                "actionable": sum(1 for r in rows
                                  if str(r.get("suggestion")) in ("noise", "baseline")),
                "owner_count": sum(1 for r in rows
                                   if str(r.get("suggestion")) == "ask_owner"),
            },
            "dependencies": {
                "stale": bool(dependency.get("stale")) if dependency else None,
                "missing": list((dependency or {}).get("gap") or [])[:10],
                "pack": (dependency or {}).get("name"),
                "built_at": (dependency or {}).get("built_at"),
            },
        }

    @app.route("/api/takeaway/catalog", methods=["GET"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_catalog():
        """内容目录：全部条目 + 实测体积 + 两种 profile 的默认集（前端不手写清单）

        体积是**后台实测 + 缓存**：首次请求会起一个 daemon 线程量（本机 lifetrace
        31 万文件约 76s），响应里 measuring=true、该项 size_state=pending ⇒ 前端轮询。
        ?refresh=1 强制重量。
        """
        try:
            refresh = str(request.args.get("refresh") or "").lower() in ("1", "true", "yes")
            root = _cat.repo_root()
            doc = _cat.catalog_payload(root, refresh=refresh)
            return jsonify({"ok": True, **doc, "resources": _resources(),
                            "alerts": _takeaway_alerts(doc, root)}), 200
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "catalog",
                                   "msg": _safe(exc, logger, "takeaway.catalog")}))
            return jsonify({"ok": False, "error": _safe(exc, logger, "takeaway.catalog")}), 500

    @app.route("/api/takeaway/<profile>/status", methods=["GET"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_status(profile: str):
        """当前构建状态 + 最近产物（只读）"""
        try:
            doc = read_status(profile)
            if doc.get("status") == "invalid":
                return _fail(str(doc.get("code") or "E_TAKEAWAY_BAD_PROFILE"), 400)
            # 每日备份读面（只针对 full）：失败不能拖垮构建状态读面
            if str(profile).strip().lower() == "full":
                try:
                    from agent.subagent import takeaway_backup as _backup
                    doc["backups"] = _backup.status()
                except Exception:  # noqa: BLE001 备份模块异常 ⇒ 只少这一块
                    doc["backups"] = {}
            return jsonify({"ok": True, **doc}), 200
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "status",
                                   "msg": _safe(exc, logger, "takeaway.status")}))
            return jsonify({"ok": False, "error": _safe(exc, logger, "takeaway.status")}), 500

    @app.route("/api/takeaway/<profile>/build", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_build(profile: str):
        """提交一次后台构建（**不在请求里打包**；单飞）"""
        body = request.get_json(silent=True) or {}
        options = {}
        for key in ("include_env", "with_audit", "with_lifetrace",
                    "with_health", "with_replays"):
            if key in body:
                options[key] = bool(body.get(key))
        # 条目化选择（新口径）：items = {id: bool} 或 id 数组；exclude = 要排除的 id
        if "items" in body:
            options["items"] = body.get("items")
        if "exclude" in body:
            options["exclude"] = body.get("exclude")
        if "offline_pack" in body:
            options["offline_pack"] = str(body.get("offline_pack") or "")
        # 分身 bundle：按名字导出（密钥闸在导出处；失败不落到子进程）
        bundle_name = str(body.get("bundle") or "").strip()
        if bundle_name:
            from agent.server_routes.routes_subagent import export_bundle_for
            from agent.subagent.credentials import ManifestSecretLeak
            try:
                payload = export_bundle_for(Yunshu, bundle_name)
            except KeyError:
                return _fail("E_TAKEAWAY_BAD_BUNDLE", 404)
            except ManifestSecretLeak as exc:
                logger.warning(log_dict({"module_name": "routes_takeaway",
                                         "action": "build.bundle_secret",
                                         "msg": str(exc), "level": "WARNING"}))
                return _fail("E_TAKEAWAY_SECRET_LEAK", 409)
            except Exception as exc:  # noqa: BLE001
                logger.error(log_dict({"module_name": "routes_takeaway",
                                       "action": "build.bundle",
                                       "msg": _safe(exc, logger, "takeaway.bundle")}))
                return _fail("E_TAKEAWAY_BAD_BUNDLE", 400)
            options["bundle"] = bundle_name
            options["bundle_text"] = json.dumps(payload, ensure_ascii=False)
        try:
            doc = start_build(profile, options=options)
        except _cat.SelectionError as exc:
            return _build_error(TakeawayBuildError(str(exc), code=exc.code))
        except TakeawayBuildError as exc:
            return _build_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "build",
                                   "msg": _safe(exc, logger, "takeaway.build")}))
            return jsonify({"ok": False, "error": _safe(exc, logger, "takeaway.build")}), 500
        return jsonify({"ok": True, **doc}), 202

    @app.route("/api/takeaway/backup/run", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_backup_run():
        """立即跑一次每日备份（后台线程；HTTP 只负责"已受理"）

        不在请求里打包：一次 full 备份约 108s / 540 MB，同步做会把请求线程占住、
        浏览器超时后用户以为没生效又点一次（双跑抢盘）。这里只做单飞判定 + 起线程，
        进度/结果统一从 GET /api/takeaway/full/status 的 backups 读（不新增状态路由）。
        """
        try:
            from agent.subagent import takeaway_backup as _backup
            doc = _backup.start_async()
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, "code", "") or "")
            if code in _TEXT:
                logger.warning(log_dict({"module_name": "routes_takeaway",
                                         "action": "backup.run", "code": code,
                                         "msg": str(exc), "level": "WARNING"}))
                return _fail(code)
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "backup.run",
                                   "msg": _safe(exc, logger, "takeaway.backup_run")}))
            return _fail("E_BACKUP_START_FAILED", 500)
        return jsonify({"ok": True, **doc}), 202

    @app.route("/api/takeaway/new/apply", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_new_apply():
        """按规则处理 data/ 顶层新增（无 LLM）：noise→DATA_NEVER，baseline→顶层基线

        不自动处理 ask_owner（规则判不了的），响应里原样返回，交给 Owner/LLM。
        改的是仓库源码与 committed 基线 ⇒ 返回 commit_required，由人 review 后提交。
        """
        body = request.get_json(silent=True) or {}
        names = body.get("names")
        if names is not None and not isinstance(names, list):
            return _fail("E_TAKEAWAY_BAD_ITEM", 400)
        if names is not None:
            names = [str(n) for n in names if str(n).strip()]
            if not names:
                return _fail("E_TAKEAWAY_BAD_ITEM", 400)
        # 构建中不改源码/基线：正在读文件的构建会拿到半套规则
        try:
            for prof in ("full", "clone"):
                if str(read_status(prof).get("status") or "") == "running":
                    return _fail("E_TAKEAWAY_RUNNING")
        except Exception:  # noqa: BLE001 状态读不到 ⇒ 不拦（apply 自身还有语法闸）
            pass
        try:
            res = _cat.apply_new_top_level(_cat.repo_root(), names=names)
        except _cat.SelectionError as exc:
            code = str(getattr(exc, "code", "") or "")
            logger.warning(log_dict({"module_name": "routes_takeaway",
                                     "action": "new.apply.reject", "code": code,
                                     "msg": str(exc), "level": "WARNING"}))
            return _fail(code if code in _TEXT else "E_TAKEAWAY_BAD_ITEM")
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway",
                                   "action": "new.apply", "msg": _safe(exc, logger, "takeaway.new_apply")}))
            return _fail("E_TAKEAWAY_APPLY_FAILED")
        logger.info(log_dict({"module_name": "routes_takeaway", "action": "new.apply.applied",
                              "data_never": len(res.get("data_never") or []),
                              "baseline": len(res.get("baseline") or []),
                              "needs_owner": len(res.get("needs_owner") or [])}))
        return jsonify({"ok": True, **res}), 200

    @app.route("/api/takeaway/new/decide", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_new_decide():
        """人工处置一个 ask_owner 新增：baseline（兜底）或 data_never（永不带走）"""
        body = request.get_json(silent=True) or {}
        name = str(body.get("name") or "").strip()
        decision = str(body.get("decision") or "").strip()
        if not name or decision not in ("baseline", "data_never"):
            return _fail("E_TAKEAWAY_BAD_ITEM", 400)
        try:
            res = _cat.decide_new_top_level(_cat.repo_root(), name, decision)
        except _cat.SelectionError as exc:
            code = str(getattr(exc, "code", "") or "")
            logger.warning(log_dict({"module_name": "routes_takeaway",
                                     "action": "new.decide.reject", "code": code,
                                     "msg": str(exc), "level": "WARNING"}))
            return _fail(code if code in _TEXT else "E_TAKEAWAY_BAD_ITEM")
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway",
                                   "action": "new.decide",
                                   "msg": _safe(exc, logger, "takeaway.new_decide")}))
            return _fail("E_TAKEAWAY_APPLY_FAILED")
        logger.info(log_dict({"module_name": "routes_takeaway", "action": "new.decide.applied",
                              "name": name, "decision": decision}))
        return jsonify({"ok": True, **res}), 200

    @app.route("/api/takeaway/new/autopilot", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_new_autopilot():
        """一键到底：归类 →（需要时）离线包 → 带走包，detached 后台跑

        立即返回 202 + 状态；进度看 GET /api/takeaway/new/autopilot/status。
        有 ask_owner（规则判不了）时直接 409，不启动。
        """
        body = request.get_json(silent=True) or {}
        profiles = body.get("profiles")
        if profiles is not None and not isinstance(profiles, list):
            return _fail("E_TAKEAWAY_BAD_ITEM", 400)
        skip_offline = bool(body.get("skip_offline"))
        try:
            doc = start_autopilot(_cat.repo_root(), profiles=profiles,
                                  skip_offline=skip_offline)
        except _cat.SelectionError as exc:
            code = str(getattr(exc, "code", "") or "")
            logger.warning(log_dict({"module_name": "routes_takeaway",
                                     "action": "new.autopilot.reject", "code": code,
                                     "msg": str(exc), "level": "WARNING"}))
            return _fail(code if code in _TEXT else "E_TAKEAWAY_BAD_ITEM")
        except TakeawayBuildError as exc:
            return _build_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway",
                                   "action": "new.autopilot.start",
                                   "msg": _safe(exc, logger, "takeaway.autopilot_start")}))
            return _fail("E_TAKEAWAY_APPLY_FAILED")
        return jsonify({"ok": True, **doc}), 202

    @app.route("/api/takeaway/new/autopilot/status", methods=["GET"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_new_autopilot_status():
        """一键到底的进度（纯读状态文件；运行中 pid 没了按 failed，不猜成功）"""
        try:
            doc = read_autopilot(_cat.repo_root())
            # autopilot 是独立进程：它改了 DATA_NEVER 源码后，本进程要重新读一次，
            # 否则状态已 done、目录读面还在报旧红标（2026-12-09 真机踩到）。
            if str(doc.get("status") or "") == "done" and doc.get("data_never"):
                try:
                    _cat.reload_data_never()
                except Exception:  # noqa: BLE001 重载失败不回滚已完成的任务，只记日志
                    logger.warning(log_dict({"module_name": "routes_takeaway",
                                             "action": "new.autopilot.reload_never",
                                             "msg": "reload DATA_NEVER failed", "level": "WARNING"}))
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway",
                                   "action": "new.autopilot.status",
                                   "msg": _safe(exc, logger, "takeaway.autopilot_status")}))
            return _fail("E_TAKEAWAY_APPLY_FAILED")
        return jsonify({"ok": True, **doc}), 200

    @app.route("/api/takeaway/new/autopilot/cancel", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_new_autopilot_cancel():
        """取消在跑的一键到底（按 pid 树）"""
        try:
            doc = cancel_autopilot(_cat.repo_root())
        except TakeawayBuildError as exc:
            return _build_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway",
                                   "action": "new.autopilot.cancel",
                                   "msg": _safe(exc, logger, "takeaway.autopilot_cancel")}))
            return _fail("E_TAKEAWAY_APPLY_FAILED")
        return jsonify({"ok": True, **doc}), 200

    @app.route("/api/takeaway/<profile>/cancel", methods=["POST"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_cancel(profile: str):
        """取消在跑的构建（按 pid 树；成功记 cancelled，不显示成 failed）"""
        try:
            doc = cancel_build(profile)
        except TakeawayBuildError as exc:
            return _build_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "cancel",
                                   "msg": _safe(exc, logger, "takeaway.cancel")}))
            return jsonify({"ok": False, "error": _safe(exc, logger, "takeaway.cancel")}), 500
        return jsonify({"ok": True, "status": "cancelled", **doc}), 200

    @app.route("/api/takeaway/<profile>/download", methods=["GET"])
    @require_token
    @trace_route("Takeaway")
    def api_takeaway_download(profile: str):
        """下载最近一次产物（受保护；找不到就 409，不回空文件）"""
        try:
            paths = pack_paths(profile)
            found = artifact(profile)
            if not found:
                return _fail("E_TAKEAWAY_NOT_BUILT")
            path = str(found.get("artifact_path") or "")
            base = os.path.realpath(paths["dest"])
            real = os.path.realpath(path)
            if not real.startswith(base + os.sep) or not os.path.isfile(real):
                return _fail("E_TAKEAWAY_IO", 500)
            name = str(found.get("artifact_name") or "takeaway.tar.gz")
            return send_file(real, as_attachment=True, download_name=name,
                             mimetype="application/gzip")
        except TakeawayBuildError as exc:
            return _build_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.error(log_dict({"module_name": "routes_takeaway", "action": "download",
                                   "msg": _safe(exc, logger, "takeaway.download")}))
            return jsonify({"ok": False, "error": _safe(exc, logger, "takeaway.download")}), 500
