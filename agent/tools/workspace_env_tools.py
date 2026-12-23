"""E5-2 会话级工作目录与依赖信息工具（只读；2026-12-23 自主决策实现）。

设计稿：docs/plan/2026-12-23-p5-e5-2-工作目录与依赖工具方案.md

【边界】
1. 只读：不改会话工作目录、不创建目录、不安装依赖、不改技能/工具状态。
2. 取不到会话 id 或会话不存在 ⇒ ok=False（fail-closed）；不回落进程 cwd。
3. 工作目录解析复用 SessionManager.get_session_workspace_dir（绑定/项目/默认三级同源），
   不复制第二套优先级逻辑；切目录仍走会话工作区 HTTP/UI。
4. 两个工具 YAML 默认 enabled:false（新能力先停用观察）；运行期由 Owner/操作者开启。
"""
from __future__ import annotations

import logging
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from agent import tools as _tools

logger = logging.getLogger(__name__)

WORKING_DIRECTORY = "working_directory"
DEPENDENCIES = "load_workspace_dependencies"


def _resolve_session() -> str:
    try:
        from agent.context import session_bind
        return str(session_bind.current() or "").strip()
    except Exception:  # noqa: BLE001 绑定层不可用 ⇒ 交给调用方返回 no_session
        return ""


def _manager():
    try:
        from app_server import _session_mgr
        return _session_mgr
    except Exception:  # noqa: BLE001 独立脚本/测试里没有 app_server
        return None


def collect_working_directory(session_id: Optional[str] = None, mgr: Any = None,
                              ) -> Dict[str, Any]:
    """只读收集当前会话工作目录（纯函数，mgr 可注入便于测试）。"""
    sid = str(session_id or "").strip() or _resolve_session()
    if not sid:
        return {"ok": False, "code": "no_session",
                "error": "拿不到当前会话（需要会话上下文）"}
    mgr = mgr if mgr is not None else _manager()
    if mgr is None:
        return {"ok": False, "code": "no_session_manager", "error": "会话管理器不可用"}
    try:
        get_session = getattr(mgr, "get_session", None)
        if callable(get_session):
            try:
                sess = get_session(sid)
            except Exception:  # noqa: BLE001 不存在/读取失败统一按 not_found
                sess = None
            if sess is None:
                return {"ok": False, "code": "not_found", "error": "会话不存在"}
        meta = mgr.get_session_metadata(sid) or {}
        root = Path(str(mgr.get_session_workspace_dir(sid)))
        meta_ws = str(meta.get("workspace_root") or "").strip()
        project_id = str(meta.get("project_id") or "").strip()
        project_root = ""
        resolver = getattr(mgr, "_project_workspace_root", None)
        if project_id and callable(resolver):
            try:
                project_root = str(resolver(project_id) or "").strip()
            except Exception:  # noqa: BLE001 只是来源标注，不阻断读取
                project_root = ""
        source = "bound" if meta_ws else ("project" if project_root else "default")
        exists = bool(root.is_dir())
        writable = bool(exists and os.access(str(root), os.W_OK))
        try:
            workspace_id = str(mgr.workspace_id_for(sid) or "")
        except Exception:  # noqa: BLE001 workspace_id 是附加信息
            workspace_id = ""
        note = "" if exists else "工作目录尚未创建（不会自动创建；可在会话工作区 UI/API 创建或绑定）"
        return {
            "ok": True,
            "session_id": sid,
            "cwd": str(root),
            "source": source,
            "exists": exists,
            "writable": writable,
            "workspace_id": workspace_id,
            "project_id": project_id,
            "note": note,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("[working_directory] 读取失败 sid=%s err=%s", sid, type(exc).__name__)
        return {"ok": False, "code": "workspace_unavailable",
                "error": "读取会话工作目录失败（详见服务日志）"}


def _node_info() -> Dict[str, Any]:
    path = ""
    try:
        from agent.skills_mgmt import node_sandbox
        path = str(node_sandbox._node_exe() or "")
    except Exception:  # noqa: BLE001 没有 Node 不是错误
        path = ""
    if not path:
        try:
            path = str(shutil.which("node") or "")
        except Exception:  # noqa: BLE001
            path = ""
    return {"path": path, "available": bool(path)}


def collect_dependencies(session_id: Optional[str] = None, mgr: Any = None,
                         ) -> Dict[str, Any]:
    """只读报告本会话工作目录 + 本机 Python/Node 运行时路径（不执行、不安装）。"""
    wd = collect_working_directory(session_id, mgr)
    if not wd.get("ok"):
        return {"ok": False, "code": wd.get("code", "no_session"),
                "error": wd.get("error") or "拿不到当前会话"}
    try:
        py_version = platform.python_version()
    except Exception:  # noqa: BLE001
        py_version = ""
    python_info = {
        "path": sys.executable,
        "executable": sys.executable,
        "version": py_version,
        "is_venv": bool(sys.prefix != getattr(sys, "base_prefix", sys.prefix)),
    }
    return {
        "ok": True,
        "session_id": wd.get("session_id", ""),
        "cwd": wd.get("cwd", ""),
        "python": python_info,
        "node": _node_info(),
        "platform": platform.system().lower(),
        "note": "只读：只报告路径/版本，不安装依赖、不写工作目录",
    }


@_tools.register(
    "working_directory",
    "返回当前会话的工作目录（cwd）与来源（会话自绑 workspace_root / 所属项目 / 默认 data/sessions/<id>/workspace），"
    "并给出是否存在、是否可写、workspace_id。只读：不创建目录、不切换工作目录、不改会话状态。"
    "Return the current session's working directory and its source (read-only)",
    schema={"type": "object", "properties": {}},
)
def working_directory(**_: Any) -> Dict[str, Any]:
    return collect_working_directory()


@_tools.register(
    "load_workspace_dependencies",
    "报告当前会话的工作目录，以及本机 Python 解释器与 Node 运行时的路径/可用性（只读；不安装依赖、不执行命令、"
    "不返回环境变量）。用于确认子任务/脚本该用哪个解释器与 Node。"
    "Report the session working directory and local Python/Node runtime paths (read-only)",
    schema={"type": "object", "properties": {}},
)
def load_workspace_dependencies(**_: Any) -> Dict[str, Any]:
    return collect_dependencies()


def register_all(dl: Any = None) -> None:  # noqa: ARG001 与其它工具模块同签名
    for name in (WORKING_DIRECTORY, DEPENDENCIES):
        if name not in _tools._registry:
            logger.error("[workspace_env_tools] 工具 %s 未在注册表（导入期注册失败？）", name)
    logger.info("[workspace_env_tools] 工具 %s / %s 已就绪（默认停用：YAML enabled=false）",
                WORKING_DIRECTORY, DEPENDENCIES)
