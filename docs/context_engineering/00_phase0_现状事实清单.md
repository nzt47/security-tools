# Phase 0 现状事实清单（会话任务管理）

> 时间：2026-12-14 晚；代码树 `5d148f8bc`（服务树 `7931f7801`）。仅勘探不改代码。
> 所有断言带证据（文件:行号 或可复现命令/实测值）。测不了/没测的列入 §8。

## 1. 两条对话入口与装配链路

| 项 | 工作台流式（主 UI） | 编排器 `/api/chat` | 证据 |
|---|---|---|---|
| 入口 | `/api/chat/stream` → `plugins/chat.py::_workbench_real_stream` | `Orchestrator._call_llm` | plugins/chat.py:2133；agent/orchestrator/orchestrator.py:3442 |
| 系统提示 | `data/system_prompt.txt` 渲染（仅填 memory_context/tool_status/skill_instructions，其余槽位留空） | 同模板，但填 body_status/skill_instructions/memory_context/tool_status | plugins/chat.py:2065-2100；orchestrator.py:3591-3600 |
| 易变尾簇 | 检索/技能/时钟块拼到**最后一条用户消息**（不进 system 前缀）；开关 `YUNSHU_PROMPT_VOLATILE_TAIL` 默认开 | `split_volatile_tail` 在 `## 当前状态` / `## 记忆线索` 标记处切，尾簇作为最后一条消息 | plugins/chat.py:2485-2507；agent/system_prompt_manager.py:68,113-139；orchestrator.py:3809-3820 |
| 工具集 | 主线装配 `line_whitelist` → 并交互原语 → `get_tool_defs(whitelist)` → `prune_tool_defs` | 同源选择链 + schema pruner | plugins/chat.py:2540-2633；agent/lines/integration.py:153-173 |
| 历史装配 | `resolve_context_budget(窗口, overhead=系统+工具, max_output)` → `_select_within_budget` 从后往前按 token 保留 | `MemoryManager.get_context(token_limit=...)`：摘要 + 最近 20 条，超限丢最旧 | plugins/chat.py:2679-2728,1585-1614；memory/memory_manager.py:1069-1163,58 |
| 实测口径 | 每轮 `token_meter.record(prompt_tokens=系统+工具+历史, window, overhead, history)` | 每轮 orchestrator 记同一入口 | plugins/chat.py:2707-2721；orchestrator.py:3179-3182 |
| 输出上限 | `resolve_max_output_tokens(memory.per_message_recv_limit, model)`（配置优先/档位下限 8192·16384/硬顶 131072） | 同一函数 | agent/chat_limits.py:56-82 |

**窗口来源**：`agent/lines/context_window.py::resolve_window` 三级优先：运行时覆盖 > 主线档案 `context_window_tokens` > 内置默认 131072。
实测当前 `token_limit_source = line:engineering(65536)`（/api/context/status）。12 条线窗口：assistant 16384 / content,data,dev,digital_life,harness,ops,security 32768 / netops 49152 / engineering 65536 / recon 65536 / knowledge 131072。
配置默认：`MEMORY_TOKEN_LIMIT_DEFAULT=131072`、`compress_threshold=0.8`、`per_message_recv_limit=16384`、`per_message_send_limit=8192`（仅告警不截断）——config.py:148-154,176-184。

## 2. L0 常驻开销实测（tiktoken cl100k_base；可复现 `data/_phase0_probe3.py`）

组成：工作台系统提示渲染 236 tok（278 字符）+ 工具 schema（实测；无技能索引段、无调度清单、无传感器块）。
工具注册表内可下发 108 个（`_register_builtin_tools` 后脚本实测；运行卡片计 114 含插件/MCP）；全量 schema 27,215 tok（逐工具合计 27,337）。

| 主线 | 工具数 | 工具 schema tok | 窗口 tok | L0(系统+工具) 占窗口 | 备注 |
|---|---:|---:|---:|---:|---|
| assistant | 20 | 5,360 | 16,384 | **34.2%** | 超 20% 线 |
| dev | 24 | 7,237 | 32,768 | **22.8%** | 超 20% 线 |
| harness | 29 | 7,779 | 32,768 | **24.5%** | 超 20% 线 |
| engineering（当前） | 37 | 11,217 | 65,536 | 17.5% | 加人格技能 473 tok ⇒ 18.2% |
| security | 22 | 4,930 | 32,768 | 15.8% | |
| content | 20 | 4,550 | 32,768 | 14.6% | |
| data | 22 | 4,607 | 32,768 | 14.8% | |
| ops | 24 | 4,131 | 32,768 | 13.3% | |
| digital_life | 20 | 4,222 | 32,768 | 13.6% | |
| netops | 26 | 5,442 | 49,152 | 11.6% | |
| recon | 24 | 5,621 | 65,536 | 8.9% | |
| knowledge | 27 | 5,073 | 131,072 | 4.1% | |

