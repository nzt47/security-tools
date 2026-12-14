# Phase 2 会话任务管理机制设计（云枢）

> 原则：**复用优先**（summary/token_meter/spill/pruner/handoff/summary_history/promptlab 已有）；新增组件均给出「为什么现有不够」。
> 开关默认：行为类改动默认关或 shadow；可观测/原子性/安全类默认开。所有新开关登记 `agent/settings/registry.py`。

## 1. 目标架构（生命周期）

```
创建（新会话/首条消息）
   │  L0 预算检查（系统提示 + 工具 schema + 技能 ≤ 窗口 X%）
   ▼
运行（每轮）
   │  实测 prompt_tokens（token_meter） + 信号（轮次/工具调用/任务边界/污染度）
   │  ⚠ 推迟条件：连续调试同一报错 / 刚拿到关键检索 / 缓存刚命中 → 不处置
   ▼
膨胀监控（window_policy.decide）
   ├─ none  < L1
   ├─ l1_light  ≥ L1：工具结果截断/Spill + Prune + 折叠已完成子任务（零/轻模型成本）
   ├─ l2_heavy  ≥ L2：覆写任务状态卡 + 摘要压缩（现有 MemoryManager.compress + 新摘要规格）
   ├─ l3_rollover ≥ L3 或 污染度/边界信号：生成**会话交接**（结构化 schema）→ 开新会话冷启动 → 旧会话归档
   └─ hard_backstop ≥ W−floor：硬截断 + 告警（说明前几级失效）
   ▼
交接（session_handoff：版本化 JSON，覆盖 F 节硬清单）
   ▼
归档（旧会话只读保留：messages.jsonl append-only + summary_versions + handoff 版本）
```
执行体：`window_policy`(纯函数) → `MemoryManager/AsyncCompressor`(现有) / `tools.call`(现有 spill/pruner) / `session_handoff`(新) / `compaction_metrics`(新，落盘与指标)。

## 2. L0 常驻开销预算化（Phase 0 实测 3 条线 >20% ⇒ 优先于调阈值）

- **实测**：见 Phase 0 §2。系统提示仅 236 tok；**工具 schema 占 L0 的 98%**（assistant 5360/5596；harness 7779；engineering 11217）；技能只注入编排器路径的 7 条人格技能 473 tok；工作台无技能索引（按轮命中注入最后一条消息）；调度任务不入提示词。
- **机制**：复用既有 `agent/tool_schema_pruner.prune_tool_defs(budget_tokens=...)`（已有受保护工具、shadow、账目 prune_plan）与主线 `max_tools`：
  - 新增纯函数 `agent/context/l0_budget.py::tool_budget_for_window(window)` = `clamp(round(window*0.18), 1536, 20000)`（L0 工具预算 ≤18% 窗口；16K→2949；32K→5898；64K→11796；128K→20000）。
  - 工作台在 `prune_tool_defs(...)` 时当 `CP_L0_TOOL_BUDGET=1` 传 `budget_tokens=tool_budget_for_window(_window_tokens)` 且 `budget_order=_whitelist`（现有主线顺序）；默认关（先 shadow 观察：`CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW=1` 已存在）。
  - 技能：保持「人格技能只进编排器稳定块（473 tok，可接受）；工作台按轮检索命中」——不新增全量索引（当前无索引可压）。若未来加入全量技能索引：只发「名称 + 一句话」，正文按需检索（本设计登记为规则，不新造）。
  - 调度清单：确认不进提示词（无改动）。
- **改造前后预估**（按实测，budget 后按受保护工具优先保留；实际以 `prune_plan` 为准）：assistant 5360→≤2949（L0 34.2%→≈18%）；dev 7237→≤5898（22.8%→≈18%）；harness 7779→≤5898（24.5%→≈18%）；engineering 11217→≤11796（不变，17.5% 已达标）；其余线均 <预算。
- **为什么不是砍主线工具**：预算裁剪只削减「超预算且可裁」的工具，受保护（high risk / confirm≥L2）不裁；账目进 `_prune_ctx['prune_plan']` 可观测；有开关可即时回滚。

## 3. 感知/环境数据通道

- 实测：当前模板 `data/system_prompt.txt` 无 `body_status` 占位符 ⇒ 传感器数据**不进提示词**（工作台/编排器都让该槽为空）；默认模板仍有 `{body_status}`，在 F3-1 下被 `## 当前状态` 标记切成易变尾簇。
- 规则（保持）：① 永不进 system 稳定块；② 仅在「显著变化」时注入（阈值过滤，不注入每轮采样）；③ 只能拼在稳定前缀**之后**（最后一条消息或易变尾簇）；④ 若未来默认模板回退，F3-1 的尾簇切割是兜底。
- 本阶段无需代码（现状合规）；若后续要主动注入环境状态，走易变尾簇同一 helper，不另开注入点。

