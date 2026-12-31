"""git worktree 模型工具（P2 2027-01-01）：`worktree`（action=list/create/commit）。

复用 `agent/git_worktree.py` 已有 API 与两把钥匙：
- `CP_WORKTREE_PANEL_ENABLED`（面板/只读开关，默认关）
- `CP_WORKTREE_WRITE_ENABLED`（写路径：create/commit，默认关）
范围与既有 HTTP 路由一致：只建 worktree（分支 yunshu/<name>）、在该 worktree 本地提交；
**不推送、不改远程、不删 worktree**。YAML 默认 `enabled: false`（操作者显式启用后模型可见）。
"""
from __future__ import annotations

from typing import Any

from agent import tools as _tools


def register_all(dl: Any = None) -> None:  # noqa: ARG001
    @_tools.register(
        "worktree",
        "git worktree 管理：action=list 列出现有 worktree；create 在 .worktrees/<name> 新建分支 yunshu/<name>；commit 在该 worktree 内 git add -A && git commit -m <message>（不推送）。受开关 CP_WORKTREE_PANEL_ENABLED（读）与 CP_WORKTREE_WRITE_ENABLED（写，默认关）控制。Manage git worktrees (list/create/commit)",
        schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "create", "commit"],
                    "description": "list 列出现有 worktree（只读）；create 在 .worktrees/<name> 新建分支 yunshu/<name>；commit 在指定 worktree 本地提交（不推送）",
                },
                "name": {
                    "type": "string",
                    "description": "worktree 名字（1-40 位小写字母/数字/连字符，以字母或数字开头）；create/commit 必填",
                },
                "message": {
                    "type": "string",
                    "description": "commit 提交信息（1-200 字符）；commit 必填",
                },
            },
            "required": ["action"],
        },
    )
    def _worktree(**kwargs):
        action = str(kwargs.get("action") or "list").strip().lower()
        try:
            from agent import git_worktree as wt
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "worktree 模块不可用（详见服务日志）"}
        if not wt.enabled():
            return {"ok": False, "code": "disabled",
                    "error": wt.CODE_MESSAGES.get("disabled", "worktree 面板未启用")}
        if action not in ("list", "create", "commit"):
            return {"ok": False, "code": "bad_action",
                    "error": "action 只能是 list / create / commit"}
        if action in ("create", "commit") and not wt.write_enabled():
            return {"ok": False, "code": "write_disabled",
                    "error": wt.CODE_MESSAGES.get("write_disabled", "worktree 写路径未启用")}
        try:
            if action == "list":
                return wt.collect()
            if action == "create":
                return wt.create(kwargs.get("name"))
            return wt.commit(kwargs.get("name"), kwargs.get("message"))
        except Exception:  # noqa: BLE001 详细异常只进日志，不回显 git 输出
            return {"ok": False, "error": "worktree 操作失败（详见服务日志）"}


__all__ = ["register_all"]
