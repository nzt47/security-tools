# 「全量回归（含慢速测试）」首次转绿 — 2026-12-19 00:25

- workflow_dispatch run **50334522284**（head `957fb9f11`）= success，12m5s；此前最近 100 次全 failure。
- 根因 ① `quick-rest --timeout=60` < e2e 启动等待 120s / visibility_report 集成扫描 → 改 `--timeout=300`（5283117d8）。验证 run 50329002773 的 integration JUnit：1914 tests / 0 fail。
- 根因 ② e2e conftest `stdout=PIPE, stderr=PIPE` 但循环不读 → app_server 启动日志写满 Linux 64KB 管道缓冲阻塞 → 改临时日志文件并发在超时错误里（6eb3613c9）。
- 根因 ③ `LLM_API_KEY=test-key` 只有 8 字符 < `LLMService.MIN_API_KEY_LENGTH=10`，app_server 启动直接 `LLMServiceError` → 改 `test-key-e2e-1234567890`（957fb9f11）。
- 插曲：`${{ replace(matrix.file, '/', '_') }}` GitHub Actions 不识别 → workflow 解析失败，已回退该行（44eb3cea2）；artifact 名仍为旧 `${SAFE_NAME}`（未修）。
- 后续 commit 69588b093 扩商店 URL 白名单；main CI 50335800273 success 26m28s；部署 528a7e759 → bundle index-D1oepHyy.js / pid 28032 / 三处一致。
