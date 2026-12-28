#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""运行时能力探测脚本（薄入口；实现见 agent/runtime_capability.py）。

用法::
    python scripts/audit/runtime_capability_probe.py            # 单行摘要
    python scripts/audit/runtime_capability_probe.py --json     # 完整 JSON
    python scripts/audit/runtime_capability_probe.py --check    # 关键项失败退出 1
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.runtime_capability import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())