"""编排的**常量路径**（叶子模块：不 import 本包任何东西）。

【为什么单独一个文件】`runs.py` 只需要 `RUN_ROOT`，却原本
`from agent.orchestration.runtime import RUN_ROOT` —— 于是 runs ↔ runtime 在静态依赖图上成环
（observability-ci 的「架构规则校验」no_circular_dependency 因此长期红，2026-11-30 实测）。
把共用常量下沉到叶子模块后，两边都只依赖这里，环消失（口径 §11：跨模块共用的东西下沉到叶子模块）。

【纪律】本文件只放**常量**，不放函数、不做 IO、不读 env（env 读点在 runtime 里统一登记）。
"""
from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]

#: run 目录根（常量路径；每个 run 一个子目录，只写这里）
RUN_ROOT = _ROOT / "data" / "orchestration"

__all__ = ["RUN_ROOT"]