- 最大单工具 schema：fan_out 1542 / delegate 1323 / git 629 / goal 587 / terminal 517 / run_orchestration_script 485 / todo_write 452 / run_lint 404（engineering 线）。
- 人格技能段（7 条 `_PERSONA_SKILL_IDS` 已启用）实测 470 字符 / 473 tok（DigitalLifePersonaMixin._build_skill_instructions）。
- 结论：**L0 不是 10K 量级，但工具是单项大头**；3 条线（assistant/dev/harness）已 >20%，assistant 达 34%。engineering 17.5%。
- 证据：`data/_phase0_probe3.py`（输出上表）；系统提示 tokens `data/_phase0_probe.py`；模板占位符 `data/_phase0_probe2.py`。

## 3. 传感器/感知数据是否进提示词

- 当前生产模板 `data/system_prompt.txt` 只含占位符 `{skill_instructions} {tool_status} {memory_context}`（实测），**没有 `{body_status}`/`{current_date}`/`{mode_name}`**；工作台渲染器与编排器 `.format()` 都传全，但模板缺失 ⇒ 传感器状态**当前不进提示词**（工作台 body_status 也传空）。
- 默认模板（agent/system_prompt_manager.py:34-50）与 digital_life.py:351-366 仍含 `{body_status}`，若用户换回默认模板，体感状态会进 system prompt；F3-1 的易变尾簇切割标记是 `\n\n## 当前状态`，会把该块搬到最后一条消息。
- 结论：【推断待验证 → 已证伪】1.2.5 #2「传感器数据每轮拼在系统提示尾部破坏缓存」在**当前生产模板下不成立**；但模板是可回退项，隐患保留。

## 4. 压缩现状（memory/）

