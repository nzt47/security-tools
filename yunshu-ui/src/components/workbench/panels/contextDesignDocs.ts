/**
 * 上下文监视器 · 设计文档索引（2026-12-15 Owner：多放几篇、介绍详细一点）
 * ------------------------------------------------------------------
 * 每篇都带：一句话定位 + 详细摘要 + 2-3 条要点；点击「在右坞打开」直接在右坞「文档」
 * 查看器里打开原文（DSH 方式），不在浏览器新标签里跳走。
 * 路径一律仓库相对路径（POST /api/filesystem/read 可读；文档存在性由右坞真实读取保证）。
 */
export interface ContextDesignDoc {
  path: string
  title: string
  tag: string
  summary: string
  points: string[]
}

export const CONTEXT_DESIGN_DOCS: ContextDesignDoc[] = [
  {
    path: 'docs/context_engineering/00_phase0_现状事实清单.md',
    title: 'Phase 0 · 现状事实清单',
    tag: '事实底座',
    summary:
      '重构前的实测勘探：会话任务有两条装配链路（工作台流式 / 编排器），系统提示、易变尾簇、工具集、历史预算、实测口径各自由谁决定；所有结论都带文件:行号证据。',
    points: [
      '两条入口的装配对比：工作台 /api/chat/stream 与编排器 /api/chat 各自怎么拼 system、tools、历史。',
      'L0 常驻开销实测：系统提示仅 236 tok，工具 schema 是单项大头；assistant / dev / harness 3 条线 L0 > 20%。',
      '压缩现状：只按 token 触发、摘要无硬清单、事件只在进程内、不进审计链；先把事实对齐再动刀。',
    ],
  },
  {
    path: 'docs/context_engineering/01_phase1_差距清单.md',
    title: 'Phase 1 · 差距清单',
    tag: '问题清单',
    summary:
      '对照上下文工程方法论列出 15 项差距并按严重度排序（Blocker / High / Medium / Low）：阈值拍百分比、缺多信号、无换会话交接、摘要无硬清单、L0 未预算化、轮内工具预算缺失、四个核心指标未接线等。',
    points: [
      '必查 15 项：每项写清现象、违反原则、证据、影响面、严重度，可直接当评审清单。',
      '按场景基线对比（工作台 engineering / assistant / knowledge / 编排器 / 分身 / 感知 / 调度）。',
      '「已确认做对、不得破坏」的约束：消息 append-only、易变尾簇、Spill/Pruner、空摘要守卫、水位 1.10×。',
    ],
  },
  {
    path: 'docs/context_engineering/02_phase2_设计.md',
    title: 'Phase 2 · 会话任务管理机制设计',
    tag: '设计主文',
    summary:
      '目标架构按会话生命周期展开：创建 → 每轮实测 token/信号 → L1/L2/L3/hard 处置 → 会话交接 → 旧会话归档；所有行为类开关默认关或 shadow。',
    points: [
      'L0 预算化：tool_budget_for_window(W)=clamp(0.18W,1536,20000)，复用现有 prune_tool_defs，受保护工具不裁。',
      'L0–L3 分层（常驻 / 任务状态卡 / 近期原文 / 冷数据）与五级处置流水线（Spill → Prune → Compaction → Rollover → hard）。',
      '阈值公式：L1=W−O−C−S、L2=W−O−S、L3=W−O、hard=W−1024，并给出 16K/32K/64K/128K 代入表。',
    ],
  },
  {
    path: 'docs/context_engineering/03_phase3_实施记录.md',
    title: 'Phase 3 · 实施记录',
    tag: '已落地',
    summary:
      '记录哪些模块已经真实落地：window_policy / l0_budget / compaction_metrics / session_handoff、摘要规格 v2 + 确定性 ctx-keep、空摘要 4000 兜底、原子写、/api/context/status 新字段；含回滚开关与未做边界。',
    points: [
      '新增模块与开关：CP_CONTEXT_POLICY=off/shadow/on、CP_CONTEXT_TURN_TRIGGER=30、CP_CONTEXT_TOOLCALL_TRIGGER=60、CP_L0_TOOL_BUDGET=0。',
      '既有设施改造：摘要六项硬清单 + 任务状态卡 + <!-- ctx-keep --> 保留块；压缩事件 JSONL 落盘 + Prometheus 指标。',
      '诚实边界：L3 自动换会话、审计链桥、轮内 40 轮累计预算尚未接（本面板会如实标出）。',
    ],
  },
  {
    path: 'docs/context_engineering/04_phase4_验证与调参方案.md',
    title: 'Phase 4 · 验证与调参方案',
    tag: '灰度与指标',
    summary:
      '基线/对照实验怎么分组、四个核心指标（压缩频率 / Token 节省率 / 任务完成率 / 重复提问率）定义与埋点、负向回归清单、上线与调参路径（先 shadow 再小范围 on），以及 Owner 2026-12-14 拍板。',
    points: [
      '观察数据在 /api/context/status.context_policy_shadow 与 context_compaction_events.jsonl；shadow 只记录旧阈值未触发的检查点。',
      'Owner 拍板：shadow 观察一周至 2026-12-21；CP_L0_TOOL_BUDGET=0、on 暂不动；L3 自动换会话暂不做。',
      '调参顺序：先观测 → 小窗口线开 L0 预算 → shadow 看判定分布 → 对 engineering/knowledge 小范围 on。',
    ],
  },
  {
    path: 'docs/closeout/上下文三旋钮口径与能力对齐_20261002.md',
    title: '上下文三旋钮：默认值、值域与生效口径',
    tag: '旋钮口径',
    summary:
      '把「最大 Token / 单次发送 / 单次回复」三个旋钮的代码默认、真机实际值与模型真实能力（1M 窗口 / 384K 输出）对齐；回答「为什么没几下就用完」以及哪些旋钮曾经是死旋钮。',
    points: [
      '三份数值互相打架的根源与修复：面板分母、真正组装窗口、回复硬编码上限。',
      '单次发送只告警不截断、单次回复受模型能力约束——面板滑块与后端口径逐项对照。',
      '模型能力参考：deepseek-flash context_window 1,048,576 / max_output_tokens 393,216 / effort low·high·max。',
    ],
  },
  {
    path: 'docs/handoff/会话预算与压缩_2026-11-05.md',
    title: '会话预算与自动压缩（实测）',
    tag: '实测笔记',
    summary:
      '实测真机会话的压缩触发不是界面写的 80%，而是 min(W×阈值, W−最大输出−余量)（当时算得 67.8%）；并记录 65% 换会话提醒脚本 session_budget_watch.py 的用法。',
    points: [
      '公式：floor(min(W × thresholdRatio, W − O − headroom))；80% 在 1M 窗口 + 256K 输出下不可达。',
      '「感觉压缩频繁」的来源：主要来自多次 compaction/prune 提示与多会话叠加，不是一次会话反复压。',
      '到 65% 换会话：先跑 handoff_snapshot.py 生成交接卡，新会话只读口径 + 最近 2 轮 + 交接卡。',
    ],
  },
  {
    path: 'docs/plan/2026-11-24-e0-2-context-spill-design.md',
    title: 'E0-2 · 大输出 Spill / read_spill 设计',
    tag: '工具结果',
    summary:
      '工具结果不再硬截断：在 tools.call 唯一汇聚点，单条结果超过阈值就落盘并返回 {spilled, locator, preview}，模型可用 read_spill 分段取回；含路径安全与生产者上限。',
    points: [
      '统一信封：{ok, spilled, locator, bytes, chars, tool, preview, hint}，ok 原样保留，下游/审批不受影响。',
      'read_spill 入参 locator/offset/limit（字符计），locator 只接受 ^spill:[0-9a-f]{16}$ 防止任意路径。',
      '与 Pruner（>32K 字符头 70/尾 30）配合：先落盘保住全文，再把预览交给模型。',
    ],
  },
  {
    path: 'docs/context_engineering/06_2026-12-19_L3换会话接线.md',
    title: 'L3 换会话接线（2026-12-19）+ 多信号判定（2026-12-26）',
    tag: '换会话',
    summary:
      '把 window_policy 的 l3_rollover 判定接成可执行链路：结构化交接 → 新会话 → 注入首条消息 → 旧会话 rollover_to 标记 → SSE rollover 事件 → 前端自动切到新会话（开关 CP_CONTEXT_ROLLOVER，默认 off）。2026-12-26 补记（§7）：按 Owner《压缩 vs 换新会话：决策逻辑》接入多信号判定（轮次/工具调用/污染度/任务边界/defer/摘要密度），并修复 L3 被水位早退/旧阈值抢先与压缩失败紧循环两个边界。',
    points: [
      '谁触发：CP_CONTEXT_ROLLOVER=on 且 CP_CONTEXT_POLICY=on 判出 l3_rollover（usage ≥ L3、污染度，或达到最低上下文比例的任务边界）；失败只记日志、不影响本轮回复。',
      '交接用 session_handoff 的确定性 schema（不调 LLM）；新会话沿用 line/agent/project/模型选择；旧会话只加标记、不删历史。',
      '2026-12-26 多信号：轮次≥30 / 工具调用≥60 → 至少 L1 压缩；污染度（连续失败≥3 或同工具失败≥3）→ L3 换会话；任务边界（goal 完成/切换、plan 批准）需窗口占用 ≥ CP_CONTEXT_TASK_BOUNDARY_MIN_RATIO（默认 0.30）才单独 L3，否则让位给压缩；检索命中/同错调试 defer 2 轮；摘要超 CP_SUMMARY_MAX_RATIO → summary_density 换会话；压缩失败退避+连续 3 次熔断。',
      '手动入口 POST /api/context/rollover；审计 context.rollover；控制台仍可用 CP_CONTEXT_ROLLOVER=off 回滚。',
    ],
  },
  {
    path: 'docs/context_engineering/08_2026-12-26_压缩vs换新会话决策逻辑与落地.md',
    title: '压缩 vs 换新会话：决策逻辑与云枢落地（2026-12-26）',
    tag: '决策逻辑',
    summary:
      'Owner 提供的《压缩 vs 换新会话：决策逻辑》：压缩看容量、新会话看连续性质量。判断依据不是剩余 token，而是「下一个决策还需要多少当前上下文、且是否仍然可信」；可操作次序为工具结果截断 → 选择性压缩 → Rollover Handoff。',
    points: [
      '三问：还依赖早期上下文吗？依赖→压缩，不依赖→换会话；上下文被污染？→换会话；摘要密度不划算？→换会话。',
      '多信号：token（L1/L2/L3 减法阈值）+ 轮次≥30 + 工具调用≥60 + 污染度（失败尝试/被推翻方案）+ 任务边界（子任务完成/切换目标；2026-12-30 起需窗口占用 ≥ CP_CONTEXT_TASK_BOUNDARY_MIN_RATIO，默认 0.30，小上下文只压缩不换会话）；连续调试同错、刚检索命中、前缀缓存命中时推迟压缩。',
      '云枢落地：window_policy.decide 统一判定；L3 先于水位早退/旧 0.8× 阈值；defer 不豁免 L3/hard；摘要超限标记 summary_density；失败退避/熔断；Rollover Handoff 带目标/验收/进度/决策/约束/实体/下一步/证据。',
    ],
  },
]
