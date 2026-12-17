# 顶栏 / 会话任务按钮改到与右坞同款（2026-12-18 00:37）

## Owner 更正

> 将会话按钮和字体改到同右坞一样就可以了
> 顶栏也一样

即：**12-17 做的 28/12（会话）和 32/12/14（顶栏）偏大，改为右坞 `Tabs variant="pill" size="xs"` 的档**。

## 右坞基准（Headless Edge 1440×1000 实测）

- 右坞标签（编辑器/文档/子代理/浏览器/终端）：`Tabs variant="pill" size="xs"` → **25px 高 / 10px 字 / 11px 图标 / 左右 8px / 上下 4px / gap 6**（`px-2 py-1 text-micro`，border 1px + 行高 15 = 25）。
- 右坞内更低层的「命令/实时活动/交互」是另一个 24/10 小档，不作为本次按钮基准；依据是 Owner 指的右坞顶部标签。

## 修改（提交 `0e833e2cf`）

- `Button.size="toolbar"`: 28/12/px4/gap4 → **`h-[25px] rounded-control px-1.5 text-micro gap-1.5`**。25px 高、10px 字、图标 11px、gap6；左右 6px（比右坞 px-2 少 2px，沿用上一条 Owner「背板调窄一点」并把 1440 的顶排保住）。没有用回 `xs`（24 高）。
- `Button.size="icon-toolbar"`: 25×25；用于顶栏纯图标开关/设置/历史/主题和发送。
- 顶栏所有按钮改 `toolbar` / `icon-toolbar`（不再用 32px 的 sm/icon），图标 14→11：面板开关、设置、主题、观测摘要历史、LLM 设置、API 令牌、报警器、重置布局、服务不可达/重连/恢复。LLM 禁用时段 Switch 的 16px 轨道保留（开关控件，非 button）。
- 会话任务所有顶层触发器：`icon 12→11`（智能体/主线/子代理/后台任务/更多/分享/模式/权限/细节/外观/模型/推理/轮次/思考/工具/计划）；顶排容器 gap 4→6。
- `.wb-vote`（附件/语音/消息反馈/引用）28→25；发送按钮 25；合计所有主区按钮与右坞等高。
- 发现并修复：若 toolbar 用 `py-1` 自适应高度，内部计数 `Badge`（21px 高）会把「思考 / 工具 / 轮次 / 报警器」撑到 **31/32**。改为 `h-[25px]` 定高（flex items-center）后，这四个带 Badge 按钮都回归 25px，与其余一致。
- 其它：无更改，上下文监视折叠条/内嵌展开 diff 的专用微控件不动。

## 最终实测（本地 Vite 5197，1440×1000，`UI_SIZES_1218_rightdock_1440.png`）

- 顶栏：导航25/图标11、右栏25、LLM设置25、观测历史25、API令牌25/字10/图标11、主题25、设置25、报警器25/字10/图标11、重置布局25/字10/图标11；LLM switch 16 保留。全部顶栏有文字按钮 10px。
- 右坞标签基准：编辑器/文档/子代理/浏览器/终端 = 25/字10/图标11（`编辑器` 65×25）。
- 会话顶部：智能体 104×25、主线 124×25、子代理 97×25、后台任务 71×25、更多 51×25、分享 51×25（左起 474，右到 1002，总跨 528，完整不溢出）；思考/工具/模式/权限/轮次/细节/外观 全部25/字10/图标11。
- 输入区：计划25/字10/图标11、模型25/字10/图标11、推理等级25/字10/图标11、发送25×25、附件/语音25×25、消息反馈/引用25×25；均与顶栏/右坞同高。`wb-vote` 之前 28 → 25。
- 唯一未跟25的可见主区按钮：上下文监视折叠条（24/10 的大摘要条）与内嵌展开 diff 等专用控件，不属于这次「按钮/字体对齐右坞」的主工具条。

## 验证

- `Button.test.tsx`：toolbar 期望 h-[25px]/text-micro/px-1.5/gap-1.5，且不得有 h-7/text-body；icon-toolbar h-[25px] w-[25px]。`SessionLineMenu.test.tsx` 旧 h-7/text-body 断言改为 h-[25px]/text-micro（并断言无 h-6/h-7）。
- 相关：`npx tsc --noEmit`、`npx vitest run src/components/ui/Button.test.tsx src/components/workbench/chat` = **32 files / 207 passed**；全量 **259 files / 1989 passed**；`npm run ui:check` 通过；`npm run build` 成功。
- CI：`50104937139`（head `0e833e2cf`，16:45:21Z→17:09:32Z，**24m11s**）= **success 30 job / 0 failed**；bot docs(ci) `6a7fce653`。
- 部署 `deploy_workbench.py --smoke`：bundle **`index-Cn0DR7pn.js`**、pid **9300**、身份 AdminWT、`/api/health` `/api/version` `/chat` 200×3、看护 Ready；服务 `6a7fce653 / 6a7fce653` 三处一致（含 `0e833e2cf` 代码树）；01:13:21 交接卡。
- 线上 5678 复测（`data/_cdp_ui_sizes_rightdock_prod_1218.mjs`，截图 `.ui_shots/UI_SIZES_1218_rightdock_prod_1440.png`）与本地一致：顶栏所有操作按钮 25 高 / 图标 11（有文字的是 10：API令牌/报警器/重置布局）；导航、右栏、设置、主题、观测历史、LLM设置全 25；报警器 Badge 不再撑高；会话顶部/工具条/输入区均 25/10/图标11；顶排 474..1002 完整显示；右坞 tab 25/10/11/pad8。
- 唯一例外：LLM switch 轨道16（不是 Button）；上下文监视折叠条 24/10、内嵌展开 diff、右坞下层「命令/实时活动/交互」24/10 等专用微控件仍保持原档，不属于本次对齐的顶层工具条按钮。
