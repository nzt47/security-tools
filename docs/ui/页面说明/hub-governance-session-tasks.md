# 会话任务台账（操作（可改） → 任务台账；会话任务页页头「任务台账」可直达）

## 一句话

把「一次执行实例」的台账摊开：看排队 / 运行 / 已阻塞 / 取消中的任务，点开看失败步骤与事件，并可取消、恢复或人工裁决不确定步骤。

## 设计目的（当初为什么这么设计）

- 原来的痛点：状态不透明、中断后不知道从哪恢复、依赖/子任务失败不传播、历史不可追溯。任务台账把工作台回合、收件箱投递、计划任务投递、委派子任务统一记为任务，状态与步骤落 SQLite，事件溯源可回放。
- 本页是 Phase 3 的**最小任务 UI**：只做排障必需的四件事——列表、详情（含步骤与事件）、取消 / 恢复、对 uncertain 步骤的人工裁决；不做甘特图、批量编排或仪表盘。
- 任务台账开关 `CP_TASK_LEDGER_ENABLED` 默认关：关时后端接口返回 404 disabled，本页只显示一条未启用说明，不报红错，也不产生任务库写入。
- 成功判定不采信模型自报：由步骤 / 子任务的收口聚合计算，有未解除失败时任务至多「部分成功」——详情里的未解除失败与失败步骤就是这条规则的可见面。

## 能做什么（动作 / 入口 / 结果与副作用）

| 动作 / 入口 | 读写的接口 | 结果与副作用 |
|---|---|---|
| 顶部统计卡 | `GET /api/session-tasks/summary` | 各状态计数、未结束数、24h 失败/部分、最老运行时长、心跳超时数（只读）。 |
| 任务列表 + 状态/会话筛选 | `GET /api/session-tasks?status=&session_id=&limit=50` | 最多显示最近 50 条；只读。 |
| 点「详情」 | `GET /api/session-tasks/<task_id>`、`GET /api/session-tasks/<task_id>/events?limit=200` | 展示阻塞原因、等待对象、错误码/消息、最近 50 个步骤（含输入/输出预览、耗时、错误分类）、最近 200 条事件（只读）。 |
| 取消任务 | `POST /api/session-tasks/<task_id>/cancel`（写审计） | 排队中 → 已取消（收件箱里对应待投递条目同步撤下）；运行中 → 取消中并触发中止回调，由执行器或看门狗收敛；已发生副作用不回滚。 |
| 恢复任务 | `POST /api/session-tasks/<task_id>/resume`（写审计） | 仅对「已阻塞」任务出现；后端置回运行中并由后台 runner 从检查点续跑。存在 uncertain 步骤需先人工裁决；连续中断需 `confirm_crash_loop`。 |
| 标记成功 / 标记失败 | `POST /api/session-tasks/<task_id>/steps/<step_id>/reconcile`（写审计） | 仅对状态为 uncertain 且未解除的步骤出现；先弹「人工裁决」确认框，可填备注。标记成功解除该失败；标记失败仍计入未解决失败。 |
| 帮助 | — | 页头「帮助」打开联机帮助弹窗；页脚给出页面说明文档位置。 |

## 操作指南（前置 → 步骤 → 失败怎么看）

