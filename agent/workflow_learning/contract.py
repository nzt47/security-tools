# -*- coding: utf-8 -*-
"""IR v0 契约（Phase 1，2026-12-26）：expect 断言 / 副作用分级 / 重试配置。

为什么独立成模块：这些字段是声明式 IR 的「可校验后置条件」，模型、执行器、dry-run
必须共用同一判定（单一事实源）；纯函数、无 I/O、不依赖项目内部模块，便于单测与复用。

判定口径（fail-closed）：未知 expect 键一律判失败；未知 side_effect 拒绝；retry 超界拒绝。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional, Tuple

#: 步骤副作用分级（read 允许 dry-run 真实预检；其余 dry-run 只出预览）
SIDE_EFFECTS: Tuple[str, ...] = ("read", "write", "execute", "extend")

#: expect 支持的断言键（全部是纯判定，不调模型）
EXPECT_KEYS = frozenset({
    "non_empty", "contains", "not_contains", "equals", "regex",
    "json_has_keys", "min_chars", "max_chars",
})

#: retry 允许的键与上限
RETRY_KEYS = frozenset({"times", "backoff_ms"})
MAX_RETRY_TIMES = 5
MAX_BACKOFF_MS = 60000
#: 注：Phase 1 执行器持工作流锁运行（锁纪律禁止锁内 sleep），backoff_ms 目前只做
#: 配置/记录、不实际等待；Phase 1b 把重试循环移出锁后再启用退避。


def validate_expect(expect: Any) -> None:
    """校验 expect 结构；不合法抛 ValueError（模型创建期即失败，不等到执行）。"""
    if expect is None:
        return
    if not isinstance(expect, dict):
        raise ValueError("expect 必须是对象（dict）")
    unknown = sorted(set(expect) - EXPECT_KEYS)
    if unknown:
        raise ValueError(f"expect 含未知键: {unknown}（支持 {sorted(EXPECT_KEYS)}）")
    for key in ("non_empty",):
        if key in expect and not isinstance(expect[key], bool):
            raise ValueError(f"expect.{key} 必须是 bool")
    for key in ("contains", "not_contains"):
        if key in expect:
            val = expect[key]
            if not isinstance(val, (str, list, tuple)) or not val:
                raise ValueError(f"expect.{key} 必须是字符串或非空字符串列表")
    if "regex" in expect and not isinstance(expect["regex"], str):
        raise ValueError("expect.regex 必须是字符串")
    if "json_has_keys" in expect:
        val = expect["json_has_keys"]
        if not isinstance(val, (list, tuple)) or not val or not all(isinstance(x, str) for x in val):
            raise ValueError("expect.json_has_keys 必须是非空字符串列表")
    for key in ("min_chars", "max_chars"):
        if key in expect:
            val = expect[key]
            if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                raise ValueError(f"expect.{key} 必须是非负整数")


def validate_retry(retry: Any) -> None:
    """校验 retry 结构；不合法抛 ValueError。"""
    if retry is None:
        return
    if not isinstance(retry, dict):
        raise ValueError("retry 必须是对象（dict）")
    unknown = sorted(set(retry) - RETRY_KEYS)
    if unknown:
        raise ValueError(f"retry 含未知键: {unknown}（支持 {sorted(RETRY_KEYS)}）")
    if "times" in retry:
        times = retry["times"]
        if not isinstance(times, int) or isinstance(times, bool) or not (0 <= times <= MAX_RETRY_TIMES):
            raise ValueError(f"retry.times 必须是 0..{MAX_RETRY_TIMES} 的整数")
    if "backoff_ms" in retry:
        backoff = retry["backoff_ms"]
        if not isinstance(backoff, int) or isinstance(backoff, bool) or not (0 <= backoff <= MAX_BACKOFF_MS):
            raise ValueError(f"retry.backoff_ms 必须是 0..{MAX_BACKOFF_MS} 的整数")


def retry_plan(retry: Optional[Dict[str, Any]]) -> Tuple[int, int]:
    """返回 (重试次数, 退避毫秒)；retry 为空 → (0, 0)。非法值 fail-closed 当 0。"""
    if not retry:
        return 0, 0
    try:
        times = int(retry.get("times", 0) or 0)
        backoff = int(retry.get("backoff_ms", 0) or 0)
    except Exception:  # noqa: BLE001
        return 0, 0
    return max(0, min(MAX_RETRY_TIMES, times)), max(0, min(MAX_BACKOFF_MS, backoff))


def step_side_effect(step: Any) -> str:
    """步骤副作用：显式声明优先；未声明按 write 处理（dry-run 采取保守策略）。"""
    value = str(getattr(step, "side_effect", None) or "").strip().lower()
    return value if value in SIDE_EFFECTS else "write"


def _as_text(output: Any) -> str:
    if isinstance(output, str):
        return output
    try:
        return json.dumps(output, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return str(output)


def evaluate_expect(expect: Optional[Dict[str, Any]], output: Any) -> Tuple[bool, str]:
    """执行 expect 断言；返回 (是否通过, 失败说明)。空 expect 恒通过。"""
    if not expect:
        return True, ""
    if not isinstance(expect, dict):
        return False, "expect 必须是对象"
    unknown = sorted(set(expect) - EXPECT_KEYS)
    if unknown:
        return False, f"未知 expect 键: {unknown}"
    text = _as_text(output)
    for key, want in expect.items():
        if key == "non_empty":
            if want and not text.strip():
                return False, "non_empty 不满足（输出为空）"
        elif key == "contains":
            items = [want] if isinstance(want, str) else list(want)
            for item in items:
                if str(item) not in text:
                    return False, f"contains 不满足（缺少 {item!r}）"
        elif key == "not_contains":
            items = [want] if isinstance(want, str) else list(want)
            for item in items:
                if str(item) in text:
                    return False, f"not_contains 不满足（出现 {item!r}）"
        elif key == "equals":
            if output != want:
                return False, "equals 不满足"
        elif key == "regex":
            try:
                if not re.search(str(want), text):
                    return False, f"regex 不满足（{want!r}）"
            except re.error as exc:
                return False, f"regex 非法: {exc}"
        elif key == "json_has_keys":
            data = output
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except Exception:  # noqa: BLE001
                    return False, "输出不是合法 JSON"
            if not isinstance(data, dict):
                return False, "输出不是 JSON 对象"
            missing = [k for k in want if k not in data]
            if missing:
                return False, f"json_has_keys 缺少键: {missing}"
        elif key == "min_chars":
            if len(text) < int(want):
                return False, f"min_chars 不满足（{len(text)} < {want}）"
        elif key == "max_chars":
            if len(text) > int(want):
                return False, f"max_chars 不满足（{len(text)} > {want}）"
    return True, ""
