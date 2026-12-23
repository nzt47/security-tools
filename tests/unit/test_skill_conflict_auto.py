# -*- coding: utf-8 -*-
"""冲突自动处置（conflict_auto）：规则判据、只停用不删除、可撤销（2026-10-30）。"""
from __future__ import annotations

import json

import pytest

from agent.skills_mgmt import conflict_auto
from agent.skills_mgmt.models import ReviewFinding, ReviewResult, Skill
from agent.skills_mgmt.service import SkillsMgmtService


def _svc(tmp_path, monkeypatch):
    monkeypatch.setenv("CP_SKILL_USAGE_LOG", str(tmp_path / "usage.jsonl"))
    monkeypatch.setattr(conflict_auto, "DECISIONS_PATH", tmp_path / "decisions.jsonl")
    return SkillsMgmtService(
        store_path=str(tmp_path / "skills.json"),
        repo_path=str(tmp_path / "repo"),
        class_registry_path=str(tmp_path / "classes.json"),
    )


def _seed(svc, sid, *, score=60.0, code="INT_SHARED_TRIGGER", enabled=True, tags=None,
          name=None, description="d", content="# c"):
    skill = Skill(id=sid, name=name or sid, description=description, content=content,
                  author="t", source="manual",
                  enabled=enabled, tags=list(tags or []))
    findings = ([ReviewFinding(code=code, severity="warn", message="与 X 共享触发词：demo",
                               category="compatibility")] if code else [])
    skill.review = ReviewResult(
        status="passed", score=score, security_score=90.0, quality_score=80.0,
        compatibility_score=70.0, auto_assessed=True, reviewed_by="auto",
        findings=findings,
    )
    svc.store.upsert(skill)
    return skill


class TestPlan:
    def test_low_score_without_usage_is_disable(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "low", score=60.0)
        out = conflict_auto.plan(svc)
        row = out["items"][0]
        assert row["action"] == "disable" and row["kind"] == "trigger_collision"
        # 没有 scripts/*.py ⇒ 不拿「0 执行」当证据（2026-11-09 口径）
        assert "0 命中/0 加载" in row["reason"]
        assert "执行不适用" in row["reason"]
        assert "0 执行" not in row["reason"]
        assert out["summary"]["disable"] == 1

    def test_low_score_with_scripts_keeps_exec_evidence(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "scripted", score=60.0)
        sc = tmp_path / "repo" / "scripted" / "scripts"
        sc.mkdir(parents=True)
        (sc / "main.py").write_text("print('{}')", encoding="utf-8")
        out = conflict_auto.plan(svc)
        assert "0 命中/0 加载/0 执行" in out["items"][0]["reason"]

    def test_high_score_without_usage_escalates_to_human(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "high", score=95.0)
        out = conflict_auto.plan(svc)
        assert out["items"][0]["action"] == "escalate"
        assert out["judge_calls"] == 0

    def test_judge_can_decide_ambiguous_case(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "high", score=95.0)
        calls = []

        def judge(item):
            calls.append(item["skill_id"])
            return "disable"

        out = conflict_auto.plan(svc, judge=judge)
        assert out["items"][0]["action"] == "disable"
        assert out["judge_calls"] == 1 and calls == ["high"]

    def test_operation_overlap_kind_and_increment(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "ovl", score=50.0, code="OVL_OPERATION_OVERLAP")
        out = conflict_auto.plan(svc)
        row = out["items"][0]
        assert row["kind"] == "operation_overlap"
        # 已找不到仍启用的重叠对象（旧发现项过期）⇒ 有增量 ⇒ 保持
        assert row["increment"] == "yes" and row["action"] == "keep"

    def test_operation_overlap_duplicate_without_usage_is_disable(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "identity-a", score=98.5, code="OVL_OPERATION_OVERLAP",
              name="身份塑造", description="定义智能体身份 语气 边界",
              content="身份 语气 边界 模板")
        _seed(svc, "identity-b", score=98.5, code=None,
              name="身份设定", description="定义智能体身份 语气 边界",
              content="身份 语气 边界 模板")
        rows = {i["skill_id"]: i for i in conflict_auto.plan(svc)["items"]}
        row = rows["identity-a"]
        assert row["increment"] == "no", "说明/正文实质重复 ⇒ 无增量"
        assert row["kind"] == "operation_overlap"
        assert row["action"] == "disable", "无增量且未使用 ⇒ 建议停用（不删除）"
        assert "系统判定无增量" in row["reason"] and "不删除" in row["reason"]

    def test_operation_overlap_distinct_content_is_keep(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "identity-a", score=50.0, code="OVL_OPERATION_OVERLAP",
              name="身份塑造", description="定义智能体身份 语气 边界 模板",
              content="身份 语气 边界 模板 示例")
        _seed(svc, "identity-b", score=50.0, code=None,
              name="身份设定", description="定义智能体身份 语气 边界 示例",
              content="完全不同的正文内容")
        rows = {i["skill_id"]: i for i in conflict_auto.plan(svc)["items"]}
        row = rows["identity-a"]
        assert row["increment"] == "yes"
        assert row["kind"] == "operation_overlap"
        assert row["action"] == "keep"
        assert "系统判定有增量" in row["reason"]

    def test_disabled_skill_is_skipped(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "off", score=10.0, enabled=False)
        assert conflict_auto.plan(svc)["items"] == []


