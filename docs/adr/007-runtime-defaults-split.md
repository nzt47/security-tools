# ADR-007 运行时默认文件拆分：代码内置默认 + 运行时覆盖

- 日期：2026-12-27
- 状态：已采纳

## 背景
`data/system_prompt.txt`、`data/system_prompt_config.json`、`data/tools_config.json`、`data/handoff_state.json` 是运行期可变状态，但历史上被 Git 跟踪；各环境（本机/CI/干净检出）会互相污染，也与 Phase 0「私有/运行期数据出库」原则冲突。计划要求单独立项拆分。

## 决策
上述 4 个文件不再入库（`git rm --cached` + `.gitignore` 固定），本地运行期文件优先；文件缺失时使用代码内置默认/自动生成：
- `data/system_prompt.txt`：`agent.system_prompt_manager.get_template()` 缺失回落 `DEFAULT_TEMPLATE`；
- `data/system_prompt_config.json`：`agent.system_prompt_config` 缺失时写入并返回默认配置；
- `data/tools_config.json`：缺失时 `runtime_tool_states()` 返回空（等价 YAML 声明默认）；
- `data/handoff_state.json`：`scripts/handoff_snapshot.py` 运行时生成；缺失时只读方（`handoff_export` 等）已安全降级。

## 验证
干净 worktree（删除 4 个文件）运行提示词/工具/能力/交接相关单测：**394 passed, 6 skipped**（skip 为需 `--runslow` 的慢测）。本地运行时文件保留，线上行为不变。

## 影响与回滚
新检出首次启动会按代码默认生成/回落；UI 保存后写回本地运行期文件，不入库。回滚：恢复对应文件跟踪并在 `.gitignore` 移除条目。