## 4. 分层上下文模型（L0–L3）

| 层 | 云枢内容 | 策略 | 落地 |
|---|---|---|---|
| L0 常驻 | 系统提示（236 tok）+ 工具 schema（5–11k）+ 人格技能（473 tok）+ 安全边界 | 永不压缩；按窗口预算化（§2） | 现有 + `l0_budget` |
| L1 任务状态 | 目标/验收/禁止/已定决策/待办/关键实体/硬约束/用户「记住」 | **覆写**（不是追加）：压缩时写入摘要头部结构化「状态卡」；独立 JSON 供交接 | `summarizer` v2 + `session_handoff` 的 `state_card` |
| L2 近期原文 | 工作台：按 token 预算从尾保留；编排器：最近 20 条（`CONTEXT_WINDOW_MESSAGES`） | 逐字保留、不进摘要；后续建议改为「最近 4–6 轮」并配 `CP_CONTEXT_WINDOW_SCOPED=1`（默认跨会话是缺陷，见 §13） | 现有 + 建议配置 |
| L3 冷数据 | 历史消息（messages.jsonl）、摘要版本（summary_versions）、交接版本（session_handoff 新）、Spill 文件（agent/data/spill）、向量/BM25 检索（Chroma/BGE-m3 + 混合） | 不删；按需检索回灌（检索注入易变尾） | 全部复用现有 |

## 5. 三级处置流水线（映射到现有模块）

| 级 | 触发 | 动作 | 现有模块 | 改/留/建 | 失败回退 |
|---|---|---|---|---|---|
| 0 Spill | 单条结果 >100KB（后续可改 token 阈值，配置） | 全文落盘 + 首尾预览 + locator | `agent/context/spill.py` + `tools.call` 汇聚点 | **留**（可配） | spill 异常原样返回 |
| 1 Prune | 结果 >32K 字符；L1 轻压缩阈值 | 头 70%/尾 30%；轮内累计预算（设计：每轮检查 loop_messages 估算，超则把老工具输出折叠为「已折叠」占位；本阶段先登记，不默认启用） | `tool_result_pruner.py`、`plugins/chat.py` loop | **留 + 预算化（开关）** | 裁剪失败用原文 |
| 2 Compaction (L2) | `window_policy.decide == l2_heavy` 或现有 token 阈值（兼容） | 覆写 L1 状态卡 + 摘要（F 硬清单 + must_keep + 实体表）+ 版本历史 | `memory/*`、`token_meter`、`compaction_log` | **改**（摘要规格 v2；原子写；事件落盘/指标） | 空摘要/合并空拒绝落盘（已有） |
| 3 Rollover Handoff (L3) | `window_policy.decide == l3_rollover` 或污染/边界信号 | 生成结构化会话交接（版本化）→ 渲染为新会话首条消息 → 旧会话归档 | 新建 `agent/context/session_handoff.py`（复用 `summary_history` 版本化模式与 `data/session_handoffs/`；与运维 handoff 语义分离） | **建** | 交接生成失败 ⇒ 退回 L2 压缩并告警 |
| hard | 用量 ≥ W − 1024 | 硬截断保留最近消息 + 告警审计 | 现有 `get_context`/`_select_within_budget` + 事件 | **改**（记录 backstop 事件） | — |

## 6. 阈值推导表（减法倒推，不是拍百分比；W=软上限，O=max_tokens 峰值）

统一公式（对所有主线窗口 W；O 需按窗口收敛，避免 16K 窗口配 16K 输出）：
- `O_eff = clamp(memory.per_message_recv_limit, 2048, min(16384, floor(W*0.25)))`（64K→16384；128K→16384；32K→8192；16K→4096）
- `C = clamp(round(W*0.15), 4096, 20000)`（一次压缩往返的压缩预算；64K→9830；16K→4096；128K→19661）
- `S = clamp(round(W*0.08), 2048, 8192)`（安全垫：估算误差 + 工具返回突增）
- `L1（轻压缩） = W − O_eff − C − S`  ← 先裁工具输出，不动摘要
- `L2（重压缩） = W − O_eff − S`     ← 读旧写新一次完整调用的上限
- `L3（换会话） = W − O_eff`          ← 仅留输出预留
- `hard = W − 1024`

