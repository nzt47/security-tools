# 经验库（记忆管理 → 经验库 Tab）

## 一句话
审阅、检索、统计、回滚、手工导入“从会话里提炼出来的经验条目”——**投喂不等于学会**，入库后要用真实问题验证命中。

## 设计目的（当初为什么这么设计）
- **提炼不在页面里自动发生**：经验库当前**不会自动生成**；会话 → 经验的提炼由离线 CLI（`agent.experience_cli extract`）承担，再用本页「导入经验样本」或 `POST /api/experience/ingest` 写入。页面负责审阅 / 检索预览 / 统计 / 批次回滚 / 手工导入。
- **必须能回滚**：经验会进检索、影响后续回答；按批次回滚是“发现污染就整批撤”的唯一手段。
- **验证状态要显式**：每条经验带 `pass / fail / unverified`，没验证过的不许伪装成已验证（页面顶部常驻提示）。
- **导入只收元数据 + diff**：含原始会话字段（messages/turns/transcript/raw/reasoning 等）整批被拒；含密钥/凭据的样本硬阻断拒收（拒收原因只回模式名）。
- **预览不写库**：`dry_run=true` 按同一套 ingest 判据预检并返回可接受/拒绝条数，不写语料/批次/审计。

## 能做什么
| 动作 | 入口 | 结果 / 副作用 |
|---|---|---|
| 看统计 | 顶部 StatCard | 只读：库规模 / 已验证分布 / 踩坑条目 / 入库批次 |
| 检索预览 | 检索预览卡 | 只读：用一句话看会命中哪些经验（本地 BM25，不走 DeepSeek） |
| 审阅 | 详情区按钮 | 「入库 / 拒收 / 废弃」三态审阅：改该条验证/审核状态并写台账 |
| 回滚批次 | 按 batch_id 回滚卡 | **整批删除/撤回**，不可恢复（先确认批次号；写审计留痕） |
| 看详情 | 左侧样本列表 | 只读：来源会话、提炼时间、diff、踩坑证据 |
| 手工导入经验样本 | 页头「导入经验样本」→ 粘贴 JSON → 解析预览 → 勾确认 → 确认导入 | 写经验库并记录批次（返回 accepted / rejected / batch_id）；可按 batch_id 回滚 |

## 操作指南
1. 先看统计与验证分布，找出 `unverified` 比例高的批次。
2. 引入其他智能体的经验：在别处用离线 CLI 提炼样本（`python -m agent.experience_cli extract <会话目录或文件> --out samples.ndjson`，支持 DSH .zstd / Claude Code .jsonl）；点页头「导入经验样本」，粘贴单条 JSON / JSON 数组 / NDJSON。
3. 点「解析预览」：本地解析条数 + 后端 dry-run 校验（可接受 / 拒绝条数；不写库）。
4. 勾选确认 →「确认导入」：成功显示 accepted 条数、batch_id，以及被拒样本的原因（只回原因码/模式名，不回显敏感值）。导入后刷新列表；有 batch_id 才能整批回滚。
5. 用检索预览模拟真实问题，确认命中的是你要的经验；再在详情里如实审阅「入库 / 拒收 / 废弃」。
6. 发现整批污染：把 batch_id 填入「按 batch_id 回滚」→ 回滚（整批删除，不可恢复），回滚后重新检索确认不再命中。

## 边界与注意
- 回滚不可恢复；不确定就只回滚单个批次，不要一次清空。
- 经验是“检索参考”，不是事实来源；回答里出现经验内容时仍要能指回原文。
- 当前**没有定时自动提炼**（无 cron / 启动逻辑调用经验提炼）；新经验来自 CLI 提炼或手工导入。
- 经验注入默认关闭（config.yaml `experience_enabled: false`），在开关中心/配置开启后才会进入上下文；开启前不要假设会影响回答。
- 导入只接受 samples 结构（元数据 + diff）；不开放任意路径、不接受上传任意文件。

## 相关
- 前端：`yunshu-ui/src/pages/hub/experience/index.tsx`、`src/lib/experienceApi.ts`、`src/components/MemoryHelp.tsx`（记忆管理六 Tab 联机帮助）
- 后端：`plugins/experience.py`（`/api/experience/ingest|list|stats|search|<id>|<id>/review|batch/<id>/rollback`）、`agent/experience_cli/`（extract / ingest）
- 接口：`POST /api/experience/ingest`（`dry_run` 预览，不写库；正式写入需要鉴权）
- 联机帮助：无（本 Tab 单屏内就地说明；完整六 Tab 操作指南见记忆管理页头「帮助」按钮，组件 `src/components/MemoryHelp.tsx`）
