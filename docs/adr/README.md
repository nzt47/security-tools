# 云枢 ADR 目录

本目录记录云枢系统的重要架构决策。

---

## 决策索引

| 编号 | 标题 | 状态 | 创建日期 |
|------|------|------|----------|
| ~~001~~ ⚠ (待确认) | 采用感知-认知-记忆-行动四层架构 | ✅ Accepted | 2026-05-31 |
| ~~002~~ ⚠ (待确认) | V2模块采用可插拔开关设计 | ✅ Accepted | 2026-05-31 |
| [003](003-error-handling-retry.md) | 统一错误处理与自动重试机制 | ✅ Accepted | 2026-05-31 |
| ~~004~~ ⚠ (待确认) | Prometheus监控体系 | ✅ Accepted | 2026-05-31 |
| [004](004-public-repo-and-data-cleanup.md) | 公开仓库保留与运行期/私有数据清理 | ✅ Accepted | 2026-12-26 |
| [005](005-permission-preset-keep-full-access.md) | 权限预设保持 full-access | ✅ Accepted | 2026-12-26 |
| [006](006-phase0-metrics-and-single-source.md) | Phase 0 度量口径与单一事实来源 | ✅ Accepted | 2026-12-26 |
| [007](007-runtime-defaults-split.md) | 运行时默认文件拆分：代码内置默认 + 运行时覆盖 | ✅ Accepted | 2026-12-27 |

---

## ADR 管理规范

### 新增 ADR 流程
1. 复制 `adr-template.md` 创建新文档
2. 文件命名规则: `NNN-{descriptive-title}.md`
3. 填写所有必填字段
4. 更新本目录索引
5. 提交评审

### 状态定义
- **待评审** - 已提交，等待评审
- **已接受** - 已采纳并将实施
- **已拒绝** - 已被拒绝，不再考虑
- **已废弃** - 已废弃的决策
- **已替代** - 被新的ADR替代

### 编号规则
- 3位数字，从001开始递增
- 编号永不复用