代入云枢实际窗口：

| W | O_eff | C | S | L1 | L2 | L3 | hard | 对照指南（64K: 40/52/58/62K） |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 16,384（assistant） | 4,096 | 4,096 | 2,048 | 6,144 (37.5%) | 10,240 (62.5%) | 12,288 (75%) | 15,360 (93.8%) | 指南无 16K 行；小窗口必须早动手 |
| 32,768 | 8,192 | 4,915 | 2,621 | 17,040 (52.0%) | 21,955 (67.0%) | 24,576 (75%) | 31,744 (96.9%) | — |
| 65,536（engineering/recon） | 16,384 | 9,830 | 5,243 | 34,079 (52.0%) | 43,909 (67.0%) | 49,152 (75%) | 64,512 (98.4%) | L2 44K（指南推荐 92K 线是 128K 例）；云枢 O=16K，故早于指南 0.8W |
| 131,072（knowledge） | 16,384 | 19,661 | 8,192 | 86,835 (66.3%) | 96,496 (73.6%) | 114,688 (87.5%) | 130,048 (99.2%) | 指南 L1/L2 70/96K 接近 |

旧口径兼容：现行 `compress_threshold=0.8`（64K→52,429）保留为**默认**行为，直到用户确认；新策略经 `CP_CONTEXT_POLICY=on` 生效，`shadow` 只记录决策。

**按场景**：
- 会话任务主链路（engineering 64K）：L1 34.1K → L2 43.9K → L3 49.2K；L0 11.8K（17.5%，预算内）；保留区由 `_select_within_budget` 的 `W−L0−O_eff−512` 计算（≈36.9K）+ 最近 4–6 轮保底。
- 助手/检索（assistant 16K，L0 34%）：先做 L0 预算（工具 5,360→≤2,949）再启用策略：L1 6.1K→L2 10.2K→L3 12.3K。
- 知识/检索（knowledge 128K）：L1 86.8K → L2 96.5K → L3 114.7K；检索片段单次 ≤30–50% 窗口（39–65K）——**当前无硬上限**（登记为待实现：`CP_RETRIEVAL_BUDGET_TOKENS` 或复用 ContextAssembler token_budget 3000 默认值已限 ≤3K，符合）。
- 子代理：独立上下文 + fork ≤6 轮/4000 字 + 只回 JSON；无需阈值改动。
- 调度：不占对话窗口（不适用）。

## 7. 多信号触发矩阵

| 信号 | 阈值（建议/可配） | 采集 | 组合逻辑 |
|---|---|---|---|
| token 占用（实测 prompt / 记忆窗口正文） | L1/L2/L3 见 §6（或旧 0.8） | token_meter / MemoryManager | 与「或」：token 达 L2 → 重压缩；达 L3 → 换会话 |
| 轮次（自上次压缩/交接） | ≥30 轮（`CP_CONTEXT_TURN_TRIGGER`） | 会话消息中 user 计数 | 或：达阈值 → 至少 L1；超 2× → 评估换会话 |
| 工具调用数（自上次处置） | ≥60 次（`CP_CONTEXT_TOOLCALL_TRIGGER`） | 会话步骤/工具事件（当前可用 session_stats/steps；本轮先作为决策输入，不强接） | 或：达阈值 → L1 |
| 任务边界 | 目标 state 完成/切换、用户新任务句子、plan 完成 | goal events/plan 命令/消息事件 | 命中 → 优先 L3（若交接信息足够），否则 L2 |
| 污染度 | 重复同一工具调用 ≥3、连续失败 ≥3、同一错误重复 ≥3、被推翻方案计数 | 会话 steps/工具轨迹（现有 steps 字段） | 与：达阈值即 L3（压缩只会把噪声摘要进去） |
| **推迟压缩** | 连续调试同一报错（同上错误 ≥3 且最近 2 轮仍在改） | 同上 | 达到 L1/L2 时豁免到下一轮（最多 2 轮），但不豁免 L3/hard |
| 推迟 | 刚拿到关键检索结果（<2 轮）/ 前缀缓存刚命中 | 检索事件；LLMMonitor cache_hit_ratio 最近一条 | 同上 |

## 8. 压缩 vs 换会话 决策树（全部可观测）

