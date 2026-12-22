"""技能 Node 资产试运行工具（assets .mjs/.cjs/.js，2026-12-22 接出）。

与 skill_script_run（scripts/*.py）并列：技能 L3 的 Node 资产走 node_sandbox
（asset 白名单 + Node --permission 权限模型 + 独立临时目录 + 最小 env + 超时/输出上限）。

【边界】
1. 默认停用（YAML enabled: false，按「新增可执行能力先停用观察」口径）。
2. 只认该技能 assets 白名单里的 .mjs/.cjs/.js，且只在技能 enabled 且 status 为
   approved/published 时允许；不注册、不启用、不改技能状态。
3. 只回执行结果（exit/stdout/stderr/耗时），不回异常原文；失败给固定文案。
4. 不自动重试（effect=execute）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from agent import tools as _tools

logger = logging.getLogger(__name__)

TOOL_NAME = "skill_node_run"
_STDOUT_TAIL_CHARS = 4000
_STDERR_TAIL_CHARS = 2000
_EXECUTABLE_STATUSES = ("approved", "published")


def _tail(text: Any, limit: int) -> str:
    s = str(text or "")
    return s[-limit:] if len(s) > limit else s


def _err(message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "error": message}
    out.update(extra)
    return out


def _sandbox_error_text(exc: Exception) -> str:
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


@_tools.register(
    "skill_node_run",
    "在 Node 权限沙箱里试运行某个技能的 assets 脚本（.mjs/.cjs/.js）：只允许该技能 assets 白名单里的"
    "文件，脚本与资产复制到独立临时目录，Node 以 --permission 运行（只读写临时目录；网络/子进程/worker/"
    "原生插件被拒），超时默认 20 秒、上限 60 秒、输出截 64KB；只在技能 enabled 且 approved/published 时"
    "可用，不改技能状态、不注册不启用。Trial-run a skill Node asset script in sandbox",
    schema={
        "type": "object",
        "properties": {
            "skill_id": {
                "type": "string",
                "description": "技能 id（其 assets 里有可试运行的 .mjs/.cjs/.js）",
            },
            "path": {
                "type": "string",
                "description": "assets 下的相对路径（如 scripts/novel-art.mjs）",
            },
            "args": {
                "type": "array",
                "items": {"type": "string"},
                "description": "传给脚本的 argv（字符串列表，最多 32 项、每项 ≤300 字符）",
            },
            "timeout": {
                "type": "integer",
                "description": "超时秒数（默认 20，上限 60）",
            },
        },
        "required": ["skill_id", "path"],
    },
)
def skill_node_run(skill_id: str = "", path: str = "",
                   args: Optional[List[str]] = None,
                   timeout: Optional[int] = None,
                   **_: Any) -> Dict[str, Any]:
    """在 Node 权限沙箱里试运行一个 assets 脚本；见模块文档四条边界。"""
    sid = str(skill_id or "").strip()
    rel = str(path or "").strip()
    if not sid:
        return _err("缺少 skill_id")
    if not rel:
        return _err("缺少 path（assets 下的相对路径，如 scripts/foo.mjs）", skill_id=sid)

    try:
        from agent.state_manager import get_skills_mgmt_service
        svc = get_skills_mgmt_service()
    except Exception as exc:  # noqa: BLE001
        logger.error("[skill_node_run] 服务不可用: %s", type(exc).__name__)
        return _err("技能服务不可用（详见服务日志）")

    try:
        skill = svc.get(sid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[skill_node_run] 取技能失败 skill=%s err=%s", sid, type(exc).__name__)
        return _err("技能不存在或不可读", skill_id=sid)

    if not bool(getattr(skill, "enabled", False)):
        return _err("技能已停用（停用技能不执行脚本）", skill_id=sid)
    status = str(getattr(skill, "status", "") or "")
    if status and status not in _EXECUTABLE_STATUSES:
        return _err("技能状态「%s」不可执行（只允许 approved/published）" % status, skill_id=sid)

    from agent.skills_mgmt import node_sandbox
    try:
        assets = node_sandbox.list_node_assets(sid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[skill_node_run] 列 Node 资产失败 skill=%s err=%s", sid, type(exc).__name__)
        assets = []
    available = [str(a.get("path")) for a in assets if a.get("path")]
    if not available:
        return _err("该技能的 assets 里没有 Node 脚本（.mjs/.cjs/.js）：Node 试运行不适用，不是执行失败",
                    skill_id=sid, applicable=False)
    if rel not in available:
        return _err("脚本不在该技能 assets 白名单里", skill_id=sid, path=rel,
                    available_assets=available)

    use_timeout = timeout
    if use_timeout is None:
        use_timeout = node_sandbox.NODE_DEFAULT_TIMEOUT
    try:
        use_timeout = int(use_timeout)
    except (TypeError, ValueError):
        use_timeout = node_sandbox.NODE_DEFAULT_TIMEOUT

    try:
        out = node_sandbox.run_node_asset(sid, rel, args=args, timeout_sec=use_timeout)
    except node_sandbox.NodeSandboxError as exc:
        logger.warning("[skill_node_run] 拒绝 skill=%s path=%s: %s", sid, rel, type(exc).__name__)
        return _err(_sandbox_error_text(exc), skill_id=sid, path=rel)
    except Exception as exc:  # noqa: BLE001
        logger.error("[skill_node_run] 执行异常 skill=%s path=%s err=%s", sid, rel, type(exc).__name__)
        return _err("试运行失败（详见服务日志）", skill_id=sid, path=rel)

    result: Dict[str, Any] = {
        "ok": bool(out.get("ok")),
        "skill_id": sid,
        "path": rel,
        "exit_code": out.get("exit_code"),
        "timed_out": bool(out.get("timed_out")),
        "duration_ms": round(float(out.get("duration_ms") or 0), 1),
        "sandbox": str(out.get("sandbox") or ""),
    }
    stdout = _tail(out.get("stdout"), _STDOUT_TAIL_CHARS)
    stderr = _tail(out.get("stderr"), _STDERR_TAIL_CHARS)
    if stdout:
        result["stdout_tail"] = stdout
    if stderr:
        result["stderr_tail"] = stderr
    return result


def register_all(dl: Any = None) -> None:
    """导入期已注册（description/schema 必须是静态字面量），这里只做可见性检查。"""
    if TOOL_NAME not in _tools._registry:
        logger.error("[skill_node_tools] 工具 %s 未在注册表（导入期注册失败？）", TOOL_NAME)
        return
    logger.info("[skill_node_tools] 工具 %s 已就绪（默认停用：YAML enabled=false）", TOOL_NAME)
