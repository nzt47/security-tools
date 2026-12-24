# 引擎（工作台 · 系统管理 → 引擎）

## 一句话
一页看系统「在跑什么、什么时候跑、跑得怎么样」：心跳监测 / 定时任务 / 执行历史 / 任务队列 / 语义与规划 / 开关中心六个页签。

## 设计目的（当初为什么这么设计）
- 心跳是「观测产出」、定时任务是「调度配置」、执行历史是两者的交集，同属引擎域；合成一页并默认落在只读的心跳，写操作收在「定时任务」Tab。
- 定时任务 Tab 同时面对两套调度器：`/api/schedules`（agent.scheduling，占位/历史）与 `/api/scheduler/*`（agent.task_scheduler，真实执行）。两块数据分开显示，不合成一张表，避免分不清记录是哪一族跑出来的。
- 计划任务「指令投递」（agent_prompt）到点会新建一个工作台会话并执行提示词：写操作必须能在这里看见、新建、编辑、暂停、删除，而不是只靠 API 或模型工具。
- 列表（`/api/scheduler/overview`）只给提示词摘要；完整提示词只在编辑弹窗按 id 取，减少总览载荷与无意暴露。

## 能做什么
| 动作 | 入口 | 结果 / 副作用 |
|---|---|---|
| 新建计划任务 | 「调度器任务（真实执行）」卡片右上角「新建计划任务」 | 弹窗填写任务名、提示词、**投递目标**（`new_session`=每次新建会话 / `this_session`=投进指定会话收件箱，需填目标会话 ID；模型 `schedule_create` 用 this_session 时自动取当前会话）、排程（按间隔秒 / 每天定时 / 每周定时 / 自定义 RRULE + 可选 IANA 时区）、执行模式、权限档、单次超时、分身/主线、是否启用；创建后写入 `data/agent_prompt_tasks.json` 并注册进运行中的调度器；记「含 LLM」 |
| 编辑计划任务 | 计划任务行「编辑」 | 先按 id 取完整配置预填（含完整提示词与投递目标/目标会话 ID），保存走 `/api/scheduler/update`；排程可在间隔 ↔ 每天 ↔ 每周 ↔ RRULE 之间互切；排程改变会重置 last_run；切 this_session 需目标会话 ID、切回 new_session 会清空它 |
| 暂停 / 恢复 | 计划任务行「暂停/恢复」（或在下方按名「保存时刻」区域改启停） | 同时写回 `data/agent_prompt_tasks.json` 与 `data/scheduler_overrides.json`，重启后保持；暂停的任务仍留在调度器列表里便于恢复 |
| 立即执行 | 计划任务行「立即执行」 | 只触发一次、不改调度计划；计划任务会异步新建会话并跑一轮（初始回执 status=running，完成记录稍后追加到 task_history）；`this_session` 任务则投进目标会话收件箱，等该会话空闲后由 drainer 跑一轮，完成记录同样追加 |
| 删除计划任务 | 计划任务行「删除」（二次确认） | 调 `/api/scheduler/delete`，从持久化文件与运行中的调度器一并移除，不可恢复 |
| 查看投递记录 | 计划任务行「记录」 | 按任务 id 拉最近 20 条执行记录（先 running 回执、完成后追加 success / failed），显示时间、状态、耗时、会话与输出/错误摘要；只读 |
| 调度器任务表 | 「调度器任务（真实执行）」 | 展示类型（每日/间隔/命令）、排程、说明、零 token 三态（零 token / 零 token（条件）/ 含 LLM / 未声明）、状态；计划任务另带 prompt 摘要说明 |
| 改每日时刻 | 卡片下方按名选择 cron 任务 → 填时/分 →「保存时刻」 | 对 cron 型计划任务同样写回持久化配置与覆盖表；改时刻会清 last_run（当日可再跑） |
| 其余页签 | 心跳监测 / 执行历史 / 任务队列 / 语义与规划 / 开关中心 | 只读观测或运行期配置开关（见各自页签就地说明） |

## 操作指南
1. 进入 系统管理 → 引擎 → 「定时任务」Tab。
2. 新建：点「新建计划任务」→ 填任务名称与提示词 → 选调度方式：
   - **按间隔**：填秒数（1..2592000；86400 = 每天一次）。注册后先等一个间隔再首跑，避免重启即烧一轮 LLM。
   - **每天定时 / 每周定时**：填时（0-23）与分（0-59）；每周再选星期。
   - **自定义 RRULE（高级）**：填 RFC5545 RRULE 子集（如 `FREQ=DAILY;BYHOUR=9;BYMINUTE=30`、`FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=0`），可选 IANA 时区（如 `Asia/Shanghai`，留空=本机时区）；仅支持 FREQ=DAILY/WEEKLY/MONTHLY/YEARLY，不支持 HOURLY/MINUTELY/SECONDLY 与 BYSECOND；与间隔/每天/每周互斥。
   → 可选执行模式、权限档、单次超时（30..7200 秒，默认 900）、分身/主线（留空 = 母体 / 全局主线）→ 决定是否启用 → 「创建」。
