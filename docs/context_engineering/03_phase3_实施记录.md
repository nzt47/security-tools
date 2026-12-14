# Phase 3 实施记录（会话任务管理重构）

> 提交：`121cc344a`（主体）+ `567341455`（摘要预算/保留块真机修复）。
> 原则：复用现有设施；行为类开关默认关/可回滚；可观测与原子性默认开。

## 1. 新增模块（纯逻辑，带单测）

| 文件 | 作用 | 开关 |
|---|---|---|
| `agent/context/window_policy.py` | 减法阈值 `derive_policy(W, O)`：O_eff=clamp(cfg,1024,min(16384,W/4))，C=clamp(0.15W,4096,20000)，S=clamp(0.08W,2048,8192)，L1=W−O−C−S、L2=W−O−S、L3=W−O、hard=W−1024；`decide()` 多信号（token/轮次/工具调用/任务边界/污染度 + defer）；`validate_tool_pairs()` | `CP_CONTEXT_POLICY`=off(默认)/shadow/on；`CP_CONTEXT_TURN_TRIGGER`=30；`CP_CONTEXT_TOOLCALL_TRIGGER`=60 |
| `agent/context/l0_budget.py` | 工具 schema 预算 `tool_budget_for_window(W)=clamp(0.18W,1536,20000)`；`measure()` 输出 L0 组成/占比/超线/超预算 | `CP_L0_TOOL_BUDGET`=0(默认)/1（只在工作台 prune 调用传 budget_tokens） |
| `agent/context/compaction_metrics.py` | 压缩事件 JSONL（`data/maintenance/context_compaction_events.jsonl`）：ok/reason/trigger/messages/version/before_tokens/summary_tokens/saved_ratio/duration_ms/used_prefix；`summarize()` 压缩频率相关计数+节省率+失败原因；`repeat_question_rate()` 完全重复代理 | 始终开（best-effort；pytest 进程内无显式 root 不写，避免污染） |
| `agent/context/session_handoff.py` | 会话任务交接 schema（目标/验收/禁止/事实来源/进度/待办/决策/硬约束/实体/坑/下一步/pointers/recent_window/unknowns）+ validate + 版本化存储 `data/session_handoffs/<token>/vN.json`（vN+index，保留 20，原子写）+ 渲染 + `parse/apply_keep_block`（确定性保留块累积） | 仅模块/CLI，不自动触发 |
| `scripts/session_handoff_cli.py` | `--build/--show/--render`（确定性提取，不调模型，缺失字段列 unknowns） | — |

## 2. 既有设施改造（改/留）

- **摘要规格 v2**（`memory/summarizer.py`）：默认（`CP_SUMMARY_SPEC=1`）改为交接级六项硬清单 + `## 任务状态卡` JSON；`0` 回退旧一句式。前缀复用路径指令仍在最后一条消息（前缀不变）。
- **空摘要预算**：首试 500 → 2000 → **4000 兜底**（仅失败路径多一次）；合并旧摘要 600 → **2000 → 4000**。真机实测模型在 500/2000 也可能空。
- **确定性保留块**：`<!-- ctx-keep {...} -->` 在保存摘要前由代码合并（旧摘要既有块 + 本次 must_keep/实体）并替换追加。理由：真机实测合并摘要时模型会丢弃「任务状态卡」；指南要求关键细节结构化保留。
- **压缩可观测**：`_execute_compression` 的 `_note_compaction` 增写事件 + 调 `business_metrics.record_memory_compression(trigger, ok)`（此前 0 调用方）；`before_tokens`＝本次并入消息正文 token、`summary_tokens`＝保存前摘要 token。
- **触发策略**：`_should_compress_now` 末尾加 window_policy 判定（默认 off：逐字旧行为；shadow：只写 `_last_trigger_detail`；on：l1_light/l2_heavy 触发压缩）。l3_rollover 不在压缩器里执行（留给交接编排）。
- **原子写**：`memory/storage.py::save_summary` 改 `.tmp`+`os.replace`（正文与版本各自原子；两文件间窗口仍在，见设计 §11）。
- **L0 预算**：`plugins/chat.py` 的 `prune_tool_defs(...)` 在开关开启时传 `budget_tokens=tool_budget_for_window(窗口)` 与 `budget_order=_whitelist`（受保护工具不裁、账目进 `prune_plan`）。
- **状态接口**：`/api/context/status` 增只读字段 `context_policy`（窗口/模式/阈值）与 `compaction_metrics`（总次数/成功失败/节省率/失败原因）。
- **配置登记**：`agent/settings/registry.py` +5 个开关（692 specs 唯一）。

## 3. 真机验证（2026-12-14 20:3x–20:4x，服务树含全部改动）

- 部署 `5e8a89195`（新后端 pid 129560 / AdminWT / 冒烟 200×3）；重启后 `/api/context/status`：
  `context_policy = {window:65536, output_reserve:16384, compress_budget:9830, safety:5243, l1:34079, l2:43909, l3:49152, hard:64512, mode:off, turn_trigger:30, toolcall_trigger:60}`。
- 探针会话 `probe-shadow-ledger-1210` 手动压缩 3 次：
  1) `empty_summary`（8 条 / before 274 tok / duration 12.7s）；
  2) `merge_empty`（duration 14.2s）；
  3) 加 FINAL_RETRY 后 **ok=true**（v104→105，summary 1413 tok，26962ms）；
  4) 加确定性保留块后 **ok=true**（v105→106，summary 1263 tok，47186ms 含重试）。
