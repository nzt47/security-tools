# Phase 4 验证与调参方案

> **2026-12-19 更新**：Owner 授权代裁后的量化目标、灰度与重开项见 `05_2026-12-19_授权代裁_量化目标与灰度.md`（本文件的「待确认」已由那份拍板）。

## 1. 基线/对照实验（复用现有设施，不另建框架）

- 分组：
  A 基线（不压缩；`CP_SUMMARY_SPEC` 不影响；可用回放/历史会话做离线对拍）。
  B 固定轮次（每 N 轮压，N=20/30）。
  C 阈值旧口径（`compress_threshold=0.8`，默认）。
  D 新减法阈值（`CP_CONTEXT_POLICY=on` + window_policy L1/L2）。
  E 混合信号（token+轮次+工具调用+边界/污染度；本仓库已实现判定，用于灰度）。
- 样本：从 `data/sessions/*/messages.jsonl` 里挑选 ≥ 20 轮或 ≥ 20k token 的会话（当前 83 个会话中 ≥10 轮的有若干；不足时用 PromptLab/回放造样本）。
- 指标（见 §2）按会话/任务汇总；先用离线回放统计 token 曲线与压缩次数，再小流量线上灰度。
- 工具：`scripts/handoff_snapshot.py`、`/api/context/status`（context_policy/compaction_metrics）、`/metrics`（yunshu_memory_compression_total）、LLM 监控缓存命中率、回放中心/PromptLab 试跑、`data/llm_monitor_last.json`。

## 2. 四个核心指标（埋点位置）

| 指标 | 定义 | 埋点/读法 | 现状 |
|---|---|---|---|
| 压缩频率 | 总轮次 / 压缩次数 | 事件 JSONL 的 ok+fail 计数；`compaction_metrics.summarize`；Prometheus `yunshu_memory_compression_total{compression_type,success}` | 已接线（新） |
| Token 节省率 | 1 − 摘要 tokens / 被替换正文 tokens | 事件 `before_tokens`/`summary_tokens`/`saved_ratio`；`summarize().token_savings` | 已接线（新） |
| 任务完成率 | 任务成功结束占比 | **【未知，需确认业务定义】** 暂可用代理：会话最后一条 assistant 非错误 + 用户未重复追问；子代理 self_eval verdict；feedback 正负 | 待定义 |
| 重复提问率 | 用户被迫重复信息的次数 | `compaction_metrics.repeat_question_rate()`（完全重复代理，保守下界） | 已提供代理（新） |

## 3. 负向回归清单（五个高频坑 + 云枢三条特有风险）

| 风险 | 用例/守卫 | 状态 |
|---|---|---|
| 摘要后丢原文索引 | 事件记录 before/summary tokens + 版本历史可回看；`ctx-keep` 保留路径/ID；`test_session_handoff::test_实体抽取/保留块` | ✅ |
| 压掉用户「记住」 | `extract_must_keep` + 摘要指令 MUST_KEEP + 确定性 `ctx-keep`；`test_summary_spec::test_默认规格含六项与状态卡`、`test_上下文...`；真机 probe | ✅（词形覆盖：记住/记一下/记下/不要忘/请记得/remember） |
| 压缩后不做记忆自检 | 未自动加探针（避免多一轮 LLM）；建议：压缩后可选让模型复述关键信息（PromptLab/CLI 验证） | ⏳设计 |
| 只压对话不压工具返回 | 工具结果不落 memory（不计压缩）；Spill 100KB + Pruner 32K 字符（`tools.call` 汇聚点）已覆盖；轮内累计预算未做 | ⚠️部分（登记） |
| 一次性压光历史 | 压缩只写摘要、不删消息；工作台历史按 token 预算保留尾部；编排器保留最近 20 条 | ✅ |
| 感知块破坏前缀缓存 | 当前模板无 body_status；F3-1 易变尾簇搬运；实测缓存命中 91.3%（30 条） | ✅（保持） |
| 压缩中断/进程重启会话语义恢复 | 消息 append-only + 摘要版本 + 原子写；事件 JSONL 持久；`test_summary_atomic`；看护拉起后 surface 重建 | ✅（两文件替换窗口见设计 §11） |
| 审计链因压缩断点 | 未改审计链（0 触点）；压缩事件另行落盘 | ✅（不触碰） |
| 工具调用配对 | `validate_tool_pairs` + `test_窗口策略::test_工具配对校验`；现有截断入口只作用在持久 user/assistant 消息 | ✅（防御） |

