# -*- coding: utf-8 -*-
"""Trae Markdown / Claude 上下文剥离的 ReDoS 回归（2026-12-31 CodeQL py/polynomial-redos）。

用大量重复标记的对抗文本验证：visible_text / parse_tools / assistant_reply / parse_header /
_strip_claude_context 都在线性时间内完成，且语义（成对标签被移除、未闭合标记保留）正确。
"""
from __future__ import annotations

import time

from agent import trae_markdown as tm
from agent import session_import as si


def _fast(fn, *a, budget=2.0, **kw):
    t = time.monotonic()
    out = fn(*a, **kw)
    dt = time.monotonic() - t
    assert dt < budget, "%s took %.2fs" % (getattr(fn, '__name__', fn), dt)
    return out


def test_details_repeated_open_tags_linear():
    bad = "<details>" * 5000 + "x"
    out = _fast(tm.visible_text, "assistant", bad)
    assert out == bad  # 只有开放标签、没有闭合标签 ⇒ 不剥除（与原非贪婪正则一致）


def test_details_pairs_removed():
    assert tm.visible_text("assistant", "a<details>hide</details>b") == "ab"


def test_wrapper_repeated_open_tags_linear():
    bad = "<command-args>" * 5000 + "x"
    out = _fast(tm.visible_text, "user", bad)
    assert out == bad


def test_wrapper_pairs_removed():
    assert tm.visible_text("user", "x<system-reminder>hide</system-reminder>y") == "xy"
    assert tm.visible_text("user", "x<command-args a='b'>hide</command-args>y") == "xy"


def test_result_blocks_linear():
    bad = "<details>" * 5000 + tm._RESULT_MARKER
    assert _fast(tm.parse_tools, bad) == []


def test_header_meta_and_title_parse():
    text = ("# Title   \n- **来源程序**: TRAE SOLO CN\n"
            "- **创建时间**: 2026-12-30 10:00:00\n"
            "## 👤 用户 · 2026-12-30 10:00:00\nhi\n")
    h = _fast(tm.parse_header, text)
    assert h["title"] == "Title"
    assert h["source"] == "TRAE SOLO CN"
    assert h["created_at"].startswith("2026-12-30")
    # 大量尾随空格不回溯
    bad = "# " + " " * 20000 + "T" + " " * 20000 + "\n"
    assert _fast(tm.parse_header, bad)["title"] == "T"


def test_tilde_json_linear_and_equivalent():
    assert tm._find_tilde_json("x ~~~ {\"a\": 1} ~~~ y") == "{\"a\": 1}"
    assert tm._find_tilde_json("~~~ notjson ~~~") is None
    bad = "~~~{" * 20000
    assert _fast(tm._find_tilde_json, bad) is None


def test_claude_context_strip_linear():
    bad = "<system-reminder>" * 5000 + "x"
    out = _fast(si._strip_claude_context, bad)
    assert out == bad
    assert _fast(si._strip_claude_context, "a<ide_opened_file>x</ide_opened_file> b") == "ab"
