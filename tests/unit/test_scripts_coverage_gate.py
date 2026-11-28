#!/usr/bin/env python3
"""scripts/check_scripts_coverage.py 单元测试草稿（批次 1 · 门禁类）

覆盖 main() 的全部判定分支（xml line-rate → 百分比 → 阈值比较）：
1. xml 解析失败（文件缺失 / 坏 xml / 缺 line-rate 属性）→ return 1 + [error]
2. 缺口 ≥ warn-gap（低于红线 - warn_gap）→ return 1 + [error]
3. 缺口 < warn-gap 但低于红线 → return 0 + [warning]
4. 达标（≥ 红线）→ return 0
5. --fail-under / --warn-gap 命令行覆盖
6. 输出形态：只有 GITHUB_ACTIONS=true 才输出 ::level::（job 注解），否则退回
   "[level] ..." 纯文本 —— 见 TestOutputChannel（2026-11-29 修：单测在 pytest 进程内
   调 main()，::error:: 曾被 Actions 当注解挂在一次全绿 run 上，红字"阻断部署"误导排障）。
"""

import pytest
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
import importlib.util


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_scripts_coverage",
        Path(__file__).resolve().parents[2] / "scripts" / "check_scripts_coverage.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CSC = _load()


@pytest.fixture(autouse=True)
def _hide_gha_env(monkeypatch):
    """把 GITHUB_ACTIONS 清空：下面断言的是"非 Actions"的纯文本等级前缀。

    CI 里 GITHUB_ACTIONS 恒为 true，若不清掉，_emit 会输出 ::error:: 而断言 [error] 失败；
    workflow command 那一支由 TestOutputChannel 显式 setenv 覆盖。
    """
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def _write_xml(tmp_path, rate_percent: float) -> Path:
    """生成 line-rate 等于 rate_percent 的 coverage xml"""
    p = tmp_path / "coverage.xml"
    root = ET.Element("coverage", {"line-rate": f"{rate_percent / 100:.6f}"})
    ET.ElementTree(root).write(p, encoding="utf-8")
    return p


class TestParseErrors:
    def test_missing_file(self, tmp_path, capsys):
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(tmp_path / "nope.xml"),
        ]):
            assert CSC.main() == 1
        assert "[error] 无法解析覆盖率报告" in capsys.readouterr().out

    def test_bad_xml(self, tmp_path, capsys):
        p = tmp_path / "bad.xml"
        p.write_text("<not-closed>", encoding="utf-8")
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 1
        assert "[error] 无法解析覆盖率报告" in capsys.readouterr().out

    def test_missing_line_rate_attr(self, tmp_path, capsys):
        p = tmp_path / "noline.xml"
        ET.ElementTree(ET.Element("coverage")).write(p, encoding="utf-8")
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 1
        assert "[error] 无法解析覆盖率报告" in capsys.readouterr().out


class TestFailThreshold:
    def test_gap_exceeds_warn_gap(self, tmp_path, capsys):
        """6.9% vs 红线50%（缺43.1pp ≥ 5pp）→ exit 1"""
        p = _write_xml(tmp_path, 6.9)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 1
        assert "[error] scripts 覆盖率缺口" in capsys.readouterr().out

    def test_gap_below_warn_gap_warning_only(self, tmp_path, capsys):
        """47% vs 红线50%（缺3pp < 5pp）→ exit 0 + ::warning::"""
        p = _write_xml(tmp_path, 47.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 0
        out = capsys.readouterr().out
        assert "[warning] scripts 覆盖率低于红线" in out

    def test_exact_boundary_warn_gap(self, tmp_path, capsys):
        """45% vs 红线50% 且 warn-gap=5（缺口==5pp）：< 严格小于 → 不阻断，仅告警"""
        p = _write_xml(tmp_path, 45.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 0
        assert "[warning] scripts 覆盖率低于红线" in capsys.readouterr().out


class TestPassThreshold:
    def test_above_red_line(self, tmp_path, capsys):
        p = _write_xml(tmp_path, 60.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 0
        assert "✅ scripts 覆盖率达标" in capsys.readouterr().out

    def test_exactly_at_red_line(self, tmp_path):
        p = _write_xml(tmp_path, 50.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 0


class TestCliOverrides:
    def test_custom_fail_under(self, tmp_path, capsys):
        """--fail-under 60：55% 视为未达标但缺口<5pp → warning"""
        p = _write_xml(tmp_path, 55.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
            "--fail-under", "60",
        ]):
            assert CSC.main() == 0
        assert "红线 60%" in capsys.readouterr().out

    def test_custom_warn_gap_zero(self, tmp_path, capsys):
        """--warn-gap 0：任何低于红线都阻断"""
        p = _write_xml(tmp_path, 49.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
            "--fail-under", "50", "--warn-gap", "0",
        ]):
            assert CSC.main() == 1


class TestOutputChannel:
    """输出通道：CI 里发 workflow command，其它场合只发纯文本（不产生附件注解）。"""

    def test_gha_emits_workflow_command(self, tmp_path, capsys, monkeypatch):
        """GITHUB_ACTIONS=true ⇒ 仍输出 ::error::（真 CI 的 job 注解契约不变）。"""
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        p = _write_xml(tmp_path, 6.9)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 1
        assert "::error::scripts 覆盖率缺口" in capsys.readouterr().out

    def test_non_gha_is_plain_text(self, tmp_path, capsys):
        """非 Actions（本地 / 单测进程内调用）⇒ 只有 [error] 文本，无 ::error::。"""
        p = _write_xml(tmp_path, 6.9)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 1
        out = capsys.readouterr().out
        assert "[error] scripts 覆盖率缺口" in out
        assert "::error::" not in out
        assert "::warning::" not in out

    def test_gha_warning_channel(self, tmp_path, capsys, monkeypatch):
        """低于红线但缺口 < warn-gap 时，CI 里发 ::warning::、非 CI 发 [warning]。"""
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        p = _write_xml(tmp_path, 47.0)
        with patch.object(sys, "argv", [
            "check_scripts_coverage.py", "--xml", str(p),
        ]):
            assert CSC.main() == 0
        assert "::warning::scripts 覆盖率低于红线" in capsys.readouterr().out


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
