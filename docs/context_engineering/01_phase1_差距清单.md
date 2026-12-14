# Phase 1 差距清单（对照方法论 A–J 与云枢现状）

> 证据全部来自 Phase 0 实测（`docs/context_engineering/00_phase0_现状事实清单.md`）。严重度：Blocker / High / Medium / Low。

## 1. 必查 15 项

| # | 现象 | 违反原则 | 证据 | 影响面 | 严重度 |
|---|---|---|---|---|---|
| 1 | 配置了「组装窗口」`token_limit`（默认 131072 / 主线声明 16K–128K），**不是**把模型 1M 当填充目标；但窗口数值来自主线手写/默认 1/8，非按模型窗口与输出预留推导；模型窗口未参与任何计算 | B（减法倒推）、A（有效窗口） | config.py:148；agent/lines/context_window.py:37-74；12 条线 yaml | 窗口可能过大（成本/稀释）或与模型能力脱节 | Medium |
| 2 | 压缩阈值 = 窗口 × `compress_threshold`（默认 0.8），是**拍百分比**，未做 W−O−C−S 减法；阈值挂在主线软上限（好）但值无推导 | B、A5 | config.py:179；memory_manager.py:833-834 | 重压缩线在输出预留 16K 时实际偏晚（64K×0.8=52.4K，只给输出+摘要留 13K） | High |
| 3 | 触发只有 token 两路（记忆窗口正文 / 实测 prompt）+ 工具结果兜底；**无**轮次、工具调用数、任务边界、污染度信号；也**无**「推迟压缩」豁免（连续调试/刚拿到检索/缓存刚命中） | C | memory_manager.py:813-873；compaction 无其他触发点 | 连续调试被摘要打断、失去推理链；边界切换时仍压不换 | High |
| 4 | 只有压缩，没有「换会话」路径；无 Rollover Handoff；无会话任务交接文档 | D、G（L3）、F | 全仓无会话 handoff；`/api/context/compress` 仅压缩（plugins/memory.py:656）；handoff_snapshot 是运维读数 | 连续性腐化（约束衰减、失败尝试堆积）只能靠反复压缩硬扛 | High |
| 5 | 运维交接卡与会话交接**没有区分**（目前只有前者）；其字段是版本/pid/bundle/身份，不覆盖 F 节硬清单 | F、1.2.5#5 | scripts/handoff_snapshot.py；agent/handoff/handoff_generator.py | 新会话/新会话窗口交接靠人读 3,500 行文档，成本高、易漂 | High |
| 6 | 表里分离：消息 `data/sessions/<id>/messages.jsonl` 不因压缩而删（append-only 方向正确）；但**摘要落盘非原子**（先写正文再写版本，无 tmp+replace），崩溃可留不一致；压缩事件只进进程内事件环，**不进审计链**；`record_memory_compression` 存在但**无调用方** | F、1.2.5#6、1.2.5#4 | storage.py:211-241；compaction_log.py:1-16；business_metrics.py:240,1759（0 调用） | 重启后丢失「这次压成没成」；压缩不可审计/难回放；看板无数据 | Medium |
| 7 | 工具配对边界：当前会话存储只落 user/assistant 文本（memory 注释自证：memory 只有 user/assistant）；工具调用与结果留在请求内 `_working`/本轮 loop，**跨轮截断不会切断配对**。**但没有显式校验器**兜住未来「把工具结果落库」 | D/E（工具配对） | memory_manager.py:688-718；plugins/chat.py:2192-2200；全仓无配对校验 | 现在无实伤；一旦持久化工具消息就会漏 | Low（防御缺口 Medium） |
| 8 | 工具返回：已有 Spill（>100KB 落盘+locator，零模型成本）+ Pruner（>32K 字符 头 70/尾 30）+ 图片 offload，覆盖所有 `tools.call`；**缺口**：阈值按字节/字符非 token；工作台一轮最多 40 轮工具循环，**轮内**累计工具结果无预算/无压缩（单条 32K 字符 ×40 可爆窗）；编排器 3 轮 | D/E、J4 | spill.py:1-32；tool_result_pruner.py:1-31；tools/__init__.py:783-826；plugins/chat.py:800 | 长工具循环一轮内可把窗口撑爆（尤其 16K/32K 小线） | Medium-High |
| 9 | 摘要 prompt 是通用一句（「总结为核心要点」），无 F 节硬清单、无结构化实体、无「用户明确说记住」白名单；线上摘要样本 272–316 字只有核心结论/关键问题/关键决策/结论；`merge_summaries` 也是通用一句 | F、J2/J3、G（L1 状态卡） | summarizer.py:16-22,45-119；data/summary_versions/.../index.json | 目标/验收/进度/阻塞/路径/ID 丢失；压缩后失忆、重复提问 | High |
| 10 | 压缩/缓存/记忆概念已分开（摘要 vs 易变尾簇搬运 vs 记忆检索）；缓存命中实测 91.3%（30 条记录）；稳定前缀约束（不按档位切工具段、易变块放最后一条消息）已落地；**但**系统提示模板可被用户编辑/默认模板含 body_status（若换回默认模板，易变状态会在 system prompt 里，虽有 F3-1 尾簇切割兜底） | H（缓存/压缩/记忆分离）、1.2.5#2 | system_prompt_manager.py:68,113-139；llm_monitor.py:503-550；data/llm_monitor_last.json（`data/_phase0_llmmon.py`） | 现网前缀稳定；无实伤，保留约束即可 | Low |
| 11 | L0 常驻：实测工具 schema 是大头。assistant 5,360 tok / 16,384 窗口 = **34.2%**；dev 22.8%；harness 24.5%；engineering 17.5%；其余 4–16%。预算化机制存在（`prune_tool_defs(budget_tokens)` + `CP_TOOLSET_SCHEMA_TOKEN_BUDGET` 默认 0=关；`CP_..._SHADOW` .env 注释掉）——**默认未启用、工作台未传 budget_tokens**；技能 7 条人格技能 473 tok 仅编排器注入；工作台无技能索引（按轮命中注入） | E、A3、1.2.5#1、J（小窗口更早动手） | `data/_phase0_probe3.py`；agent/tool_schema_pruner.py:184-265；agent/capregistry/pruning.py:117-127；plugins/chat.py:2610-2614 | 小窗口有效历史被工具定义挤占；放大会话/加工具会更糟 | High（对 3 条超 20% 线） |
| 12 | 小窗口压缩抖动：assistant/dev/harness 的 L0 已占 22–34%，阈值 0.8 ⇒ 压缩点只剩 66–78% 的窗口给历史+摘要，且压缩只写摘要不删消息（token_meter 不会自然下降，只能靠水位 1.1× 兜住）；无「先裁剪老工具输出再摘要」的 L1 轻压缩；摘要是独立一次 LLM 往返（首试 500 token，空则 2000 重试 + merge 一次） | B（小窗口）、D（分级）、J5 | memory_manager.py:381-397,813-856；summarizer.py:14,86-97；上表 L0 | 16K 线压完两轮又满；压缩成本相对收益高 | High |
| 13 | 后台压缩线程与主循环并发：`_need_compress` 单布尔 + `_pending_session` 单槽（同时刻只跟最近一次触发的会话）；`_message_window` deque 跨会话共享；摘要写非原子；`token_meter` 仅内存、重启归零（实测重启后 metered=null，触发回落到记忆窗口）；压缩事件环仅内存 | 1.2.5#3/#4、J | memory_manager.py:381-397,418,903-930；token_meter.py:1-30；plugins/memory.py status | 多会话并发丢压缩请求；重启后无实测触发样本；中断后摘要/版本可能不一致 | Medium-High |
| 14 | 31 个调度是代码内 python_func/命令任务（维护/周报/进化/备份），不是对话会话，不占对话窗口；`data/scheduled_tasks.json` 为空 | 1.2.3 对号入座（类 RPA）**不成立** | data/scheduler_overrides.json；agent/task_scheduler.py:6,354-370 | 无上下文生命周期问题；无须按 RPA 改造 | 事实澄清 |
| 15 | 四个核心指标：压缩频率（compaction_log 进程内、summary_versions 只有手动 2 条）、Token 节省率（无记录）、任务完成率（无会话级埋点）、重复提问率（无）——**全部未接线** | J1–J3 | business_metrics.py:240,1759；全仓无调用点 | 无法验证「压缩有效」，调参没有仪表 | High |

