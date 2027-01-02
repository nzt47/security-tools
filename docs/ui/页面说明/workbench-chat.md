# 会话任务页 · 上次中断的会话（待决定）

## 一句话

工作台「会话任务」页在页头与对话区之间显示上次进程中断遗留的会话回合，由用户决定「恢复」还是「丢弃」；不自动续跑。

## 设计目的

对齐 DSH 的会话重启恢复（DSH parity P3）。进程重启后，上次已开始但没有结束的工作台回合会落在 `data/session_turns.jsonl`；直接丢弃会让人白等，自动续跑又可能重复副作用。卡片只把候选摆在明面上，恢复动作按当前权限/主线/工具集重算，不继承旧授权/审批/凭据。功能默认关闭（`CP_SESSION_TURNS_ENABLED=1` 才出现）。

## 能做什么

- 列出中断候选：会话标题、开始时间、用户提问预览（最近一轮），并标出「当前会话」「连续中断 N 次」「会话已删除」。
- 「恢复」：调用 `POST /api/sessions/<id>/resume`，后台按当前会话的权限/主线/模型重跑最近一条用户提问；旧中断回合记为 `resumed`，新回合有独立 turn_id；不重复追加/落盘用户消息。
- 「丢弃」：调用 `POST /api/sessions/<id>/dismiss`，把该中断回合记为 `dismissed`，之后不再提示（幂等）。
- 连续中断保护：同一会话最近两轮连续中断时，恢复按钮先展开就地确认，确认后才带 `confirm_crash_loop=true` 发送。
- 恢复发起后卡片显示「正在恢复」，轮询会话消息；发现新的 assistant 回复后自动刷新当前会话历史（约 4 分钟未见到新回复则提示稍后手动刷新）。
- 特性关闭（后端 404 `disabled`）或没有候选时整块静默隐藏，不打扰正常对话。

## 操作指南

1. 前置：`.env` / 环境变量设 `CP_SESSION_TURNS_ENABLED=1` 并重启后端（默认关）。
2. 打开工作台「会话任务」页；若上次有中断回合，页头下方出现本卡片。
3. 通常直接点「恢复」：页面切到该会话，后台开始跑最近一条用户提问；回复出现在会话时自动刷新。
4. 若显示「连续中断 N 次」：先点「恢复」，在展开的确认行再点「确认恢复」；不想继续就点「取消」。
5. 不想恢复：点「丢弃」→ 确认行点「确认丢弃」；会话已删除的候选只能丢弃。
6. 失败时卡片内显示后端错误（如会话已删除、找不到用户提问、执行器不可用）；候选保留，可重试。

## 边界与注意

- 默认关闭：关闭时后端不写台账、候选端点/恢复/丢弃均 404，页面不显示卡片。
- 不自动续跑：重启只列出候选；恢复是显式写动作（`require_token`）。
- 不继承旧授权/凭据/审批；权限档位不接受前端传入，按当前环境默认重算。
- 旧会话已删除/找不到最近用户提问时拒绝恢复（候选保留，可丢弃）。
- 只重做最近一条用户提问；历史消息照常作为上下文。
- 台账 `data/session_turns.jsonl` 是运行期留痕（已 gitignore，不提交）；每会话只保留最近 8 轮用于展示/崩溃循环判定。
- 无候选时不渲染；卡片只显示前 3 条，其余以数量提示。
- **语音输入（STT）需要外接识别服务**：聊天输入区麦克风录音结束后会 `POST /api/voice/transcribe`；后端默认关，且只有 `CP_STT_ENABLED=1` + `CP_STT_BASE_URL`（OpenAI 兼容 `/audio/transcriptions` 端点）+ `CP_STT_API_KEY` 都配置才可用。未配置时会提示「语音识别未配置（需要 CP_STT_BASE_URL 与 CP_STT_API_KEY）」；处理：在 `.env` 配好 `CP_STT_BASE_URL` 与 `CP_STT_API_KEY`（可选 `CP_STT_MODEL`，缺省 `whisper-1`；`CP_STT_LANGUAGE`，缺省 `zh`）后重启服务；其中 `CP_STT_API_KEY` 是设置中心只读的密钥（只能写 `.env`/环境变量）。不用语音可在设置中心关闭 `CP_STT_ENABLED`。音频只在内存中转发到配置的上游，不落盘、不进日志。

