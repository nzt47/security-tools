# ADR-006: Phase 0 度量口径（自动化代理指标）与单一事实源（2026-12-26）

| 项目 | 内容 |
|---|---|
| 状态 | 已接受（Owner 2026-12-26：「换你的建议改为自动化代理指标」） |
| 创建日期 | 2026-12-26 |
| 基线脚本 | `scripts/audit/phase0_baseline.py`（只读；`--api` 可选） |

## 1. 代理指标（替代「维护工时占比 / 人工 Owner 统计」）

| 指标 | 定义（可自动算） | 当前基线（2026-12-26） |
|---|---|---|
| 零 token 覆盖率 | 定时任务中 `zero_token=true` 的占比 | **32/32 = 100%**（全部 python_func） |
| 模板活跃率 | `status=active` 工作流 ÷ 工作流总数 | **4/18 = 22.2%**（11 draft / 3 archived） |
| 模板使用率 | 近 30 天有运行（success+failure>0）的 active 模板 ÷ active 模板 | **0/4**（active 之外累计成功 21 / 失败 1；需补运行台账） |
| 重复型请求基线（上限） | 用户消息完全重复（去空白/小写）发生率；按会话命名分组 | 合并 **577/327 = 0.4333**；`sess_*` 命名组 **318/245 = 0.2296**；非 `sess_*` 探针组 **259/84 = 0.6757** |
| 交叉会话重复率 | 同文本在 ≥2 个会话出现的重复占比 | 合并 0.3154；`sess_*` 组 0.0849；探针组 0.5907 |
| 手动干预代理 | 每周对 workflow/模板/调度的手工修改次数 + 失败恢复次数（从审计/提交统计，Phase 1 埋点） | 待埋点（Phase 1） |
| 漂移修复时长 | 某模板失败 → 下次成功的时间（Phase 4 自愈后） | 暂无（无自愈） |
| 编译一次通过率 | 首次编译通过 validator+dry-run ÷ 编译次数（Phase 2） | 无编译器，待 Phase 2 |
| 每流程月 LLM 成本 | 编译/重编译/重规划 token × 路由实际单价 ÷ 运行次数（Phase 2/3） | 无；保留 Z=1514.3 tok/完成会话 对照 |
| 采纳率 | active 模板数 / 月新增；使用次数 / 月 | 4 active；待埋点 |

**口径说明（重复请求）**：`sess_YYYYMMDD_HHMMSS_*` 组里仍含验证探针（如 ui_guard_fix / s40ok 类会话），
故 0.2296 是**上限**；探针组（51 会话）主要是 ping（98 次）、只回复类测试。**不得**把合并 0.4333 当作「可编译需求占比」——
该数字高估。Phase 1 起人工/规则标注候选流程，再定 L0/L1 目标。

**现有指标保留不变**：反馈 144（全部 resolved；134 suggestion / 9 like / 1 dislike）、上下文 Y/Y'/Z（01-02 复核）、审计链、P5 窗口等。

## 2. 单一事实源（收敛，不新建平行系统）

| 职责 | 归属（Phase 1 起） | 说明 |
|---|---|---|
| 能力契约 | `agent/lines/models.py::ToolMeta` + `data/tool_definitions/*.yaml` + `agent/capregistry`（只读视图） | 只加法字段；`capregistry` 不写；守卫不动 |
| IR / 执行 / 治理 | `agent/workflow_learning`（原有 18 条、admission/retirement/skill_converter） | Phase 1 以它演化补 expect/checkpoint/step log；**不另建 IR 系统** |
| 脚本/编排运行时 | `agent/orchestration`（`run_orchestration_script`，JS 沙箱 + 五道上限） | 作为执行器/沙箱复用；与 workflow 执行器边界在 Phase 1 明确 |
| 编译期（Phase 2） | workflow_learning 上游的 compiler + validator | 产出同一 `WorkflowStep` 模型；独立任务、仅此处持 key；不绕审批 |
| 草稿/转化入口 | `ingestion` / `process_distill` → workflow 草稿 | 已是 LLM 侧入口，作为 compiler 的候选来源 |
| 调度 | `agent/task_scheduler.py`（python_func zero_token） | 32 个种子/基线；不新增第二套 scheduling |
| 权限/审批/审计 | `agent/policy` + tool_gate + 审计链 + B/C 开关 | 新能力只接入，不复制 |

## 3. 验收

- `python scripts/audit/phase0_baseline.py --api` 可复跑（零人工填报）；
- 新指标若要上板，必须先有脚本、口径与基线，再谈目标；
- Phase 1 起新增「手动干预/使用次数」埋点，Phase 3 上板。