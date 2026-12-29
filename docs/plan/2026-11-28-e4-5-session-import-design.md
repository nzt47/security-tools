# E4-5 第四批：会话导入（外部导出 → 只读预览 → 显式导入）设计

> 2026-11-28。上游：`docs/plan/2026-11-28-e4-5-inspector-design.md` §7「之后：会话导入」。
> 本批只做**导入**：不改对话链路、不新增采集、不开新监听面。

## 1. 目标与不做

- 目标：把外部导出（云枢自己的导出 / DeepSeek 会话导出）变成**云枢里可读的会话**，
  分两步：**只读预览**（几个会话、多少条、哪些已经导过）→ **显式确认导入**（建会话 + 写消息）。
- 不做：不做反向同步、不做增量追更、不解析工具原始输出与系统提示词、不导入附件二进制、
  不做跨会话合并、不提供"覆盖已有会话"（导入只追加；重复按内容指纹跳过）。

## 2. 格式白名单（本批只认两种）

| 格式 | 形状 | 说明 |
|---|---|---|
| `yunshu.session.v1` | `{format, session:{title,created_at}, messages:[{role,content,timestamp}]}` | 云枢自己的会话导出形状，用于往返 |
| `deepseek.export.v1` | `[{id,title,messages:[...]}]`，也接受 `{conversations\|chats\|data\|items:[...]}`，或"单会话"（顶层带 `messages`） | DeepSeek 会话导出 |
| `dsh.session.v1` | `session.v4.jsonl(.zstd)`（首行 `{"type":"session",...}`） | DeepSeek Harness 会话日志；只取 `source.kind=user` 的 user/message 与 assistant/message 的 text 块 |
| `claude.session.v1` | `~/.claude/projects/**.jsonl`（Claude Code 会话日志） | 只取 user/assistant 的 text 块；跳过 tool/thinking/sidechain，并剥离 `<ide_opened_file>` / `<system-reminder>` |

- 字段别名：`title\|name\|chat_name`、`role\|message_role`（`ai`→assistant / `human`→user）、
  `content\|text`、`timestamp\|created_at\|inserted_at\|create_time`。
- 其余形状一律 `unsupported_format`（**不猜、不"尽力解析"**）：静默把别家的字段错读成空会话
  比直接拒收更坏。要加格式 = 同批加解析分支 + 夹具 + 本文表格 + CHANGELOG。
- 2026-12-29 起新增**本机来源扫描**（`dsh` / `claude` / `trae`，不走上传）：与上表共用解析/去重/写入路径，详见 §8。
- 只接受 `.json` / `.zip` / `.jsonl` / `.jsonl.zstd`（ZIP 里只读 `.json` 与 `.jsonl`，最多 20 个）；**上传文件不落盘**，内存解析。

## 3. 开关与回滚

| 开关 | 默认 | 级别 | 说明 |
|---|---|---|---|
| `CP_SESSION_IMPORT_ENABLED` | 关 | A | 关 ⇒ 路由回 `disabled` 且**连上传文件都不读** |
| `CP_SESSION_IMPORT_WRITE_ENABLED` | 关 | A | 关 ⇒ 预览照常，apply 回 403 `write_disabled` |

回滚 = 关开关（已导入的会话按会话删除即可，不涉及任何数据迁移）。
两个开关都登记 `agent/settings/registry.py`（`scan_settings --check` 零缺口）。

## 4. 后端

- `agent/session_import.py`（新，**纯函数、零写入**）：
  - `parse_upload(data, filename)` → `{format, sessions, stats}`；
  - `preview(doc, known)` → 每会话只回 `title/messages/chars/first_ts/last_ts/fingerprint/duplicate`，
    **不回正文**；
  - `fingerprint(conv)` = 角色+正文的 sha256 前 16 位（**不含标题**：改名后再导一次仍算重复）。
- `POST /api/sessions/import`（`agent/server_routes/routes_session_import.py`，新）：
  - multipart：`file` + `mode=preview|apply` + `confirm=1`（apply 必填）；
  - `preview` 零写入；`apply` 需写开关 + confirm，持进程内锁（并发回 409 `busy`）；
  - 写路径：`create_session` → 逐条 `add_message(..., timestamp=原时间戳)` →
    `update_session_metadata(imported={format,file,at,fingerprint,messages})`；
    结束后**恢复导入前的"当前会话"**（导入不该把用户当前会话切走）；
  - 去重台账 `data/session_import/ledger.json`（运行期、gitignore；只存指纹/sid/标题/文件名）；
  - 错误只回稳定 `code` + 中文短句，异常原文不进响应体。

## 5. 前端

- 会话栏头部「导入会话」按钮（`data-testid=session-import-open`）→ `SessionImportDialog`：
  选文件即**只预览**；列表逐行显示标题 / 条数 / 「已导入」徽标；
  写开关关时显示「只能预览」且不给确认框；勾选「我确认写入」后才可点「确认导入」；
  成功后回调新会话 id（页面刷新列表、切回「未归属项目」并打开第一个新会话）。
