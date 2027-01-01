# 能力获取（会话与能力 → 能力 → 能力获取）

## 一句话
把外部能力（本机目录 / SKILL.md / zip / 文档 / 粘贴文本 / URL）走完**七站链路**，最后变成可审、可登记、可启用的技能草稿；另设「过程蒸馏」Tab，把内部知识/素材固化成 workflow / skill（2026-12-19 起「从记忆生成技能草稿」也并入过程蒸馏）。预览计划附 **能力卡 + 静态安全体检 + 对比裁决**（S3 万能能力转化器），上方「转换过程」把 8 步状态摊开。

## 设计目的（当初为什么这么设计）
- **页面只有按钮，没有路线图**：七站（入口材料 → 预览计划 → 重写校验 → 草稿 → 评审 → 登记 → 启用）跨了好几个面板，
  所以配了联机帮助把"哪几步自动、哪几步必须我点"讲清（自动 4 步 / 手动 3 步）。
- **判定只读、写盘要人点**：预览计划会做来源识别、L0/L1/L2 判定、去重与形态推荐，**不写任何文件**；
  真正的重写/登记/启用都要显式动作。
- **草稿不是能力**：上传的东西最后落到"草稿"，评审通过并登记后才进技能轨；这一步防止"吞进来就生效"。
- **资产层（2026-12-18）**：`.mjs`、`references/`、`examples/`、`assets/`、顶层 README 也随技能入库（`assets/` 相对路径，只存不执行）；`scripts/*.py` 仍是唯一可执行脚本口径。
- **万能能力转化器**：能力卡（运行时/资产/许可）、安全体检（静态正则，不执行）、对比裁决（新建草稿/合并/跳过/人工裁决/阻断）都是只读建议，不自动安装或启用。
 - **2026-12-19 重构**：①「从记忆生成技能草稿」从「能力获取」页签移到「过程蒸馏」页签（外部获取 vs 内部来源分家）；② 预览上方新增「转换过程」8 步时间线（读取 → 资产/能力卡 → 安全体检 → 对比裁决 → 形态 → 重写 → 草稿 → 登记/启用）；③ 结果卡片新增「登记」「登记并启用」一键盘（不用跳去转化评审）；④「2. 预览计划（只读）」「3. 确认落库（写草稿）」改名标清只读/写盘分工。
- **2026-12-20 商店发现**：「1. 选择来源」新增「商店发现」按钮 → ClawHub / GitHub 公开搜索（只读结果）→「选为 URL 来源」把 download_url 填回 URL 来源，仍走既有 preview → 安全体检 → 草稿 → 人工登记。搜索本身不下载、不安装。
- **2026-12-20 「转化评审」合并**：原「草稿评审」+「转化队列」两个 Tab 合为一个「转化评审」Tab。主列表改读统一作业台账 `jobs`（一行一个对象：标题 / 来源 / 形态 / 状态 / 安全 / 裁决 / 更新时间）：列表带搜索（标题 / id / 来源 / 裁决）与状态下拉（含计数）；点「打开详情」在抽屉里看安全体检、裁决、步骤绑定、AI 实现、**草稿正文预览（SKILL.md / CARD.md，只读）**并登记 / 合并 / 删除；候选行有「登记」「登记并启用」；已登记 →「启用」；归档放进「显示已归档」开关。草稿 manifest 只按 `job.source_ref` join 当详情，**状态以 job ledger 为准**（`/api/ingestion/drafts` 不再单独成 Tab 或主列表）。

