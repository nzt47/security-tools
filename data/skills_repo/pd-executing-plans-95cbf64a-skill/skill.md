---
id: pd-executing-plans-95cbf64a-skill
name: executing-plans
description: Use when you have a written implementation plan to execute in a separate
  session with review checkpoints。由 1 份素材蒸馏生成
content_type: markdown
category: custom
tags:
- external
- plans
- executing
- from_knowledge
- distilled
author: process_distill
source: knowledge_distill
status: approved
enabled: true
description_zh: 当你有一份书面实施计划，准备在单独的会话中执行，并且需要设置审查节点时，就可以使用它。由 1 份素材蒸馏生成
version: 0.1.0
when_not_to_use: 与「executing-plans」的适用场景不匹配、缺少必要输入/权限，或用户要求直接执行高风险操作时不要用本技能。
side_effects: 仅提供提示词指引，不直接写入或调用外部服务；实际工具调用仍受审批与权限闸门约束。
---

# executing-plans

Use when you have a written implementation plan to execute in a separate session with review checkpoints。由 1 份素材蒸馏生成

## 触发条件
- `executing`
- `plans`

## 步骤清单
### 步骤 1: （纯指令）
- Read plan file

### 步骤 2: （纯指令）
- Review critically - identify any questions or concerns about the plan

### 步骤 3: （纯指令）
- If concerns: Raise them with your human partner before starting

### 步骤 4: （纯指令）
- If no concerns: Create TodoWrite and proceed

### 步骤 5: （纯指令）
- Mark as in_progress

### 步骤 6: （纯指令）
- Follow each step exactly (plan has bite-sized steps)

### 步骤 7: （纯指令）
- Run verifications as specified

### 步骤 8: （纯指令）
- Mark as completed

### 步骤 9: （纯指令）
- Announce: "I'm using the finishing-a-development-branch skill to complete this work."

### 步骤 10: （纯指令）
- REQUIRED SUB-SKILL: Use superpowers:finishing-a-development-branch

### 步骤 11: （纯指令）
- Follow that skill to verify tests, present options, execute choice

### 步骤 12: （纯指令）
- Hit a blocker (missing dependency, test fails, instruction unclear)

### 步骤 13: （纯指令）
- Plan has critical gaps preventing starting

### 步骤 14: （纯指令）
- You don't understand an instruction

### 步骤 15: （纯指令）
- Verification fails repeatedly

### 步骤 16: （纯指令）
- Partner updates the plan based on your feedback

### 步骤 17: （纯指令）
- Fundamental approach needs rethinking

### 步骤 18: （纯指令）
- Review plan critically first

### 步骤 19: （纯指令）
- Follow plan steps exactly

### 步骤 20: （纯指令）
- Don't skip verifications

### 步骤 21: （纯指令）
- Reference skills when plan says to

### 步骤 22: （纯指令）
- Stop when blocked, don't guess

### 步骤 23: （纯指令）
- Never start implementation on main/master branch without explicit user consent

### 步骤 24: （纯指令）
- superpowers:using-git-worktrees - Ensures isolated workspace (creates one or verifies existing)

### 步骤 25: （纯指令）
- superpowers:writing-plans - Creates the plan this skill executes

### 步骤 26: （纯指令）
- superpowers:finishing-a-development-branch - Complete development after all tasks

## 来源
- executing-plans

## 示例

> 以下示例摘自上文正文（逐字引用，未新增内容）。

```
### 步骤 1: （纯指令）
- Read plan file
```
