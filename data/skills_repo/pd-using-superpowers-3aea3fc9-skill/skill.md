---
id: pd-using-superpowers-3aea3fc9-skill
name: using-superpowers
description: Use when starting any conversation - establishes how to find and use
  skills, requiring Skill tool invocation before ANY response including clarifying
  questions。由 1 份素材蒸馏生成
content_type: markdown
category: custom
tags:
- external
- superpowers
- from_knowledge
- using
- distilled
author: process_distill
source: knowledge_distill
status: approved
enabled: true
description_zh: 在每次开启对话时使用——用于确立查找和使用技能的方式，要求在做出任何回应（包括澄清性问题）之前，都必须先调用技能工具（Skill tool）。由
  1 份素材蒸馏生成
version: 0.1.0
when_not_to_use: 与「using-superpowers」的适用场景不匹配、缺少必要输入/权限，或用户要求直接执行高风险操作时不要用本技能。
side_effects: 仅提供提示词指引，不直接写入或调用外部服务；实际工具调用仍受审批与权限闸门约束。
---

# using-superpowers

Use when starting any conversation - establishes how to find and use skills, requiring Skill tool invocation before ANY response including clarifying questions。由 1 份素材蒸馏生成

## 触发条件
- `using`
- `superpowers`

## 步骤清单
### 步骤 1: （纯指令）
- User's explicit instructions (CLAUDE.md, GEMINI.md, AGENTS.md, direct requests) — highest priority

### 步骤 2: （纯指令）
- Superpowers skills — override default system behavior where they conflict

### 步骤 3: （纯指令）
- Default system prompt — lowest priority

### 步骤 4: （纯指令）
- Process skills first (brainstorming, debugging) - these determine HOW to approach the task

## 来源
- using-superpowers

## 示例

> 以下示例摘自上文正文（逐字引用，未新增内容）。

```
### 步骤 1: （纯指令）
- User's explicit instructions (CLAUDE.md, GEMINI.md, AGENTS.md, direct requests) — highest priority
```
