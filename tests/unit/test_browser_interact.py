# -*- coding: utf-8 -*-
"""browser_interact（QuickNote 167 缺口补齐）——用假浏览器覆盖动作与 SSRF 落地复检。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import agent.tools.browser_tools as bt


class _El:
    def __init__(self, text="", tag=""):
        self.text = text; self.tag = tag; self.clicks = 0; self.cleared = 0; self.sent = []
    def click(self): self.clicks += 1
    def clear(self): self.cleared += 1
    def send_keys(self, v): self.sent.append(v)


class _Browser:
    def __init__(self):
        self.current_url = "https://example.com/page"
        self.title = "示例页面"
        self.body = _El(text="页面正文内容", tag="body")
        self.css = {}
        self.scripts = []
        self.active = _El()
        self.switch_to = SimpleNamespace(active_element=self.active)
    def find_element(self, by, sel):
        if sel == "body": return self.body
        return self.css.setdefault(sel, _El())
    def execute_script(self, script): self.scripts.append(script)


@pytest.fixture
def fake(monkeypatch):
    b = _Browser()
    monkeypatch.setattr(bt, "get_browser", lambda *a, **k: b)
    monkeypatch.setattr(bt, "_landing_guard", lambda browser: None)
    return b


def test_click_type_clear_select(fake):
    btn = fake.css.setdefault("#btn", _El())
    assert bt.browser_interact("click", "#btn")["ok"] is True and btn.clicks == 1
    inp = fake.css.setdefault("#q", _El())
    r = bt.browser_interact("type", "#q", "hello")
    assert r["ok"] is True and inp.cleared == 1 and inp.sent == ["hello"]
    assert bt.browser_interact("clear", "#q")["ok"] is True and inp.cleared == 2


def test_scroll_and_get_text(fake):
    assert bt.browser_interact("scroll", value="bottom")["ok"] is True
    assert any("scrollHeight" in s for s in fake.scripts)
    r = bt.browser_interact("get_text")
    assert r["ok"] is True and r["text"] == "页面正文内容" and r["title"] == "示例页面"


def test_wait_and_validation(fake):
    assert bt.browser_interact("wait", seconds=0)["ok"] is True
    assert bt.browser_interact("nope")["ok"] is False
    assert bt.browser_interact("click")["ok"] is False
    assert bt.browser_interact("click", "x" * 501)["ok"] is False
    assert bt.browser_interact("press_key", value="NOT_A_KEY")["ok"] is False


def test_press_key_to_active_element(fake, monkeypatch):
    import selenium.webdriver.common.keys as _k  # noqa: F401 依赖可用
    r = bt.browser_interact("press_key", value="ENTER")
    assert r["ok"] is True and len(fake.active.sent) == 1


def test_landing_guard_blocks_private_redirect(monkeypatch):
    b = _Browser()
    b.current_url = "http://127.0.0.1/admin"
    import agent.guardrails.ssrf_guard as ssrf
    monkeypatch.setattr(ssrf, "check_url", lambda url: SimpleNamespace(allowed=False, reason="内网地址", is_internal=True, host="127.0.0.1", category="private"))
    monkeypatch.setattr(ssrf, "audit_block", lambda *a, **k: None)
    blocked = bt._landing_guard(b)
    assert blocked and blocked["blocked"] is True
    monkeypatch.setattr(bt, "get_browser", lambda *a, **k: b)
    r = bt.browser_interact("get_text")
    assert r["ok"] is False and r["blocked"] is True
