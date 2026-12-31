"""PostToolUse 工具钩子（P2 2027-01-01，默认关闭）。

设计：管理员在工作区 `data/tool_hooks.json` 显式写入 `{"enabled": true, "hooks": [...]}`
后，每次工具调用结束（成功或失败）经 `agent.tools.call()` 的唯一汇聚点触发匹配的本地命令。

- 只支持 `event="post_tool_use"`；`tools` 为工具名/通配符（fnmatch）列表；`command` 必须是
  argv 列表（**绝不 shell=True**）——不会把工具参数拼进命令行；参数/结果经审计脱敏后从 stdin
  以 JSON 传入（结果预览截 4000 字符）。
- 默认关闭：配置文件缺失 / `enabled` 非 true ⇒ 不执行任何子进程。
- 每个钩子有超时（1–30s，默认 5s）；超时/异常只记录结果，不影响工具本身的返回值。
- 每次执行结果写一条审计（`tool_hook.post_tool_use`，subject=钩子 id），含 tool/rc/timed_out。
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from agent.utils import proc as _proc

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 5.0
_MIN_TIMEOUT, _MAX_TIMEOUT = 1.0, 30.0
_PREVIEW_CHARS = 4000
_OUTPUT_CHARS = 1000


def hooks_config_path() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "tool_hooks.json"


def _load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    p = Path(path) if path is not None else hooks_config_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _normalize_hooks(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        hid = str(item.get("id") or "").strip()
        if not hid:
            continue
        if item.get("event") != "post_tool_use" or item.get("enabled") is False:
            continue
        tools = item.get("tools")
        command = item.get("command")
        if not isinstance(tools, list) or not tools:
            continue
        if not all(isinstance(t, str) and t.strip() for t in tools):
            continue
        if not isinstance(command, list) or not command or not all(
                isinstance(c, str) and c for c in command):
            continue
        try:
            timeout = float(item.get("timeout_sec") or _DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            timeout = _DEFAULT_TIMEOUT
        timeout = max(_MIN_TIMEOUT, min(_MAX_TIMEOUT, timeout))
        out.append({"id": hid, "tools": list(tools), "command": list(command),
                    "timeout": timeout})
    return out


def _match_tool(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, str(p)) for p in patterns)


def _payload(tool: str, params: Any, result: Any, ok: bool, duration_ms: float) -> str:
    body: Dict[str, Any] = {
        "event": "post_tool_use",
        "tool": tool,
        "ok": bool(ok),
        "duration_ms": round(float(duration_ms), 1),
        "params": params if isinstance(params, dict) else {},
        "result_preview": str(result)[:_PREVIEW_CHARS],
    }
    try:
        from agent.audit.facade import redact_payload as _redact
        body = _redact(body)
    except Exception:  # noqa: BLE001 脱敏不可用 ⇒ 只传最小字段，绝不回退明文
        body = {"event": "post_tool_use", "tool": tool, "ok": bool(ok),
                "duration_ms": round(float(duration_ms), 1)}
    try:
        return json.dumps(body, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return json.dumps({"event": "post_tool_use", "tool": tool, "ok": bool(ok)})


def _audit(tool: str, hook_id: str, outcome: Dict[str, Any]) -> None:
    try:
        from agent.audit.facade import audit as _audit_facade
        _audit_facade.record(
            "tool_hook.post_tool_use", actor="system", subject="tool_hook:" + hook_id,
            payload={"tool": tool, "ok": outcome.get("ok"),
                     "returncode": outcome.get("returncode"),
                     "timed_out": outcome.get("timed_out")},
            source="system",
        )
    except Exception as e:  # noqa: BLE001 审计故障不影响工具返回
        logger.debug("[tool_hooks] 审计写入失败: %s", e)


def run_post_tool_use(tool: str, params: Any, result: Any, *, ok: bool,
                      duration_ms: float = 0.0,
                      config_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """执行匹配的 PostToolUse 钩子；返回每个钩子的结果（永不抛异常）。"""
    try:
        cfg = _load_config(config_path)
        if cfg.get("enabled") is not True:
            return []
        hooks = [h for h in _normalize_hooks(cfg.get("hooks")) if _match_tool(tool, h["tools"])]
        if not hooks:
            return []
    except Exception as e:  # noqa: BLE001
        logger.debug("[tool_hooks] 配置解析失败: %s", e)
        return []
    payload = _payload(tool, params, result, ok, duration_ms)
    outcomes: List[Dict[str, Any]] = []
    for hook in hooks:
        env = dict(os.environ)
        env["CP_TOOL_HOOK_TOOL"] = tool
        env["CP_TOOL_HOOK_ID"] = hook["id"]
        started = time.time()
        try:
            proc = subprocess.run(
                hook["command"], input=payload, capture_output=True, text=True,
                timeout=hook["timeout"], env=env, **_proc.hidden_kwargs(),
            )
            rc = int(proc.returncode)
            out = {"id": hook["id"], "ok": rc == 0, "returncode": rc,
                   "timed_out": False,
                   "stdout": (proc.stdout or "")[:_OUTPUT_CHARS],
                   "stderr": (proc.stderr or "")[:_OUTPUT_CHARS]}
        except subprocess.TimeoutExpired:
            out = {"id": hook["id"], "ok": False, "returncode": None,
                   "timed_out": True, "stdout": "", "stderr": ""}
        except Exception as e:  # noqa: BLE001 命令不存在/无法启动等
            out = {"id": hook["id"], "ok": False, "returncode": None,
                   "timed_out": False, "stdout": "",
                   "stderr": (str(e)[:_OUTPUT_CHARS])}
        out["duration_ms"] = round((time.time() - started) * 1000.0, 1)
        outcomes.append(out)
        _audit(tool, hook["id"], out)
    return outcomes


__all__ = ["hooks_config_path", "run_post_tool_use"]