## 4. 上线与调参路径

1. **先观测**（已具备）：保持 `CP_CONTEXT_POLICY=off`，收集一周 compaction_metrics 与 Prometheus 计数，确认压缩频率/失败原因/节省率基线。
2. **L0 预算化**：先对 16K/32K 线运行 `CP_L0_TOOL_BUDGET=1`（或先 `CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW=1` 看 `prune_plan`），核对受保护工具不裁、工具可用性无回归，再全局开启。
3. **新阈值**：先 `CP_CONTEXT_POLICY=shadow` 看一周判定分布（多少轮会触发 l1/l2/l3），再对 engineering/knowledge 线小范围 `on`；观察 `saved_ratio` 与任务完成率代理。
4. 动态阈值：检查点可参考指南（0.7→0.85 试探）；本仓窗口策略把 O/C/S 固化公式，改比例需要改 `window_policy` 常量与单测，并更新文档。
5. **警惕看起来成功**：若 token 降了但完成率也降 → 先查 `ctx-keep` 是否含关键实体、摘要六项是否齐全（看 `unknowns` 与事件）、再调摘要规格/模型预算。
6. 观察周期：小流量 3–7 天 → 全量；每次开关变更记录到 `handoff_next`。

## 5. 待确认/待办（阻塞项排序）

1. **量化验收目标**（必须用户确认）：超限报错下降 X%、任务完成率提升 Y%、单任务成本下降 Z%。
2. 任务完成率/重复提问率的业务定义（当前只有代理指标）。
3. 是否开启 `CP_L0_TOOL_BUDGET=1` 与对哪些线；是否把新阈值设为默认（会提高压缩频率/成本）。
4. L3 自动换会话：是否要自动创建新会话并把 `render_handoff_text` 注入为第一条消息（需产品与 UI 决策）。
5. 压缩事件是否进审计链（当前遵守 0 断点，未接）。
6. 摘要 v2 在短历史下过长（saved_ratio 为负）：要加长度上限/按窗口收紧吗？（建议：短会话不走压缩、直接换会话）。

## 6. Owner 拍板（2026-12-14 22:2x）

1. 量化验收目标：暂不设三个数；先用现有代理观察 7 天（2026-12-14→2026-12-21），届时带基线再定。
2. 任务完成率 / 重复提问率：先用现有代理（见 §2）。
3. 灰度：先只开 `CP_CONTEXT_POLICY=shadow` 一周（只记录、行为不变）；`CP_L0_TOOL_BUDGET=0`、`on` 暂不动。
4. 其余维持现状：L3 自动换会话暂不做（保留 schema/CLI）；压缩事件暂不接审计链；
   摘要短历史暂不加长度上限（短会话走换会话）。
5. 观察数据：`/api/context/status.context_policy_shadow` 或 `data/maintenance/context_policy_shadow.jsonl`
   （`agent.context.policy_shadow.summarize()`）；真实压缩事件仍在 `context_compaction_events.jsonl`。
   注：shadow 只在「旧阈值未触发」的消息检查点记录（反映新策略会更早/额外触发多少），不是全部判定；
   同一会话新增消息各记一条（user+assistant 两条），维护线程重复检查不记。
6. 开关状态改走开关中心（`POST /api/cp/settings/CP_CONTEXT_POLICY`，A 级 hot；覆盖层可回滚），
   不手改 `.env`；重启后由 bootstrap 自动应用覆盖层（已真机验证）。
7. 代理已实现并测（2026-12-15）：`compaction_metrics.task_completion_proxy` + `repeat_question_rate`；
   基线：完成率 0.619（52/84 会话）、重复提问率 0.3484（193/554 条用户消息）、压缩事件 4 次（探针，
   平均 saved_ratio −3.8832）。只读一屏：`python scripts/audit/observation_report.py`；
   合成场景测试见 `tests/unit/test_observation_scenarios.py`。
