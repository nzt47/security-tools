# 提示词影响因素全面评估与重构（2026-12-17）

基线：`f2d1ccd55`（仅 docs，生产代码 `127341aff`）。审计入口：`yunshu-ui/src/lib/promptFactors.ts`、`yunshu-ui/src/stores/usePromptLabStore.ts`、`yunshu-ui/src/pages/prompt-lab/`、`plugins/chat.py::api_prompt_lab_llm_preview`、`plugins/status.py::PersonalityManager`、`agent/digital_life_persona.py`、`agent/orchestrator/orchestrator.py`。

## 1. 结论摘要

- 旧页面把 **21 个默认因素**混在同一层级：其中只有一部分会改变默认「云枢默认 LLM」试跑的请求；多个只是把数字写进试跑文本、只画自评雷达、或只写后端存档。
- **最重的问题**：默认试跑路径把前端 `llm.model` 默认值 `gpt-4o-mini` 传给后端，盖掉服务端配置的模型。2026-12-17 19:4x 线上最小实测（`maxTokens=16`）返回 **502 LLMServiceError**；同载荷去掉 `model` 后返回 `deepseek-flash`。把 `model` 留空 + `maxTokens=128` 实测 HTTP 200、returns "OK"、约 650ms。→ 这解释了为什么“试跑”可能一直失败。
- 默认后端路径只把 `maxTokens` 传给 `LLMService.chat`，**`temperature` / `top_p` 被忽略**；只有“高级：自定义接口”直连才发这两项。
- **效果评估雷达是自评**：`radarData()` 只是把用户拖的 relevance / creativity / accuracy 读出来，coherence / completeness 由其它滑块算术推导；它不看模型输出，也不是测量。`context_completeness` 只进这个雷达，不进任何请求。
- **自定义因素从未生效**：旧 `buildPrompt(values)` 只有 values、不接收自定义定义；自定义项只存 localStorage/导出。且 hydrate 时 `sanitizeValues` 只白名单默认因素，**自定义值刷新后还会被丢掉**（只剩定义、值回默认）。
- `history_len` 只是往试跑文本写“携带最近 N 轮对话”，后端 `LLMService.chat` 实际只有 `[{"role":"user","content":prompt}]`，**没有历史**。
- **人格 6 维从未接到线上提示词**；同时交接卡“persona 模块未安装”的旧描述不准确：本机 `importlib.util.find_spec('persona')` 返回模块（`C:\Users\Administrator\agent\persona`，tracked），但运行期日志明确 v2_persona 请求=False、实际=False，身份提示词配置已无 persona 节且列为 OBSOLETE。旧 PersonaInjector 即使启用也读自己的 PersonaModel.layer2（默认 0.3/0.2/0.7/0.6/0.1/0.4），**不读 `/api/personality` 的 custom_params**；`PersonalityManager` 的 data/personality.json 只被 `/api/personality*` 和 `/api/status/config` 读写，无提示词消费者。
- 效果大小的结论边界：本次做的是**链路级、确定性**的评估与修复（变量是否到达 user 消息 / 请求参数 / 仅存档）。没有现成任务集与评分标准，未做“回答质量 A/B”的收益声明；旧自评雷达不能作为效果证据。

## 2. 旧默认因素逐项表（基线 f2d1ccd55）

