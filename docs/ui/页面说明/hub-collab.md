# 协作交接（会话与能力 → 会话 → 协作交接）

## 一句话
DSH（DeepSeek Harness 编码代理）与云枢共享的**协作台账**与 **git/CI 共同认知**：双方都能读、都能写，交接不再只靠人转述。

## 设计目的（当初为什么这么设计）
- DSH 写交接文档、云枢写观测快照，两边各自为政：DSH 不知道云枢这边最近的 git/CI 状态，云枢也不知道 DSH 在仓库里做了什么。
- 本页把两边共同需要的事实集中成一处：**git/CI 只读快照** + **双向消息流**（append-only，不覆盖历史）。
- 运行期数据（`data/collab/ledger.jsonl` / `acks.jsonl`）不提交仓库；提交的是采集/渲染/接口代码，避免把机内状态带进 git。默认不随普通带走包带走；2026-12-16 起只进带走包每日备份（目录里的可选条目 `collab`）。
- 云枢一侧不是靠人复制：`agent/collab/context_block.py` 把台账未读 + 仓库/CI 状态渲染成**易变提示块**，每轮随最后一条用户消息下发（不进系统前缀，保护缓存）。

## 能做什么
| 动作 | 入口 | 结果 / 副作用 |
|---|---|---|
| 看仓库与 CI | 顶部「仓库与 CI」卡片 | 只读：分支、HEAD、未提交数、与上游的领先/落后、最近提交、本地 CI 缓存 |
| 看云枢本轮看到的提示块 | 「云枢本轮看到的协作提示块」卡片 | 只读：未读消息数 + 最近消息 + 回复方式，与云枢实际拿到的一致 |
| 给 DSH 留言 | 「给 DSH 留言」表单 | 写入 `data/collab/ledger.jsonl`（作者 owner）；不修改仓库文件 |
| 看协作台账 | 底部列表 | 只读：消息类型、作者→收件方、时间、标题、正文、id |
| 刷写 | 页头「刷新」 | 重新读取 `/api/collab/status` 与 `/api/collab/messages` |

## 操作指南
1. 打开本页先看「仓库与 CI」：确认 DSH 最近提交、是否有未提交改动、CI 缓存状态。
2. 看「云枢本轮看到的协作提示块」：这就是云枢接下来对话时会看到的 DSH 留言与回复指引（未读数在标题里）。
3. 需要 DSH 接续处理时，在「给 DSH 留言」填标题与正文，选类型（交接/问题/状态等）后发送；记下返回的消息 id。
4. DSH 处理后在同一个台账回复，页面刷新即可看到；云枢在对话里可用 `collab_write` 工具回复并带 `reply_to` 自动回执。
5. 命令行侧（DSH）：`python scripts/collab_cli.py status` 看 git/CI + 未读；`list` / `post` / `ack` / `reply` 读写同一份台账。

## 边界与注意
- 台账是**运行期数据**：不提交、不进 git；默认不随普通带走包带走（2026-12-16 起只进每日备份；也可在带走目录里手动勾选 `collab` 或单独复制 `data/collab/`）。
- CI 状态读的是 `data/ci/status.json` 的本地缓存（服务每 30 分钟同步）；缓存里没有主 CI 条目时页面会如实写「未见」，不会伪造结论。
- 仓库状态由 git 只读命令现场采集；不是 git 仓库或 git 不可用时显示不可用，不抛错。
- 云枢只有工具集里带 `collab_write` 的线（当前 engineering 线）才能直接写台账；其他线可以直接在回复里说明，由操作者转达或在本页留言。
- 台账 append-only，不提供删除/编辑；写错请再发一条更正消息（历史保留用于追溯）。

## 相关
- 前端：`yunshu-ui/src/pages/hub/collab/index.tsx`；接口常量 `src/api/endpoints.ts`
- 后端：`plugins/collab.py`；模块 `agent/collab/{ledger,git_activity,context_block}.py`；工具 `agent/tools/collab_tools.py`（`collab_write`）
- CLI：`scripts/collab_cli.py`；方法学文档：`docs/collab/DSH协作方法与工作流程.md`
- 接口：`GET /api/collab/messages`、`POST /api/collab/messages`、`POST /api/collab/messages/<id>/ack`、`GET /api/collab/status`
- 联机帮助：无（本页单屏自解释；完整协作方法见仓库文档 `docs/collab/DSH协作方法与工作流程.md`）
