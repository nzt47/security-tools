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

## 相关

- 后端接口：`GET /api/sessions/interrupted`、`POST /api/sessions/<id>/resume`、`POST /api/sessions/<id>/dismiss`（`agent/server_routes/routes_session_insight.py`）
- 台账/动作：`agent/session_turns.py`；工作台回合接线：`plugins/chat.py::workbench_turn_stream`（`resume_user_message` 避免重复用户消息）
- 组件：`yunshu-ui/src/components/workbench/chat/InterruptedTurnsCard.tsx`；页面：`yunshu-ui/src/workbench/WorkbenchChatPage.tsx`
- 方案稿：`docs/plan/2026-12-25-P2子代理持久化与P3会话恢复方案.md` §4
- 联机帮助：无（卡片自带就地说明与按钮提示；工作台会话页目前没有独立 Help 组件）