## 工作模式：自动（2026-12-27 Owner #149）

### 一句话

会话页输入区工具条里与「计划」并列的「⚡ 自动」开关：默认关；开启后助手自动梳理待办与计划、每轮自动续跑、自主决策并同步告知，运行中由上下文策略自动判断压缩还是换会话。

### 设计目的

让长任务（多步待办 / 全部规划内任务）在一次开启后连续推进，不必每轮手动发「继续」；同时对失控烧 token、跳过人工审批、与计划模式安全边界冲突保持默认关与 fail-closed。

### 能做什么

- 开关状态：`GET /api/work-mode/state?session_id=` 回填；`POST /api/work-mode/mode {session_id, mode: manual|auto}` 切换（需令牌）。按会话存储（`data/logs/work_mode/<sha256(session)[:32]>.json`，运行期不提交），默认 `manual`。
- 自动推进：开启后系统提示注入「[工作模式：自动]」指令：用 `todo_write` 维护待办清单（按会话隔离）、无需等待确认逐项推进、遇决策点自主判断并说明理由、新任务入清单、全部完成后标 completed 并说明「自动模式任务全部完成」。
- 自动续跑：每轮收尾后端 driver 判断（先于 `done` 发 `work_mode` SSE 事件）：todo 清单有未完成项 ⇒ `auto_continue` + `next_prompt`，前端用同一条 `sendMessage` 续跑；全部完成 ⇒ `tasks_completed` 停止；没有待办清单 ⇒ `no_plan` 停止（fail-closed）；单次开启最多 32 轮（`max_rounds`）。
- 目标优先：若会话同时有 active 目标，由既有目标 driver 接管续跑，自动模式不重复续跑。
- 压缩/换会话：运行期窗口策略自动判断压缩（L1/L2）或换会话（L3）；L3 换会话时自动模式与 todo 清单继承到新会话，页面切到新会话后自动发一条续跑提示保持连续。
- 互斥：计划模式开启时「自动」按钮禁用（后端 409 `plan_mode_active`）；进入计划模式会关闭自动模式（计划模式要求批准后才执行，安全边界取严）。
- 状态可视化：开启后按钮高亮，跑过轮次后显示 `轮次/上限` 徽标；切换失败在按钮旁显示原因。

### 操作指南

1. 打开工作台「会话任务」页，当前会话无计划模式时，点输入区工具条的「⚡ 自动」开启。
2. 发送任务描述（可含多项待办）；助手会先写 todo 清单并开始执行，每轮结束后自动续跑。
3. 需要人工介入：再点一次「⚡ 自动」关闭（停止后续续跑；当前轮不受影响），或点「停止生成」。
4. 想先只读调研出计划再执行：先退出/不要开启自动模式，用「🧭 计划」。
5. 换会话后若进入自动续接会话，页面会自动发一条「自动模式 · 续跑」用户消息继续推进。

### 边界与注意

- 默认关：从未开启的会话 `mode=manual`；状态只在该会话显式切换时写盘。
- 自动模式不绕过权限/审批：工具级审批（如 L2 确认）仍照常生效；需要审批或缺少凭据时助手应停下说明阻塞原因。
- 自动续跑只认「todo 清单未完成」这一可见计划；没写清单或全部完成即停止，不会在无计划时空转（fail-closed）。
- 轮次上限 32：到上限写 `stop_reason=max_rounds` 停止，需重新开关或用户追加消息后再走。
- 跨会话隔离：todo 清单按 session_id 绑定（工作台回合显式绑定请求级会话键）；旧版本落在 `default` 共享槽位的历史清单不会自动迁移。
- 运行期状态文件 `data/logs/work_mode/*.json` 不提交 Git；删除会话时一并清理。

