"""主线管理 HTTP 面（主线档案 CRUD + 装配预览）

【任务定位】
    `agent/lines/` 已经把「能力平面 → 主线档案 → 本轮工具集」这条链做成了
    纯数据驱动，本模块**只做 HTTP 投影**，让"看 / 建 / 改 / 激活 / 删"这五件事
    不用改代码（与 `routes_skills`/`routes_ui_panels` 同款：模块只提供 JSON，
    页面由 `yunshu-ui/src/pages/hub/tools/lines.tsx` 渲染）：

    | 层 | 唯一权威 |
    |---|---|
    | L1 工具原子 | `data/tool_definitions/*.yaml`（plane/effect/risk/tags） |
    | L2 主线档案 | `data/agent_lines/*.yaml`（平面权重 + 保底 + 效果上限 + 技能包） |

【为什么必须有 /preview】
    "改权重即时看效果"是这条链唯一能被人理解的地方。装配结果本身就是
    **可解释的 trace**（保底入选 / 打分入选 / 被效果上限拒绝 / 被 mute / 被截断），
    所以本模块把它**原样**回给前端，而不是让前端自己算一遍——前端算一遍就等于
    出现了第二份装配口径，两份口径迟早会分叉。

【写路径不新增权限实现】
    与 `routes_skills` 同款：读端点不挂令牌，写端点一律 `@require_token`。
    删除是**破坏性动作**，除令牌外还要求显式 `confirm: true`——这与
    `LineRegistry.delete(confirm=True)` 自身的纪律同源，本层不绕过、不放宽。
    `preview` / `validate` 是**纯计算、零副作用**（不落盘、不改激活指针），
    故与 GET 同级，不挂令牌：否则一旦启用 FLASK_API_TOKEN，"调权重看效果"
    这一核心动作会退化成 401。

【错误映射】
    响应体只允许两种安全出口（C-6）：已知领域异常回自定义属性 `exc.message`，
    未预期异常回固定文案（原文只进 `logger.exception`）。
    `LineRegistryError` 按 `exc.code` 映射：not_found → 404 / exists → 409 / 其余 → 400；
    `LinesValidationError`（档案字典非法 / 请求体不是对象）→ 400；
    `LineUnavailable`（点名主线装不上）→ 400（该任务失败，不回退全量授权）；
    其余未预期异常 → 500（**不回异常文本**，只回「服务内部错误（详见服务日志）」）。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

from flask import jsonify, request

from agent.lines import (
    EFFECTS,
    PLANES,
    RISKS,
    LineProfile,
    LineRegistryError,
    LinesValidationError,
    assemble,
    get_line_registry,
    known_skill_ids,
    load_tool_meta,
    resolve_skill_pack,
)
from agent.server_auth import log_request, require_token
from agent.server_routes.tracing_decorator import trace_route
from agent.server_routes._errors import safe_error as _safe

logger = logging.getLogger(__name__)

#: 四平面文案（UI 单一来源：前端不再自造中文名，避免两处各说各话）
PLANE_LABELS: Dict[str, str] = {
    "resident": "常驻",
    "perceive": "感知",
    "act": "行动",
    "govern": "治理",
}
PLANE_HINTS: Dict[str, str] = {
    "resident": "每轮必发（高频低 token）",
    "perceive": "只读取，不改变世界",
    "act": "改变世界",
    "govern": "改变云枢自身能力集 ⇒ 天然就是审批边界",
}

#: effect 偏序文案：read < write < execute < extend（越靠后后果越大）
EFFECT_LABELS: Dict[str, str] = {
    "read": "只读",
    "write": "写入",
    "execute": "执行",
    "extend": "扩展能力",
}

RISK_LABELS: Dict[str, str] = {
    "low": "低",
    "medium": "中",
    "high": "高",
    "critical": "严重",
}

#: 档案默认值（与 `LineProfile` 的 dataclass 默认一致，供 UI "新建"预填）
DEFAULT_PROFILE: Dict[str, Any] = {
    "id": "",
    "name": "",
    "description": "",
    "enabled": True,
    "plane_weights": {"resident": 1.0, "perceive": 1.0, "act": 1.0},
    "plane_floors": {"resident": 2, "perceive": 2, "act": 2},
    "boost": [],
    "mute": [],
    "tags": [],
    "max_tools": 20,
    "effect_allow": ["read", "write", "execute"],
    "requires_approval": [],
    "allow_govern": False,
    "skills": [],
    "prompt_note": "",
}


# ════════════════════════════════════════════════════════════
#  内部工具
# ════════════════════════════════════════════════════════════


def _json_body() -> Dict[str, Any]:
    """读取 JSON 请求体（非对象体一律拒绝：这里没有"顺便兼容"的余地）"""
    body = request.get_json(silent=True)
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise LinesValidationError("请求体必须是 JSON 对象")
    return body


def _fail(message: str, status: int = 400, **extra: Any) -> Tuple[Any, int]:
    """统一失败响应：`{"ok": false, "error": ...}` + HTTP 码"""
    payload: Dict[str, Any] = {"ok": False, "error": str(message)}
    payload.update({k: v for k, v in extra.items() if v is not None})
    return jsonify(payload), status


def _error_response(exc: BaseException) -> Tuple[Any, int]:
    """异常 → HTTP 状态码（映射规则见模块 docstring）

    【C-6 安全出口】响应体只允许两种来源：① 已知领域异常的**自定义属性** `exc.message`
    （LineRegistryError / LinesValidationError / LineUnavailable，状态码由 `exc.code` 决定）；
    ② 未预期异常回**固定文案**，原文只进 `logger.exception`。
    不出现 `str(exc)` / `f"{e}"` —— 那是 `py/stack-trace-exposure` 的判定面。
    """
    from agent.subagent.assembly import LineUnavailable  # 局部导入：避免把装配链拉进模块导入期

    if isinstance(exc, (LineRegistryError, LinesValidationError, LineUnavailable)):
        code = str(getattr(exc, "code", "") or "invalid")
        status = {"not_found": 404, "exists": 409}.get(code, 400)
        return _fail(getattr(exc, "message", "") or "主线操作失败", status)
    if isinstance(exc, ValueError):
        # 本层自造的校验消息（非 Python 异常派生）：仍经 _fail 的固定字段回显，
        # 但不接受「异常对象直接转字符串」的路径 —— 领域异常请改用 LinesValidationError。
        detail = getattr(exc, "message", "") or ""
        return _fail(detail or "请求参数非法（详见服务日志）", 400)
    logger.exception("[AgentLines] 未预期异常")
    return _fail("服务内部错误（详见服务日志）", 500)


def _runtime_tool_names() -> List[str]:
    """运行时可挂载的工具名（`agent.tools.list_tools()`，已注册的全部）"""
    try:
        from agent import tools as T
        return [str(t.get("name")) for t in T.list_tools() if t.get("name")]
    except Exception as e:  # noqa: BLE001 注册表不可用不得让整条链挂掉
        logger.warning("[AgentLines] 工具注册表读取失败: %s", e)
        return []


def _meta_and_available() -> Tuple[Dict[str, Any], List[str], str]:
    """装配所需的两个输入：工具元数据 + 候选工具名（附来源，便于如实标注）

    【不易】候选集优先取**运行时注册表**（真正会被装配的那批）。注册表为空时
            （独立脚本/测试进程：`agent.tools` 的工具模块尚未被导入）退回
            "已声明即存在"，否则预览会把全部工具判成 `denied_unknown`，
            给出一个看起来很像结论、实际只是环境没加载的误导结果。
    """
    meta = load_tool_meta()
    names = _runtime_tool_names()
    if names:
        return meta, names, "registry"
    return meta, sorted(meta.keys()), "declarations"


#: 可调用性清单缓存（按 mtime+size 失效，避免每次请求读 100KB JSON）
_CALLABILITY_CACHE: Dict[str, Any] = {"stamp": None, "data": {}}


def _callability_index() -> Dict[str, Dict[str, Any]]:
    """读 `data/capability_manifest.json` → {能力名: 标注}

    【为什么读清单文件而不是现算】清单是**同源派生**的（`agent/lines/callability.py`），
            由 `scripts/sync_capability_manifest.py` 生成并受 `--check` 守门；
            请求线程里现算要重扫 91 个 YAML + AST，得不偿失。
    【不易】文件缺失/损坏 ⇒ 返回空表（界面退化为"无标注"，绝不因标注不可用而 500）。
    """
    import json
    import os as _os
    try:
        from agent.lines.callability import MANIFEST_PATH
    except Exception as e:  # noqa: BLE001
        logger.debug("[AgentLines] 可调用性模块不可用: %s", e)
        return {}
    try:
        st = _os.stat(MANIFEST_PATH)
    except OSError:
        return {}
    stamp = (st.st_mtime_ns, st.st_size)
    if _CALLABILITY_CACHE["stamp"] == stamp:
        return _CALLABILITY_CACHE["data"]
    try:
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("[AgentLines] 可调用性清单不可读: %s", e)
        return {}
    index = {
        str(e.get("tool_name")): e
        for e in (doc.get("entries") or []) if e.get("tool_name")
    }
    _CALLABILITY_CACHE["stamp"] = stamp
    _CALLABILITY_CACHE["data"] = index
    return index


def _runtime_executors() -> Dict[str, str]:
    """运行时注册表里的执行器事实 → {工具名: "模块:函数"}

    为什么需要：动态工具（吞噬登记的自生成工具）由 `register_all()` 在运行时注册，
    没有 `@tools.register(...)` 装饰器 ⇒ `static_executors()` 的 AST 扫描找不到它们；
    不注入的话，新登记的工具会被判成「无执行器 ❌ 不可调用」，比"没有徽章"更误导。
    """
    try:
        from agent import tools as T
        out: Dict[str, str] = {}
        for t in T.list_tools():
            name = str(t.get("name") or "")
            handler = T.get_handler(name) if name and hasattr(T, "get_handler") else None
            if name and callable(handler):
                out[name] = "%s:%s" % (getattr(handler, "__module__", ""),
                                       getattr(handler, "__name__", ""))
        return out
    except Exception as e:  # noqa: BLE001 注册表不可用不得让页面 500
        logger.debug("[AgentLines] 运行时执行器读取失败: %s", e)
        return {}


#: 运行时补算缓存：清单戳 / 声明文件戳 / 注册表版本任一变化即失效。
#: 【为什么必须缓存】`runtime_only_tool_entries()` 每次要重扫全部 YAML 并做 AST 执行器扫描
#: （实测数百毫秒）；`/preview` 与 `/planes` 都是高频读端点，不缓存会把"看徽章"变成慢操作。
_RUNTIME_CALLABILITY_CACHE: Dict[str, Any] = {"key": None, "data": {}}


def _runtime_entry_key(missing: List[str]) -> Any:
    """运行时补算的失效键 = 清单戳 + 缺标注的工具名 + 这些 YAML 的 mtime/size + 注册表版本"""
    stamps: List[Tuple[str, Any]] = []
    try:
        from agent.tools.persistence import TOOL_DEFS_DIR
        for name in missing:
            try:
                st = os.stat(os.path.join(TOOL_DEFS_DIR, name + ".yaml"))
                stamps.append((name, (st.st_mtime_ns, st.st_size)))
            except OSError:
                stamps.append((name, None))
    except Exception:  # noqa: BLE001
        stamps = [(n, None) for n in missing]
    try:
        from agent import tools as _T
        version = int(getattr(_T, "_registry_version", 0))
    except Exception:  # noqa: BLE001
        version = 0
    return (_CALLABILITY_CACHE.get("stamp"), tuple(sorted(missing)), tuple(stamps), version)


def _callability_with_runtime(names: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """清单标注 + **运行时新登记工具**的即时标注

    清单是提交产物（快照），登记工具不会触发重派生；缺标注时按 `runtime_only_tool_entries`
    现算一条 `scope=runtime` 的标注，界面才不会出现"新工具没有徽章"的空洞。
    """
    index = _callability_index()
    missing = [str(n) for n in names if str(n) not in index]
    if not missing:
        return index
    key = _runtime_entry_key(missing)
    if _RUNTIME_CALLABILITY_CACHE["key"] == key:
        extra = _RUNTIME_CALLABILITY_CACHE["data"]
    else:
        try:
            from agent.lines.callability import runtime_only_tool_entries
            extra = {e["tool_name"]: e for e in
                     runtime_only_tool_entries(missing, executors=_runtime_executors())}
        except Exception as e:  # noqa: BLE001 标注补算失败 ⇒ 退回"无徽章"，不影响主链
            logger.debug("[AgentLines] 运行时标注补算失败: %s", e)
            extra = {}
        _RUNTIME_CALLABILITY_CACHE["key"] = key
        _RUNTIME_CALLABILITY_CACHE["data"] = extra
    return {**index, **extra} if extra else index


def _preview_dict(profile: LineProfile, meta: Dict[str, Any],
                  available: List[str]) -> Dict[str, Any]:
    """跑一次装配并给出可解释 trace（前端直接上屏，不做二次计算）

    【为什么 `tools_meta` 覆盖"payload 里出现的**全部**工具名"而不只是入选工具】
        预览面板用同一份 meta 渲染各组 chip（入选 / 需人工确认 / 被效果上限拒绝 /
        被 mute / 被截断 / 无声明 fail-closed 拒绝）。只给入选工具的话，其余 chip
        既没有 plane 也没有可调用性标注 —— 而"被拒绝的那个工具是什么等级"恰恰是
        这条 trace 最需要看清楚的部分。
    【为什么 callability 必须与目录端点同源】标注的权威是 `data/capability_manifest.json`
        （由 `agent/lines/callability.py` 派生的产物）。预览与目录各算一次就会出现两份
        口径（这正是"十三处工具真相"的老毛病），故两处都读同一份缓存（`_callability_index`）。
    【不易】清单缺失/损坏 ⇒ `callability` 为空对象，前端退化为"无徽章"，**不报错**。
    """
    result = assemble(profile, available, meta=meta)
    payload = result.to_dict()

    names: set = set(result.tools)
    for key in ("by_plane", "denied_by_effect", "denied_unknown",
                "muted", "truncated", "needs_approval"):
        value = payload.get(key)
        if isinstance(value, dict):
            for items in value.values():
                names.update(items or [])
        elif isinstance(value, list):
            names.update(value)

    callability = _callability_with_runtime(names)
    payload["tools_meta"] = {
        name: {**meta[name].to_dict(), "callability": callability.get(name, {})}
        for name in sorted(names)
        if name in meta
    }
    payload["callability_source"] = "data/capability_manifest.json"
    return payload


def _issues_of(profile: LineProfile, meta: Dict[str, Any]) -> List[str]:
    """档案校验问题（空 = 通过）；已知工具集/技能目录为空时只做结构校验

    【为什么技能也要传真实目录】与工具同款口径：写错的技能 id 必须在这里被
    指出（`引用了未注册的技能: [...]`），否则它只会在运行时静默不生效。
    目录读不到（空集）⇒ 传 None，退回结构校验 —— 环境故障不该被说成数据错误。
    """
    known = set(meta.keys()) or None
    known_skills = set(known_skill_ids()) or None
    return list(profile.validate(known_tools=known, known_skills=known_skills))


def _prompt_fragments_payload(profile: LineProfile) -> Dict[str, Any]:
    """这条档案会注入系统提示词的**片段**（当前只有 role=line）——HTTP 投影。

    为什么由后端投影而不是前端自己判断：前端再判一遍就等于出现第二份"什么会被
    注入提示词"的口径，与系统提示词的真实组装结果迟早分叉（和 /preview 之所以
    由后端算装配结果完全同理）。判定本身的唯一实现在
    `agent/orchestrator/prompt_builder.py::line_fragment_for_profile`
    —— 与运行时装配（`line_prompt_fragment`）共用同一个函数，不另立口径。

    Returns:
        {"prompt_fragments": [...], "prompt_fragments_note": str}
        - 有片段：列表一项（role / source / content / chars / priority / croppable），
          note 为空串；
        - 无片段：列表为空，note 给人读原因（未启用 / prompt_note 为空 / 取用降级）。

    注：本函数只描述"这条档案自己会产生什么片段"；**是否真的生效**还取决于
    这条线是不是当前激活线、且保存内容与预览的草案一致 —— 前者由
    `GET /api/agent-lines` 的 `active` 给出，后者是前端自己手里的 draft 状态。
    """
    try:
        from agent.orchestrator.prompt_builder import line_fragment_for_profile
        from agent.prompt_manager.roles import is_croppable_role

        frag = line_fragment_for_profile(profile)
    except Exception as e:  # noqa: BLE001 片段信息不得影响预览本身
        logger.warning("[agent-lines] prompt 片段信息降级（预览照常）: %s", e)
        return {
            "prompt_fragments": [],
            "prompt_fragments_note": "片段信息不可用（已降级）：%s" % (e,),
        }
    if frag is None:
        if not getattr(profile, "enabled", False):
            note = "本线已停用（enabled=false）⇒ 按未装线处理，不注入任何 role=line 片段"
        elif not (getattr(profile, "prompt_note", "") or "").strip():
            note = ("prompt_note 为空 ⇒ 不注入 role=line 片段；"
                    "系统提示词与未装线时逐字一致")
        else:
            note = "本档案不产生 role=line 片段"
        return {"prompt_fragments": [], "prompt_fragments_note": note}
    return {
        "prompt_fragments": [{
            "role": frag.role,
            "source": frag.source,
            "content": frag.content,
            "chars": len(frag.content),
            "priority": frag.priority,
            "croppable": is_croppable_role(frag.role),
        }],
        "prompt_fragments_note": "",
    }


#: 分身面的人读语义文案（前端只上屏；判断本身只有一处实现，见下）
#: 键 = `subagent_assembly.semantics`；值 = 该档的中文说明（含"为什么"）。
SUBAGENT_SEMANTICS: Dict[str, str] = {
    "named-resolved": (
        "点名主线已装配：去 govern 平面、去 §5.7 机制 3 硬禁（子代理不含记忆读写）。"
        "基准是**已保存档案**（派发时 registry 的真实状态）—— "
        "未保存的改动不会体现在这里。"),
    "unnamed-default-readonly": (
        "任务未点名 line 且无全局激活主线 ⇒ 只读默认集。**这不是降级**："
        "没点名就按最小集给（写文件 / Shell 不在内），而不是按最大集给。"),
    "named-but-unavailable": (
        "点了名却装不上 ⇒ 派发时该任务就地失败（E_FAN_OUT_LINE_UNAVAILABLE），"
        "**绝不回退成全量授权**（fail-closed）。"),
    "degraded": "装配单计算异常（已降级）：只影响本块，装配预览其余部分照常。",
}


def _subagent_assembly_payload(line_id: str, registry: Any, meta: Dict[str, Any],
                               available: List[str]) -> Dict[str, Any]:
    """分身面：派一个分身时它到底拿到什么 —— HTTP 投影（判定只有一处实现）

    【为什么由后端投影】装配算法与子代理权限矩阵的唯一权威在
    `agent/subagent/assembly.py::resolve_subagent_assembly`（派发路径
    `agent/tools/fan_out_tools.py` 的唯一入口）。前端自己拼一遍就是第二份
    "分身能拿到什么"的口径 —— 与 /preview 之所以由后端算装配结果完全同理。

    【本字段锚定**已保存档案**】`resolve_subagent_assembly` 按 line_id 从 registry
    取档案（派发时就是这个状态）。因此 /preview 里若填了一个**尚未保存**的新 id，
    本块会如实显示"装不上" —— 那不是渲染失败，那正是真去派发会得到的结果。

    【两条相反失败语义（唯一权威见 assembly 模块 docstring）】
      1. `line_id` 为空 ⇒ 只读默认集（`mode=default-readonly`，**不是降级**）；
      2. 点名了但不存在 / 已停用 / 损坏 ⇒ `LineUnavailable` ⇒ 本块 `available=false`
         并给出原因，**响应其余部分（预览本体 / 详情本体）照常返回**。

    Returns:
        `SubagentAssembly.to_dict()` 的全部字段 + 四个投影字段：
        `available`（装配单是否成立）/ `reason`（仅 available=false）/
        `semantics` + `semantics_note`（人读失败语义）。
        `semantics` 直接读装配单自己的 `mode`，不在本层重判一遍。
    """
    from agent.subagent.assembly import LineUnavailable, resolve_subagent_assembly

    empty: Dict[str, Any] = {
        "line_id": str(line_id or ""),
        "tools": [], "needs_approval": [], "note": "",
        "skills": [], "skills_mode": "", "skills_note": "",
        "prompt_note": "", "prompt_source": "",
    }
    try:
        asm = resolve_subagent_assembly(str(line_id or ""), registry, meta, available)
    except LineUnavailable as e:
        # fail-closed 的错误路径：如实回"该任务会失败"，而不是回一份看起来正常的空装配单
        return {
            **empty, "available": False, "mode": "unavailable",
            "semantics": "named-but-unavailable",
            "semantics_note": SUBAGENT_SEMANTICS["named-but-unavailable"],
            # 安全出口：LineUnavailable.message（C-6：不回 str(exc) 派生串）
            "reason": getattr(e, "message", "") or "主线不可用",
        }
    except Exception as e:  # noqa: BLE001 本块失败不得把预览端点带崩（与片段投影同款）
        logger.warning("[AgentLines] 分身装配单投影降级（预览照常）: %s", e)
        return {
            **empty, "available": False, "mode": "unavailable", "semantics": "degraded",
            "semantics_note": SUBAGENT_SEMANTICS["degraded"],
            "reason": "装配单不可用（已降级：%s）" % type(e).__name__,
        }
    payload: Dict[str, Any] = dict(asm.to_dict())
    payload["available"] = True
    payload["reason"] = ""
    # 语义取自装配单自己的 mode（同一份判定），本层不另立第二套判断
    payload["semantics"] = ("unnamed-default-readonly"
                            if asm.mode == "default-readonly" else "named-resolved")
    payload["semantics_note"] = SUBAGENT_SEMANTICS[payload["semantics"]]
    payload["delegate_grant"] = _delegate_grant(asm, meta)
    return payload


def _delegate_grant(asm: Any, meta: Dict[str, Any]) -> Dict[str, Any]:
    """模板钉线后「分身**实际**能拿到什么」= 装配集 ∩ 只读默认集（A2：只减不增）

    【为什么必须由后端算】这是派发路径唯一实现（subagent/assembly.narrow_tools_for_line）
    的投影；前端自己拿 5 个默认工具名去求交，就是第二份"分身能用什么"的口径。

    【为什么吃已经算好的装配单】传 line_id 会再调一次 resolve_subagent_assembly，
    于是"一个端点调几次唯一入口"从 1 变 2（`test_agent_lines_subagent_face` 的第一条
    断言正是钉这个：端点若自己拼口径、或重复解析，替身的调用记录会变）。装配单里
    的 tools 已经是"装配集 − 硬禁"，与默认集取交即可，语义与 narrow_tools_for_line 一致。
    """
    from agent.tools.subagent_tools import _default_subagent_tools

    from agent.subagent.readonly_policy import filter_allowed_tools
    requested = [t for t in filter_allowed_tools(_default_subagent_tools()) if t in meta]
    allowed = set(getattr(asm, "tools", ()) or ())
    kept = [t for t in requested if t in allowed]
    dropped = [t for t in requested if t not in allowed]
    if not requested:
        note = "本次未申请任何工具（纯推理委派）"
    elif not kept:
        note = ("该线对分身开放的 %d 项与只读默认集 %d 项**零交集** ⇒ 委派没有任何工具可用"
                "（子代理一旦声称调用工具即判越界 E_TOOL_NOT_AUTHORIZED）" % (len(allowed), len(requested)))
    elif dropped:
        note = "保留 %d/%d，被该线挡下 %d 项 %s" % (len(kept), len(requested), len(dropped), dropped)
    else:
        note = "只读默认集 %d 项都在该线开放范围内（无裁剪）" % len(requested)
    return {"requested": list(requested), "tools": kept,
            "dropped": dropped, "note": note,
            "zero": bool(requested) and not kept}


def _num(value: Any, default: float = 0.0) -> float:
    """宽容取数（仅用于生成提示文案，失败即回默认值）"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_notes(raw: Dict[str, Any], profile: LineProfile) -> List[str]:
    """如实说明 `LineProfile.__post_init__` 做了哪些自动规范化

    为什么单独列出来：这两条规范化是**刻意的自洽性保护**（治理平面必须能过
    effect 上限；allow_govern=False 时不留 govern 权重）。用户填完看到结果里
    多了/少了东西，必须能在这里找到原因，而不是怀疑系统有 bug。
    """
    notes: List[str] = []
    raw_effect_allow = [str(e) for e in (raw.get("effect_allow") or [])]
    if bool(raw.get("allow_govern", False)) and "extend" not in raw_effect_allow:
        notes.append(
            "allow_govern=True：已自动把 extend 加入 effect_allow"
            "（否则治理平面会被效果上限过滤成空集，「允许治理」就成了静默失效的开关）")
    raw_weights = raw.get("plane_weights")
    if not bool(raw.get("allow_govern", False)) and isinstance(raw_weights, dict):
        if any(str(k).strip().lower() == "govern" and _num(v) > 0
               for k, v in raw_weights.items()):
            notes.append(
                "allow_govern=False：已丢弃 govern 平面权重"
                "（治理平面 = 审批边界，必须显式开启）")
    return notes