| 旧因素（id） | 旧版是否真的发生作用 | 旧链路 / 证据 | 效果 / 副作用 | 重构处理 |
|---|---|---|---|---|
| 指令明确性 `clarity` | 是，但只把 `70/100` 数字写进试跑 user 文本 | `buildPrompt` 任务段“指令明确度”；不是参数、不是评估 | 数字本身不保证更明确；无数值验收 | **删除** |
| 上下文完整性 `context_completeness` | 否 | 只有 `radarData` 的 completeness；`buildPrompt` 从未使用 | 误以为在改上下文 | **删除** |
| 任务描述清晰度 `task_clarity` | 是，但只写 `75/100` 数字；另进雷达 | `buildPrompt` 任务段 + radarData | 同上；自评不是测量 | **删除** |
| 用词精准度 `word_precision` | 是，只写数字；另进雷达连贯性 | `buildPrompt` + radarData | 同上 | **删除** |
| 句式复杂度 `sentence_complexity` | 是，只写数字；另进雷达 | `buildPrompt` + radarData（反向） | 同上 | **删除** |
| 专业术语使用 `terminology` | 否（旧 buildPrompt 完全没用该 select） | 只有因素定义/存储/导出 | 三档选完与试跑无关 | **保留并接线**：三档各生成一句「术语要求」 |
| 历史对话长度 `history_len` | 否（只是文字声称）；没有实际历史消息 | `buildPrompt` 写“携带最近 N 轮”；后端只发一条 user | 反而诱导模型以为有历史；长上下文/缓存都不涉及 | **删除** |
| 角色设定 `role_setting` | 是（仅试跑 user 文本的「角色」段） | `buildPrompt` 读 strOf → `## 角色` | 不改线上身份提示词 | **保留**（描述改准） |
| 背景信息注入 `background_inject` | 是（仅试跑 user 文本的固定背景段） | `buildPrompt` 读 boolOf | 固定一句话，用户不可编；不是线上注入 | **保留**（描述改准） |
| 温度系数 `temperature` | 部分：自定义直连生效；默认后端忽略 | 后端只读 maxTokens，没把 temperature 传 `LLMService.chat` | 两个入口行为不同 | **修通**：后端校验并传 temperature；默认与直连都带 |
| Top-P `top_p` | 部分：自定义直连生效；默认后端忽略 | 同上；后端没有 topP 入参/透传 | 同上 | **修通**：后端校验 0–1 后经 `extra_body={"top_p":…}` 传 |
| 最大输出长度 `max_tokens` | 是（两条路径） | 后端 `max_tokens=int(data...)`；直连 `max_tokens` | 过小会截断、推理模型还要思考 token；原实现 `or 1024` 会把 0 吞成 1024 | **保留**；修 0 越界 400，范围 1–32768 |
| 相关性评分 `relevance` | 否 | 仅 radarData → RadarChart | 只是用户自填，不是模型评估 | **删除** |
| 创造性指数 `creativity` | 否 | 仅 radarData → RadarChart | 同上 | **删除** |
| 事实准确性 `accuracy` | 否 | 仅 radarData → RadarChart | 同上 | **删除** |
| 人格·语气 `personality.tone` | 否（仅旧 /api/personality 存档） | 滑块 → 防抖 400ms → data/personality.json；全仓无提示词消费者 | 当前线上不读 | **改接试跑**：渲染为「表达风格」0.xx（0=正式，1=随意） |
| 人格·情感 `personality.emotion` | 否（同上） | 同上 | 同上 | **改接试跑** 0.xx（0=克制，1=丰富） |
| 人格·简练 `personality.conciseness` | 否（同上） | 同上 | 同上 | **改接试跑** 0.xx（0=详细，1=简洁） |
| 人格·主动 `personality.initiative` | 否（同上） | 同上 | 同上 | **改接试跑** 0.xx（0=被动，1=主动） |
| 人格·幽默 `personality.humor` | 否（同上） | 同上 | 同上 | **改接试跑** 0.xx（0=严肃，1=幽默） |
| 人格·同理心 `personality.empathy` | 否（同上） | 同上 | 同上 | **改接试跑** 0.xx（0=理性，1=感性） |

> 旧人格六维即使“全部为 1”也只在 `data/personality.json` 的 custom_params 里；旧 PersonaInjector 读取的是另一个 PersonaModel。上表“否”指线上和旧试跑均不受影响；“改接试跑”是 Owner 2026-12-17 在 ask_user_question 拍板的方案。

## 3. 非默认因素 / 周边操作逐项表

