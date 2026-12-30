# -*- coding: utf-8 -*-
"""Trae 导出 md 的经验提炼适配（写/改 + 命令退出码 + 异步 CheckCommandStatus 回填）。"""
from __future__ import annotations

import json

import pytest

from agent.experience_cli import main


def _call_block(name, args):
    return [
        "> 🔧 **调用工具**: `%s`" % name,
        ">",
        "> ```json",
        "> " + json.dumps(args, ensure_ascii=False),
        "> ```",
        "",
    ]


def _result_block(obj):
    return [
        "<details>",
        "<summary>📎 工具返回结果</summary>",
        "",
        "~~~",
        json.dumps(obj, ensure_ascii=False),
        "~~~",
        "",
        "</details>",
        "",
    ]


@pytest.fixture()
def fake_trae(tmp_path):
    root = tmp_path / "trae"
    root.mkdir()
    lines = [
        "# Trae 示例",
        "",
        "- **来源程序**: TRAE SOLO CN",
        "- **创建时间**: 2026-12-30 10:00:00",
        "- **更新时间**: 2026-12-30 10:05:00",
        "",
        "---",
        "",
        "## 👤 用户 · 2026-12-30 10:00:00",
        "",
        "修复 pytest 断言失败并补充回归测试",
        "",
        "---",
        "",
        "## 🤖 AI助手 · 2026-12-30 10:00:01",
        "",
    ]
    lines += _call_block("Edit", {"file_path": "C:\\proj\\a.py", "old_string": "x = 1", "new_string": "x = 2"})
    lines += _result_block({"status": "success", "data": {"exit_code": 0}})
    lines += _call_block("RunCommand", {"command": "python", "args": ["-m", "pytest", "-q"], "cwd": "C:\\proj"})
    lines += _result_block({"status": "success", "data": {"command_id": "cmd-1", "exit_code": 0, "status": "Exited"}})
    lines += ["---", "", "## 👤 用户 · 2026-12-30 10:01:00", "", "新增写入功能并补充入口实现", "", "---", "",
              "## 🤖 AI助手 · 2026-12-30 10:01:01", ""]
    lines += _call_block("Write", {"file_path": "C:\\proj\\b.py", "content": "print(1)\n"})
    lines += _result_block({"status": "success", "data": {"exit_code": 0}})
    lines += _call_block("RunCommand", {"command": "pytest -q"})
    lines += _result_block({"status": "running", "data": {"command_id": "cmd-2", "exit_code": None, "status": "Running"}})
    lines += _call_block("CheckCommandStatus", {"command_id": "cmd-2"})
    lines += _result_block({"status": "success", "data": {"command_id": "cmd-2", "exit_code": 1, "status": "Exited"}})
    lines += ["---", ""]
    (root / "sess-trae.md").write_text("\n".join(lines), encoding="utf-8")
    return str(root)


def test_extract_trae_md_edit_write_and_verify(fake_trae, tmp_path):
    out = tmp_path / "trae.ndjson"
    assert main(["extract", fake_trae, "--out", str(out)]) == 0
    rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 2, [(r.get("task"), r.get("verified")) for r in rows]
    s1, s2 = rows
    assert s1["source"]["type"] == "trae" and s1["source"]["session"] == "sess-trae"
    assert "pytest" in s1["task"]
    assert s1["diffs"][0]["path"] == "a.py" and s1["diffs"][0]["op"] == "edit"
    assert s1["verified"] == "pass" and s1["signal"]["test_cmds"] == 1
    assert s1["created_at"].startswith("2026-12-30T")
    assert s2["diffs"][0]["path"] == "b.py" and s2["diffs"][0]["op"] == "write"
    assert s2["verified"] == "fail" and s2["signal"]["isError"] == 1, s2["signal"]


def test_session_import_reuses_trae_markdown_parser():
    from agent import session_import as si
    from agent import trae_markdown as tm
    md = ("# t\n\n- **来源程序**: TRAE SOLO CN\n- **创建时间**: 2026-12-30 10:00:00\n\n"
          "## 👤 用户 · 2026-12-30 10:00:00\n\n问题\n\n"
          "## 🤖 AI助手 · 2026-12-30 10:00:01\n\n> 🔧 **调用工具**: `finish`\n>\n> ```json\n> {\"summary\": \"回答\"}\n> ```\n")
    assert tm.is_trae_export(md)
    doc = si.parse_upload(md.encode("utf-8"), "x.md")
    assert doc["format"] == "trae.export.v1"
    assert doc["sessions"][0]["messages"][-1]["content"] == "回答"


def test_expanded_hard_block_patterns():
    """2026-12-30：Trae 语料暴露的密钥形态要硬阻断；risk- 之类正常词不能误报。"""
    from agent.experience_cli._common import desensitize
    blocked = [
        "ANTHROPIC_AUTH_TOKEN=sk-" + "a" * 20,
        "TAVILY_API_KEY=tvly-" + "b" * 20,
        "ZHIPU_API_KEY=\"" + "a" * 32 + "." + "c" * 16 + "\"",
        'apiKey: "' + "d" * 24 + '"',
        "token=" + "e" * 24,
    ]
    for text in blocked:
        assert desensitize(text)[1], text
    assert desensitize("risk-and-hard-to-detect colorectal lesions")[1] is None