class TestApplyUndo:
    def test_apply_requires_confirm(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "low", score=60.0)
        with pytest.raises(ValueError):
            conflict_auto.apply(svc, conflict_auto.plan(svc)["items"])

    def test_apply_disables_and_records_decision(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "low", score=60.0, tags=["imported"])
        out = conflict_auto.apply(svc, conflict_auto.plan(svc)["items"], confirm=True)
        assert out["count"] == 1
        skill = svc.get("low")
        assert skill.enabled is False, "自动处置只能停用（不删除）"
        assert "auto_dormant" in (skill.tags or []) and "imported" in (skill.tags or [])
        rows = conflict_auto.read_decisions()
        assert len(rows) == 1 and rows[0]["before"]["enabled"] is True
        assert rows[0]["action"] == "disable"

    def test_undo_restores_enabled_and_tags(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "low", score=60.0, tags=["imported"])
        conflict_auto.apply(svc, conflict_auto.plan(svc)["items"], confirm=True)
        did = conflict_auto.read_decisions()[0]["decision_id"]
        out = conflict_auto.undo(svc, did, confirm=True)
        assert out["restored_enabled"] is True
        skill = svc.get("low")
        assert skill.enabled is True and "auto_dormant" not in (skill.tags or [])

    def test_keep_items_are_not_touched(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "high", score=95.0)
        out = conflict_auto.apply(svc, conflict_auto.plan(svc)["items"], confirm=True)
        assert out["count"] == 0 and svc.get("high").enabled is True


