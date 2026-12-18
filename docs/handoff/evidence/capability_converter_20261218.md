# 能力获取全量资产层 + 万能能力转化器（S1–S4）证据 —— 2026-12-18

## 请求与拍板

- Owner：云枢 Claude 导入只搬 SKILL.md + scripts/*.py，shuohao 的 `.mjs` / references / examples / assets 全丢；问能否全搬，并把「能力获取」重构成万能能力自动转化器（网上商店/其他途径/本机其他智能体技能 → 对比自身能力去重、合并、安全审核 → 重写成本身能力）。
- Owner 2026-12-18 13:2x：先按建议执行；21:19 与后续：继续。拍板口径：`.mjs` 先全量存储不执行；默认只到草稿、不自动启用；上限 200 文件 / 单 5MB / 合计 20MB；网络域名白名单默认 GitHub/ClawHub（CP_INGEST_URL_ALLOWLIST 可调）。

## 提交（按时间）

| 提交 | 内容 |
|---|---|
| `03b798713` + `ad65f97eb` | S1 资产层：file_store assets、list_assets/read_asset、install_from_zip/dir、claude_import .mjs+references+examples+assets+顶层 README |
| `4c50f3ec6` | S2 共享 asset_collect.py；ingestion docs/skill_md/skill_json/zip 适配器；NormalizedSkill.assets；_build_zip；rewrite 存档 assets_b64 |
| `e8b6b1f93` | S3 converter.py：capability_card / scan_security / decide_conversion；IngestPlan 三字段；preview 接入 |
| `5c87ff837` | URL 来源 remote.py：https 白名单 + SSRF 守卫 + 25MB + downloads 缓存；IngestSource kind=url + origin_url；settings registry CP_INGEST_URL_ALLOWLIST |
| `c8c1c83f5` | UI：URL 来源 Tab，能力卡/安全体检/转化裁决展示，blocked 禁生成草稿；Help + hub-ingestion 页面说明 |
| `a0c64cfe9` | 活体预览发现同 id 被误报 duplicate_skip → conflict_review 提前 |
| `5d735ac2a` | _enrich_conversion（存档计划补三字段）；_install_plan 对 security.blocked 抛 409 security-blocked |
| `2b848d7b5` | S4：draft manifest 持久化 security/conversion/capability_card；list_drafts 返回；blocked 草稿 register_draft 拒绝；ReviewPanel 显示 + 禁用登记 |
| `84f97e28b`, `85a7f03eb`, `e28b65234` | 口径 §76/§77 + design status 记录 |

## 关键证据

### 资产层（S1/S2）

- shuohao 7 技能重导：106 文件 / 0 缺 / 0 sha256 差异，19 个 `.mjs`。character-refs 16(7 mjs)、novel-art 14(2)、novel-characters 16(2)、novel-outline 11(2)、novel-script 13(2)、novel-staging 15(2)、novel-storyboard 21(2)。
- ingestion adapters 共用 collect_skill_assets；rewrite.validate_rewrite 带 assets，存档 assets_b64 经 load_archive/skill_from_archive 可回读（test_ingestion_assets 覆盖）。

### 安全/裁决（S3）

- 本地活体 preview `~/.claude/skills/novel-art`（dedupe=True）：adapter=claude, L1, capability_card.runtime=[node]，node_scripts=[scripts/novel-art.mjs, scripts/selftest.mjs]，assets 14，security low 100 / blocked false / findings 0，conversion conflict_review（same id）。
- URL 实链：`https://raw.githubusercontent.com/anthropics/skills/main/skills/frontend-design/SKILL.md` → /api/ingestion/preview 200，id frontend-design-url，source.origin_url 保留，adapter skill_md/L1，security low 100，conversion merge_candidate（同名既有技能）。
- security blocked 样例（skill 正文含 “ignore all previous instructions”）：blocked=true risk=critical；直接 commit 抛 IngestionError code=security-blocked（test_ingestion_converter 新增）。

### 草稿持久化（S4）

- write_skill_draft → manifest.security (blocked/risk/score/counts/findings)、manifest.conversion、manifest.capability_card。
- list_drafts 返回同名字段（capability_card.assets.names 截 30）；ReviewPanel 行显示「安全 critical 0 · 已阻断」与裁决 label 并禁用登记/登记并启用。
- register_draft 在 manifest.security.blocked 时抛 RegisterError。

## 测试

- `test_claude_skill_import.py` 13 passed；`test_skill_manager.py` 52；`test_skill_file_store_path_traversal.py` 34。
- ingestion 全套 204 passed（含 converter 13、assets 4、url 9、draft_security 3）。
- `ReviewPanel.test.tsx` 12 passed（新增 blocked 行显示/按钮禁用）；`index.test.tsx` 19 passed（URL tab / 三块展示）。
- `npm run ui:check` 通过、`tsc -b --noEmit` 通过。
- 已知本机噪声：test_settings_registry 5 条（未跟踪运行期文件）；非本轮。

## 部署 / CI

- S3 CI 50307162718 success 30/0（27m32s）；deploy d954e520f → bundle index-l819JwK5.js / pid 28484 / AdminWT / 200×3。
- S4 CI 50314885107（head 2b848d7b5）在本文写时 queued；绿后 deploy。

## 边界

- `.mjs` 只存不执行；云枢执行仍是 scripts/*.py 口径。
- URL 只接受 https 白名单 + SSRF 守卫；下载缓存 data/ingestion/downloads；25MB 上限；只读不执行。
- 安全体检是静态正则 advisary，不等于安全认证。error/warn 需人工复核。
- 万能转化器当前供 preview 只读裁决 + blocked 门禁；不会自动 merge/自动启用。