| 事实 | 证据 |
|---|---|
| 触发 1：会话最近 200 条正文 token ≥ `token_limit*0.8`（工具结果 role=tool 或带 tool_call_id 单独计量、不计触发） | memory/memory_manager.py:813-856,688-718,33-35；summarizer.py:31-43 |
| 触发 2：token_meter 实测 prompt_tokens ≥ 窗口*0.8（水位需再长 1.10 倍） | memory/token_meter.py:141-176；memory_manager.py:858-873 |
| 触发 3：工具结果自身 ≥ token_limit 才触发（兜底） | memory_manager.py:839-842 |
| 仅 token 信号；**无**轮次/工具调用数/任务边界/污染度信号 | 全文件；`_should_compress_now` 无此类输入 |
| 压缩=摘要：`compress()`（默认策略「将以下对话总结为核心要点…」；首试 max_tokens 500，空则 2000 重试）+ `merge_summaries()`（max 600，一次额外 LLM 往返） | memory/summarizer.py:45-119 |
| 摘要保留清单：**无** F 节硬清单、无结构化实体、无「用户说记住」白名单；实测线上摘要 272–316 字符（仅核心结论/关键问题/关键决策/结论） | summarizer.py:16-22；data/summary_versions/b3d01c768c515b3f/index.json |
| 表里分离：压缩只写摘要（`storage.save_summary`），消息文件 `data/sessions/<id>/messages.jsonl` 不删 | memory_manager.py:447-673；agent/session_manager.py:4 |
| 摘要落盘**非原子**：先 write_text(summary) 再 write_text(version)，无 tmp+replace；中途崩溃会留下摘要与版本不一致 | memory/storage.py:211-241 |
| 后台压缩是独立线程（interval 60s），触发标记 `_need_compress` 单布尔 + `_pending_session` 单槽；同刻多会话触发只保留最后一个 | memory_manager.py:85-176,418,389-390,917-931 |
| 压缩事件环仅进程内存（重启即空），不落盘；`_note_compaction` 记 ok/reason/version/messages/used_prefix/trigger | agent/context/compaction_log.py:1-16；memory_manager.py:475-488 |
| 压缩进入 Prometheus 的钩子存在但**无调用方**（`business_metrics.record_memory_compression` 0 命中）⇒ `yunshu_memory_compression_total` 恒空 | agent/monitoring/business_metrics.py:240-250,1759-1770；全仓检索无调用点 |
| 压缩事件**不进审计链**（audit 检索无 memory_compress/compaction 写入点）；仅黑匣子 `memory_compress`（老文件 2026-07 后无新写入） | agent/audit/*.py 无命中；memory_data/blackbox/blackbox_001.jsonl 最后 2026-07-07 |
| 手动压缩：`POST /api/context/compress`；配置：`POST /api/context/config`；状态：`GET /api/context/status` | plugins/memory.py:205,595,656 |
| 复现摘要前缀复用：开关 `CP_COMPRESS_REUSE_CHAT_PREFIX`（默认关，实测命中 99.8% 时开启可省 81%） | memory_manager.py:529-543；.env 未开 |
| 摘要版本历史可回滚：`summary_versions` + restore 接口 | agent/context/summary_history.py；plugins/memory.py:467,559 |
| 触发检查线程：维护循环每轮对最近会话调 `_should_compress_now` 后置 `_need_compress` | agent/orchestrator/lifecycle_manager.py:895-922 |

## 5. 工具结果 Spill / Pruner（已有）

- Spill：`tools.call` 唯一汇聚点，结果 > 100KB 写 `agent/data/spill/<id>.txt`，回 `{spilled, locator, preview}`，`read_spill` 按 locator 分段取；`CP_SPILL_ENABLED`（agent/context/spill.py:1-32；agent/tools/__init__.py:796-818）。
- Pruner：spill 之后 > 32,000 字符保留头 70% + 尾 30%，默认开，可 `CP_TOOL_RESULT_PRUNER=0` 关（agent/context/tool_result_pruner.py:1-31；tools/__init__.py:825+）。
- 图片 offload：base64 先落盘为占位（tools/__init__.py:783-795）。
- 缺口：阈值按字节/字符（100KB/32K 字符），非 token；未按场景分级（L1 轻压缩未独立存在）。

## 6. 会话存储与交接/目标/待办

- 会话消息：`data/sessions/<id>/messages.jsonl`（append-only；SessionManager）——`agent/session_manager.py:4`。已实测 83 个会话有消息，合计 480,875 tokens；top3 会话 137,732 / 118,463 / 81,430 tokens（最大单条 14,128 tok）—— `data/_phase0_sessions.py`。
- 摘要存储：`data/summary_<token>.txt` + `.version.txt`，版本历史 `data/summary_versions/<token>/`（仅 1 个会话有 2 个版本 v105/106，均 manual）。
- 会话级目标：`agent/context/goal.py`（`data/goals/<sha256(sid)[:32]>/events.jsonl` append-only + state.json 投影）；计划模式 `agent/context/plan_mode.py`；待办 `todo_write` 工具（未查存储）。
- 运维交接：`agent/handoff/handoff_generator.py` + `scripts/handoff_snapshot.py` + `data/handoff_state.json`，语义是**部署/运维读数**（版本/pid/bundle/身份/未完成清单），非会话任务交接。
- `agent/context/summary_history.py` 的版本化模式（vN 文件 + index.json，保留 20 版，原子性 best-effort）可复用为会话交接存储。

## 7. 子代理、调度、缓存、指标

- 子代理：`agent/subagent/*` 独立上下文；`fork=true` 时把父会话最近 ≤6 轮（≤4000 字、单条 ≤1200 字，标注不可信）放 task_file metadata；最终只回 JSON 记录（status/summary/artifacts/self_eval/tool_calls）——`agent/subagent/fork_context.py:1-40`、`executor.py:223,354-372`。
- 调度：31 个调度是**代码内注册的 python_func/命令任务**（维护/周报/进化/备份等，scheduler_overrides 给出 20 个名字）；`data/scheduled_tasks.json` 为空 `{tasks:[],scheduler_tasks:[]}`。它们不是对话会话，不占上下文窗口（证据：`data/scheduler_overrides.json`、`agent/task_scheduler.py:6,354-370`）。
- prompt cache：`LLMInteraction.prompt_cache_hit_tokens / miss_tokens` 已有埋点（agent/llm_monitor.py:142-143,503-550）；最近 30 条记录命中 398,336 / 未命中 37,728 = **91.3%**（deepseek-flash，data/llm_monitor_last.json，`data/_phase0_llmmon.py`）。稳定前缀措施（易变尾簇搬运、工具段默认不分档）已生效。
- 四个核心指标现状：
  - 压缩频率：无（compaction_log 进程内计数，重启丢；summary_versions 仅手动 2 条；metrics 钩子未接线）。
  - Token 节省率：无（无压缩前后 token 记录）。
  - 任务完成率：无会话级定义与埋点（只有 feedback 点赞/点踩、子代理 self_eval）。
  - 重复提问率：无。
- 单位看板已有 `memory.compress` 探针（摘要大小/版本）——agent/monitoring/unit_probes.py:299,394。
- `/api/context/status` 已有：token_limit（生效 65536/来源 line:engineering）、configured 131072、compress_threshold 0.8、percentage（记忆窗口口径 12.9% 示例）、metered（实测，重启后 null）、context_breakdown（{}）、compression_trigger、compactions_recent、session_stats、legacy_pool（22 条 frozen）。

## 8. 未能确认（需后续/用户确认）

- 模型清单与各模型窗口/最大输出的权威表（仅从 config.py 注释与 llm_monitor 看到 deepseek-flash：context_window 1,048,576、max_output 393,216；其它通道未见配置表）。
- 压缩的真实时延/成本样本（最近无压缩发生；日志无「压缩完成」记录；黑匣子 7 月后停写）。
- 31 个调度任务的完整清单来源（scheduler_overrides 只覆盖 20 个名字）。
- 任务完成率/重复提问率的业务定义（须用户确认）与基线。
- 会话绑分身的语义取舍（session-agent-line-scope，P3）。