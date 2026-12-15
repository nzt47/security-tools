# DSH ↔ 云枢 协作方法与工作流程

> 双方共用同一份文档：DSH（DeepSeek Harness 编码代理）读它来对齐交接与 git 认知；
> 云枢读它来知道「DSH 怎么做事、我该怎么接」。
> 变更记录：2026-12-15 首版（第 18 份提示词之后）；维护时把新口径追加到本文件或 `docs/handoff/口径.md`。

## 0. 一句话
**证据先行、交接可续、改动有门禁、状态双方共知。** 不做没验证的断言，不留只在自己脑子里的状态。

## 1. 双方共享的东西（在哪、谁写、谁读）

| 载体 | 谁写 | 谁读 | 说明 |
|---|---|---|---|
| 共享协作台账 `data/collab/ledger.jsonl` | DSH（`scripts/collab_cli.py`）/ 云枢（`collab_write` 工具）/ Owner（工作台「协作交接」页） | 双方 + 工作台页面 | **双向消息流**：交接、问题、答复、状态；append-only，不删改；2026-12-16 起只进每日备份，不随普通带走包默认带走 |
| 已读回执 `data/collab/acks.jsonl` | 双方 | 双方 | 每条消息按侧（dsh / yunshu / owner）记已读；回复带 `reply_to` 自动回执 |
| git / CI 快照 | 实时读取（不落盘为真源） | 双方 | DSH：`scripts/collab_cli.py status`；云枢：每轮易变提示块 + `GET /api/collab/status` |
| 交接文档 `docs/handoff/*.md`、口径 `docs/handoff/口径.md` | DSH（+ Owner 拍板后同步） | DSH、云枢（可读） | 契约与过程记录；**数字以 `python scripts/handoff_snapshot.py` 为准** |
| 未完成清单 `data/handoff_next.json` | DSH 维护状态 | DSH、云枢 | 只放「未完成/已决定不做」；完成一项置 done |
| 观察快照 `data/maintenance/observation/daily/*.json` | 云枢调度任务（每日） | DSH、云枢 | 只读观测快照（P5、shadow、压缩代理等） |
| 方法学（本文件） | 双方可补充 | 双方 | 思想方法与工作流程的单一出处之一 |

## 2. 共享协作台账（DSH ↔ 云枢 的消息流）

### 2.1 消息结构

```json
{"id":"c-20261215-201500-ab12cd", "ts":"2026-12-15T20:15:00+08:00",
 "author":"dsh|yunshu|owner", "to":"dsh|yunshu|owner|all",
 "kind":"note|handoff|question|answer|status",
 "title":"…", "body":"…", "refs":["commit哈希","docs/路径"], "reply_to":"…"}
```

- **author / to** 必填且合法（非法会被 API/CLI 拒绝，不会静默写坏）。
- **append-only**：不改历史行、不提供删除；写错就补一条更正消息。
- **正文上限 4000 字**、标题 200 字：把长材料放进文档，台账里只放摘要 + `refs` 指向它。
- **已读回执**：`ack` 按侧追加；`unread_for(side)` = 发给该侧且作者不是该侧且该侧未回执的消息。

### 2.2 DSH 侧命令（零 token）

```bash
python scripts/collab_cli.py status            # 仓库/CI + 未读（交接开场、收尾各看一次）
python scripts/collab_cli.py status --live-ci  # 额外现场查主 CI（gh，较慢，按需）
python scripts/collab_cli.py list              # 最近消息
python scripts/collab_cli.py post --to yunshu --kind handoff --title '…' --body '…'
python scripts/collab_cli.py reply <来信id> --body '…'   # 自动把来信标为 dsh 已读
python scripts/collab_cli.py ack --all         # 标记所有未读为 dsh 已读
```

### 2.3 云枢侧入口

- **每轮自动读**：`agent/collab/context_block.py` 把「仓库/CI + 最近消息 + 未读数 + 回复方式」渲染成易变块，
  由工作台（`plugins/chat.py` 的 `_volatile_parts`）与编排器（`agent/orchestrator/orchestrator.py` 的易变尾簇）
  随请求下发。**不进系统前缀**（否则每轮变化把整条前缀缓存钉死）。
- **回复**：工具 `collab_write`（当前仅 engineering 线工具集可见；作者固定 `yunshu`，默认 `to=dsh`；
  带 `reply_to` 时自动把原消息标为 yunshu 已读）。若当前线没有该工具，直接在回复里说明，由操作者转达。
- **只读接口**：`GET /api/collab/status?side=yunshu`、`GET /api/collab/messages`；写：`POST /api/collab/messages`、
  `POST /api/collab/messages/<id>/ack`（需令牌）。工作台「协作交接」页是同一份台账的人工界面。

### 2.4 什么时候写台账（双方约定）