| 项 | 旧版行为 | 结论 / 本次处理 |
|---|---|---|
| 自定义因素（任意控件、任意名称） | 只 localStorage/导出；旧 buildPrompt 不接受 customFactors；hydrate 又只认默认 id ⇒ 值刷新丢失 | **旧版是假开关**。现 `buildPrompt(values, customFactors)` 追加「## 自定义补充 / - 名称：当前值」，并修 hydrate 保留自定义值；统一归 prompt 分类，旧分类自动迁移。表单不再允许伪造 model/personality 分类。 |
| 人格预设（温和助人型/专业顾问型/幽默风趣型） | `POST /api/personality/profile` 改存档 + 回填滑块；不影响提示词 | 保留（仍走原接口），现在回填的值会更新试跑提示词。仍只影响试跑；旧存档同步仍在但无线上消费者。 |
| 人格重置 | `POST /api/personality/reset`（gentle_helper） | 保留；与上同。 |
| 页头「重置」 | `resetValues()` 只设 `{...DEFAULT_VALUES}`，会丢失自定义值，清除其显示 | 修为全部默认 + 自定义各自 defaultValue；保留。 |
| 「跑一次看效果」默认模型 | 前端传 `llm.model` 默认 `gpt-4o-mini`；端点用它盖掉 .env | **实测 502**。现后端路径不传 model（用服务端 .env 当前配置），模型输入框仅高级自定义接口显示。 |
| 「真实模型」试跑 | `POST /api/prompt-lab/llm-preview` → `LLMService.chat([user], system_prompt, max_tokens)` | 保留，是真调模型、会消耗 token；现响应带实际 model/provider/temperature/topP/maxTokens/elapsedMs。 |
| 「效果评估」雷达 | 自填分数画五边形，不是模型输出评估 | **删除** RadarChart.tsx / 样式 / radarData / 对应测试。替换为「本次试跑读数（非质量评分）」：返回模型、客户端端到端耗时、输出字符、输出 token 估算（有结果后才显示）。 |
| Token「预算（各节声明值 · 非实测）」 | 实际 `estimateTokens(systemTemplate)+estimateTokens(prompt)`，不含 tools/历史/推理；文案还写旧的 7.6k/130/97% 数字与“各节声明预算” | 改称「Token 估算（启发式 · 非实测）」，写明 CJK≈0.7 tok/字、其余≈4 字符/tok、不含 tools/运行时注入/推理/不是 usage/不能判断费用或缓存；删旧数字。 |
| 缓存提示 | 旧文案写“缓存命中率 ~97%”和旧 token 数字 | 删除（随上线身份提示词重构已过时）；本页试跑不读 provider cache，不能拿估算判断命中。 |
| JSON/CSV 导出 | 实际下载；JSON 文案说“可再导入”但全仓无导入实现 | 导出保留；文案改为“当前没有导入功能”；JSON app 名改为云枢 · 提示词影响因素，version 4，新增 scope 与 factors[].scope。 |
| contextWindow 窗口值 | 只影响占比估算 | 保留并明确是“你填的窗口值”，不是模型真实窗口/用量。 |
| 身份提示词两处旧 Persona 文案 | 旧 PreviewPanel 说明仍把 Persona 列为运行期注入 | 删除 Persona 的说法（该节已经不存在）。 |

## 4. 重构后的确定性契约

- 三类：`prompt`（提示词内容）/ `model`（模型参数）/ `personality`（人格风格，仅试跑）。
- 默认 13 项：`role_setting`、`task_instruction`（新增）、`background_inject`、`terminology`、`temperature`、`top_p`、`max_tokens` + 6 个 `personality.*`。
- `buildPrompt` 的段落：角色 → 背景 → 任务 → 术语要求 → 表达风格（人格六维）→ 自定义补充。温度/Top-P/max_tokens **不再**写进 prompt 文本，而是真实请求参数；UI 的「本次请求参数」另列。
- `personalityStyleText` 每个维度都带两位小数与两端语义（0/1），因此任何一维数值改变都会改变文本；不再依赖 persona 节或 PersonaInjector。
- 旧 localStorage 的 `values` 键仍按 id 读；删掉的因素 id 被 `sanitizeValues` 忽略。`yunshu:prompt-lab:v1` 键名、`factors` tab id、`readPromptLabDeepLink` 的参数与 tab 存储值不变。
- 提示词页面显示名：`提示词影响因素`（旧名只在历史交接/审计记录中保留）；页头仍是整页的「提示词实验室」，另有身份提示词 / LLM 通信监控两个 Tab。

## 5. 验证