3. 编辑：在「调度器任务（真实执行）」表找到 `type=agent_prompt` 的任务，点「编辑」→ 弹窗预填完整提示词 → 修改 → 「保存」。
4. 暂停/恢复：在任务行点「暂停」或「恢复」；需要立即验证一次用「立即执行」（不改调度计划）。
5. 删除：点「删除」并在确认框确认；不可恢复。
6. 失败怎么看：创建/保存校验失败会在弹窗内红框给出原因（名称重复、缺提示词、排程非法、周几越界等）；运行失败留在 `data/task_history.jsonl`（如 `agent_prompt_runner_not_wired`、LLM 失败）和会话消息里。点任务行「记录」可按任务看最近投递记录。

## 边界与注意
- 计划任务到点会真实调用模型（「含 LLM」），不是零 token 任务；间隔型首跑等一个间隔，cron 型等下一次时刻。
- **重启补最近一次**：服务重启时，若某条启用的计划任务此前有投递记录、且停机期间错过了最近一次排程，会立即补投一次（多个错过也只补一次；同一次排程中途崩溃的最后一条 running 记录不会让同一次重跑）。从未投递过的新任务不会因启动立刻触发。
- 计划任务默认在后台新建会话；投递回合期间全局 current 会话临时指向投递会话、结束后恢复。既有「首条消息自动命名」逻辑可能把准备时的「计划任务·<name>」标题改成提示词前 28 字。
- **this_session 收件箱**（2026-12-25）：目标会话固定在创建/编辑时（模型工具自动取当前会话）；投递落 `data/session_inbox/<session_id>.json`（最多 100 条），会话有进行中回合时等待，空闲后由 drainer 用工作台回合入口执行；目标会话被删除时任务失败（`session_prepare_failed`）；等待超过任务 `timeout_sec`+30s 记 `inbox_timeout` 并撤下未开始的条目。与已开始的手工回合**不抢锁**（云枢没有中途 steer），极端下仍会像两个并发请求一样并行。
- 若调度器未注入执行器（如单测/脚本直连），到点会记 `agent_prompt_runner_not_wired` 失败，不会静默成功。
- 删除计划任务不可恢复；暂停（enabled=false）可以随时恢复。排程改动会重置 last_run，可能让当日已跑过的 cron 任务再跑一次。
- 编辑带乐观锁版本号：若编辑期间任务被其他入口（模型工具 / API）改过，保存会报「任务已被其他操作修改（当前版本 N），请刷新后重试」，不会覆盖别人的修改；关闭弹窗重新打开即可刷新到最新配置再保存。
- RRULE 任务按任务时区判定「当前分钟是否排程时刻」（分钟级、同一分钟只触发一次；last_run 去重）；时区只随 RRULE 使用，间隔/每天/每周不接受时区；`schedule_text` 显示 `RRULE <rule>（时区）`，类型列显示 `RRULE`。重启补最近一次同样按 RRULE 最近一个排程时刻与最后投递记录比较。
- 模型侧 `schedule_create / schedule_list / schedule_view / schedule_edit` 是同一份底层配置的另一入口（默认停用，需在工具集启用）；模型只能暂停不能删除，删除只留界面/API。
- 投递记录弹窗读 `GET /api/scheduler/history?type=agent_prompt&task_id=<id>&limit=20`（JSONL 中按任务 id 过滤）；一次投递会出现两条记录（running 初始回执 + 最终 success/failed），不是重复执行。
- 「/api/schedules」那一族的 `action` 分支尚未实现：在旧「新建任务」表单里填 action 会被后端 400 NOT_IMPLEMENTED 拒绝，请留空或用计划任务。
- `data/agent_prompt_tasks.json`、`data/scheduler_overrides.json`、`data/task_history.jsonl` 都是运行期数据，不入库。
- 列表总览只给 prompt 摘要；完整 prompt 需点「编辑」按 id 取（GET `/api/scheduler/agent-prompt/<id>`，带令牌）。

## 相关
- 前端：`yunshu-ui/src/pages/hub/engine/hub.tsx`、`scheduler.tsx`、`scheduler.test.tsx`；接口常量 `yunshu-ui/src/api/endpoints.ts`
- 后端接口：`plugins/mcp_scheduler.py`（`/api/scheduler/overview`、`/configure`、`/create`、`/update`、`/agent-prompt/<id>`、`/history`、`/delete`、`/toggle`、`/execute-now`）
- 调度与持久化：`agent/agent_prompt_tasks.py`、`agent/task_scheduler.py`、`plugins/chat.py`（`prepare_agent_prompt_session` / `run_agent_prompt_task`）
- 模型工具：`agent/tools/schedule_tools.py`
- 方案与验收记录：`docs/plan/2026-12-23-P1-组织调度补齐方案.md`（B0/B1/B2/B3）
- 联机帮助：无（该页为低频运维配置页；每个动作就地有说明，表单字段有占位与取值范围）