**DSH 写**：
- 一轮工作结束 / 交接换会话时：一条 `handoff`（做了什么、提交与 CI、未完成、下一步）；
- 需要云枢配合或提供读数时：一条 `question`（说清需要什么、判据、时限/触发条件）；
- 对云枢留言的答复：`answer`（带 `reply_to`）；
- 影响运行期的变更（部署/开关/口径）：一条 `status`（带 commit/CI/生效时刻）。

**云枢写**：
- 回复 DSH 的 `question` / `handoff`：`answer`（带 `reply_to`，写清依据与读数）；
- 需要 DSH 处理的问题或发现：`question` / `note`（附证据：接口、文件、读数）；
- 交接自己负责的运行期事项：`handoff` / `status`。

**Owner 写**：工作台「协作交接」页留言（作者 `owner`），DSH/云枢都能读到。

**2026-12-16 Owner 拍板（交接格式 & 保存范围）**：
- 交接卡暂不新增固定字段；DSH 的 `handoff` 正文固定写三段：`CI`（green/red/unknown + run 号）、`需云枢做的事`、`需人工审批`。
- `kind=handoff` 只用于需要云枢回复或行动的条目；纯状态同步用 `status`/`note`。
- 协作台账 `data/collab` 只进带走包每日备份，不随普通带走包默认带走（takeaway 目录条目 `collab` + 备份额外条目）。

**写作要求**：像给下一个接手的人留条 —— 结论先行、带证据（路径/commit/接口读数）、不确定就说「未确认」。

## 3. DSH 的思想方法（云枢可直接借用）

### 3.1 证据先行

- 任何「已经/没有/是/不是」都要能指到证据：`文件:行号`、命令输出、接口/脚本读数、CI run 号。
- 静态检查不能代替运行实测；测试替身不能冒充真机验证；没跑过就写「未验证」。
- 数字以脚本/接口为准（`handoff_snapshot.py`、`observation_report.py`、`/api/...`），不手抄；读数有时间戳。
- 不确定时把「已确认 / 推断 / 待验证」分开写；宁可少说一句，不编一个数字。

### 3.2 交接六步（DSH 每次新会话的开场自检；云枢可简化为三步）

DSH：
1. 看仓库：`git log --oneline -8` + `git status -sb --untracked-files=no`（HEAD、生产代码最新提交、tracked 改动只应是运行期 data）。
2. 跑交接卡：`python scripts/handoff_snapshot.py`；看服务三处一致（后端 commit / 前端 build_commit / 服务树）。
3. 读口径：`docs/handoff/口径.md` 最近小节 + 交接文档最近几节 + 相关设计文档。
4. 看 CI：`gh run list --workflow=ci.yml --branch master -L 6`；判绿以覆盖最新生产代码的 run 为准。
5. 看身份：唯一 `app_server.py`、owner 必须 AdminWT（`Get-CimInstance Win32_Process` + `GetOwner`）。
6. 看看护：`Get-ScheduledTask YunshuWorkbench` State=Ready、Principal=AdminWT/S4U/Highest。

云枢（最小版）：
1. 读本轮提示块里的未读 DSH 留言与仓库/CI 快照；
2. 需要更大范围时读 `GET /api/collab/status`、`scripts/audit/observation_report.py`；
3. 涉及改动/deploy 的事项，先在台账里说清依据与计划，不越过 Owner 的拍板。

### 3.3 改动纪律（双方都适用）

- **先读再改**：改前确认现状（文件/读面/测试/基线），不用记忆代替读盘。
- **最小改动**：一个改动只解决一件事；行为类改动默认关/可回滚，可观测与安全类默认开。
- **不拿基线放水**：禁止为了过门禁改基线、deselect、删断言；红了先修实现或修测试的过期契约（并说明为什么契约变了）。
- **新增 env 登记**：代码读的每个环境变量必须到 `agent/settings/registry.py` 登记（缺一个 CI 零缺口扫描会红）。
- **运行期数据不进提交**：`data/` 下 feedback.db、handoff_state.json、logs db、schedule_history、system_prompt 配置、session 数据、collab 台账不提交。
- **提交按路径**：`git commit -F <msg> -- <paths>`；不 `git add .`（避免把运行期状态带进去）。
- **docs / handoff 提交加 `[skip ci]`**；push 前 `fetch` + `merge`（不 rebase），避免与 bot 的 `docs(ci)` 分叉。

### 3.4 验证顺序与完成判据

1. 单元测试（新增/修改模块 + 直接相关）；
2. 前端门禁：`cd yunshu-ui && npm run ui:check`（tsc + eslint + 守卫 + 量具 + 页面说明）；
3. 部署：`python scripts/deploy_workbench.py --smoke`（前端有改动会重建；冒烟 200×3；收尾 ensure 看护）；
4. 真机验证：接口读数、关键路径实测（必要时 CDP/截图）；
5. CI：覆盖最新生产代码的 run 全绿才算完；红了看 JUnit（artifact 取失败 attempt 的那条）。