- 本地前端三文件（promptLab / promptLabRequirements / personalityFactors）：**3 files / 28 tests passed**（新增页面级断言：作用范围、无雷达、无旧假因素、试跑发 temperature=0.7/topP=0.9/maxTokens=2048 且不带 model、显示真实读数）。
- 新增 `yunshu-ui/src/stores/usePromptLabStore.test.ts`：**2 passed**（hydrate 保留自定义值并把旧分类迁到 prompt；resetValues 回到自定义默认值且保留定义）。
- 后端新增 `tests/unit/test_prompt_lab_preview_params.py`：**3 passed**（温度/topP/maxTokens 实际到 LLMService.chat，extra_body 透传 top_p；model 留空用服务端配置；越界参数 400 且不调用上游）。
- 受影响后端测试（c6 预览异常、信封 batch8、prompt 节契约、新试跑参数）：**50 passed**；删除 RadarChart 后可达性报告重派生（source 369 / reachable 361 / pages 112 / 不可达 0），`test_shard_time_weights.py + test_ui_reachability.py` **25 passed**。
- 完整前端套件（加 store 测试之前）**257 files / 1978 tests passed**；`npm run build` 成功。
- `cd yunshu-ui && npm run ui:check` 通过（tsc + eslint + guard 26 tests + 量具 + 页面说明门禁 + 术语守卫）。

## 6. CI / 部署 / 真机

- 首轮 CI `50048116364`（head `edf1711d1`）30 job 中仅 Shard 1 ubuntu/windows 失败，同一处 `test_context_limits_alignment::test_对话链路无写死的输出上限字面量` 报 `chat.py: _max_tokens = 1024`。根因是本次新端点缺省 maxTokens 写了字面量，与改动直接相关；26 job success、2 fail。
- 修复 `2c7ce4684`：缺省改为 `_resolve_stream_max_tokens(_preview_model)`（工作台同一口径：配置优先+模型启发式+硬上限），显式 maxTokens 仍 1–32768 校验；新增测试断言缺省确实走 resolver 并传给 LLMService.chat。本地 `test_context_limits_alignment + test_prompt_lab_preview_params` 28 passed；相关四文件再跑 50 passed。
- 修复后 CI run `50053413846`（head `2c7ce4684`，12:31:22Z 触发，13:01:49Z 完成，30m27s）= **success 30 job / 0 failed**。bot 追加 docs(ci) `fb26f9a91`（仅 `docs/dashboards/ci_health_dashboard.md` 一行）。
- 部署：`python scripts/deploy_workbench.py --smoke`（21:03 完成）—— 前端重建 `index-CsFuSkyG.js`、新后端 pid 12960、运行身份 `DESKTOP-CN00D5I\AdminWT`、`/api/health` `/api/version` `/chat` 均 200、看护 Ready（AdminWT/S4U/Highest）、身份守卫无告警；服务三处一致 `fb26f9a91 / fb26f9a91`。部署后 21:06 交接卡确认 bundle `index-CsFuSkyG.js`、pid 12960、open 仍 15（收口 handoff_next 后 14）。
- 真机 API（部署后）：POST 带 `temperature=0.2, topP=0.8, maxTokens=128`（不传 model）→ HTTP 200、code 200、text `OK`、model `deepseek-flash`、provider `deepseek`、回显 temperature 0.2 / topP 0.8 / maxTokens 128、elapsedMs 为非负 int；`temperature=3` → HTTP 400、message「temperature 必须是 0–2 之间的数字」。
- 真机 UI（Headless Edge 1440，独立 profile，截图在 `.ui_shots/PROMPT_FACTORS_1217_before_trial_1440.png` 与 `..._after_trial_1440.png`，未跟踪证据）：h1=提示词实验室；tabs 精确为 `提示词影响因素 / 身份提示词 / LLM 通信监控`；正文 oldNameInBody=false；分类=提示词内容 / 模型参数 / 人格风格（仅试跑）；13 个 factorNames 与默认集一致；hasRadar=false；作用范围提示存在。点「跑一次看效果」真返回 `OK`，读数 `deepseek-flash · deepseek` / 客户端端到端耗时 1,068 ms / 输出 2 字符 / 输出 token 估算 ~1；无错误。
- open：`prompt-lab-factors-refactor-1217` → done，open 15 → 14。
