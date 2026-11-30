# P5 放行取证：6 个会话的 order_same_ts（2026-12-01）

> 用途：给 Owner 拍板「排除 or 写明可解释」提供可复核证据。**本文不含灰度名单、不改任何事件/消息**
> （append-only 口径）。数字来自 2026-11-30 20:55 的演练报告
> `data/session_events/_drills/20261130_205552/_drill_report.json`（运行期产物，不进库）。

## 1. 结论

- 演练：**74** 个可比会话，**68** 逐行相等（`eligible_sessions`），**6** 个不是逐行相等，共 **20 行**。
- 这 20 行**全部**是同一 `timestamp` 内 `user` / `assistant` 两行的**先后顺序不同**：
  条数相同、时间戳相同、正文相同（`order_same_ts`）。
- 已做**更强的复核**（比演练的整会话多重集更细）：把原副本与会话事件派生结果**按 timestamp 分组**，
  逐组比 `(role, content)` 多重集 —— **6/6 会话、164 行全部相等**，0 组不等。
  ⇒ 差异**只发生在同秒组内部的行序**，没有任何内容/条数/时间戳丢失。

## 2. 逐会话

| 会话 | 行数 | 时间戳组 | 差异行 | 方向（原 → 派生） |
|---|---|---|---|---|
| `sat_21` | 8 | 6 | 2（1 对） | user,assistant → assistant,user |
| `sess_20260627_015053_e005a920` | 24 | 21 | 2（1 对） | user,assistant → assistant,user |
| `sess_20260907_220445_39c3ebf7` | 58 | 51 | 10（5 对） | user,assistant → assistant,user |
| `sess_20260918_190237_d039716f` | 34 | 33 | 2（1 对） | user,assistant → assistant,user |
| `sess_20260919_225510_b7cafec3` | 30 | 28 | 2（1 对） | user,assistant → assistant,user |
| `sess_probe_cache_20261108` | 10 | 8 | 2（1 对） | assistant,user → user,assistant |

## 3. 为什么会这样（根因）

历史消息投影按 `(timestamp, id=sha256)` 排序；同秒写入的 user/assistant 两条，**sha256 先后不一定等于写入先后**
⇒ 派生结果里这对可能互换。事件本身 append-only、内容未变，**不需要也不能改**。

## 4. 两个选项与影响

| 选项 | D1 名单 | 覆盖 | 代价 / 风险 |
|---|---|---|---|
| A 排除这 6 个 | 68 个 | 68 / 74 可比会话（**91.9%**） | 6 个老会话永远读不到 `READ=events` 档；其中含一个 58 行的大会话 |
| B 判据写明「同秒组内行序不计差异」 | 74 个 | **100%** 可比会话 | 判据必须带**多重集复核**（本文 §1 的做法），否则真出现同秒内容差异时会被放过 |

> 口径 §15 已写「`order_same_ts` 不算内容损坏（历史投影按 `(ts,id)` 排序）」——
> B 只是把这句话**落到 D1 名单的生成口径**上，并保留可复跑的复核。

## 5. 决定与落地（Owner 2026-12-01 选 B）

两个硬条件都已落地：

1. **分标注**：`scripts/audit/session_events_d1_list.py` 产出的名单里，68 个逐行相等是 `reason=clean`，
   这 6 个是 `reason=order_same_ts_explained`，不混写（可审计）；
2. **判据脚本化**（只读、无写入）：同秒组 `(role, content)` 多重集不等 ⇒ 这个会话不进名单；
   有未解释 / 无可比 / 名单为空 / 超 `MAX_READ_WHITELIST` ⇒ **整体拒绝出名单**（不给半份、不给空名单）。

名单**现在不写进 .env**：30 天时间锁满时重跑一次演练 + 生成器（eligible 会随会话增长变），
再写 `CP_SESSION_EVENTS_READ_SESSIONS` 并切 `READ=events`（单会话灰度 → 7 天稳定 → Phase D）。

## 6. 复核方法（任何人可重跑）

```text
1) python scripts/audit/session_events_rebuild_drill.py   # 产出 eligible/ineligible 与 diff 行
2) python scripts/audit/session_events_d1_list.py         # 名单 = eligible + 复核通过的 order_same_ts
   （退出码 0 才打印 env 行；1 = 拒绝出名单；2 = 环境错误）
   内部做的是：按 timestamp 分组，比 data/sessions/<sid>/messages.jsonl
   与 agent.session_events.messages_from_events(sid) 的 (role, content) 多重集
```

2026-12-01 复核：6/6 相等（本机只读，无写入）；生成器对本机最近一次演练的实测 =
**74 个名单（68 clean + 6 explained）、退出码 0**。