1. **前置**：后端 `.env` 设置 `CP_TASK_LEDGER_ENABLED=1` 并重启后端（默认关）。开关关时页面顶部显示「任务台账未启用（CP_TASK_LEDGER_ENABLED=0）」。
2. **看概览**：先看「运行中」「已阻塞」「心跳超时」与阻塞原因分布，判断是否真的有任务卡住。
3. **收窄列表**：状态下拉切换（全部 / 排队中 / 运行中 / 已阻塞 / 取消中 / 已成功 / 部分成功 / 失败 / 已取消）；会话 id 输入框**完整匹配**，回车或点「查询」生效。
4. **看详情**：点某一行「详情」，下方出现「任务详情」卡片：阻塞提示、错误信息、任务字段、步骤表、事件时间线。步骤的入/出预览会截断（后端上限 1000 字/条），只用于定位，不是全文。
5. **取消**：确认不是有用的长任务后点「取消任务」。终态任务该按钮禁用。结果提示会写「已提交取消：<id>（取消中 / 已取消）」。
6. **恢复**：先处理阻塞原因：`needs_reconcile` → 在步骤表把 uncertain 步骤逐条裁决；`process_lost` → 确认进程已不在执行后点「恢复任务」。成功提示「已发起恢复：<id>（后台执行中）」。
7. **人工裁决**：uncertain 步骤行出现「标记成功 / 标记失败」，点击后弹窗确认（可填备注）→「确认裁决」。裁决会写 `step.reconciled` 事件与审计；当前不提供撤销。
8. **失败怎么看**：读页面顶部错误条的后端中文原因（如 `会话任务台账未启用`、`恢复执行器不可用`、`存在 uncertain 步骤，需先 reconcile 后再 resume`、`版本已变化`）；HTTP 非 2xx 由 `hubGet/hubPost` 转成带后端原因的错误。

## 边界与注意（不可撤销 / 会覆盖 / 需重启 / 已知限制）

- **开关默认关**：不设置 `CP_TASK_LEDGER_ENABLED=1` 时 7 个 `/api/session-tasks*` 接口全部 404 `disabled`，本页只显示未启用提示；开启/关闭开关需要重启后端。
- **取消不回滚**：已执行工具产生的副作用不会因取消而撤销；运行中任务先进入「取消中」，由执行器收尾或看门狗按宽限期收敛为已取消。
- **恢复的守卫**：仅 `blocked` 任务可恢复；存在 uncertain 步骤时先 reconcile；连续中断达到崩溃循环阈值时需要确认（页面不自动代替确认）。恢复执行器由后端启动期注入，未注入时接口返回 409 `resume_unavailable`。
- **裁决不可撤销**：标记成功/失败只允许对 `uncertain` 步骤，写审计；会改变后续收口与恢复资格，务必先核对工作区 / 工具结果。
- **展示上限**：列表 limit=50、详情步骤只取最近 50 个（`steps_total` 给出总数）、事件 limit=200；提示词 / 结果只展示截断预览（prompt_preview ≤200 字，step preview ≤1000 字，摘要 ≤500 字），完整正文不落任务库。
- **数据位置**：`data/tasks.db`（SQLite，WAL + synchronous=FULL）；事件溯源唯一事实源，`data/tasks/ckpt/` 为检查点目录（终态删除）。
- **角色边界**：接口需令牌（`require_token`）；本页按登录态令牌调用，不做额外角色区分。

## 相关（接口 / 代码入口 / 帮助组件 / 文档链接 / 联机帮助声明）

- 后端路由：`agent/server_routes/routes_tasks.py`（`/api/session-tasks/summary|列表|详情|events|cancel|resume|steps/<step_id>/reconcile`）。
- 后端服务：`agent/tasks/service.py`、`agent/tasks/hooks.py`、`agent/tasks/recovery.py`、`agent/session_inbox.py`（排队可见化：先 start 后 pop）。
- 前端页面：`yunshu-ui/src/pages/hub/governance/session-tasks.tsx`；导航 key `governance/session-tasks`（操作（可改） → 任务台账）；会话任务页页头「任务台账」按钮直达本页；端点常量在 `yunshu-ui/src/api/endpoints.ts`。
- 联机帮助：`yunshu-ui/src/components/SessionTasksHelp.tsx`（页头「帮助」按钮 → `ModalBase`，底部给出本文档位置）。
- 设计稿：`docs/plan/2027-01-01-会话任务管理重构方案.md`（§2 状态机/收口判定、§4.4 验收、Phase 3）。
- 交接记录：`docs/handoff/口径.md`；操作入口说明见 `docs/ui/封装规范.md`。
- 联机帮助：有，`SessionTasksHelp.tsx`。