- 不新增页面（`ui_reachability` 零漂移）；端点同批进 `endpoints.ts`（覆盖率脚本能匹配）。

## 6. 边界

- 只追加：不覆盖、不合并、不删除任何既有会话；重复只按内容指纹跳过。
- 上限：20MiB 上传、ZIP 20 个 .json、50 个会话、每会话 5000 条、单条正文 100k 字符、
  标题 120 字符；越界**截断并计数**（`stats.truncated_*`），不静默丢。
- 只导入 `user`/`assistant` 正文；`system`/`tool` 只计数后丢弃。
- 不落盘上传文件、不接受客户端路径、argv 全为常量。

## 7. 判据

1. 开关关：200 + `disabled`，且**不调用解析**（用例用 monkeypatch 断言）；
2. 预览：计数/去重标记/正文不出现；不建会话（`mgr.calls == 0`）；
3. 写闸：写开关关 403、无 confirm 400、并发 409；
4. 写入：消息角色与**原始时间戳**保留、`imported` 元数据落 meta、当前会话被恢复；
   同一份导出第二次导入 `created_count=0`；
5. 失败：500 固定文案（不含异常原文）、当前会话仍恢复；
6. 前端：预览渲染 / 开关关提示 / 勾选后才可导入 / 成功回调；`npm run ui:check` 绿；
7. 派生：`route_ui_coverage` 重派生（+1 路由且 ui_pending=false，pending 仍 0）；
   工具 / 清单 / S0 / τ 不变（159 / 109 / 5.9497 / 0.0295）。


## 8. 2026-12-29 合并：本机来源扫描 + 「全话导入」收敛

**背景**：记忆运维页的「② 全话导入：原始会话 → 消息流」原本把 DSH / Claude / Trae 的整段会话追加到 `data/messages.jsonl`（消息流文件，不是向量记忆、也不是 `data/sessions` 会话库）；与 2026-12-29 新增的会话导入（上传文件 → 会话库）在来源与解析上重叠，但落点不同，导致"导入了却看不到"。

**改动**：
- 后端 `agent/session_import.py`：新增本机来源扫描（`LOCAL_SOURCES = ("dsh","claude","trae")`、`local_source_availability()`、`parse_local()`）。DSH 读 `~/.dsh/sessions` 顶层（`session.v4.jsonl(.zstd)`，跳过 .tmp 工作区与子代理）；Claude 读 `~/.claude/projects/*/*.jsonl` 顶层（不含 subagents）；Trae 复用 `agent.memory_import.readers.trae`（本地只有用户提问轨迹，session_id 为 `trae-prompts-YYYY-MM-DD`）。发布为内部格式 `trae.session.v1`；输出形状与上传解析一致。
- 后端 `agent/server_routes/routes_session_import.py`：新增 `GET /api/sessions/import/sources`（只数文件）与 `POST /api/sessions/import/local`（JSON：`source/mode/confirm/limit`；preview 只回计数；apply 与上传共用 `_apply`，同一套两道开关/confirm/锁/指纹去重/台账）。每次 apply 默认 20、最多 50 个待导入会话（可反复执行；UI 可调 1–50），剩余可再次扫描导入；本机扫描结果在进程内缓存 5 分钟且命中滑动续期（DSH 全量约 80s，避免预览/分批→确认重复扫描；只影响速度，不影响判据）。
- 前端 `SessionImportDialog`：新增「上传文件 / 扫描本机来源」页签；本机页签先探测来源（DSH/Claude/Trae + 文件数/说明），再「扫描并预览」→ 勾选确认 → 导入；结果提示剩余待导入数。
- 记忆运维页：移除「全话导入」卡片，改为一行提示（已并入会话导入）；旧 `/api/memory/import/sessions*` 路由保留一个版本，响应带 `deprecated=true` + 迁移说明，旧台账/报告/`data/messages.jsonl` 行只读不动。
- 迁移：2026-12-29 的 312 条 Trae 提问行（41 个 `trae-prompts-*` 会话）已通过本机来源导入物化为 41 个云枢会话（`trae.session.v1`）；旧消息流文件不删。

**验证**：`test_session_import.py` + `test_session_import_route.py`（含本机来源/缓存/limit/去重用例）通过；`test_memory_sessions_import.py` 19 passed；`npm run ui:check` 与相关 vitest 通过；重启云枢后真机：Claude 52 个全部重复；Trae 41 个会话/312 条提问导入成功；DSH 本机扫描发现旧命名 `session.jsonl.zstd` 历史会话 64 个并补导入（7 批、每批≤10）；云枢索引 417→481（DSH 290 / Claude 52 / Trae 41 导入 + 原有 98）。