# ════════════════════════════════════════════════════════════
#  路由注册
# ════════════════════════════════════════════════════════════


def register_routes(app: Any, state: Any = None) -> None:  # noqa: ARG001
    """把主线管理路由注册到 Flask app（与既有 `server_routes/*` 同款模式）"""

    # ── 1. 主线列表（含当前激活指针） ──

    @app.route("/api/agent-lines", methods=["GET"])
    @trace_route("AgentLines")
    @log_request(show_response=False)
    def api_agent_lines_list():
        """全部主线档案 + 当前激活的主线（`active: null` = 不装线，全量工具）"""
        try:
            reg = get_line_registry()
            loaded = reg.load_all()
            lines = [loaded[k].to_dict() for k in sorted(loaded)]
            # 损坏的档案如实回报（load_all 只记 warning，不静默吞掉）
            broken = sorted(set(reg.list_ids()) - set(loaded.keys()))
            return jsonify({
                "ok": True,
                "active": reg.get_active(),
                "lines": lines,
                "broken": broken,
                "defaults": DEFAULT_PROFILE,
                "note": "active=null 表示不装线（全量工具）",
            })
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 2. 四平面 / 效果 / 风险 分类法 + 工具目录（供 UI 建选择器） ──

    @app.route("/api/agent-lines/planes", methods=["GET"])
    @trace_route("AgentLines")
    @log_request(show_response=False)
    def api_agent_lines_planes():
        """分类法单一来源 + 全量工具目录 + 未登记（fail-closed）工具清单

        每行工具附带 `callability`：该工具的「可被 LLM 调用」统一标注
        （`llm_callable` / `callable_mode` / `schema_registered` / `host_executor` /
        `permission_level` / `sandbox_allowed` / `reason` / `mark`），口径与
        `data/capability_manifest.json` 同源（见 agent/lines/callability.py）。
        """
        try:
            meta, available, source = _meta_and_available()
            callability = _callability_with_runtime(meta.keys())
            counts: Dict[str, int] = {p: 0 for p in PLANES}
            tools: List[Dict[str, Any]] = []
            for name in sorted(meta.keys()):
                m = meta[name]
                counts[m.plane] = counts.get(m.plane, 0) + 1
                row = m.to_dict()
                row["description"] = m.description[:120]
                row["callability"] = callability.get(name, {})
                # 生效的启停 = UI 开关（tools_config.json）优先，其次 YAML enabled。
                # 停用时徽章必须如实说"不可调用"，否则会出现"状态=停用、徽章=✅"的自相矛盾
                # （能力清单的派生不看 enabled，UI 开关也不在清单里）。
                try:
                    from agent import tools as _T
                    enabled = _T.tool_enabled(name, getattr(m, "enabled", True))
                except Exception:  # noqa: BLE001
                    enabled = getattr(m, "enabled", True)
                row["enabled"] = bool(enabled)
                if not enabled:
                    row["callability"] = {
                        **(row["callability"] or {}),
                        "mark": "❌ 不可调用",
                        "llm_callable": False,
                        "reason": "已停用（enabled: false 或界面开关），模型不可见",
                    }
                tools.append(row)
            # 运行时存在、但没有 plane/effect 声明 ⇒ 装配时 fail-closed 拒绝
            undeclared = sorted(n for n in available if n not in meta)
            marks: Dict[str, int] = {}
            for row in tools:
                mark = str((row["callability"] or {}).get("mark") or "")
                if mark:
                    marks[mark] = marks.get(mark, 0) + 1
            return jsonify({
                "ok": True,
                "planes": [
                    {"key": p, "label": PLANE_LABELS[p], "hint": PLANE_HINTS[p],
                     "count": counts.get(p, 0)}
                    for p in PLANES
                ],
                "plane_counts": counts,
                "effects": [
                    {"key": e, "label": EFFECT_LABELS[e], "rank": i}
                    for i, e in enumerate(EFFECTS)
                ],
                "effect_order": list(EFFECTS),
                "effect_note": "effect 是偏序：read < write < execute < extend"
                               "（档案的 effect_allow 是「上限」，不是「只允许这几项」）",
                "risks": [
                    {"key": r, "label": RISK_LABELS[r], "rank": i}
                    for i, r in enumerate(RISKS)
                ],
                "tools": tools,
                "tool_count": len(tools),
                "tools_without_declaration": undeclared,
                "tool_source": source,
                "callability_marks": marks,
                "callability_note": "✅ 可被模型发起 / ⚠️ 可执行但触发有条件"
                                    "（需人工确认，或由系统·人工触发，如技能）"
                                    " / ❌ 不可达（无执行器·已停用·被策略拒绝）",
                "defaults": DEFAULT_PROFILE,
            })
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 2b. 统一可调用性清单（工具 + 技能同构；派生自权威数据） ──

    @app.route("/api/capability-manifest", methods=["GET"])
    @trace_route("AgentLines")
    @log_request(show_response=False)
    def api_capability_manifest():
        """工具 / 技能的「可被 LLM 调用」统一清单（`data/capability_manifest.json`）

        只读投影：数据由 `scripts/sync_capability_manifest.py` 从
        `data/tool_definitions/*.yaml` + `data/skill_callability.yaml` 等权威数据派生，
        `--check` 守门防止手改。

        另附 `runtime_skills`：**只在运行时**目录/台账里存在的技能标注（每条的
        `scope` 为 `runtime`）。提交产物必须能从干净 checkout 复算，故这类技能不在清单文件里；
        但界面需要给它们标识（否则那几行没有徽章，实测 id=`skill`（易之三义）就是如此），
        于是在请求期就地补算并单独成字段 —— 两类来源靠 `scope` 区分，不混成一份口径。
        """
        try:
            from agent.lines.callability import MANIFEST_PATH, runtime_only_skill_entries
        except Exception as e:  # noqa: BLE001
            return _fail(_safe(e, logger, "callability.mgr"), 500)
        import json
        import os as _os
        if not _os.path.exists(MANIFEST_PATH):
            return _fail("可调用性清单不存在，请运行 scripts/sync_capability_manifest.py", 404)
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            return _fail(_safe(e, logger, "callability.index"), 500)

        runtime_skills: List[Dict[str, Any]] = []
        try:
            existing = {str(e.get("tool_name")) for e in (doc.get("skills") or [])}
            runtime_skills = runtime_only_skill_entries(existing_names=existing)
        except Exception as e:  # noqa: BLE001 运行时补标注失败不得让清单端点挂掉
            logger.warning("[AgentLines] 运行时技能标注补算失败（界面将缺这几行的徽章）: %s", e)

        st = _os.stat(MANIFEST_PATH)
        return jsonify({
            "ok": True,
            "manifest": doc,
            "runtime_skills": runtime_skills,
            "runtime_note": "运行时目录/台账里才有的技能（scope=runtime）：随进程可见性变化，"
                            "不参与清单文件的 CI 守门；界面按同一套判定显示标识",
            "path": _os.path.relpath(MANIFEST_PATH, _os.path.dirname(_os.path.dirname(
                _os.path.dirname(_os.path.abspath(__file__))))).replace("\\", "/"),
            "updated_at": st.st_mtime,
        })

    # ── 3. 单条主线 + 装配预览（"这条线现在会长什么样"） ──

    @app.route("/api/agent-lines/<line_id>", methods=["GET"])
    @trace_route("AgentLines")
    @log_request(show_response=False)
    def api_agent_lines_detail(line_id: str):
        """单条档案 + 现场装配预览（不保存、不改状态）

        【为什么也带 skills / prompt_fragments】本端点已经在回 `preview`（现场装配），
        却独独缺这两项 —— 于是"已保存的线会注入什么"在三个读端点里只有两个能答，
        将来谁用详情页渲染那两块，就会自己再算一遍（本模块 docstring 明令避免的第二份口径）。
        这里复用同一对判定（`resolve_skill_pack` / `_prompt_fragments_payload`），
        与 `/preview`、`/validate` **同源**；纯计算、零副作用、不挂令牌的既有口径不变。

        【为什么还带 subagent_assembly】「主线档案 = 工具/技能/提示词/分身 四面共用」，
        前两面在本端点已有的 `preview` / `skills` 里，第三面在 `prompt_fragments` 里，
        唯独分身面此前**没有任何读端点**（判定只在派发路径内部）—— 于是"这条线派出去的
        分身拿到什么"在 UI 上无从查证。这里复用派发路径的同一个装配单入口
        （`resolve_subagent_assembly`），纯只读投影，不产生第二份口径。
        """
        try:
            reg = get_line_registry()
            profile = reg.load(line_id)
            if profile is None:
                return _fail(f"主线不存在: {line_id}", 404)
            meta, available, source = _meta_and_available()
            return jsonify({
                "ok": True,
                "line": profile.to_dict(),
                "preview": _preview_dict(profile, meta, available),
                "skills": resolve_skill_pack(profile).to_dict(),
                "issues": _issues_of(profile, meta),
                "tool_source": source,
                # 第 4 面（分身面）：与 fan_out 派发路径同一个装配单入口，不是第二份判定
                "subagent_assembly": _subagent_assembly_payload(
                    profile.id, reg, meta, available),
                **_prompt_fragments_payload(profile),
            })
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 4. 装配预览（未保存的档案也能算：改权重即时看效果） ──

    @app.route("/api/agent-lines/preview", methods=["POST"])
    @trace_route("AgentLines")
    @require_token
    @log_request(show_response=False)
    def api_agent_lines_preview():
        """按请求体里的档案跑一次装配（**零副作用**：不落盘、不动激活指针）

        响应除工具段外还带 `skills`：这条线的技能包判定（白名单/不限制 +
        allowed + unknown + 人读原因）。**纯计算、不挂令牌**：与工具预览同级，
        否则"调权重看效果"会退化成 401（口径见模块 docstring）。

        `subagent_assembly`（第 4 面 / 分身面）与详情端点同源同算，且**锚定已保存
        档案**：草案里尚未保存的新 id 会如实显示"装不上"（见该投影函数的 docstring）。
        """
        try:
            body = _json_body()
            profile = LineProfile.from_dict(body)
            meta, available, source = _meta_and_available()
            preview = _preview_dict(profile, meta, available)
            issues = _issues_of(profile, meta)
            return jsonify({
                "ok": True,
                "line_id": profile.id,
                "line": profile.to_dict(),
                "preview": preview,
                "skills": resolve_skill_pack(profile).to_dict(),
                "issues": issues,
                "notes": _normalize_notes(body, profile),
                "tool_source": source,
                "saved": False,
                # 分身面：与详情端点、fan_out 派发路径同一个装配单入口（唯一判定）
                "subagent_assembly": _subagent_assembly_payload(
                    profile.id, get_line_registry(), meta, available),
                # 会注入系统提示词的片段（role=line 的内容与来源），与运行时同源；
                # 前端据此渲染，不再自行判断"会不会注入"
                **_prompt_fragments_payload(profile),
            })
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 5. 新建主线（已存在 ⇒ 409，绝不静默覆盖） ──

    @app.route("/api/agent-lines", methods=["POST"])
    @trace_route("AgentLines")
    @require_token
    @log_request()
    def api_agent_lines_create():
        """新建主线档案（`registry.create`：overwrite=False，冲突即失败）"""
        try:
            body = _json_body()
            line_id = str(body.get("id") or "").strip()
            if not line_id:
                return _fail("缺少主线 id", 400)
            reg = get_line_registry()
            if reg.load(line_id) is not None:
                return _fail(f"主线已存在: {line_id}", 409)
            profile = reg.create(body)
            return jsonify({"ok": True, "line": profile.to_dict(),
                            "created": profile.id})
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 6. 保存 / 覆盖单条主线 ──

    @app.route("/api/agent-lines/<line_id>", methods=["PUT"])
    @trace_route("AgentLines")
    @require_token
    @log_request()
    def api_agent_lines_save(line_id: str):
        """保存主线档案（upsert：路径即身份，body 里的 id 不允许与路径冲突）"""
        try:
            body = _json_body()
            body_id = str(body.get("id") or "").strip()
            if body_id and body_id != line_id:
                return _fail(
                    f"请求体 id（{body_id}）与路径 id（{line_id}）不一致："
                    "改名请用「新建 + 删除」，不做静默改名", 400)
            body["id"] = line_id
            profile = LineProfile.from_dict(body)
            reg = get_line_registry()
            existed = reg.load(line_id) is not None
            reg.save(profile)
            # 【按类装载·审计】"谁装载了哪些类"是**配置变更**事件：在这里留痕，
            # 而不是每次检索留一条（那会把审计链变成噪声源）。默认档（只有 general）不写。
            try:
                from agent.memory.topic_policy import audit_line_declared

                audit_line_declared(profile, line_id=line_id)
            except Exception as exc:  # noqa: BLE001 审计失败不影响保存
                logger.warning("主线 topics 审计写入失败: %s", type(exc).__name__)
            return jsonify({"ok": True, "line": profile.to_dict(),
                            "created": not existed,
                            "note": "已覆盖保存" if existed else "已新建保存"})
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 7. 删除主线（破坏性：必须显式 confirm） ──

    @app.route("/api/agent-lines/<line_id>", methods=["DELETE"])
    @trace_route("AgentLines")
    @require_token
    @log_request()
    def api_agent_lines_delete(line_id: str):
        """删除主线档案；**必须** body 里带 `{"confirm": true}`"""
        try:
            body = _json_body()
            if not body.get("confirm"):
                return _fail(
                    "删除主线需要 confirm=true（破坏性操作，不做静默删除）", 400)
            reg = get_line_registry()
            deleted = reg.delete(line_id, confirm=True)
            if not deleted:
                return _fail(f"主线不存在: {line_id}", 404)
            return jsonify({"ok": True, "deleted": line_id,
                            "active": reg.get_active(),
                            "note": "若删除的是当前激活主线，激活指针已自动清空"})
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 8. 设置当前激活主线（null = 不装线，全量工具） ──

    @app.route("/api/agent-lines/active", methods=["POST"])
    @trace_route("AgentLines")
    @require_token
    @log_request()
    def api_agent_lines_active():
        """设置全局激活主线：`{"line_id": "<id>"}` 或 `{"line_id": null}`"""
        try:
            body = _json_body()
            if "line_id" not in body:
                return _fail("缺少 line_id（传 null 表示不装线、回到全量工具）", 400)
            target = body.get("line_id")
            if target is not None:
                if not isinstance(target, str):
                    return _fail("line_id 必须是字符串或 null", 400)
                target = target.strip() or None
            reg = get_line_registry()
            reg.set_active(target)
            # 【2026-11-15】按主线分窗：切换激活主线后，把"新主线声明的窗口"推给正在跑的编排器
            # （没有这一步的话，面板显示的来源变了、真正组装上下文用的还是旧值 —— 同一个旋钮两套账）。
            # 用户手动设过运行时覆盖时**不推**（人手调的窗口优先，见 apply_window_to）。
            window = None
            try:
                from config import MEMORY_TOKEN_LIMIT_DEFAULT as _default_limit
                from agent.lines.context_window import apply_window_to
                try:
                    from app_server import _Yunshu as _runtime
                except Exception:      # noqa: BLE001 测试/裸跑环境没有主对象
                    _runtime = None
                window = apply_window_to(_runtime, _default_limit)
            except Exception as e:      # noqa: BLE001 窗口同步失败不得让切换失败
                logger.warning("切换主线后同步上下文窗口失败（不影响激活指针）: %s", e)
            return jsonify({
                "ok": True,
                "active": reg.get_active(),
                "context_window": ({"tokens": window[0], "source": window[1]}
                                   if window else None),
                "note": "null = 不装线（全量工具）",
            })
        except Exception as e:  # noqa: BLE001
            return _error_response(e)

    # ── 9. 校验档案（只报问题，不保存） ──

    @app.route("/api/agent-lines/validate", methods=["POST"])
    @trace_route("AgentLines")
    @require_token
    @log_request(show_response=False)
    def api_agent_lines_validate():
        """跑 `LineProfile.validate(known_tools, known_skills)` 并返回问题列表（**不保存**）

        技能段与 `/preview` 同源：`skills` 给出该档案的技能包判定，`issues` 里
        会逐条指出未注册的技能 id（写错 id 不再静默失效）。
        """
        try:
            body = _json_body()
            profile = LineProfile.from_dict(body)
            meta, _available, source = _meta_and_available()
            issues = _issues_of(profile, meta)
            return jsonify({
                "ok": True,
                "valid": not issues,
                "issues": issues,
                "line": profile.to_dict(),
                "skills": resolve_skill_pack(profile).to_dict(),
                "notes": _normalize_notes(body, profile),
                "tool_source": source,
                "saved": False,
                # 与 /preview 同源：两个端点给同一份"片段"判定
                **_prompt_fragments_payload(profile),
            })
        except Exception as e:  # noqa: BLE001
            return _error_response(e)


__all__ = ["register_routes", "PLANE_LABELS", "EFFECT_LABELS", "RISK_LABELS"]
