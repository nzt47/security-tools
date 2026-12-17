# 顶栏 / 会话任务按钮尺寸统一（2026-12-17 晚，第 3 个反馈）

> **后续更正（2026-12-18 00:37）**：Owner 说「将会话按钮和字体改到同右坞一样就可以了」「顶栏也一样」。已提交 `0e833e2cf` 改为右坞 Tabs xs 同款：25px 高 / 10px 字 / 11px 图标。本文件 §2–§4 的 32/28 是历史记录；最新口径见 `docs/handoff/evidence/ui_button_rightdock_match_20261218.md` 与口径 §72。

## 1. Owner 反馈

> 顶栏的按钮、字号、图标做大小统一。会话任务的按钮高度和字号统一，按钮背板调窄一点。

（来源：反馈中心记录 `c373f6b9`，suggestion / dev-note / pending。）曾发 ask_user_question 让 Owner 选档位，10 分钟未收到回答；按推荐档执行，可在旧会话后续调：**顶栏 32px 高 / 12px 字 / 14px 图标；会话任务工具条 28px 高 / 12px 字 / 12px 图标 / 左右 4px**。

## 2. 改前实测（Headless Edge 1440×1000，innerWidth=1416，默认「会话任务」页）

- 全局顶栏高 48px，但按钮档混用：
  - 32×32 / icon 14：导航、右栏、观测摘要历史、界面主题、通用设置；
  - 32 高：API 令牌 **12px 字 / icon 12 / px12**；重置布局 **12px 字 / icon 13**；服务不可达/重连按钮 icon 13（仅异常时）；
  - **24×24**：设置 LLM 禁用时段（icon-sm）/ icon 14；
  - **24 高 / 10px 字 / icon 13**：报警器（size=xs）；
  - LLM 禁用时段 switch 为 16 高（开关轨道，不是普通 button）。
- 会话任务区菜单/工具条普遍是 `size=xs`：**24 高 / 10px 字 / icon 11（部分 icon 10）/ px8 / gap6**，按钮间距 gap8。顶排 6 个（智能体/主线/子代理/后台任务/更多/分享）占 x=474..1036，**分享按钮超出中央列右边界被右栏裁掉**。
- 会话任务区其它可见按钮：附件/语音 22×20（icon13）、消息反馈/引用 22×20（icon12，bare 无背板）、发送 32×32（icon15）、输入区的计划/模型/推理等级/轮次/细节/外观等均 24/10；上下文监视器折叠条是 24/10 的专用摘要条。
- 截图：`.ui_shots/UI_SIZES_1217_before_1440.png`。

## 3. 改动

- `ui/Button` 新增两档（原语测试锁定）：
  - `size="toolbar"`: `h-7`(28px) / `text-body`(12px) / `px-1`(左右4px) / `gap-1`(4px)；
  - `size="icon-toolbar"`: 28×28 方形，用于输入区发送；
  - 原 `xs`(24/10)、`sm`(32/12) 等不动，避免影响其它页面。
- 顶栏全部操作按钮对齐 32px 高 / 有文字的统一 12px / 图标统一 14px：
  - `LlmGateControl` 设置按钮 `icon-sm`→`icon`；`AlarmBell` 触发器 `xs`→`sm`、铃 icon 13→14；
  - `ApiTokenField` KeyRound 12→14；`WorkbenchApp` 重置布局 RotateCcw 13→14；
  - `ServiceHealthPill` 三个状态图标 13/11→14（异常/重连 button 本就 `sm` 32）。
- 会话任务工具条全部用 `size="toolbar"` 并 icons 11/10→12：
  - `WorkbenchChatPage` 分享，`ChatPanel` 思考/工具/轮次/计划；
  - `SessionAgentMenu` / `SessionLineMenu` / `SubagentMenu` / `BackgroundTasksMenu` / `SessionMoreMenu`；
  - `ChatModeMenu` / `PermissionModeMenu` / `WorkDetailMenu` / `ChatStyleMenu` / `SessionLlmMenus`（模型/推理）。
- 输入区：`MessageInput` 发送 `icon`→`icon-toolbar`（32→28），busy「插话/排队」`sm`→`toolbar`；附件/语音/消息反馈共用的 `.wb-vote` 22×20→28×28；图标 15→14/13 保持不变（非文字按钮）。
- 「背板」收窄：顶排 gap `gap-2`→`gap-1`（8→4），toolbar px6→px4。桌面 1440 下会话顶部 6 按钮总跨度：改前 562px（474..1036，被裁）→ 首轮28/12/px6 575px → **终版 531px（474..1005，完整可见）**。
- 未改：上下文监视器摘要条、消息内展开 diff 等专用微控件/折叠条保持紧凑专用档（非顶部菜单按钮）。

## 4. 验证

- `Button.test.tsx` 新增 2 条：toolbar 为 h-7/text-body/px-1/gap-1（不再是 gap-1.5）；icon-toolbar 28×28。`SessionLineMenu.test.tsx` 旧 h-6 断言改为 h-7/text-body（不再 h-6/h-8）。
- 相关 33 文件 / 212 tests passed；空闲环境全量前端 **259 files / 1989 tests passed**；`npm run ui:check` 通过；`npm run build` 成功。
- 备注：本地连续全量过程中曾出现 2 次资源/并发型超时（Login HOME_PAGE 一次、literalBold 守卫 5s 超时一次）；两次单测分别通过，停掉临时 Vite 5197 + Headless Edge 后空闲全量 1989/1989 通过；与本轮改动无交集。
- 本地 Vite 5197 预览（`data/_cdp_ui_sizes_after_1217.mjs`）确认：顶栏 action button 全 32 高（switch 16 保留）、有文字 12px、icon 14；会话顶排 28/12/icon12/pad4 且完整显示。改后截图：`.ui_shots/UI_SIZES_1217_after_local_1440.png`。
- 代码提交 `6cfec9b86`；CI run `50092887192`（head `6cfec9b86`，15:47:42Z 触发，16:11:10Z 完成，23m28s）= **success 30 job / 0 failed**；bot docs(ci) `b377446c2`。部署 `deploy_workbench.py --smoke`：bundle `index-8vEOMP0D.js`、pid 23732、AdminWT、`/api/health` `/api/version` `/chat` 200×3、看护 Ready；服务 `b377446c2 / b377446c2` 三处一致。00:15:08 交接卡复核。
- 线上 5678 复测（脚本 `data/_cdp_ui_sizes_after_prod_1217.mjs`，截图 `.ui_shots/UI_SIZES_1217_after_prod_1440.png`）：顶栏操作按钮全 32px 高 / 14px 图标，有文字 12px（LLM 时段开关轨道 16px 保留，不是 button）；会话顶部六按钮 28/12/icon12/px4，x=474..1005 合计 531px 完整可见；思考/工具/模式/权限/轮次/细节/外观/计划/模型/推理/发送/附件/语音/反馈均 28px 高；`.wb-vote` 的 message 反馈也 28×28。剩余 24px 的是上下文监视器折叠条 / 内嵌展开 diff 等专用微控件。
- 未找到其它尺寸回退：会话 `size="xs"` 只留在菜单内部选项/专门微型按钮；顶栏所有 Button 均 sm/icon。
