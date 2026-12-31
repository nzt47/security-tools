# -*- coding: utf-8 -*-
"""自定义分身身份提示词模板库（QuickNote 164 Stage 1）。"""
import pytest

from agent.subagent import role_prompt_templates as rpt
from agent.subagent.role_prompt_library import prompt_sets_catalog, validate_library


def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(rpt, "TEMPLATES_FILE", tmp_path / "role_prompt_templates.json")


def test_新建_列表_更新_删除(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    assert rpt.list_templates() == []
    rec = rpt.create_template("code_review", "我的审查", "审 diff", "你是代码审查员。")
    assert rec["id"].startswith("custom-")
    assert rec["role_id"] == "code_review" and rec["title"] == "我的审查"
    assert rpt.list_templates("code_review") == [rec]
    assert rpt.list_templates("code_review")[0]["body"] == "你是代码审查员。"
    up = rpt.update_template(rec["id"], title="改名", body="新正文")
    assert up and up["title"] == "改名" and up["body"] == "新正文"
    assert rpt.get_template(rec["id"])["title"] == "改名"
    assert rpt.update_template("custom-missing", title="x") is None
    assert rpt.delete_template(rec["id"]) is True
    assert rpt.delete_template(rec["id"]) is False
    assert rpt.list_templates() == []


def test_校验_角色_必填_长度_占位符_同名(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        rpt.create_template("no_such_role", "t", "", "body")
    with pytest.raises(ValueError):
        rpt.create_template("code_review", "", "", "body")
    with pytest.raises(ValueError):
        rpt.create_template("code_review", "t", "", "")
    with pytest.raises(ValueError):
        rpt.create_template("code_review", "t", "", "x" * 2001)
    with pytest.raises(ValueError):
        rpt.create_template("code_review", "t", "", "含 {占位} 不行")
    rpt.create_template("code_review", "同名", "", "正文一")
    with pytest.raises(ValueError):
        rpt.create_template("code_review", "同名", "", "正文二")
    # 不同角色可同名
    rpt.create_template("generic_readonly", "同名", "", "正文三")


def test_方案库投影追加自定义且静态库校验不变(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    assert validate_library() == []
    base = {g["role_id"]: {s["id"] for s in g["sets"]} for g in prompt_sets_catalog()}
    assert all(len(v) >= 2 for v in base.values())
    rec = rpt.create_template("code_review", "自定义审查", "审 diff", "自定义正文")
    cat = prompt_sets_catalog()
    g = next(x for x in cat if x["role_id"] == "code_review")
    custom = [s for s in g["sets"] if s.get("custom")]
    assert [s["id"] for s in custom] == [rec["id"]]
    assert custom[0]["chars"] == len("自定义正文") and custom[0]["body"] == "自定义正文"
    # 静态方案仍全在
    assert base["code_review"] <= {s["id"] for s in g["sets"]}
    assert validate_library() == []


def test_缺失或损坏文件按空处理(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    rpt.TEMPLATES_FILE.write_text("{not json", encoding="utf-8")
    assert rpt.list_templates() == []
    assert rpt.templates_as_prompt_sets() == {}
