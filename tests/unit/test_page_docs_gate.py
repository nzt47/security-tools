"""页面说明门禁自身的单测（2026-12-05）：6 章节 + 联机帮助声明。

为什么要测门禁：`page_docs_coverage.py` 是"以后每个新前端都会自动加说明文档"的执行点。
如果它自己判错（例如把缺章节算过、或把「无帮助」当沉默通过），规范就退化成口号。
本文件按**路径加载**脚本（它不在包内），只测纯函数 `inspect_doc` + 真实仓库 `--check`。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit" / "page_docs_coverage.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("_page_docs_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


FULL_DOC = """# 演示页（治理与运营）

## 一句话
这一页解决谁的什么问题。

## 设计目的（当初为什么这么设计）
为什么用这个形态。

## 能做什么
| 动作 | 入口 | 结果 |
|---|---|---|
| 看 | 页面 | 只读 |

## 操作指南
1. 打开；
2. 看。

## 边界与注意
- 只读。

## 相关
- 接口：`/api/demo`
- 联机帮助：无（单屏只读，说明已就地给出）
"""


class TestInspectDoc:
    def test_合规文档零缺口(self, tmp_path):
        mod = _load_module()
        p = tmp_path / "demo.md"
        p.write_text(FULL_DOC, encoding="utf-8")
        info = mod.inspect_doc(p)
        assert info["missing_sections"] == []
        assert info["help_declared"] is True

    def test_缺设计目的会被点名(self, tmp_path):
        mod = _load_module()
        p = tmp_path / "demo.md"
        p.write_text(FULL_DOC.replace("## 设计目的（当初为什么这么设计）", "## 背景"), encoding="utf-8")
        info = mod.inspect_doc(p)
        assert "设计目的" in info["missing_sections"]

    def test_帮助未声明判红(self, tmp_path):
        mod = _load_module()
        p = tmp_path / "demo.md"
        p.write_text(FULL_DOC.replace("- 联机帮助：无（单屏只读，说明已就地给出）", ""), encoding="utf-8")
        assert mod.inspect_doc(p)["help_declared"] is False

    def test_写了帮助组件也算声明(self, tmp_path):
        mod = _load_module()
        p = tmp_path / "demo.md"
        p.write_text(FULL_DOC.replace("- 联机帮助：无（单屏只读，说明已就地给出）",
                                      "- 联机帮助：`src/components/BoardsHelp.tsx`"), encoding="utf-8")
        assert mod.inspect_doc(p)["help_declared"] is True


def test_repo_docs_pass_gate():
    """真实仓库必须过（存量 14 份已补齐；新文档一律按新规）。"""
    mod = _load_module()
    assert mod.main(["--check"]) == 0
