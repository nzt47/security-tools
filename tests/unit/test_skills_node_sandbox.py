# -*- coding: utf-8 -*-
"""Node .mjs 资产沙箱：只读白名单 + Node 权限模型拒绝外部文件 + 超时。"""
from __future__ import annotations

import json
import shutil

import pytest

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node runtime not installed")


class _Store:
    def __init__(self, root):
        self.root = root

    def list_assets(self, skill_id):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())

    def get_asset_path(self, skill_id, rel):
        return self.root / rel


def _store(tmp_path):
    root = tmp_path / "assets"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "hello.mjs").write_text("console.log('hello sandbox')\n", encoding="utf-8")
    (tmp_path / "outside-secret.txt").write_text("secret", encoding="utf-8")
    (root / "scripts" / "escape.mjs").write_text(
        "import fs from 'node:fs'; try { console.log('LEAK', fs.readFileSync(" + json.dumps(str(tmp_path / "outside-secret.txt")) + ", 'utf8').length) } catch(e) { console.error('DENIED', e.code); process.exit(9) }",
        encoding="utf-8")
    (root / "scripts" / "hang.mjs").write_text("setInterval(()=>{}, 1000)\n", encoding="utf-8")
    (root / "references").mkdir()
    (root / "references" / "note.md").write_text("doc", encoding="utf-8")
    return _Store(root)


def test_list_node_assets_only_node_files(tmp_path):
    from agent.skills_mgmt.node_sandbox import list_node_assets
    st = _store(tmp_path)
    names = [x["path"] for x in list_node_assets("s", st)]
    assert names == ["scripts/escape.mjs", "scripts/hang.mjs", "scripts/hello.mjs"]
    assert list_node_assets("s", st)[0]["bytes"] > 0


def test_run_hello_mjs_success(tmp_path):
    from agent.skills_mgmt.node_sandbox import run_node_asset
    r = run_node_asset("s", "scripts/hello.mjs", file_store=_store(tmp_path))
    assert r["ok"] is True and r["exit_code"] == 0 and "hello sandbox" in r["stdout"]
    assert r["timed_out"] is False


def test_node_permission_model_denies_outside_read(tmp_path):
    from agent.skills_mgmt.node_sandbox import run_node_asset
    r = run_node_asset("s", "scripts/escape.mjs", timeout_sec=15, file_store=_store(tmp_path))
    assert r["ok"] is False and r["exit_code"] != 0
    assert "LEAK" not in r["stdout"]
    assert "ERR_ACCESS_DENIED" in r["stderr"] or "access" in r["stderr"].lower()


def test_non_whitelist_path_rejected(tmp_path):
    from agent.skills_mgmt.node_sandbox import NodeSandboxError, run_node_asset
    st = _store(tmp_path)
    for bad in ("scripts/nope.mjs", "../scripts/hello.mjs", "references/note.md", "scripts/./hello.mjs"):
        with pytest.raises(NodeSandboxError):
            run_node_asset("s", bad, file_store=st)


def test_timeout_marks_timed_out(tmp_path):
    from agent.skills_mgmt.node_sandbox import run_node_asset
    r = run_node_asset("s", "scripts/hang.mjs", timeout_sec=1, file_store=_store(tmp_path))
    assert r["timed_out"] is True and r["ok"] is False and r["exit_code"] is None