```
token ≥ L3 或 污染度命中 或 任务边界命中? ── 是 ──► 若 handoff 可生成（目标/实体可提取）⇒ L3 Rollover
   │否                                         └ 否则 ⇒ L2 + 告警（交接信息不足）
   ▼
三问（可观测代理）：
 Q1 剩余任务还依赖早期上下文吗？⇒ 看 goal/todo/约束是否仍在当前窗口 vs 仅早期消息（检查 L1 状态卡/目标状态非空）→ 依赖 ⇒ L2；不依赖 ⇒ L3
 Q2 上下文被污染了吗？⇒ 污染度信号命中 ⇒ L3（不是 L2）
 Q3 压缩后密度还划算吗？⇒ 预计 savings = 1 − 预计摘要 tokens / 被替换 tokens；<25%（或摘要≥原文 40%）⇒ L3
```

## 9. 会话交接 Schema（`agent/context/session_handoff.py`）

字段（严格校验，缺必填即拒绝落盘）：
- `schema_version`/`session_id`/`created_at`/`source`
- `goal`（原始目标文本）、`acceptance`[]、`forbidden`[]
- `facts`[{`claim`,`source`}]（已确认事实与来源）
- `progress`{`done`[],`modified`[],`tests`[]}
- `open_items`[{`item`,`blocker`}]
- `decisions`[{`decision`,`why`,`rejected`[]}]
- `hard_constraints`[{`type`(order|amount|deadline|permission|other),`value`,`source`}]
- `must_keep`[]（用户明确「记住」内容，原样字符串）
- `entities`{`paths`[],`ids`[],`interfaces`[],`params`[],`error_codes`[]}
- `pitfalls`[]、`next_actions`[]（可执行首动作）
- `pointers`（L3 引用：`session_messages`、`summary_version`、`spill_locators`[]、`goal_events`）
- `recent_window`（保留的最近 N 轮引用）

冷启动：新会话首条消息 = `render_handoff_text(doc)`（结构化 Markdown + 机器块）；旧会话保留只读。
与运维交接卡边界：`handoff_snapshot.py`/`handoff_state.json` 由 owner=部署/看护，字段是版本/pid/身份；会话交接存 `data/session_handoffs/<token>/vN.json` + index.json，**复用版本化模式**（vN 文件 + index、保留 20 版、原子写），不共用文件、不混语义。
已落地：schema/validate/build（从 goal/摘要/最近消息/must_keep 扫描）/store/render + CLI。

## 10. 表里分离与可回放

- surface = `messages`（按预算选尾）+ 摘要（首条 system 消息）；append-only 日志 = `data/sessions/<id>/messages.jsonl`（不删）；摘要版本历史 = `summary_versions/`；交接版本 = `session_handoffs/`。
- 压缩事件：新增**落盘** `data/maintenance/context_compaction_events.jsonl`（append-only JSONL，含 at/session/ok/reason/trigger/messages/version/before_tokens/summary_tokens/saved_ratio/duration_ms/used_prefix），由 `compaction_metrics.record()` 写；失败不阻塞压缩。
- 审计链：不改写审计存储；压缩事件先落专用 JSONL（不动 0 断点）；若要进审计链，下一步用现有 `agent/audit` 写入接口补事件（本轮先不接，避免触碰 0 断点承诺；列为待确认项）。
- 回放/回滚：摘要版本 restore 已有；交接版本可回看；事件 JSONL 可重放统计。

## 11. 并发与重启安全

- 原子写：`Storage.save_summary` 改为 `.tmp` + `os.replace`（正文与版本两个文件各自原子；写顺序 version 先? 先正文后版本仍可能半态 → 更好的顺序：写摘要 tmp→replace，再写版本 tmp→replace；读侧校验 version 文件存在；若崩溃在两步之间，读侧取旧版本? 采用「先写版本后写正文」？不可兼得；设计：写入临时目录双文件 + 最后 replace 一个 `meta` 指针/版本文件，读侧以版本文件为准校验摘要长度；**本轮实现 tmp+replace 两个文件并在 load_summary 校验 version 解析失败时回退 None/日志**，并将「版本指针」列为后续改进）。
- 并发：保留现有结构，新增 `CP_COMPRESS_PENDING_PER_SESSION`（设计）把 `_pending_session` 单槽改为按会话队列；本轮实现：`_pending_sessions` set/deque + `_need_compress` 按会话布尔（兼容旧属性），并加锁。若测试风险高，则先文档登记 → 下一批。
- 重启：token_meter 纯内存重启归零 → 触发回落记忆窗口（现状）；新增事件 JSONL 不依赖内存；surface 可由 messages+summary 重建。

## 12. 工具配对边界

