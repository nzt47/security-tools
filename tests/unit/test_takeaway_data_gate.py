"""data/ 顶层归类闸（2026-12-07）

为什么要测：带走包的 `data_rest` 是**目录级兜底** —— 任何没被条目认领、也不在
`DATA_NEVER` 的 data/ 顶层名，会被整目录静默带走。本机实测 174 个这样的名字
（28 个目录）。闸的正确性有两个方向：

  · 漏报（新增目录没人管）⇒ 包里悄悄多出测试数据/临时脚本；
  · 误报（按日期滚动的台账天天报"新增"）⇒ 提示疲劳，最后没人看。

所以既钉"新增名字必须点名"，也钉"同族日期文件靠数字折叠不重复报"，
并钉"基线缺失时 fail-closed"（不许把"没基线"当成"全部合规"）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.subagent import takeaway_catalog as C  # noqa: E402


def _make_repo(tmp: Path) -> Path:
    files = {
        "app_server.py": "print('server')\n",
        ".env": "FLASK_API_TOKEN=t0\n",
        # 被条目认领（learning 条目 globs = data/learning）
        "data/learning/note.json": "{}",
        # 在 DATA_NEVER（日志）
        "data/logs/x.log": "noise\n",
        # 下划线开头 = 临时脚本（DATA_NEVER 的 data/_ 前缀）
        "data/_probe.py": "print(1)\n",
        # 未归类：一个目录 + 一个按日期滚动的台账
        "data/foo/a.json": "{}",
        "data/bar-2026-10-28.json": "{}",
    }
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp


def _scripts():
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    import data_top_level_baseline as BASE  # noqa: PLC0415
    return BASE


class TestGate:
    def test_只算没被认领且不在_DATA_NEVER的顶层名(self, tmp_path):
        repo = _make_repo(tmp_path)
        assert C.data_top_level_unclaimed(str(repo)) == [
            "bar-2026-10-28.json", "foo"]

    def test_基线缺失时_fail_closed(self, tmp_path):
        repo = _make_repo(tmp_path)
        gate = C.takeaway_data_gate(str(repo))
        assert gate["ok"] is False
        assert gate["baseline_error"], "缺基线必须给原因，不许当成合规"
        assert gate["new_count"] == 2

    def test_基线覆盖后通过(self, tmp_path):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        gate = C.takeaway_data_gate(str(repo))
        assert gate["ok"] is True
        assert gate["counts"] == {"unclaimed": 2, "baseline": 2, "new": 0}

    def test_新增未归类名会被点名(self, tmp_path):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        (tmp_path / "data" / "newdir").mkdir()
        (tmp_path / "data" / "newdir" / "x.txt").write_text("x", encoding="utf-8")
        gate = C.takeaway_data_gate(str(repo))
        assert gate["ok"] is False
        assert gate["unclassified"] == ["newdir"]
        assert gate["counts"]["new"] == 1

    def test_数字折叠_同族日期文件不算新增(self, tmp_path):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        (tmp_path / "data" / "bar-2026-12-07.json").write_text("{}", encoding="utf-8")
        gate = C.takeaway_data_gate(str(repo))
        assert gate["ok"] is True, gate
        assert gate["new_count"] == 0

    def test_数字折叠规则本身(self):
        assert C.fold_data_top_level("skill_usage_events-2026-10-28.jsonl") == \
            "skill_usage_events-*-*-*.jsonl"
        assert C.fold_data_top_level("foo") == "foo"

    def test_基线形状_排序去重且带格式(self, tmp_path):
        repo = _make_repo(tmp_path)
        path = _scripts().write_baseline(str(repo))["path"]
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        assert doc["format"] == C.DATA_TOP_LEVEL_FORMAT
        assert doc["fold"] == "digits"
        assert doc["names"] == sorted(set(doc["names"]))

    def test_基线坏文件也_fail_closed(self, tmp_path):
        repo = _make_repo(tmp_path)
        p = tmp_path / "config" / "takeaway_data_top_level.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not json", encoding="utf-8")
        gate = C.takeaway_data_gate(str(repo))
        assert gate["ok"] is False and "JSON" in gate["baseline_error"]


class TestSqliteSidecars:
    """SQLite 边车（-wal / -shm）必须跟所属 db 同属一个条目

    【2026-12-07 真机实伤】`data/orchestrator_config.db` 进 WAL 模式后长出
    `-wal` / `-shm` 两个**顶层名** ⇒ 闸在真机报「新增未归类 2 个」（本机 CI 干净
    checkout 看不到，因为它们是运行期文件）。边车不是"新种类"，也不能甩给
    `data_rest` 兜底 —— 把 db 条目写成 `db*` 就同时认领三件，**文件集不变**
    （它们原本就被兜底带走），只是归属从"兜底"变成"显式"。
    """

    def test_同库的_wal_shm_跟_db_同条目(self):
        for rel in ("data/orchestrator_config.db",
                    "data/orchestrator_config.db-wal",
                    "data/orchestrator_config.db-shm"):
            assert C.claimed_by_other_items(rel) is True, rel

    def test_边车不算未归类(self, tmp_path):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        for rel in ("data/orchestrator_config.db", "data/orchestrator_config.db-wal",
                    "data/orchestrator_config.db-shm"):
            p = tmp_path / rel
            p.write_bytes(b"")
        gate = C.takeaway_data_gate(str(repo))
        assert gate["ok"] is True, gate
        assert gate["unclassified"] == []


class TestScript:
    def test_check_有新增时_exit1_干净时_exit0(self, tmp_path):
        repo = _make_repo(tmp_path)
        BASE = _scripts()
        assert BASE.main(["--repo", str(repo), "--write"]) == 0
        assert BASE.main(["--repo", str(repo), "--check"]) == 0
        (tmp_path / "data" / "newdir").mkdir()
        assert BASE.main(["--repo", str(repo), "--check"]) == 1

    def test_write_与_check_互斥(self, tmp_path):
        assert _scripts().main(["--repo", str(tmp_path), "--write", "--check"]) == 2


class TestWiring:
    def test_目录_payload_带闸读数(self, tmp_path):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        payload = C.catalog_payload(str(repo), sizes={}, measure=False)
        assert payload["data_top_level"]["ok"] is True
        assert payload["data_top_level"]["format"] == C.DATA_TOP_LEVEL_FORMAT

    def test_cli_默认只告警_strict_才失败(self, tmp_path, capsys):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        (tmp_path / "data" / "newdir").mkdir()
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import build_takeaway_pack as CLI  # noqa: PLC0415

        base = ["--profile", "clone", "--repo", str(repo), "--dry-run"]
        assert CLI.main(base) == 0
        out = capsys.readouterr().out
        assert "未归类" in out and "newdir" in out

        assert CLI.main(base + ["--strict-data-classify"]) == 2

    def test_清单里带闸结论(self, tmp_path):
        repo = _make_repo(tmp_path)
        _scripts().main(["--repo", str(repo), "--write"])
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import build_takeaway_pack as CLI  # noqa: PLC0415
        dest = tmp_path / "out"
        # clone 默认带离线依赖/运行时（2026-12-09）⇒ 本用例只验 data 闸，显式排除离线两条
        rc = CLI.main(["--profile", "clone", "--repo", str(repo), "--dest", str(dest),
                       "--name", "d", "--no-tar", "--include-env",
                       "--exclude", "offline_wheelhouse,offline_runtime"])
        assert rc == 0
        man = json.loads((dest / "d" / "pack_manifest.json").read_text(encoding="utf-8"))
        assert man["data_gate"]["ok"] is True
        assert man["data_gate"]["baseline"] == C.DATA_TOP_LEVEL_BASELINE
