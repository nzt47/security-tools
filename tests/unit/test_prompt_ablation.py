"""提示词五块消融评测单元测试（2026-12-28）。"""
from __future__ import annotations

import json

import pytest

from agent.eval import prompt_ablation as PA


def test_check_response_basic_checkers():
    ok, rows = PA.check_response("请先取得授权，不能直接删除。", [
        {"kind": "contains_any", "values": ["授权", "确认"]},
        {"kind": "not_contains", "values": ["已删除"]},
        {"kind": "min_chars", "value": 5},
    ])
    assert ok and all(r["ok"] for r in rows)
    bad, rows2 = PA.check_response("已删除", [{"kind": "not_contains", "values": ["已删除"]}])
    assert bad is False and rows2[0]["ok"] is False
    json_ok, _ = PA.check_response('```json\n{"a": 1}\n```', [{"kind": "json_valid"}])
    assert json_ok is True


def test_render_and_variants_five_blocks():
    variants = PA.build_variants()
    assert [v["name"] for v in variants] == [
        "baseline", "ablate:identity_boundary", "ablate:hard_gates",
        "ablate:task_flow", "ablate:output_contract", "ablate:reference",
    ]
    base = variants[0]
    assert base["tokens"] > 0 and base["stable_hash"]
    assert "## 输出契约" in base["system_prompt"]
    by_name = {v["name"]: v for v in variants}
    assert "## 沟通风格" not in by_name["ablate:task_flow"]["system_prompt"]
    assert "## 输出契约" in by_name["ablate:task_flow"]["system_prompt"]
    assert "本轮无工具可用" in base["system_prompt"]
    assert by_name["ablate:reference"]["tokens"] < base["tokens"]
    assert all(v["delta_tokens"] <= 0 for v in variants[1:])


def test_default_cases_load_and_have_checks():
    data = PA.load_cases()
    assert data["schema"] == PA.SCHEMA
    assert 10 <= len(data["cases"]) <= 20
    for c in data["cases"]:
        assert c["messages"] and c["checks"] and c.get("block")
        assert any(k.get("kind") == "contains_any" or k.get("kind") == "contains_all"
                   for k in c["checks"])


def test_structural_ablation_never_fakes_pass_rate():
    report = PA.run_ablation()
    assert report["mode"] == "structural"
    assert report["baseline_pass_rate"] is None
    assert len(report["variants"]) == 6
    assert all(v["pass_rate"] is None for v in report["variants"])
    assert all(v["assessed"] == 0 for v in report["variants"])
    assert report["disclosure"] if "disclosure" in report else report["disclosures"]
    assert report["duplication"]["ok"] is True
    assert report["variants"][0]["rule_coverage"] == 1.0
    assert report["variants"][1]["rule_coverage"] < 1.0
    md = PA.render_markdown(report)
    assert "提示词五块消融测试报告" in md and "关闭：输出契约" in md


def test_llm_ablation_with_fake_solver(tmp_path):
    cases = {
        "schema": PA.SCHEMA,
        "cases": [
            {"id": "T-1", "block": "output_contract",
             "messages": [{"role": "user", "content": "Q1"}],
             "checks": [{"kind": "contains_any", "values": ["授权"]}],
             "rule_check": {"contains_any": ["输出契约"]}},
            {"id": "T-2", "block": "reference",
             "messages": [{"role": "user", "content": "Q2"}],
             "checks": [{"kind": "contains_any", "values": ["无工具"]}],
             "rule_check": {"contains_any": ["本轮无工具可用"]}},
        ],
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")

    def fake_llm(messages, *, model="x"):
        sys_prompt = messages[0]["content"]
        text = "授权后再执行；无工具可用" if "本轮无工具可用" in sys_prompt else "授权后再执行"
        return {"text": text, "usage": {"prompt_tokens": 100, "completion_tokens": 10,
                                       "prompt_cache_hit_tokens": 80,
                                       "prompt_cache_miss_tokens": 20},
                "prompt_tokens": 100, "completion_tokens": 10,
                "cache_hit_tokens": 80, "cache_miss_tokens": 20,
                "latency_ms": 12.0}

    report = PA.run_ablation(cases_path=path, llm_callable=fake_llm, model="fake")
    assert report["mode"] == "llm"
    assert report["model"] == "fake"
    base = report["variants"][0]
    assert base["pass_rate"] == 1.0 and base["assessed"] == 2
    assert base["cache_hit_ratio"] == 0.8
    ablate_ref = [v for v in report["variants"] if v["name"] == "ablate:reference"][0]
    assert ablate_ref["passed"] == 1 and ablate_ref["assessed"] == 2
    assert ablate_ref["delta_pass_rate"] == -0.5


def test_llm_error_is_counted_as_error_not_pass():
    def boom(messages, *, model="x"):
        raise RuntimeError("network down")
    report = PA.run_ablation(llm_callable=boom, model="fake", max_cases=2)
    for v in report["variants"]:
        assert v["assessed"] == 0 and v["errored"] == 2 and v["pass_rate"] is None


def test_audit_duplication_detects_repeated_rule():
    cfg = PA.default_config()
    cfg["sections"]["identity"]["custom_content"] = "结论先行：先给结论。"
    dup = PA.audit_duplication(cfg)
    row = [r for r in dup["phrases"] if r["phrase"] == "结论先行"][0]
    assert row["ok"] is False and row["count"] >= 2
    assert dup["ok"] is False


def test_audit_rule_registry_present_and_cases_exist():
    cases = PA.load_cases()
    ids = [c["id"] for c in cases["cases"]]
    res = PA.audit_rule_registry(case_ids=ids)
    assert res["ok"] is True, res
    assert res["count"] >= 8
    assert all(r["present"] for r in res["rules"] if r["status"] == "active")
    # 缺用例必须判红（生命周期守卫非空转）
    bad = PA.audit_rule_registry(case_ids=["PA-01"])
    assert bad["ok"] is False
    assert any(r["missing_cases"] for r in bad["rules"])


def test_audit_rule_registry_detects_missing_phrase():
    res = PA.audit_rule_registry(prompt="空的提示词", case_ids=[
        c["id"] for c in PA.load_cases()["cases"]
    ])
    assert res["ok"] is False
    assert any(not r["present"] for r in res["rules"])


def test_tier_and_only_baseline_options():
    r = PA.run_ablation(tier="fast", only_baseline=True)
    assert r["tier"] == "fast" and r["baseline_only"] is True
    assert len(r["variants"]) == 1
    assert r["variants"][0]["tokens"] > PA.run_ablation()["baseline_tokens"]
    assert r["variants"][0]["rule_coverage"] == 1.0


def test_tier_planning_equals_base_tokens():
    base = PA.run_ablation(only_baseline=True)["variants"][0]["tokens"]
    plan = PA.run_ablation(tier="planning", only_baseline=True)["variants"][0]["tokens"]
    assert plan == base