## 旧会话重换会话与输入锁（2026-12-29）

### 一句话

自动/手动换会话后的旧会话在续接会话还只有交接种子时允许再次换会话；续接会话一旦已有种子之外的内容，旧会话就锁定输入并给出提示。

### 行为

- 旧会话 meta 有 `rollover_to` 时：续接会话只有交接种子（`user` 角色的 `_SEED_PREFIX` 首消息） ⇒ 允许再次 `rollover_session`（自动 L3 或 `POST /api/context/rollover`），生成新的交接与新续接会话，旧会话 `rollover_to` 指向新目标；上一个未使用的续接会话保留。
- 续接会话已出现种子之外的**任何消息**（云枢消息没有 source 字段，含真人消息与自动续跑提示） ⇒ 旧会话锁定：
  - `GET /api/sessions` 的该行带 `rollover_to / rollover_target_title / rollover_blocked / rollover_block_message`；
  - 工作台输入框禁用、发送/附件/语音禁用，上方显示锁定提示；`useLayoutStore.rolloverBlock` 非空时 `sendMessage` 直接返回；窗口回到前台时刷新会话列表以同步别的窗口造成的锁定；
  - `POST /api/chat` 拒绝（409 `session_rollover_blocked`）；`/api/chat/stream`、`workbench_turn_stream`（计划任务/收件箱共用）回 SSE `error` + `done`，不进入 LLM、不落消息；手动 `POST /api/context/rollover` 返回 400 说明；
  - 规则同样适用于自动换会话（`CP_CONTEXT_ROLLOVER=on` 或自动工作模式判 L3）：不会给已锁定的旧会话再建新交接。

### 边界与注意

- 判定“已有内容”= 续接会话消息里除交接种子外的任意消息；无 source 字段可用，无法只算真人输入。
- 前端锁定来自会话列表；别的窗口刚在续接会话发消息时，旧窗口最迟在 focus 刷新/发送被后端拒绝时感知（后端始终是硬闸门）。
- 续接会话不存在 / 被删除 ⇒ 不锁定旧会话，允许再次换会话。
- 上一个未使用的续接会话不会被删除，也不会被标记；旧会话再次换出后它成为无人指向的会话。

## 相关

- 工作模式后端：`agent/context/work_mode.py`、`agent/server_routes/routes_work_mode.py`、`plugins/chat.py`（SSE 驱动与指令注入）、`agent/context/rollover.py`（换会话继承）
- 工作模式前端：`yunshu-ui/src/lib/workModeApi.ts`、`yunshu-ui/src/components/workbench/panels/ChatPanel.tsx`、`yunshu-ui/src/stores/useLayoutStore.ts`、`yunshu-ui/src/workbench/WorkbenchChatPage.tsx`
- 联机帮助：无（按钮 title 已就地说明；工作台会话页目前没有独立 Help 组件）
- 后端接口：`GET /api/sessions/interrupted`、`POST /api/sessions/<id>/resume`、`POST /api/sessions/<id>/dismiss`（`agent/server_routes/routes_session_insight.py`）
- 台账/动作：`agent/session_turns.py`；工作台回合接线：`plugins/chat.py::workbench_turn_stream`（`resume_user_message` 避免重复用户消息）
- 组件：`yunshu-ui/src/components/workbench/chat/InterruptedTurnsCard.tsx`；页面：`yunshu-ui/src/workbench/WorkbenchChatPage.tsx`
- 方案稿：`docs/plan/2026-12-25-P2子代理持久化与P3会话恢复方案.md` §4
- 联机帮助：无（卡片自带就地说明与按钮提示；工作台会话页目前没有独立 Help 组件）
