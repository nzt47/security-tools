# PostToolUse 工具钩子（P2，2027-01-01）

**状态**：已实现，默认关闭。实现：[agent/tool_hooks.py](C:/Users/Administrator/agent/agent/tool_hooks.py) + `agent/tools/__init__.py::call()` 的唯一汇聚点（成功与失败路径都触发）。

## 开启方式

在仓库根 `data/tool_hooks.json`（运行期配置，不入库）写入：

```json
{
  "enabled": true,
  "hooks": [
    {
      "id": "format-after-edit",
      "event": "post_tool_use",
      "tools": ["write_file", "edit"],
      "command": ["python", "scripts/my_hook.py"],
      "timeout_sec": 5,
      "enabled": true
    }
  ]
}
```

- `enabled` 必须严格为 `true`；文件缺失 / JSON 非法 / `enabled` 非 true ⇒ 不执行任何子进程。
- `tools` 支持 fnmatch 通配符（如 `write_*`）；`event` 仅支持 `post_tool_use`。
- `command` 必须是 argv 列表（**绝不 shell=True**）；工具参数/结果不会拼进命令行。
- stdin 收到 JSON：`{event, tool, ok, duration_ms, params, result_preview}`（result_preview ≤ 4000 字符；经 `audit.redact_payload` 脱敏）。环境变量额外带 `CP_TOOL_HOOK_TOOL` / `CP_TOOL_HOOK_ID`。
- 超时 1–30 秒（默认 5）；超时 / 非零退出 / 启动失败只记录结果，不影响工具返回值。
- 每次执行写审计 `tool_hook.post_tool_use`（subject=`tool_hook:<id>`，payload：tool/ok/returncode/timed_out）。
- 安全边界：默认关闭；命令只能由本地管理员写入运行期配置；不改变工具结果与权限；无 shell 展开。

## 测试

`tests/unit/test_tool_hooks.py` 6 passed（默认关闭/缺失不执行、通配匹配与 JSON 载荷、非匹配跳过、超时、非法 command 形态跳过、非零退出与审计）。干净 worktree：`test_tool_hooks + test_tool_governance + test_tool_calling_comprehensive + test_proc_hidden_window` **151 passed**。