## 2. 按场景基线对比（实测/推断）

| 场景（主线/入口） | 窗口基线 | L0 实测 | 现阈值（0.8） | 保留区（实测） | 与指南差 |
|---|---|---|---|---|---|
| 会话任务主链路 · 工作台（engineering 线） | 65,536 | 11,453 tok（17.5%，含系统提示 236；不含人格技能） | 52,429（80%） | 历史按 token 预算 `W−系统−工具−max_output(16384)−512 ≈ 37,400`；工作台轮内工具 40 轮 | 编码型建议 50–70%：0.8 偏晚；L0 未预算化 |
| 通用助手/检索（assistant 线） | 16,384 | 5,596 tok（34.2%） | 13,107（80%） | 剩余可压历史仅 ~10.7K tok | L0 超 20% 线；小窗口必须先降 L0、再勤快小步压 |
| 知识/检索（knowledge 线） | 131,072 | 5,309 tok（4.1%） | 104,858（80%） | 历史 + 检索片段共享预算；检索注入最后一条 user 消息 | 阈值 0.75–0.8 合建议；检索预算无硬上限（缺） |
| 编排器 /api/chat（engineering） | 65,536 | 11,217 + 系统 236 + 人格技能 473 ≈ 11,926（18.2%） | 52,429（80%） | 摘要 + 最近 20 条（`CONTEXT_WINDOW_MESSAGES`），超限丢最旧 | 最近消息窗口默认**跨会话**（scoped 开关默认关）；20 条非「4–6 轮」 |
| 分身/子代理 | 子独立上下文 | 父 fork ≤6 轮 ≤4000 字 | 不适用 | 子只回 JSON（summary/artifacts/self_eval/tool_calls） | 符合指南（子只回结果+依据）；返回体积上限未 token 化 |
| 数据分析/大文档 | 同上 | 工具返回 Spill/Prune 已有 | — | 原始数据行不入库；工具单次 ≤32K 字符（裁剪） | 阈值非 token；轮内累计无预算 |
| 感知层 | — | 当前模板无 body_status 占位符 ⇒ 0 | — | — | 指南「感知进提示词」当前**不成立**（证伪），仅默认模板回退时有 |
| 31 个调度任务 | 不适用 | 无对话窗口 | — | — | 不属对话会话 |

## 3. 已确认做对了、不得破坏的既有约束

- 消息 append-only、摘要独立存储（表里分离方向）；摘要版本历史可回看/恢复（summary_history）。
- 易变尾簇搬运（`YUNSHU_PROMPT_VOLATILE_TAIL`）与「不按档位切工具段」保持稳定前缀；实测缓存命中 91.3%。
- Spill/Pruner/图片 offload 覆盖所有工具调用（零摘要成本的那一层已有）。
- 空摘要守卫（空/合并空拒绝落盘，连续 3 次放弃本轮）。
- 压缩水位（1.10×）+ 按会话分桶（摘要/触发已按会话；仅最近消息窗口默认跨会话）。
- 工具结果不计入压缩触发（防止「一次大工具输出 = 一次压缩」）。
- 子代理隔离与 fork 上限、结果 JSON 契约。