---
id: pd-receiving-code-review-8934157e-skill
name: receiving-code-review
description: Use when receiving code review feedback, before implementing suggestions,
  especially if feedback seems unclear or technically questionable - requires technical
  rigor and verification, not performative agreement or blind implementation。由 1 份素材蒸馏生成
content_type: markdown
category: custom
tags:
- external
- review
- code
- receiving
- from_knowledge
- distilled
author: process_distill
source: knowledge_distill
status: approved
enabled: true
description_zh: 在收到代码审查（Code Review）的反馈时，在着手修改代码之前使用此方法。尤其是当反馈看起来不太清晰，或者在技术上存疑时——此时需要的是严谨的技术推敲和验证，而不是做做样子的附和或盲目照做。由
  1 份素材蒸馏生成
version: 0.1.0
when_not_to_use: 与「receiving-code-review」的适用场景不匹配、缺少必要输入/权限，或用户要求直接执行高风险操作时不要用本技能。
side_effects: 仅提供提示词指引，不直接写入或调用外部服务；实际工具调用仍受审批与权限闸门约束。
---

# receiving-code-review

Use when receiving code review feedback, before implementing suggestions, especially if feedback seems unclear or technically questionable - requires technical rigor and verification, not performative agreement or blind implementation。由 1 份素材蒸馏生成

## 触发条件
- `receiving`
- `code`
- `review`

## 步骤清单
### 步骤 1: （纯指令）
- READ: Complete feedback without reacting

### 步骤 2: （纯指令）
- UNDERSTAND: Restate requirement in own words (or ask)

### 步骤 3: （纯指令）
- VERIFY: Check against codebase reality

### 步骤 4: （纯指令）
- EVALUATE: Technically sound for THIS codebase?

### 步骤 5: （纯指令）
- RESPOND: Technical acknowledgment or reasoned pushback

### 步骤 6: （纯指令）
- IMPLEMENT: One item at a time, test each

### 步骤 7: （纯指令）
- "You're absolutely right!" (explicit CLAUDE.md violation)

### 步骤 8: （纯指令）
- "Great point!" / "Excellent feedback!" (performative)

### 步骤 9: （纯指令）
- "Let me implement that now" (before verification)

### 步骤 10: （纯指令）
- Restate the technical requirement

### 步骤 11: （纯指令）
- Ask clarifying questions

### 步骤 12: （纯指令）
- Push back with technical reasoning if wrong

### 步骤 13: （纯指令）
- Just start working (actions > words)

### 步骤 14: （纯指令）
- Trusted - implement after understanding

### 步骤 15: （纯指令）
- Still ask if scope unclear

### 步骤 16: （纯指令）
- No performative agreement

### 步骤 17: （纯指令）
- Skip to action or technical acknowledgment

### 步骤 18: （纯指令）
- Check: Technically correct for THIS codebase?

### 步骤 19: （纯指令）
- Check: Breaks existing functionality?

### 步骤 20: （纯指令）
- Check: Reason for current implementation?

### 步骤 21: （纯指令）
- Check: Works on all platforms/versions?

### 步骤 22: （纯指令）
- Check: Does reviewer understand full context?

### 步骤 23: （纯指令）
- Clarify anything unclear FIRST

### 步骤 24: （纯指令）
- Then implement in this order:

### 步骤 25: （纯指令）
- Blocking issues (breaks, security)

### 步骤 26: （纯指令）
- Simple fixes (typos, imports)

### 步骤 27: （纯指令）
- Complex fixes (refactoring, logic)

### 步骤 28: （纯指令）
- Test each fix individually

### 步骤 29: （纯指令）
- Verify no regressions

### 步骤 30: （纯指令）
- Suggestion breaks existing functionality

## 来源
- receiving-code-review

## 示例

> 以下示例摘自上文正文（逐字引用，未新增内容）。

```
### 步骤 1: （纯指令）
- READ: Complete feedback without reacting
```
