"""运行时能力探测单元测试（2026-12-28）。"""
from __future__ import annotations

import json

from agent import runtime_capability as RC


def _mk_repo(root):
    (root / "data" / "tool_definitions").mkdir(parents=True)
    (root / "data" / "tool_definitions" / "a.yaml").write_text("name: a\n", encoding="utf-8")
    (root / "data" / "tool_definitions" / "b.yaml").write_text("name: b\n", encoding="utf-8")
    (root / "data" / "skills_repo" / "s1").mkdir(parents=True)
    (root / "data" / "skills_repo" / "s2").mkdir(parents=True)


def test_probe_ok_and_summary(tmp_path):
    _mk_repo(tmp_path)
    res = RC.probe_runtime_capabilities(tmp_path)
    assert res["schema"] == RC.SCHEMA
    assert res["ok"] is True
    assert res["checks"]["tools"]["definitions"] == 2
    assert res["checks"]["skills"]["count"] == 2
    assert "工具=2" in res["summary"] and "技能=2" in res["summary"]
    assert len(res["summary"]) <= 300
    assert res["warnings"] == []
    assert res["checks"]["subagent"]["max_depth"] >= 1


def test_probe_missing_dirs_warns_and_fails(tmp_path):
    res = RC.probe_runtime_capabilities(tmp_path)
    assert res["ok"] is False
    assert any("工具定义" in w for w in res["warnings"])
    assert any("技能仓库" in w for w in res["warnings"])
    assert res["checks"]["tools"]["ok"] is False
    assert res["checks"]["skills"]["ok"] is False


def test_probe_readonly_workspace(tmp_path, monkeypatch):
    _mk_repo(tmp_path)
    real_access = RC.os.access
    def fake_access(path, mode):
        if str(path).startswith(str(tmp_path)):
            return False
        return real_access(path, mode)
    monkeypatch.setattr(RC.os, "access", fake_access)
    res = RC.probe_runtime_capabilities(tmp_path)
    assert res["checks"]["filesystem"]["workspace_writable"] is False
    assert res["checks"]["filesystem"]["ok"] is False
    assert res["ok"] is False
    assert any("不可写" in w for w in res["warnings"])


def test_cli_json_check_exit_codes(tmp_path, capsys):
    rc = RC.main(["--root", str(tmp_path), "--json", "--check"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    _mk_repo(tmp_path)
    rc2 = RC.main(["--root", str(tmp_path), "--check"])
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "运行时能力:" in text