- 事件 JSONL 逐条落盘；`/api/context/status?session_id=probe-...` 的 `compaction_metrics`：`total=4, ok=2, failed=2, failed_by_reason={empty_summary:1, merge_empty:1}`（随后 v106 事件亦在）。
- 摘要 v106 尾部确有 `<!-- ctx-keep {"must_keep": [], "entities": {"paths": ["C:\\Users\\Administrator\\agent\\AGENTS.md"], ...}} -->`（该会话消息无「记住」句，must_keep 为空是正确结果）。
- 观察（如实记录）：短历史（274 tok）下 spec-v2 摘要 1263 tok，`saved_ratio≈-3.6`（摘要比原文长）。这是「压缩后密度不划算」的真实案例——按指南应走换会话/收紧摘要；已进待调参项。

## 4. 测试

- 新增测试文件 7 个：`test_window_policy.py`、`test_context_l0_and_metrics.py`、`test_session_handoff.py`、`test_summary_spec.py`、`test_summary_atomic.py`、`test_context_compaction_wiring.py`；修改旧断言 2 处（摘要默认指令、保存摘要带保留块）。
- 已跑：新/相关 111 passed；扩展相关 203 passed（27 slow skip）；压缩 guard/spec/接线 64 passed；settings registry 151 passed / 5 failed（5 条均为**既有环境问题**：未跟踪 `.ci_watch*.py`、`agent/data/checkpoints`、`data/tool_definitions` 里未跟踪 YAML 引入的 env 名；与本次 keys 无关，CI 干净检出应通过）。

## 5. 本轮**未做**（诚实边界）

- L3 Rollover 的自动执行：未自动创建新会话/注入交接；只交付交接 schema/构建/版本化/渲染/CLI（需产品拍板：是否自动换会话、UI 入口）。
- 压缩事件写入审计链：未动 `agent/audit`（保护 0 断点承诺）；事件先落专用 JSONL。
- 前端展示/按钮（ContextManagerBar 等）：未改 UI，因此未触发 `ui:check` 门禁；新增状态字段后端已给。
- 后台压缩 `_pending_session` 单槽 → 按会话队列：未改（并发丢触发的风险已在设计 §11 登记）；仅做原子写与事件可观测。
- 轮内（单轮 40 次工具循环）LLM 上下文预算：未改（现有 spill 100KB/pruner 32K 字符仍生效；轮内累计预算列为下一批）。
- 会话窗口「最近消息按会话」开关 `CP_CONTEXT_WINDOW_SCOPED` 仍默认关（既有缺陷，未在本次改默认值以免行为突变；建议按设计 §13 打开）。
- 感知数据通道：现状已不进提示词，无需改动；默认模板回退风险已记录。

## 6. 回滚

- 摘要规格：`CP_SUMMARY_SPEC=0`（恢复旧一句式；保留块仍会写，若也想去掉需回滚代码）。
- 策略触发：`CP_CONTEXT_POLICY=off`（默认）。
- L0 预算：`CP_L0_TOOL_BUDGET=0`（默认）。
- 其余（事件/原子写/保留块/预算兜底）如需回滚：`git revert 567341455` / `121cc344a`。

## 7. CI（收口）

- 首次 CI（head `b3cce5dd7`，run `49289216754`）**failure**，JUnit 定位到两处均因本次改动：
  1) shard3：`test_summary_history.py` 断言摘要正文严格等于「压缩后的摘要」——现在保存前会确定性追加
     `<!-- ctx-keep -->` 保留块 ⇒ 改为 `startswith`；
  2) shard4：settings_registry 零缺口扫描把 `compaction_metrics` 里读 `PYTEST_CURRENT_TEST` 判成
     未登记的 env 读点 ⇒ 改为 `sys.modules.get('pytest')`（不读 env）。
- 修复提交 `e1d4d8a7c`；本地 summary 相关 18 文件 262 passed、prompt/status 相关 10 文件 121 passed。
- **run `49294875822`（head `e1d4d8a7c`）= success**（30 job / 0 failed）。
- 其后只有 docs（`[skip ci]`）；服务按 `origin/master` 最终部署对齐（见交接卡）。

## 8. 2026-12-14 22:2x 补记（Owner 拍板后）：shadow 判定落盘观测（`55b5f807e`）

- Owner 拍板先开 `CP_CONTEXT_POLICY=shadow` 一周（行为不变；至 2026-12-21）；`CP_L0_TOOL_BUDGET=0`、`on` 暂不动；
  L3 自动换会话 / 压缩事件进审计链 / 摘要短历史长度上限 三项维持现状。
- 发现原 shadow 只写进程内 `_last_trigger_detail`（会被维护线程/下一次判定覆盖）⇒ 新增 `agent/context/policy_shadow.py`：
  仅 shadow 且来自会话新增消息检查（`shadow_source="message"`）时追加 `data/maintenance/context_policy_shadow.jsonl`；
  `/api/context/status` 增 `context_policy_shadow` 只读汇总；on/off 不写；维护线程重复检查不写。
- 真机：部署 `55b5f807e`（pid 129980 / AdminWT / 冒烟 200×3 / bundle `index-BE1VD4qB.js`）；重启后 mode 仍 shadow；
  探针会话 `sess_20261214_222803_a8526064` 记 2 条 `none`（usage 9387，counted 16）；`compaction_metrics` 仍 0。
- 测试：`tests/unit/test_context_policy_shadow.py` 5 条；相关 18 + 51 passed。

