---
id: pd-verification-before-completion-af010352-skill
name: verification-before-completion
description: Use when about to claim work is complete, fixed, or passing, before committing
  or creating PRs - requires running verification commands and confirming output before
  making any success claims; evidence before assertions always。由 1 份素材蒸馏生成
content_type: markdown
category: custom
tags:
- external
- completion
- verification
- from_knowledge
- before
- distilled
author: process_distill
source: knowledge_distill
status: approved
enabled: true
description_zh: 在准备宣布工作已完成、问题已修复或测试已通过之前（比如在提交代码或创建 PR 之前），必须先运行验证命令并确认输出结果，绝不能凭空宣称成功。记住：先拿证据，再做断言。由
  1 份素材蒸馏生成
version: 0.1.0
when_not_to_use: 与「verification-before-completion」的适用场景不匹配、缺少必要输入/权限，或用户要求直接执行高风险操作时不要用本技能。
side_effects: 仅提供提示词指引，不直接写入或调用外部服务；实际工具调用仍受审批与权限闸门约束。
---

# verification-before-completion

Use when about to claim work is complete, fixed, or passing, before committing or creating PRs - requires running verification commands and confirming output before making any success claims; evidence before assertions always。由 1 份素材蒸馏生成

## 触发条件
- `verification`
- `before`
- `completion`

## 步骤清单
### 步骤 1: （纯指令）
- IDENTIFY: What command proves this claim?

### 步骤 2: （纯指令）
- RUN: Execute the FULL command (fresh, complete)

### 步骤 3: （纯指令）
- READ: Full output, check exit code, count failures

### 步骤 4: （纯指令）
- VERIFY: Does output confirm the claim?

### 步骤 5: （纯指令）
- If NO: State actual status with evidence

### 步骤 6: （纯指令）
- If YES: State claim WITH evidence

### 步骤 7: （纯指令）
- ONLY THEN: Make the claim

### 步骤 8: （纯指令）
- Using "should", "probably", "seems to"

### 步骤 9: （纯指令）
- Expressing satisfaction before verification ("Great!", "Perfect!", "Done!", etc.)

### 步骤 10: （纯指令）
- About to commit/push/PR without verification

### 步骤 11: （纯指令）
- Trusting agent success reports

### 步骤 12: （纯指令）
- Relying on partial verification

### 步骤 13: （纯指令）
- Thinking "just this once"

### 步骤 14: （纯指令）
- Tired and wanting work over

### 步骤 15: （纯指令）
- ANY wording implying success without having run verification

### 步骤 16: （纯指令）
- your human partner said "I don't believe you" - trust broken

### 步骤 17: （纯指令）
- Undefined functions shipped - would crash

### 步骤 18: （纯指令）
- Missing requirements shipped - incomplete features

### 步骤 19: （纯指令）
- Time wasted on false completion → redirect → rework

### 步骤 20: （纯指令）
- Violates: "Honesty is a core value. If you lie, you'll be replaced."

### 步骤 21: （纯指令）
- ANY variation of success/completion claims

### 步骤 22: （纯指令）
- ANY expression of satisfaction

### 步骤 23: （纯指令）
- ANY positive statement about work state

### 步骤 24: （纯指令）
- Committing, PR creation, task completion

### 步骤 25: （纯指令）
- Moving to next task

### 步骤 26: （纯指令）
- Delegating to agents

### 步骤 27: （纯指令）
- Exact phrases

### 步骤 28: （纯指令）
- Paraphrases and synonyms

### 步骤 29: （纯指令）
- Implications of success

### 步骤 30: （纯指令）
- ANY communication suggesting completion/correctness

## 来源
- verification-before-completion

## 示例

> 以下示例摘自上文正文（逐字引用，未新增内容）。

```
### 步骤 1: （纯指令）
- IDENTIFY: What command proves this claim?
```
