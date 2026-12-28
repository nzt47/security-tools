---
id: status-audit
name: 现状核查
description: "Use when the user asks for an evidence-backed status audit of a repository, module, prompt, configuration switch, or system behavior. Collect real files, configs, tests, and runtime readings, then report facts, gaps, risks, and next steps. Not for implementing changes or quick factual lookup."
description_zh: 现状核查：先读现场证据，输出事实、缺口、风险与建议；只读，不直接修改文件。
category: custom
tags:
- audit
- governance
- evidence
version: 1.0.0
enabled: true
status: approved
author: yunshu
source: manual
content_type: markdown
when_not_to_use: 用户要直接改代码、实施改造或只需一句事实回答时不要用；实施类任务走主流程并遵守审批闸门。
side_effects: 只读审计；默认不写文件、不执行副作用命令；仅在用户明确要求时才生成报告文件。
---

# 现状核查

## 何时使用

- 用户问“现在是什么状态 / 哪些已落地 / 哪些是假开关 / 有没有漏接线”。
- 需要把结论建立在文件、配置、测试、运行期读数上，而不是凭印象。
- 审计对象是仓库某个模块、提示词、配置开关或一次故障的现象。

## 何时不该用

- 用户要求直接实现、重构或修复（走主流程并遵守审批/验证）。
- 只需要一句确定事实的快速查询（直接查证回答即可）。
- 纯创意/方案发散（用 solution-eval 或直接讨论）。

## 步骤

1. 明确审计问题、范围与判定标准（什么算通过/未落地）。
2. 只读收集证据：源码、配置、台账、测试、运行期产物；记录路径与行号/时间戳。
3. 对每个结论标注证据来源；区分事实、推断、未验证项。
4. 输出缺口清单（影响 + 建议动作 + 是否阻塞），不把“应该可以”当结论。

## 输出契约

- 结论先行；每条结论附证据路径/命令/读数。
- 不确定或未实测的项显式标“未验证”，并给出最小验证命令。
- 只读审计不顺手修改文件；需要改动时先征得用户授权。

## 示例

- “检查身份提示词哪些节真的生效” → 读 `agent/system_prompt_config.py`、`data/system_prompt_config.json`、`tests/unit/test_prompt_*.py`，输出节→生效路径→测试覆盖表。

## 约束 / 反例

- 反例：只看配置文件就断言“已生效”，不核对运行时读取点。
- 反例：发现缺口后直接改代码（越界，应先报告并取得授权）。