## 能做什么
| 动作 | 入口 | 结果 / 副作用 |
|---|---|---|
| 选来源 | 「1. 选择来源」 | 只读扫描；自动探测**本机所有智能体**的用户级技能目录（claude / openclaw / trae / WorkBuddy / Cherry Studio / Qoder / 炉子 / CodeBuddy / Codex / Hermes / Doubao …，默认表 51 根，`INGEST_SCAN_ROOTS` 可覆盖）；「URL 来源」支持多行（每行一个）https 白名单链接下载后走同一 path 管线 |
| 批量多来源转化 | 商店发现勾多条 →「批量选为 URL 来源」；或「URL 来源」每行一个 →「批量生成草稿（N）」 | 逐条 preview（L2 自动重写）→ 每条约生成一份隔离草稿；不安装 / 不注册 / 不启用；单批 ≤20 条 |
| 预览计划 | 「预览计划」 | **只读**：判定 / 去重 / 推荐形态 + 能力卡 / 安全体检 / 转化裁决 |
| 重写 + 校验 | 仅 L2 需要，自动 | 产出可评审的草稿 |
| 转化评审 | 「转化评审」Tab（统一作业台账 jobs） | 一行一个对象：标题 / 来源 / 形态 / 状态 / 安全 / 裁决 / 更新时间；点「打开详情」抽屉：安全体检、裁决、步骤绑定、AI 实现、登记 / 合并 / 删除；候选行有 登记 / 登记并启用；已登记 → 启用；归档在「显示已归档」 |
| 登记 | 候选行的「登记」或详情抽屉的「登记」 | 走唯一端点 `/api/ingestion/drafts/<id>/register`（enable=false）；**启用是另一件事** |
| 启用 | 已登记 skill 行 / 详情抽屉的「启用」 | 走 `/api/skills-mgmt/transforms/enable`；文件轨 + 主轨双写；启用后模型才看得见 |
| 过程蒸馏 | 「过程蒸馏」Tab：query 或 paths | 调用 LLM 蒸馏，产出 workflow / skill；产物仍需到技能中心/工作流验收 |
| 转换过程 | 预览后的「转换过程」8 步时间线 | 只读：每步状态（完成/待进行/需处理/已阻断/跳过）一眼可见 |
| 结果卡片一键登记 | 「4. 结果」的「登记」/「登记并启用」 | 用 commit 返回的 draft_id 直接调 /api/ingestion/drafts/<id>/register；启用后模型即可调用 |
| 从记忆生成技能草稿 | 「过程蒸馏」Tab 下方 | 聚类最近记忆 → 质量闸 → 草稿（2026-12-19 从能力获取页签移入） |

## 操作指南
1. 先选来源（能自动探测就勾选，探测失败可手输路径）。
2. 点「预览计划」，看判定、去重、能力卡、安全体检与转化裁决——**这一步不改任何东西**。不知道来源 URL 时点「商店发现」搜关键词（ClawHub / GitHub）；选中结果的 download_url 会填进「URL 来源」，再预览。可勾选多条 →「批量选为 URL 来源」一次填进（每行一个），再点「批量生成草稿（N）」；也可直接在「URL 来源」里每行填一个链接（去重后 ≤20 条/批）。多行时「预览第 1 条」只看第一条。
   网上商店：下载 URL 必须是 https 且域名在 `CP_INGEST_URL_ALLOWLIST` 白名单（默认 GitHub / ClawHub / skills.sh / claudeskills.info / claudemarketplaces.com / claudemarket.ai / skillsmp.com / smithery.ai / glama.ai / mcp.so；SSRF 守卫叠加；上限 25MB）。
3. 按提示补材料或直接生成草稿；L2 会多一步重写 + 校验。
4. 草稿生成后可在「4. 结果」直接点「登记」或「登记并启用」；也可以去「转化评审」：在统一作业列表打开详情 → 看安全体检 / 裁决 → 登记 → 启用。
5. 想少点几下：批量提交 + 直通；仍建议逐条看判定，别把重复能力再吞一份。作业列表默认不含已归档；要看 / 找回 / 彻底删除，勾「显示已归档」。
6. 内部知识/素材要固化成能力：切「过程蒸馏」Tab → 填 query 或 paths（至少一个）→ 开始蒸馏 → 到技能中心/工作流验收；同页签下方「从记忆生成技能草稿」可从最近记忆聚类生成草稿。
7. 历史草稿没有对应 job 行的：`python scripts/backfill_draft_jobs.py`（只列候选）/ `--apply`（补账，幂等；只补缺不改已有 job）。不补账会出现「草稿目录在，但主列表看不到」。

## 边界与注意
- 预览计划只读；**没点"登记/启用"就不算入库**。
 - 「2. 预览计划（只读）」只算不写；「3. 确认落库（写草稿）」是唯一写盘口（写进隔离草稿）。草稿生成后「4. 结果」里的「登记并启用」要再确认一次，调用 `/api/ingestion/drafts/<draft_id>/register`；blocked 草稿仍被后端拒绝。
