# ADR-004: 公开仓库的处置——保持 public + 私有数据出库（2026-12-26）

| 项目 | 内容 |
|---|---|
| 状态 | 已接受（Owner 2026-12-26 授权本轮决定「不影响使用就转，你自己决定」） |
| 创建日期 | 2026-12-26 |
| 决策者 | Owner（授权）+ 会话 48 审计 |
| 关联 | 审计计划 `docs/plan/2026-12-26-0token与工程闭环设计审计与云枢重构计划.md`；提交 `02a2edea5` |

## 1. 背景

审计发现公开仓库 `nzt47/security-tools`（`isPrivate=false`）整棵树跟踪了私有/运行期数据：
`.ci_logs/`（13 文件，含 6.4MB zip 与 3MB 日志）、`memory_data/`（4 文件，1.5MB 真实对话）、
`workspace/云枢记忆/`（353 个会话记录）、`data/feedback/feedback.db`、`data/logs/`（6 文件）、
`data/lifetrace/`（14165 个观察文件），合计 **14542 个文件**。
其中 `workspace/云枢记忆/会话记录_20260625_003.txt:13` 出现 `github_pat_...` 形态串（已脱敏）。

Owner 条件：**如果转 private 不影响使用就转**。

## 2. 是否转 private 的判定：会影响使用 ⇒ 本轮不转

| 依赖项 | public 现状 | 转 private 的影响 |
|---|---|---|
| GitHub Pages | `has_pages=true`；`deploy-pages.yml` 在 docs/** 变更时发布 `https://nzt47.github.io/security-tools/` | Free 计划不支持私有仓库 Pages（需付费）→ 文档站停更 |
| Actions | public 标准 runner 免费不限分钟；当前 50 个 workflow（主 CI 30 jobs + 覆盖率 6 shards + 每日/定时多组） | private 消耗月度分钟额度；本机 token 无 `user` scope，billing API 读不到 plan/额度（已核对 404），**无法证明够用** → 有 CI 停摆风险 |
| CodeQL / code scanning | public 免费；当前 open 50 条 | private 需 GHAS/付费 → 代码扫描能力下降 |
| secret scanning / push protection | public 已启用（push protection=enabled） | private 需 GHAS/付费 |

⇒ **判定：有明确使用影响，不满足「不影响使用」，本轮不转 private。**

## 3. 已执行（本轮）

1. **私有/运行期数据出库**（commit `02a2edea5`）：`git rm --cached` 14542 文件（本地文件**保留**）；
   `.gitignore` 追加显式规则（`.ci_logs/`、`memory_data/`、`data/feedback/`、`data/logs/`、`data/lifetrace/`、`workspace/云枢记忆/`）防回归。
2. **凭据核对**：`gh api .../secret-scanning/alerts` 显示 alert #1（`github_personal_access_token`）
   `state=resolved, resolution=revoked`（2026-06-29 创建）→ 该 PAT **已被吊销**，无需再次轮换；当前 open secret alerts = **0**。
3. **push protection 已 enabled**（`security_and_analysis` 核对）；`dependabot_security_updates=enabled`。
4. **未做（破坏性，需 Owner 单独批准窗口）**：历史重写（`git filter-repo` + force push）清除历史中的已吊销 token 与私有对话。当前历史仍可读，但凭据已撤销。

## 4. 后续可选动作（Owner 决定）

- **A（现状）**：保持 public + 数据已出库 + push protection；接受源码公开与历史中的旧对话记录。
- **B（彻底）**：另开窗口做历史重写（备份 → filter-repo 去除 6 个目录/文件 → force push → 通知/刷新 fork）；或 GitHub Support 协助清理缓存。
- **C（转 private）**：若确认账号 plan/CI 额度足够、或不再需要 Pages/CodeQL（例如迁移 self-hosted runner），再执行：
  `gh api -X PATCH repos/nzt47/security-tools -f private=true`（可逆）。

## 5. 复核触发

- 确认 plan 额度足够 / 迁 self-hosted runner / 不再需要 Pages 或 CodeQL → 重评 C；
- 出现新的私有数据入库意图 → 先过本 ADR；
- secret scanning 新开告警 → 立即按既有流程处置。