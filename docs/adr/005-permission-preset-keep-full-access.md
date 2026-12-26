# ADR-005: 权限预设保持 full-access（2026-12-26）

| 项目 | 内容 |
|---|---|
| 状态 | 已接受（Owner 2026-12-26 授权「如果不影响什么又非切不可就切，你决定」） |
| 创建日期 | 2026-12-26 |
| 决策者 | Owner（授权）+ 会话 48 审计 |

## 1. 决策

**不切 `CP_PERMISSION_PRESET`**：保持当前 `full-access`（source=default，风险 B）。本轮 Phase 0 不做权限档切换。

## 2. 为什么不切（逐条判定）

- **会破坏已验收能力**：受限/workspace-write 档下 `terminal` 一律拒绝（`agent/tools/terminal_tools.py` 既有口径），
  而 Owner 于 2026-12-26 14:4x 明确「`CP_TERMINAL_ENABLED` 启用并保持 on」——切换会直接违背当天的 Owner 指令。
- **已知功能损失**：E0-1 记录受限档下 bash 不可用（WSL/MSYS2 结构性限制）、默认 shell 为 cmd；
  生产切档已于 2026-11-28 由 Owner 冻结（见 `data/handoff_next.json` 的 `dsh-parity-e0-1-followups`）。
- **非「非切不可」**：当前已有工具门（`CP_TOOL_GATE_ENABLED=true`）、策略引擎（egress/taint/matcher）、审批与 B/C 级二次认证、
  audit 链（99k 条 / 0 断点）、fs_fence、受限档拒绝 terminal 等补偿控制。

## 3. 本轮已做/已排的补偿控制

- 私有/运行期数据出库 + push protection（ADR-004）；
- 依赖 critical/high 修复（vite/axios/es-toolkit/pypdf，见 Phase 0 基线分诊）；
- 继续：默认最小工具集（子代理 7 工具只读边界，11 停用 5 项等）、审批门、审计链；
- Phase 1 待做：Selenium 浏览器 `--no-sandbox` 改隔离（独立 profile/受限用户/容器）评估。

## 4. 复核触发（任一发生即重评）

- 受限档支持 terminal（或 Owner 接受失去 terminal/bash）；
- 服务对外暴露（非 127.0.0.1）或多用户/SaaS 化；
- 发生与 full-access 相关的事故或红队结论；
- 每季度安全复核。