- 草稿与已启用技能是两种状态；启用会同时写文件轨与主轨。
- 草稿 manifest 持久化 `security` / `conversion` / `capability_card`；转化评审行只读 join 显示安全等级与转化裁决（job ledger 的 status 才是状态）。`security.blocked` 的草稿「登记」「登记并启用」禁用且后端 `register_draft` 同样拒绝（先修 critical 项）。
- **状态以 job ledger 为准**：2026-12-20 实测历史 manifest 的 status 可能滞后（3 条 job enabled 但 manifest 仍 draft；archived 同理）；列表不会按 manifest 改状态。缺 job 的旧 draft 由 `scripts/backfill_draft_jobs.py --apply` 补过 2 条（learning 1 / ingestion 1）。
- 旧的「草稿评审」（含 /api/skills-mgmt/queue 的审核/放行）与「转化队列」两 Tab 已合为一个「转化评审」；`?tab=queue` 旧深链归一为 `tab=review`。
- **2026-12-21 草稿登记增强（技能载荷随技能入库）**：`write_skill_draft` 现在把适配器收集的 `scripts/*.py` 写到草稿 `scripts/`、把资产层（`references/`、`examples/`、`assets/`、`scripts/` 非 `.py`、顶层 README/LICENSE 等）写到草稿 `assets/`；`register_skill` 登记时原样搬进 `data/skills_repo/<id>/scripts/`（可执行，走 skill_script_run）与 `data/skills_repo/<id>/assets/`（只存不执行；上限 200 文件 / 单文件 5MB / 合计 20MB；相对路径防穿越）；重新登记会先清旧 `scripts/` / `assets/`。旧草稿没有这两个目录时维持只落 `skill.md` + `CARD.md`。
- 来源脚本不会被本页执行（只做识别与摘录）。
- 资产层里的 `.mjs` 等只是参考文件：云枢当前不执行非 `.py` 脚本（需要另期 Node 运行时+沙箱）。
- 商店发现只做公开搜索，返回的是条目元数据与待下载 URL；不信任商店的官方/可安装标记，仍须 preview 的静态安全体检 + 人工确认（不自动安装）。
- **2026-12-20 本机来源=所有智能体**：默认扫描根覆盖本机所有智能体的**用户级**技能目录 —— 除 claude / openclaw / trae，还包括 WorkBuddy（`~/.workbuddy/skills`）、Cherry Studio（`%APPDATA%/CherryStudio/Data/Skills`）、Qoder（`~/.qoder/skills`）、炉子（`~/.luzi/staging/imports`）、CodeBuddy / Codex / Windsurf / Hermes / Doubao / LobsterAI 等（全表见 `agent/ingestion/sources.py::_DEFAULT_SPECS`）。只扫直接子项；marketplace / 备份 / 项目级目录不扫；`INGEST_SCAN_ROOTS` 可整体覆盖。候选必须能看到 SKILL.md 等可预览标记才 `previewable`；缺失根如实标「不存在」。
- **2026-12-20 批量多来源**：商店发现可勾选多条 →「批量选为 URL 来源」一次填进 URL 来源（每行一个）；URL 来源是多行文本框 →「批量生成草稿（N）」逐条 preview（L2 自动重写）→ 只落草稿（不安装 / 不注册 / 不启用）。单批最多 20 条（去重后），超出只处理前 20 条并有提示。
- 安全体检只做静态正则扫描，**不等于安全认证**；`critical` 的 conversion=blocked 会禁用生成草稿按钮（仍需人工先修）；`error/warn` 供人工复核。
- URL 下载经 http_client + SSRF 守卫，缓存在 `data/ingestion/downloads/<hash>/`；同一 URL 复用缓存。白名单可用环境变量 `CP_INGEST_URL_ALLOWLIST` 调整（逗号分隔，只加可信域名）。
- 过程蒸馏会调用 LLM、可能耗时；paths 必须真实可读，产物固化后仍需人工验收，不等于已上线。

## 相关
- 前端：`yunshu-ui/src/pages/hub/ingestion/index.tsx`、统一转化评审 `ReviewPanel.tsx`、商店发现 `components/StoreSearchDialog.tsx`、过程蒸馏 `DistillPanel.tsx`、联机帮助 `components/IngestionHelp.tsx`
- 后端：`agent/ingestion/store_search.py`、`agent/ingestion/remote.py`；草稿/登记 `agent/ingestion/drafts.py`（`_write_skill_payload` / `safe_asset_rel`）、`agent/ingestion/register_draft.py`（`_copy_skill_payload`）
- 接口：`/api/skills-mgmt/*`、`/api/ingestion/*`
