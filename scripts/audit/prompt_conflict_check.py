#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""提示词规则冲突检测脚本（薄入口；实现见 agent/prompt_conflict.py）。

用法::
    python scripts/audit/prompt_conflict_check.py           # 人读摘要
    python scripts/audit/prompt_conflict_check.py --check   # 有冲突退出 1
    python scripts/audit/prompt_conflict_check.py --json    # 机器可读
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.prompt_conflict import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())