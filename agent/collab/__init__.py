# -*- coding: utf-8 -*-
"""DSH ↔ 云枢 协作层（2026-12-15）。

三个部件：
  - ledger：双方共享的 append-only 协作台账（data/collab/ledger.jsonl + acks.jsonl）；
  - git_activity：仓库 git / CI 状态的只读快照（双方看到同一份事实）；
  - context_block：把「协作台账 + git/CI」渲染成易变提示块，接入云枢对话链路；
    并告诉云枢如何通过 collab_write 工具回复 DSH。

口径见 docs/collab/DSH协作方法与工作流程.md 与 docs/handoff/口径.md §55。
"""
from __future__ import annotations

__all__ = ["ledger", "git_activity", "context_block"]
