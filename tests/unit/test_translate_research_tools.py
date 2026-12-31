"""翻译封装 / 深度研究编排模板（2027-01-01 P2）合同测试。"""
from __future__ import annotations

import pytest

from agent import tools as T
from agent.context import session_title
from agent.tools import translate_research_tools as trt


class _Engine:
    def __init__(self, reply="你好世界", exc=None):
        self.reply = reply
        self.exc = exc
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if self.exc is not None:
            raise self.exc
        return self.reply


@pytest.fixture(autouse=True)
def _registered():
    trt.register_all()


def test_translate_success_strips_label(monkeypatch):
    eng = _Engine("译文：你好世界")
    monkeypatch.setattr(session_title, "build_llm", lambda timeout=30: eng)
    r = T.get_handler("translate")(text="hello", target="zh")
    assert r["ok"] is True and r["text"] == "你好世界" and r["target"] == "zh"
    assert eng.calls and "中文" in eng.calls[0][1]["system_prompt"]


def test_translate_validates_inputs(monkeypatch):
    monkeypatch.setattr(session_title, "build_llm", lambda timeout=30: _Engine())
    assert T.get_handler("translate")(text="  ")["code"] == "bad_text"
    assert T.get_handler("translate")(text="hi", target="xx")["code"] == "bad_target"
    assert T.get_handler("translate")(text="x" * 6001)["code"] == "text_too_long"


def test_translate_llm_unavailable(monkeypatch):
    def boom(timeout=30):
        raise RuntimeError("no llm config")
    monkeypatch.setattr(session_title, "build_llm", boom)
    r = T.get_handler("translate")(text="hello")
    assert r["ok"] is False and r["code"] == "llm_unavailable"


def test_translate_upstream_error(monkeypatch):
    monkeypatch.setattr(session_title, "build_llm", lambda timeout=30: _Engine(exc=RuntimeError("boom")))
    r = T.get_handler("translate")(text="hello")
    assert r["ok"] is False and r["code"] == "translate_failed"


def test_deep_research_default_zh_template():
    r = T.get_handler("deep_research")(topic="AI 安全")
    assert r["ok"] is True and r["depth"] == "standard" and r["language"] == "zh"
    assert r["output_path"].startswith("reports/research-") and r["output_path"].endswith(".md")
    assert len(r["steps"]) == 7 and "摘要" in r["report_sections"]
    assert any("未验证" in c for c in r["constraints"])


def test_deep_research_en_deep_template():
    r = T.get_handler("deep_research")(topic="AI safety & policy", depth="deep", language="en")
    assert r["ok"] is True and r["depth"] == "deep" and r["language"] == "en"
    assert r["output_path"] == "reports/research-AI-safety-policy.md"
    assert "Summary" in r["report_sections"]
    assert any("Never fabricate" in c for c in r["constraints"])


def test_deep_research_validates_inputs():
    assert T.get_handler("deep_research")(topic="  ")["code"] == "bad_topic"
    assert T.get_handler("deep_research")(topic="x", depth="extreme")["code"] == "bad_depth"
    assert T.get_handler("deep_research")(topic="x", language="fr")["code"] == "bad_language"


def test_registered_with_schemas():
    names = {t["name"] for t in T.list_tools()}
    assert {"translate", "deep_research"} <= names
    assert T.get_tool_schema("translate")["required"] == ["text"]
    assert T.get_tool_schema("deep_research")["required"] == ["topic"]
