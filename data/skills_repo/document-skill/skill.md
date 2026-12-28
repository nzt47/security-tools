---
id: document-skill
name: document-skill
description: '文档处理技能 - 让 AI 能够读取、解析、提取 PDF、DOCX、PPT 等文档的关键信息，支持文档解析、内容提取、关键信息整合、多格式文档处理、PDF/DOCX/PPT 读取、表格数据提取、图片素材提取、核心观点总结、行业数据整合、竞品分析内容提取、加密文档读取、跨文档内容合并、特定内容筛选、超链接提取、页面标题提取、文档修复、内容翻译、字数统计、错别字检查、目录生成。当用户要求分析文档、提取内容、总结报告时触发此技能。'
description_zh: '文档处理技能：读取/解析 PDF、DOCX、PPT，抽取表格与图片素材，做关键信息整合、跨文档合并、超链接与标题提取、目录生成。'
author: yunshu-ingestion
category: ingested
source: ingestion:openclaw
tags: [ingested, openclaw]
content_type: markdown
enabled: false
version: 1.0.2
status: draft
when_not_to_use: 与「document-skill」的适用场景不匹配、缺少必要输入/权限，或用户要求直接执行高风险操作时不要用本技能。
side_effects: 仅提供提示词指引，不直接写入或调用外部服务；实际工具调用仍受审批与权限闸门约束。
---

## 何时使用

用户需要解析文档、提取 PPT/PDF 内容、处理 WPS 文档时触发。

## Workflow

仅用于技能搜索展示，无执行命令

Tags: pdf,docx,ppt,document,document-pro,word,extract,parser,analysis,summary
