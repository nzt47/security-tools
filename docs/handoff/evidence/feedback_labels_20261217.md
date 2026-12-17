# 反馈中心类型 / 分类中文化 + 补全分类筛选（2026-12-17 晚）

## 1. Owner 反馈

> 反馈中心 面板上的 全部类型 、对每条反馈的 编辑 分类全部改成中文。全部分类怎么只有随记1类？

## 2. 原因（代码 + 实时数据）

- 前端 `yunshu-ui/src/pages/hub/governance/feedback.tsx` 的「全部类型」选项写的是英文原值：`like / dislike / report / suggestion`；列表行与提交反馈的类型下拉也直接上屏这些值。
- 「全部分类」筛选被写死为 `options={[{ label: '开发随记', value: 'dev-note' }]}`（2026-12-03「开发随记并入反馈列表」时留下的单项）。编辑弹窗虽列出了 9 个分类，但 label 直接用了英文 id。**不是数据库或接口只有随记**。
- 后端 `FeedbackCategory` 枚举 8 类：quality / accuracy / relevance / completeness / speed / safety / usability / other；工作台另有 `dev-note` = 开发随记，共 9 类。后端 category 也允许自由文本。
- 2026-12-17 22:34 实时 `data/feedback/feedback.db`（92 条）：category = dev-note 84 / other 6 / quality 1 / accuracy 1；feedback_type = suggestion 84 / like 7 / dislike 1；status = resolved 86 / pending 6。`/api/feedback/summary?days=7` 返回 `by_category={dev-note:33}`、`by_type={suggestion:33}`（**7 天窗口**，刚好全是用户近期的随记）。所以“筛选只看到随记”的直接原因是前端选项写死单项，不能用这个 7 天 summary 去生成全部枚举。

## 3. 修改

- `feedback.tsx` 新增单一映射并导出：`FEEDBACK_TYPE_LABELS`（like→点赞、dislike→点踩、report→举报、suggestion→建议）、`FEEDBACK_CATEGORY_LABELS`（8 枚举+dev-note→质量问题/准确性问题/相关性问题/完整性问题/速度问题/安全问题/可用性问题/其他/开发随记）、`FEEDBACK_STATUS_LABELS`（pending/analyzed/resolved/archived→待处理/已分析/已解决/已归档）；`FEEDBACK_TYPE_OPTIONS` / `FEEDBACK_CATEGORY_OPTIONS` 从映射派生。
- 「全部类型」筛选、列表行类型、提交反馈类型下拉 → 中文类型；列表行 category 与 status → 中文；dev-note 保留青色标签「开发随记」。
- 「全部分类」筛选 → 全部 9 类中文（不再只有 dev-note）；编辑弹窗分类下拉 → 同一个 `FEEDBACK_CATEGORY_OPTIONS`，全部中文。
- 所有 onChange/loadList/PUT/submit 仍发送原英文协议值（如 `quality`、`dislike`）；只有 label 变化，不破坏 API。
- 未知自由文本（后端允许）不在已知映射时保留原值，不冒充「其他」；提交反馈的 subType 初始 `suggestion` 不变，显示为「建议」。
- 页面说明 `docs/ui/页面说明/hub-governance.md` 同步 9 类清单，并说明“全部类型/全部分类中文、请求仍发 protocol value；不能从 7 天 summary 生成全部枚举”。

## 4. 测试与部署

- `yunshu-ui/src/pages/hub/governance/feedback.test.tsx`：原 2 条 + 新 3 条，全部通过。新断言：类型筛选 =「全部类型/点赞/点踩/举报/建议」；分类筛选 =「全部分类 + 9 类中文」；行内 `suggestion/usability/pending` 不直接上屏；改筛选后请求仍带 `feedback_type=report&category=quality`；编辑下拉 9 项全中文、当前 usability 显示「可用性问题」、改成 quality 保存仍发 `category:'quality'`；提交类型下拉中文。
- 全量前端：**259 files / 1987 tests passed**；`npm run ui:check` 通过；`npm run build` 成功。
- 代码提交 `6c489ccbb`；CI run `50078250939`（head `6c489ccbb`，14:39:22Z 触发，15:10:10Z 完成，30m48s）= **success 30 job / 0 failed**；bot docs(ci) `31865eeb9`。
- 部署 `python scripts/deploy_workbench.py --smoke`（23:12 完成）：bundle `index-DIwTfTBh.js`、新 pid 12656、AdminWT、`/api/health` `/api/version` `/chat` 200×3、看护任务存在且启用；服务 `31865eeb9 / 31865eeb9` 三处一致。23:16:57 交接卡复核 bundle/pid/AdminWT/看护 Ready，身份守卫无告警。

## 5. 部署后真机复核（Headless Edge 1440，独立 profile）

- 页面上有「反馈中心」，三个筛选选项：`反馈类型=[全部类型, 点赞, 点踩, 举报, 建议]`；`反馈分类=[全部分类, 质量问题, 准确性问题, 相关性问题, 完整性问题, 速度问题, 安全问题, 可用性问题, 其他, 开发随记]`；`反馈状态=[全部状态, 待处理, 已分析, 已解决]`。
- 列表行中可直接读到中文：「建议 / 开发随记 / 待处理 / … / 编辑 / 标记已解决」；找不到 label 为 `suggestion/usability/pending` 的叶子。宽泛 `body.innerText` 正则在反馈正文的文件名 `observation_report.py` 里命中过 `report`——这是评论原文，不是 UI 标签。
- 打开第一条未解决反馈的「编辑」：`编辑反馈分类` 的下拉选项 = 9 个中文名（质量问题 … 其他 / 开发随记），当前 `value=dev-note`，选中文本「开发随记」，没有英文标签；点「取消」后 1 秒内弹窗关闭（`CLOSED=true`），未保存、未改库。
- 首轮验收曾因脚本在设置令牌前就打开 `/chat`，把旧 401 弹层留到导航后，误把它的「取消」当成编辑弹窗取消；刷新页面带令牌重测后已消除，和产品无关。
- 截图（未跟踪）：`.ui_shots/FEEDBACK_LABELS_1217_list_1440.png`、`.ui_shots/FEEDBACK_LABELS_1217_edit_1440.png`。

