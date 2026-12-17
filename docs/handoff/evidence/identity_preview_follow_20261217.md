# 身份提示词「实时预览」顶部对齐与左侧节跟随（2026-12-17 晚）

## 1. Owner 指示

> 身份提示词 的 实时预览 面板应靠最上方。与左边各节的关联预览应跟随。看看文案是否需要修正？

## 2. 修改前真机量测（1440×1000 Headless Edge，innerHeight=908）

- 滚动顶部（scrollY=0）：左栏 `.pl-identity-col` / 分节标题 top=**104px**；右栏 `.pl-preview` top=**158px**，比左栏低 **54px**。左栏标题 104–125，右栏「实时预览」标题 173–194。
- 根因：`.pl-preview` sticky 写死 `top:158px`、`max-height:calc(100vh - 178px)`。页头实高 84px，`.pl-body` top padding 20px ⇒ 顶边应为 **104px**；旧值 158 是早先页头更高时的遗留。身份提示词页的预览自然 top=104 < 158，sticky 的 top 会**立即把它下推**到 158（factors 页因内容更高、自然 top 本来就大于 158 才没暴露）。
- 页面滚动 700px 时：页头 bottom=84，`.pl-preview` top 仍 158 ⇒ 中间 **74px 空档**；左列标题已随页滚到 -596。
- hover「执行与验收」：左侧卡片获得 focused，右侧出现 `mark.pl-hl` 且文本是该节的「## 执行与验收…」；但当时只是**高亮**，没有让预览盒滚动。
- hover「记忆与上下文」：800ms 后 mark 文本已换成该节，`.pl-preview.scrollTop` 仍为 **0**；高亮段在预览可视区（约 158–888）之外，用户看不到。根因：`PreviewPanel` 没有对 `highlightSnippet` 变化做预览盒滚动。
- 文案实测：
  - 分节说明仍写「原工作台…并入」「右侧『系统提示词』区域」「悬停卡片即可…高亮定位」，右侧早已叫「实时预览」；
  - off-template 说明仍把旧的 LifeTrace 检索/「记忆线索那一行恒为空」当现状，但当前 15 节里已经没有 LifeTrace；
  - 「保存即对模型生效」的页面说明与代码不符：保存只写配置库，**应用到运行时**才更新运行时模板；
  - 工具栏里的缓存提示在 440px 列中被挤成 1–2 字一行的竖条，不可读。
- 改前截图（未跟踪）：`.ui_shots/IDENTITY_LAYOUT_1217_top_1440.png`、`..._scrolled_1440.png`、`..._hover_1440.png`、`..._hover2_1440.png`。

## 3. 本次修正

- CSS `.pl-preview`: `top:158px→104px`；`max-height:calc(100vh - 178px)→calc(100vh - 124px)`（对齐 `.pl-body` 顶边；sticky 时只留页头 84 + 20 的间距）。只作用横向双栏，≤1300px 堆叠时仍 `position:static; max-height:none`。
- `PreviewPanel`：新增 `highlightScrollTop` 纯函数 + `useEffect`。当 `highlightSnippet`/模板变化、`mark` 已渲染但不在预览滚动视口内时，只对 **`.pl-preview` 自己** `scrollTo({top, behavior:'smooth'})`，把高亮段居中（超高段贴顶端 margin=16，结果夹在 `[0, scrollHeight-clientHeight]`）。**不滚外层页面**，避免悬停行被滚出指针下方而抖动。
- 文案：
  - 分节标题：`分节配置（哪些块进提示词）` → `分节配置（哪些节启用）`。
  - tab hint：`分节配置（每个开关就是一节组装）…` → `分节配置（开关决定该节是否发出）→ 右侧实时预览；悬停或聚焦左侧节会自动高亮并滚动到对应段落`。
  - 左栏说明：去掉「原工作台…并入」；不再叫「系统提示词区域」；明确「进入 system message 模板的启用节」按顺序出现在右侧实时预览，悬停**或键盘聚焦**会高亮并滚动，不在模板里的节单列通道。
  - 右栏说明：「这一段是线上 system message 的**模板原文**…占位符不代入；不在模板里的启用节见下」。
  - off-template 标题：`这段文本只是 system message 模板 —— 下面这些启用节不在其中`；正文按当前阶段标签说明：tools 参数 / 独立 system 消息 / 用户消息前置 / 运行期注入，并指向 LLM 通信监控原始请求。删除旧 LifeTrace「记忆线索恒为空」等过时叙述。
  - 工具栏缓存提示：`ⓘ 改身份会让下一次调用的稳定前缀缓存失效一次（按未命中计价，之后重新稳定）`；独立 className 换到工具栏下一行（`.pl-id-toolbar{flex-wrap:wrap}` + `.pl-id-cache-note{flex-basis:100%}`），不再挤成竖列；去掉 inline 硬编码色/字号。
  - 页面说明：修正「保存即生效」为「保存配置只写配置库，应用到运行时才生效」；补预览对齐/跟随/模板原文/缓存边界。

## 4. 验证

- 新增 `yunshu-ui/src/pages/prompt-lab/PreviewPanel.highlight.test.tsx`（4 条）：highlightScrollTop 可见不滚、下方/上方居中、超高贴顶夹取；渲染后真的调用预览盒 `scrollTo({top:430,behavior:'smooth'})`；已可见不调；验证 `mark.pl-hl`。
- 相关 3 文件 18 tests passed；全量前端 **259 files / 1984 tests passed**；`npm run ui:check` 通过；`npm run build` 成功。
- 代码提交 `759d40968`；CI 与部署结果见文末/口径 §68。

## 5. CI / 部署 / 修正后真机复核

- CI run `50066338441`（head `759d40968`，13:40:36Z 触发，14:08:25Z 完成，27m49s）= **success 30 job / 0 failed**；bot 追加 docs(ci) `bf308b87f`（仅 CI 看板趋势行）。
- 部署 `python scripts/deploy_workbench.py --smoke`（22:10 完成）：前端重建 bundle `index-ef_AtbMo.js`，新后端 pid 1604，AdminWT，`/api/health` `/api/version` `/chat` 200×3，看护存在且启用；服务 `bf308b87f` 三处一致。
- 同一 Headless Edge/1440×1000 复测（脚本 `data/_cdp_identity_layout_after_1217.mjs`，截图 `.ui_shots/IDENTITY_LAYOUT_AFTER_1217_*_1440.png`）：
  - scrollY=0：左栏 title top=**104**，右栏 preview top=**104**，preview height 784（104–888）；
  - scrollY=700：页头 bottom=84，preview top 仍 **104**（紧贴页头 20px），bottom=888，不再有 74px 空档；
  - hover「执行与验收」（已可见）：mark 631–762 在 preview 104–888 内，scrollTop 保持 0；
  - hover「记忆与上下文」（在视口外）：800ms 后 preview.scrollTop **0→614**，mark 从原位置滚到 **458–532**，完整进入预览视口并居中，页面 scrollY 仍 0（只滚预览盒，不抖外层页面）；
  - 截图确认：顶部时左/右面板齐平；hover2 截图里「## 记忆与上下文」高亮完整可见；off-template 新文案与列出的 4 节（tool_definitions/smart_tool_selection = tools 参数，tool_urge=独立 system 消息，working_memory=运行期注入）一致；工具栏缓存提示已换行可读。
