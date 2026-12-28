---
id: solution-eval
name: 方案评估
description: "Use when the user asks to compare design, refactor, or implementation options against explicit goals, constraints, risks, costs, and evidence, and expects a clear recommendation with rollback. Not for executing changes, writing code, or open-ended brainstorming."
description_zh: 方案评估：按目标、约束、风险、成本与证据对比候选方案并给出推荐；只读，不直接实施。
category: custom
tags:
- evaluation
- design
- governance
version: 1.0.0
enabled: true
status: approved
author: yunshu
source: manual
content_type: markdown
when_not_to_use: 用户要直接实施、写代码或纯创意发散时不要用；实施走主流程与审批，创意发散用头脑风暴类技能。
side_effects: 只读评估；不修改代码/配置；仅在用户明确要求时才写评估报告。
---

# 方案评估

## 何时使用

- 用户要求在多个方案/架构/重构路径之间做选择或评审。
- 需要列出评判标准、权衡、失败模式、迁移/回滚成本和推荐结论。
- 已有一份方案文档或若干候选，需要可追溯的对比结论。

## 何时不该用

- 用户已明确要做某个方案、只等你执行。
- 用户只是要创意清单或没有约束的发散（先收敛标准再评估）。
- 缺少任何可验证约束且用户拒绝补充时，不要编造评分。

## 步骤

1. 先复述目标、约束、验收标准与不可协商边界。
2. 对每个候选方案按同一组维度打分/定性：收益、成本、风险、可逆性、验证方式。
3. 给出明确推荐、前提条件与回滚/兜底方案；指出未验证假设。
4. 只输出评估，不擅自实施；需要实施时交给主流程审批执行。

## 输出契约

- 结论先行；对比表 + 推荐理由 + 风险/未验证项。
- 不编造基准数据；缺数据时写“待评测”并给最小评测建议。

## 示例

- “是保留 N 套提示词还是合并成一套？” → 按 token、缓存、维护成本、行为回归四个维度对比并推荐。

## 约束 / 反例

- 反例：只列优点不给回滚与失败模式。
- 反例：没有评测数据却声称“效果更好”。