class TestNativeIncrementJudgment:
    """2026-12-23（feedback 48263fb6）：系统主动判定原生重叠技能是否有增量。"""

    def test_builtin_native_skill_is_not_planned(self, tmp_path, monkeypatch):
        """内置原生能力技能本身不是「与原生功能重叠」，旧发现项也不进计划。"""
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "memory_summary", score=98.5, code="DUP_NATIVE_FUNC",
              name="memory_summary")
        assert conflict_auto.plan(svc)["items"] == []

    def test_core_duplicate_without_assets_is_no_increment_disable(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "ext-mem", score=98.5, code="DUP_NATIVE_FUNC",
              name="外部记忆摘要助手", description="压缩对话历史生成摘要",
              content="把长对话总结为记忆摘要")
        row = conflict_auto.plan(svc)["items"][0]
        assert row["increment"] == "no"
        assert row["action"] == "disable", "名/ID 直接命中原生能力且无脚本资产 ⇒ 无增量，即使高分也建议停用"
        assert "系统判定无增量" in row["reason"] and "不删除" in row["reason"]

    def test_incidental_overlap_is_increment_absorb(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "novel-outline", score=0.0, code="DUP_NATIVE_FUNC",
              name="novel-outline", description="小说大纲",
              content="支持导出的 tts 示例")
        row = conflict_auto.plan(svc)["items"][0]
        assert row["increment"] == "yes"
        assert row["action"] == "absorb"
        assert "系统判定有增量" in row["reason"]
        assert row["evidence"].startswith("原生重叠；系统判定：")

    def test_assets_make_increment_even_for_core_name(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "ext-assets", score=98.5, code="DUP_NATIVE_FUNC",
              name="外部记忆摘要助手", description="压缩对话历史生成摘要",
              content="把长对话总结为记忆摘要")
        adir = tmp_path / "repo" / "ext-assets" / "assets"
        adir.mkdir(parents=True)
        (adir / "notes.md").write_text("x", encoding="utf-8")
        row = conflict_auto.plan(svc)["items"][0]
        assert row["increment"] == "yes" and row["action"] == "absorb"

    def test_active_skill_kept_even_without_increment(self, tmp_path, monkeypatch):
        from agent.skills_mgmt import usage_log
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "ext-mem", score=60.0, code="DUP_NATIVE_FUNC",
              name="外部记忆摘要助手", description="压缩对话历史生成摘要",
              content="把长对话总结为记忆摘要")
        monkeypatch.setattr(usage_log, "stats",
                            lambda days: {"skills": {"ext-mem": {"hits": 2}}})
        row = conflict_auto.plan(svc)["items"][0]
        assert row["increment"] == "no"
        assert row["action"] == "keep"

    def test_apply_absorb_tags_and_undo(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "novel-outline", score=0.0, code="DUP_NATIVE_FUNC",
              name="novel-outline", description="小说大纲",
              content="支持导出的 tts 示例", tags=["claude-skills"])
        items = [i for i in conflict_auto.plan(svc)["items"] if i["action"] == "absorb"]
        out = conflict_auto.apply(svc, items, confirm=True)
        assert out["count"] == 1 and out["absorbed"] == 1 and out["disabled"] == 0
        skill = svc.get("novel-outline")
        assert skill.enabled is True, "吸收只打标保留，不停用"
        assert {"absorbed", "native-overlap", "claude-skills"} <= set(skill.tags or [])
        rows = conflict_auto.read_decisions()
        assert rows[0]["action"] == "absorb" and rows[0]["increment"] == "yes"
        conflict_auto.undo(svc, rows[0]["decision_id"], confirm=True)
        skill = svc.get("novel-outline")
        assert "absorbed" not in (skill.tags or []) and skill.enabled is True

    def test_absorb_persists_for_fresh_service(self, tmp_path, monkeypatch):
        """打标落盘后，新建 service（模拟读完盘/重置单例后的 API 读面）也看到「已打标保留」。"""
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "novel-outline", score=0.0, code="DUP_NATIVE_FUNC",
              name="novel-outline", description="小说大纲",
              content="支持导出的 tts 示例", tags=["claude-skills"])
        items = [i for i in conflict_auto.plan(svc)["items"] if i["action"] == "absorb"]
        conflict_auto.apply(svc, items, confirm=True)
        svc2 = SkillsMgmtService(
            store_path=str(tmp_path / "skills.json"),
            repo_path=str(tmp_path / "repo"),
            class_registry_path=str(tmp_path / "classes.json"))
        row = conflict_auto.plan(svc2)["items"][0]
        assert row["action"] == "keep" and "已按「增量吸收」打标保留" in row["reason"]

    def test_apply_absorb_is_idempotent(self, tmp_path, monkeypatch):
        svc = _svc(tmp_path, monkeypatch)
        _seed(svc, "novel-outline", score=0.0, code="DUP_NATIVE_FUNC",
              name="novel-outline", description="小说大纲",
              content="支持导出的 tts 示例", tags=["claude-skills"])
        items = [i for i in conflict_auto.plan(svc)["items"] if i["action"] == "absorb"]
        conflict_auto.apply(svc, items, confirm=True)
        second = conflict_auto.plan(svc)["items"][0]
        assert second["action"] == "keep" and "已按「增量吸收」打标保留" in second["reason"]
        out = conflict_auto.apply(svc, [second], confirm=True)
        assert out["count"] == 0