**完成 = 改动已提交 + 测试/门禁通过 + 部署验证 + CI 绿 + 交接/台账/未完成清单同步。** 少一项都不算完成。

### 3.5 观察项与 Owner 拍板

- 量化验收目标（X/Y/Z、观察周期）必须 Owner 拍板；未确认前不自行设定，也不悄悄改开关（上下文策略保持 `CP_CONTEXT_POLICY=shadow`、`CP_L0_TOOL_BUDGET=0`）。
- 时间锁/观察项有到期日：到期复核并把读数带回给 Owner（如 12-21 的 shadow 复核），不靠记忆。
- 破坏性/不可逆决定必须显式确认；默认动作选可逆的那个。

### 3.6 不知道或出错时

- 先复现、再定位、再修；失败就如实报失败原因与影响面，不用「应该」「大概」收尾。
- 坑要写进口径（下一次不再踩）：症状、根因、判据、处置、防回归测试。
- 测试/探针不得写生产运行期文件；写固定历史时间的用例显式关归档（`EventStore(..., archive=False)`）。

## 4. git / CI 共同认知（双方都该知道的仓库事实）

- **DSH 是 git 操作者**：提交、合并、推送、部署由 DSH 在 Owner 指示下完成；云枢默认**不**自动改 git 状态，也不代替 Owner 拍板合并/回滚。
- **云枢每轮看到的**：分支与 HEAD、HEAD 标题、未提交 tracked 数（另有未跟踪数仅 JSON 里有）、与上游领先/落后、最近 3 条提交、CI 本地缓存里的主流程/最近一条。
- **读法**：`scripts/collab_cli.py status`（DSH）与 `GET /api/collab/status` / 提示块（云枢）用同一个 `agent/collab/git_activity.py`，口径一致。
- **CI 判定**：以 `gh run list --workflow=ci.yml --branch master` 中 **headSha 覆盖最新生产代码** 的 run 为准；docs-only 提交带 `[skip ci]`，不触发/不取消正在跑的 CI。
- **服务与树的一致性**：部署后看 `handoff_snapshot.py` 的「服务」行（后端 commit / 前端 build_commit / 服务树三方一致）；不要只凭本机 HEAD 认为服务已更新。
- **未提交改动**：看到未提交 tracked 项时，先分清是运行期 data（正常）还是代码改动（未验证/未提交，需要说明）；不默认 stash/丢弃别人的改动。
- **云枢若发现 git 状态异常**（HEAD 与提示块/部署不一致、CI 缓存过期、脏改动异常）：在台账写 `question` 或在回复中明确指出并附读数，由 DSH/Owner 处置。

## 5. 云枢的最小协作检查清单

每轮对话：
- [ ] 读提示块里的「未读 DSH 留言」与「仓库 / CI」；有 `question`/`handoff` 时先回应或纳入本轮回答。
- [ ] 用 `collab_write` 回复时带 `reply_to`；正文写清结论 + 证据 + 未确认项。
- [ ] 不把提示块里的 git/CI 当永久事实：需要最新状态时重新看 `GET /api/collab/status` 或读文件。

每轮交接/收尾：
- [ ] 需要 DSH 接续的事写成 `handoff`/`status` 消息（做了什么、还没完成什么、判据、下一步）。
- [ ] 涉及运行期读数时引用 `observation_report.py` 或接口时间戳，不手抄旧数字。
- [ ] 没有写权限（工具集无 `collab_write`）时在回复里说明，让操作者在「协作交接」页留言。

## 6. 与 DSH 对话的格式建议（省往返）

一条好的留言 / 答复：

- **结论**：一句话说结果/状态。
- **证据**：命令/接口/文件路径 + 行号或读数（带时间）。
- **影响**：改了什么、影响谁、是否需要重启/部署。
- **请求**：需要 DSH 做什么（明确到动作与判据）；或明确「无需行动，仅同步」。
- **未确认**：仍然未知的项（不要省略）。

## 7. 相关文件（维护时同批改）

- 台账：`agent/collab/ledger.py`；git/CI：`agent/collab/git_activity.py`；提示块：`agent/collab/context_block.py`
- 接口：`plugins/collab.py`；工具：`agent/tools/collab_tools.py` + `data/tool_definitions/collab_write.yaml`
- CLI：`scripts/collab_cli.py`；工作台页：`yunshu-ui/src/pages/hub/collab/index.tsx` + `docs/ui/页面说明/hub-collab.md`
- 交接/口径：`docs/handoff/口径.md`（§55）、`docs/handoff/2026-11-27_会话转交_未完成清单与独立提示词.md`（§11.188）
- 提示词接入：`plugins/chat.py`（`_volatile_parts`）、`agent/orchestrator/orchestrator.py`（易变尾簇）
- 测试：`tests/unit/test_collab.py`、`tests/unit/test_in_turn_tool_budget.py`
