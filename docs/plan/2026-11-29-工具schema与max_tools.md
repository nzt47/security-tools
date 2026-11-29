# 工具 Schema 裁剪与 max_tools：现状、数字、怎么做（2026-11-29）

> 回答 Owner「schema 裁剪 和 max_tools 要如何做？」。**结论先行**：
> max_tools 是「目录上限」，不是省 token 的旋钮；省 token 靠三件事 —— 字段级裁剪（已开）、
> 每轮 token 预算（已实现但默认关）、结构去重（未做）。下面给实测数字与推荐顺序。

## 1. 现在有哪几道门（都在，别重复造）

| 门 | 实现 | 现状 | 生效方式 |
|---|---|---|---|
| 目录上限 max_tools | agent/lines/assembler.py ①（按平面/分数截断，保底+受保护先占名额） | engineering = **37** | 改 data/agent_lines/<line>.yaml → 重启（装配期读） |
| 字段级 schema 裁剪 | agent/tool_schema_pruner.py（描述截断 / 去 deprecated 属性 / 去冗余 additionalProperties） | **已开**：SCHEMA_DESC_MAX_LEN=100、SCHEMA_PROP_DESC_MAX_LEN=80 | 模块导入时读 env ⇒ **改完必须重启后端** |
| 每轮 token 预算 | 同文件 ⑦ + agent/capregistry/pruning.py（保序裁尾，高危/L2 受保护） | **关**：CP_TOOLSET_SCHEMA_TOKEN_BUDGET=0 | 同上，重启 |
| 每轮相关性选工具 | agent/tool_router（BM25/平面/boost） | 已开（26/37 就是一例） | 无开关 |

## 2. 实测数字（本机，2026-11-29）

```text
全量 114 个工具 schema：不裁 29,294 tok → 当前档(100/80) 25,851 tok（-11.75%）
主线可见 37 个：        不裁 11,859 tok → 当前 10,065 → 60/50 9,019 → 40/40 8,357
最近一次真实装配：      26 个工具 / 6,700 tok（context_breakdown，另一轮实测）
```

含义：
- **字段级裁剪已经拿到 11.75%**；再收到 60/50 只多省 ~1,046 tok（37 个可见集），边际收益约 10%。
  40/40 再多省 ~662 tok，但工具描述只剩一句，选型准确率风险明显上升。
- **每轮只下发 26 个**，所以 max_tools 从 37 降到 26 不会「少给 token」，而是**把工具从目录里永久踢掉**
  （37 是「加 boost 后零丢失」的实测值，36 会挤掉 run_tests —— 见 engineering.yaml 注释）。
- 若对 37 个可见集套 CP_TOOLSET_SCHEMA_TOKEN_BUDGET=6000：保留 25 个 / 7,771 tok（受保护项超预算也留），
  被裁的是 docx_read / xlsx_read / run_lint / run_tests 这一类 —— **不能盲开**。

## 3. 推荐顺序（收益 / 风险从低到高）

1. **先量后调（零风险）**：用 scripts/verify_schema_token_reduction.py 看字段级降幅；
   用 POST /api/agent-lines/preview 看 max_tools 加减的 added/lost。两者都不改线上。
2. **字段级 100/80 → 60/50**（推荐先做）：省 ~10% tools token；改 .env 两行 + 重启；
   观察一周 eval_route_conflict 的 τ 与 run_routing_reliability 的 top1，掉点就回 100/80。
3. **每轮 token 预算（shadow 一周再开）**：先只记录「若预算=N 会裁谁」（prune_plan 的
   dropped/protected_dropped/token_used 已在实现里，缺的是「只看不裁」的开关位），
   确认被裁的永远是这一轮用不到的工具，再开 CP_TOOLSET_SCHEMA_TOKEN_BUDGET（建议 6,000 起）。
4. **结构去重（收益最大、要单独立项）**：114 个工具里同一形态重复的（byted_* / 各 read 变体 /
   session_* 三件套）合并或改成 action 枚举；这一步动的是接口契约，要同批改派生、路由基线与前端引用。
5. **不要**为了省 token 降 max_tools：它改的是「工具在不在目录」，省不了每轮下发量，只会让模型找不到工具。

## 4. 落地清单（按第 2/3 步做时）

- .env：SCHEMA_DESC_MAX_LEN=60、SCHEMA_PROP_DESC_MAX_LEN=50（或 CP_TOOLSET_SCHEMA_TOKEN_BUDGET=6000）；
- **重启后端**（模块导入时读 env，热改无效）；部署走 deploy_workbench.py --ref master --no-fetch --smoke；
- 复测：python scripts/verify_schema_token_reduction.py、python scripts/run_routing_reliability.py、
  GET /api/context/status 的 context_breakdown.tools_tokens / tool_count；
- 回滚：改回 100/80（或预算 0）+ 重启；**不需要**改代码/YAML；
- 判据：tools token 降 ≥15% 且路由 top1 / τ 不掉（τ 现为 0.0295）；掉点就回滚，别硬上。

## 5. 执行记录（2026-11-29 18:00，按本文第 3 节第 2/3 步）

- **字段级**：`.env` 收到 `SCHEMA_DESC_MAX_LEN=60` / `SCHEMA_PROP_DESC_MAX_LEN=50`；重启后实测
  `context_breakdown.tools_tokens` = **9,033**（37 个工具；100/80 时同口径约 10,065，-10.3%）；
  全量 114 个 schema 29,294 → 23,776 tok（-18.84%）。
- **预算 shadow**：`CP_TOOLSET_SCHEMA_TOKEN_BUDGET=6000` + `CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW=1`；
  工具集不变，`context_breakdown.tools_budget_shadow` 与日志给「若真开会裁谁」。
- **先修排序再谈真开**：预算裁剪原先按**传入顺序**（=工具注册表顺序）从尾部裁，
  实际会裁「注册得晚」的工具；已改为 `budget_order`（chat 传主线装配顺序、orchestrator 传路由白名单），
  输出仍保持原顺序（不破坏前缀缓存）。
- **shadow 真实一轮账目**（37 个工具、预算 6000）：计划裁 8 个 ——
  ui_guard_check / xlsx_read / compress / read_spill / **run_lint / run_tests** /
  **ask_user_question / present**；受保护保留 5 个；估算 5,855 tok；**工具集实际未变**。
- **结论**：静态排序下 `run_tests` / `run_lint` 以及交互原语（`ask_user_question` / `present`，
  `merge_meta_tools` 追加在末尾）排得靠后 ⇒ 真开预算会先裁掉它们；
  **因此本轮只保留 shadow**；真开之前必须先把「跑测试 / 跑 lint」提进 boost（或改成按问句的相关性排序），
  再用 shadow 账目确认「被裁的都是这一轮用不到的」。
- **永不裁名单（2026-11-29 21:00 落地）**：`run_tests` / `run_lint` / `ask_user_question` / `present`
  进 `ALWAYS_KEEP`（按名字无条件保护，优先于「显式可裁」）。preview（cap 37）：boost 这四个
  **无增减**；把交互原语加进 boost 反而挤掉 run_tests / run_sandbox ⇒ 只走保护名单，不动 boost / max_tools。
- **shadow 复测**：预算 6000 太紧（would_drop 10，含 search_files / docx_read）；调到 **7000** 后
  would_drop 只剩 **compress / read_spill**（used 6,898、applied=false、工具集不变），四个永不裁一个不碰。
  下一步：观察一周，若 `would_drop` 始终只含可选工具，再把 `CP_TOOLSET_SCHEMA_TOKEN_BUDGET_SHADOW` 置 0 真开。
