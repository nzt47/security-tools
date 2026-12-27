# -*- coding: utf-8 -*-
"""Phase 3 语义检索测试：精确 hash 优先 / 槽位对齐 / RRF 融合。"""
from types import SimpleNamespace

from agent.workflow_learning.retrieval import (
    exact_hash, lexical_similarity, retrieve_workflows, slot_alignment,
)


def _wf(wid, sig="", triggers=(), steps=(), name="", desc=""):
    return SimpleNamespace(id=wid, task_signature=sig, trigger_patterns=list(triggers),
                           steps=list(steps), name=name, description=desc, status="active")


def test_exact_hash_priority():
    a = _wf("w-lex", sig="读取文件", triggers=["读取"], name="读取 文件")
    b = _wf("w-exact", sig="查看交接未完成项", triggers=[], name="别的")
    rows = retrieve_workflows("查看交接未完成项", [a, b], top_k=2)
    assert rows[0]["workflow_id"] == "w-exact" and rows[0]["exact"] is True
    assert rows[1]["exact"] is False


def test_trigger_and_lexical():
    a = _wf("tpl-handoff-open", sig="查看交接未完成项", triggers=["交接未完成"], name="模板·交接未完成项")
    b = _wf("other", sig="别的", triggers=["架构规则"], name="模板·架构规则报告")
    rows = retrieve_workflows("交接未完成", [a, b], top_k=2)
    assert rows[0]["workflow_id"] == "tpl-handoff-open"
    assert rows[0]["trigger_score"] > 0


def test_slot_alignment_and_missing():
    step = SimpleNamespace(params_template={"path": "$param.repo_path"})
    wf = _wf("slot-wf", steps=[step])
    full = slot_alignment(wf, "读取 repo_path", {"repo_path": "x"})
    assert full["slot_coverage"] == 1.0 and full["missing_slots"] == []
    none = slot_alignment(wf, "读取文件", None)
    assert none["missing_slots"] == ["repo_path"] and none["slot_coverage"] == 0.0
    rows = retrieve_workflows("读取文件", [wf], params=None, top_k=1)
    assert rows[0]["missing_slots"] == ["repo_path"]


def test_rrf_and_matcher_signal():
    a = _wf("a", sig="读取文件", name="读取 文件")
    b = _wf("b", sig="读取文件", name="读取 文件")
    class _M:
        def match_scored(self, q, top_k=5):
            return [(b, SimpleNamespace(combined=0.9, evidence=0.9))]
    rows = retrieve_workflows("读取文件", [a, b], matcher=_M(), top_k=2)
    smap = {r["workflow_id"]: r for r in rows}
    assert smap["b"]["signals"]["matcher_ranked"] is True
    assert smap["a"]["signals"]["matcher_ranked"] is False
    assert all(r["rrf_score"] > 0 for r in rows)
    assert lexical_similarity("读取文件", "读取文件") > 0
    assert len(exact_hash("x")) == 16