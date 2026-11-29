"""`scripts/audit/daily_regression_triage.py` —— 每日回归定性（2026-11-30）

【为什么钉】这套脚本是"日志接口不可用时的替代路径"：它只读 junit 产物。
判据写错会让人得出"没有失败"的假绿，所以这里把三件事钉死：
① 只挑 test-results-unit-* 产物；② failure 与 error 都算失败；③ message 只取首行。
"""
from __future__ import annotations

from scripts.audit.daily_regression_triage import (
    format_report,
    parse_junit_failures,
    pick_unit_artifacts,
    summarize,
)

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="3">
  <testcase classname="tests.unit.test_a.TestX" name="test_ok" time="0.01"/>
  <testcase classname="tests.unit.test_b.TestY" name="test_bad" time="0.02">
    <failure message="TypeError: boom">Traceback (most recent call last):
  line 2
</failure>
  </testcase>
  <testcase classname="tests.unit.test_c.TestZ" name="test_err" time="0.03">
    <error message="RuntimeError: kaput">detail</error>
  </testcase>
</testsuite></testsuites>
"""


def test_只挑单元测试产物并按名排序():
    artifacts = [
        {"name": "test-results-unit-windows-latest-py3.12", "id": 2},
        {"name": "coverage-report-ubuntu-latest-py3.12", "id": 3},
        {"name": "test-results-integration-ubuntu-latest-py3.12", "id": 4},
        {"name": "test-results-unit-ubuntu-latest-py3.12", "id": 5},
    ]
    picked = pick_unit_artifacts(artifacts)
    assert [a["name"] for a in picked] == [
        "test-results-unit-ubuntu-latest-py3.12",
        "test-results-unit-windows-latest-py3.12",
    ]


def test_failure与error都算失败且message只取首行():
    parsed = parse_junit_failures(_JUNIT)
    assert parsed["total"] == 3
    assert [f["name"] for f in parsed["failures"]] == ["test_bad", "test_err"]
    assert {f["kind"] for f in parsed["failures"]} == {"failure", "error"}
    assert parsed["failures"][0]["message"] == "TypeError: boom"


def test_汇总与报告_有失败():
    per = {"a": parse_junit_failures(_JUNIT)}
    report = summarize(per)
    assert report["failed"] is True
    assert report["total_cases"] == 3
    assert len(report["failures"]) == 2
    text = format_report(report, run={"databaseId": 1, "headSha": "abc", "conclusion": "failure"})
    assert "test_bad" in text and "TypeError: boom" in text


def test_全绿时明确说没有失败():
    per = {"a": {"total": 5, "failures": []}}
    report = summarize(per)
    assert report["failed"] is False
    assert "没有失败用例" in format_report(report)