- 现状安全（工具调用/结果不落 memory，只在请求内），但仍定义规则：不可切断的协议单元 = `assistant(tool_calls)` + 其后全部 `tool` 结果；任何按 token 截断/摘要的入口必须调用 `validate_tool_pairs(messages)`（新纯函数，放 `window_policy.py` 或 `session_handoff` 同包），违反即拒绝该切片并保留到上一个安全边界。本轮实现 validator + 用例，现有截断入口仅做「输入不含工具消息」的天然保证。

## 13. 摘要保留策略

- `summarizer` 摘要规格 v2（默认开，`CP_SUMMARY_SPEC=0` 回退旧一句）：强制输出六项（原始目标/验收/禁止；已确认事实与来源；进度/已改/测试；未完成与真正阻塞；必须精确的 ID/接口/路径/参数；下一步可执行动作）+ **结构化状态卡块**（`## 任务状态卡` + JSON：goal/acceptance/forbidden/facts/progress/open_items/decisions/hard_constraints/must_keep/entities）。
- `must_keep`：扫描窗口内 user 消息里的「记住/记一下/remember/不要忘/请记得」句 + 全局 `user_memory`（记忆库重要性）— 本轮实现确定性扫描（正则+会话消息），写入提示词「必须原样保留」并在写盘前用 `verify_summary_preserves(summary, must_keep)` 校验，缺失则告警并在摘要尾部追加「【必须保留】」块（不二次调 LLM）。
- 关键实体：要求摘要用「实体」段列出路径/ID/接口/错误码；同时由 `session_handoff` 的 entities 做权威存储（摘要自然语言之外的第二份结构化）。
- 记忆自检：设计为可选探针（压缩后用一句复述；本轮不自动加一轮 LLM 调用，避免成本；由测试/CLI 验证）。

## 14. 缓存友好性

- 约束：系统提示模板/工具 schema 版本化（变更即前缀失效一次）；易变数据不进 system 稳定块（已实现 F3-1/易变尾簇）；工具段不随档位切换（已默认关 plain 子集）。
- 压缩后摘要进入历史头部 → 摘要变化自然改变缓存前缀（可接受）；前缀复用压缩已存在（`CP_COMPRESS_REUSE_CHAT_PREFIX` 默认关，实测≈99.8% 命中、−81% 成本）→ 建议在 L2 频繁的小窗口线开启（列为建议，默认不动）。

## 15. 可观测性与调参

- 事件记录（新）：`compaction_metrics`（JSONL + 汇总：压缩频率 = 总轮次/压缩次数；Token 节省率 = 1 − 摘要/被替换正文；每会话最近压缩）。
- 指标：调用已存在但此前无调用方的 `business_metrics.record_memory_compression(trigger, ok)`（Prometheus `yunshu_memory_compression_total`）。
- `/api/context/status` 追加只读字段（兼容）：`context_policy`（当前窗口的 L1/L2/L3/hard 与 O/C/S 取值、开关状态）、`compaction_metrics`（最近压缩次数/节省率）。
- 任务完成率/重复提问率：见 §17 待用户确认定义；本轮提供可计算的代理（`compaction_metrics` 中预留字段、重复提问=同会话用户消息完全重复占比，从 messages 计算，只读）。
- A/B：优先复用 PromptLab/回放；新指标可对比旧阈值 vs 新策略（`CP_CONTEXT_POLICY=off/shadow/on`）。

## 16. 跨机迁移

- 会话交接 JSON 是纯结构化、可序列化；`agent/subagent/takeaway_catalog.py` 已有带走清单注册模式 → 后续把 `data/session_handoffs/` 加入带走目录；本轮不改打包器，只保证 schema 稳定与无绝对本机路径（pointers 用 token/相对标识）。

## 17. 风险与兼容 / 待确认

- 所有行为类开关默认关或保持旧值：`CP_CONTEXT_POLICY`（off/shadow/on）、`CP_L0_TOOL_BUDGET`（0/1）、`CP_SUMMARY_SPEC`（1 默认新规格，0 回退）、`CP_CONTEXT_TURN_TRIGGER` 等。
- 无路由签名破坏；`/api/context/status` 只增字段；无 UI 改动（因此不触发页面说明门禁）；新增代码带单测。
- 量化验收目标（超限报错下降 X%、完成率提升 Y%、成本下降 Z%）**必须由用户确认**（见待确认清单）。
- 待确认：模型窗口权威表；四指标业务定义；是否默认开启新策略阈值（会改变压缩频率）；压缩事件进审计链;前端是否要暴露交接/换会话入口（需 ui:check）。