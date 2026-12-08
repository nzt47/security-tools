"""「带走」包（full / clone）的选取与安装契约单测（2026-12-05）。

为什么要测：`scripts/build_takeaway_pack.py` 是「母体迁移 / 独立分身」的唯一实现。
它选错文件的两个方向都会伤：
  · 少带（漏 settings/技能）⇒ 新机器"看起来装了但用不了"；
  · 多带（日志/回放/历史）⇒ 包从 200 MB 涨到 GB 级，还可能把会话/密钥带出去。
所以本文件钉的是**白名单与排除项**，不是"能不能跑"。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.subagent import takeaway as T  # noqa: E402


def _make_repo(tmp: Path) -> Path:
    files = {
        "app_server.py": "print('server')\n",
        "agent/core.py": "VALUE = 1\n",
        "tests/test_x.py": "def test_x(): pass\n",
        "docs/ui/a.md": "# a\n",
        "docs/zh/b.md": "# b\n",
        "static/index.html": "<html></html>\n",
        # 【2026-12-09】前端入口 HTML（构建产物，不进版本控制）：必须和 static/ 一起进包，
        # 否则目标机打开 /chat 只得到「工作台尚未构建」。
        "templates/yunshu.html": "<html><script src=\"/static/assets/index-x.js\"></script></html>\n",
        ".env": "FLASK_API_TOKEN=old-token\nMODEL_API_KEY=keep-me\n",
        ".env.example": "FLASK_API_TOKEN=\n",
        "data/ui_settings.json": "{}",
        "data/messages.jsonl": '{"m":1}\n',
        "data/logs/x.log": "noise\n",
        "data/tool_definitions/x.yaml": "name: x\n",
    }
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp


TRACKED = [
    "app_server.py", "agent/core.py", "tests/test_x.py", "docs/ui/a.md",
    "docs/zh/b.md", "static/index.html", ".env", ".env.example",
    "data/ui_settings.json", "data/messages.jsonl", "data/logs/x.log",
    "data/tool_definitions/x.yaml",
]


class TestSelection:
    def test_full_带全部文档与会话_但不带测试和日志(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        assert "app_server.py" in sel.code and "agent/core.py" in sel.code
        assert sel.env_action == "copy", "full 默认带 .env（装完即用）"
        assert not any(x.startswith("tests/") for x in sel.code)
        assert ".env" not in sel.code, "密钥文件绝不能当代码带走"
        assert "docs/ui/a.md" in sel.docs and "docs/zh/b.md" in sel.docs
        assert "data/messages.jsonl" in sel.data
        assert not any(x.startswith("data/logs/") for x in sel.data)

    def test_clone_只带设计文档与最小数据(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "clone", tracked=TRACKED)
        assert sel.docs == ["docs/ui/a.md"], "clone 不带全量 docs"
        assert "data/ui_settings.json" in sel.data
        assert "data/messages.jsonl" not in sel.data, "clone 不带会话历史"
        assert "data/messages.jsonl" in sel.excluded

    def test_前端产物条目同时收_static_与入口_html(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        assert "static/index.html" in sel.static
        assert "templates/yunshu.html" in sel.static, "入口 HTML 必须跟 static 同进同出"

    def test_include_env_口径不同(self, tmp_path):
        repo = _make_repo(tmp_path)
        assert T.takeaway_resolve_selection(str(repo), "full", include_env=True,
                                   tracked=TRACKED).env_action == "copy"
        assert T.takeaway_resolve_selection(str(repo), "clone", include_env=True,
                                   tracked=TRACKED).env_action == "rotate_token"

    def test_未知_profile_直接报错(self, tmp_path):
        with pytest.raises(ValueError):
            T.takeaway_resolve_selection(str(_make_repo(tmp_path)), "shard", tracked=TRACKED)


class TestRotateToken:
    def test_只换_FLASK_API_TOKEN_其它行逐字保留(self):
        text = "A=1\nFLASK_API_TOKEN=old\nB=2\n"
        out, token = T.takeaway_rotate_api_token(text, new_token="new-token")
        assert "FLASK_API_TOKEN=new-token" in out
        assert "old" not in out
        assert "A=1" in out and "B=2" in out
        assert token == "new-token"

    def test_没有该键时追加不静默(self):
        out, token = T.takeaway_rotate_api_token("A=1", new_token="t0")
        assert out.strip().endswith("FLASK_API_TOKEN=t0")
        assert token == "t0"


class TestManifest:
    def test_清单如实写_profile_密钥与排除项(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "clone", include_env=True, tracked=TRACKED)
        doc = T.takeaway_manifest(sel, root=str(repo), files=["app_server.py"])
        assert doc["format"] == "yunshu.takeaway.v1"
        assert doc["profile"] == "clone"
        assert doc["env"]["action"] == "rotate_token"
        assert doc["secrets"]["contains_secrets"] is True
        assert "data/logs" in doc["excluded"]
        assert doc["checksums"]["app_server.py"]

    def test_安装脚本先备份且不删除(self):
        ps1 = T.takeaway_installer_ps1("full")
        assert "data.bak-" in ps1 and "Copy-Item" in ps1
        sh = T.takeaway_installer_sh("clone")
        assert "data.bak-" in sh
        assert "\r" not in sh, "POSIX 安装脚本不能有 CRLF"


def test_启动脚本先判端口占用_并用_pid_证明是自己(tmp_path):
    """实伤预防（2026-12-09）：5678 是固定端口，母体/分身不能同时跑。

    旧脚本直接起进程再探 /api/health —— 端口被另一个实例占着时探到的是**别人的** 200
    （还会触发后端端口守卫杀掉旧实例）。新脚本必须：①启动前判占用，占了 exit 2；
    ②用 /api/version 的 process.pid 核对"这个 200 是我拉起的进程"。
    """
    ps = T.takeaway_start_ps1()
    sh = T.takeaway_start_sh()
    for script in (ps, sh):
        assert "5678 已被另一个云枢实例占用" in script
        assert "/api/version" in script
        assert "process" in script and "pid" in script
    assert "exit 2" in ps and "exit 2" in sh
    readme = T.takeaway_readme_md(T.takeaway_resolve_selection(
        str(_make_repo(tmp_path)), "clone", tracked=TRACKED))
    assert "端口与并发" in readme and "5678" in readme


def test_cli_dry_run_and_build(tmp_path, capsys):
    repo = _make_repo(tmp_path)
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_takeaway_pack as CLI  # noqa: PLC0415

    assert CLI.main(["--profile", "clone", "--repo", str(repo), "--dry-run",
                     "--json"]) == 0
    out = capsys.readouterr().out
    doc = json.loads(out[out.index("{"):])
    assert doc["dry_run"] is True and doc["profile"] == "clone"

    dest = tmp_path / "out"
    # clone 默认带离线依赖/运行时（2026-12-09 口径）⇒ 本用例只验其它东西，显式排除离线两条
    assert CLI.main(["--profile", "clone", "--repo", str(repo), "--dest", str(dest),
                     "--no-tar", "--include-env", "--name", "demo",
                     "--exclude", "offline_wheelhouse,offline_runtime"]) == 0
    pack = dest / "demo"
    assert (pack / "pack_manifest.json").is_file()
    assert (pack / "install.ps1").is_file() and (pack / "start.sh").is_file()
    assert (pack / "app" / "app_server.py").is_file()
    assert (pack / "env" / ".env").is_file()
    manifest = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
    assert manifest["profile"] == "clone"
    assert manifest["env"]["action"] == "rotate_token"


def test_cli_入口_html_落在包的_templates_下不是_static_下(tmp_path):
    """实伤回归：曾把 templates/yunshu.html 按 static 前缀落成 <pack>/static/templates/…，
    目标机 /chat 仍提示「工作台尚未构建」。"""
    repo = _make_repo(tmp_path)
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "clone", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "d",
                      "--exclude", "offline_wheelhouse,offline_runtime"])
    assert rc == 0
    pack = dest / "d"
    assert (pack / "templates" / "yunshu.html").is_file(), "入口 HTML 必须在 <pack>/templates/"
    assert (pack / "static" / "index.html").is_file(), "static/ 仍要落到 <pack>/static/"
    assert not (pack / "static" / "templates").exists()


def test_cli_full_默认带_env(tmp_path):
    """full 是「装完即用」：CLI 不传 --include-env 也必须带 .env（目录默认）。"""
    repo = _make_repo(tmp_path)
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "d",
                      "--exclude", "offline_wheelhouse,offline_runtime"])
    assert rc == 0
    pack = dest / "d"
    assert (pack / "env" / ".env").is_file(), "full 默认必须带 .env（否则目标机还要手配）"
    man = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
    assert man["env"]["action"] == "copy"
    assert man["secrets"]["contains_secrets"] is True


def _make_offline_pack(tmp: Path, *, with_runtime: bool = True) -> Path:
    src = tmp / "offline_src"
    (src / "wheelhouse").mkdir(parents=True)
    (src / "wheelhouse" / "a.whl").write_bytes(b"x" * 10)
    (src / "requirements.lock").write_text("a==1\n", encoding="utf-8")
    if with_runtime:
        (src / "runtime" / "python").mkdir(parents=True)
        (src / "runtime" / "python" / "python.exe").write_bytes(b"MZ")
    return src


def _cli():
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_takeaway_pack as CLI  # noqa: PLC0415
    return CLI


def test_cli_离线部件按勾选复制并在清单记账(tmp_path):
    repo = _make_repo(tmp_path)
    src = _make_offline_pack(tmp_path)
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "d",
                      "--items", "offline_wheelhouse,offline_runtime",
                      "--offline-pack-dir", str(src)])
    assert rc == 0
    pack = dest / "d"
    assert (pack / "offline" / "wheelhouse" / "a.whl").is_file()
    assert (pack / "offline" / "runtime" / "python" / "python.exe").is_file()
    man = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
    assert man["runtime"]["embedded"] is True
    ids = {i["id"]: i for i in man["items"]["included"]}
    assert ids["offline_wheelhouse"]["files"] >= 2
    assert ids["offline_runtime"]["files"] >= 1
    assert man["bytes"]["offline"] > 0
    assert man["bytes"]["total"] >= man["bytes"]["offline"]


def test_cli_声明运行时但半包必须失败(tmp_path, capsys):
    repo = _make_repo(tmp_path)
    src = _make_offline_pack(tmp_path, with_runtime=False)
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "d", "--items", "offline_runtime",
                      "--offline-pack-dir", str(src)])
    assert rc == 2, "声明随包运行时但包里没有解释器 ⇒ 按半包失败，不许假装成功"
    assert "半包" in capsys.readouterr().err


def test_cli_勾了离线条目但没给离线包必须失败(tmp_path, capsys):
    repo = _make_repo(tmp_path)
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(tmp_path / "o"),
                      "--no-tar", "--name", "d", "--items", "offline_wheelhouse"])
    assert rc == 2
    assert "离线包" in capsys.readouterr().err


def test_cli_full_默认自动复用仓库里的离线包(tmp_path):
    """full 默认带依赖+运行时：CLI 不传 --offline-pack-dir 也应自动找到并复制。"""
    repo = _make_repo(tmp_path)
    src = _make_offline_pack(tmp_path)
    pack_dir = repo / "data" / "exports" / "_offline_build" / "alice" / "pack"
    (pack_dir / "wheelhouse").mkdir(parents=True)
    (pack_dir / "wheelhouse" / "b.whl").write_bytes(b"y" * 4)
    (pack_dir / "requirements.lock").write_bytes(b"a==1\n")
    (pack_dir / "runtime" / "python").mkdir(parents=True)
    (pack_dir / "runtime" / "python" / "python.exe").write_bytes(b"MZ")
    (pack_dir / "pack_manifest.json").write_text(
        '{"built_at": "2026-12-06T00:00:00+08:00", "version": "1", "runtime": {"embedded": true}}',
        encoding="utf-8")
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "auto"])
    assert rc == 0
    pack = dest / "auto"
    assert (pack / "offline" / "wheelhouse" / "b.whl").is_file()
    assert (pack / "offline" / "runtime" / "python" / "python.exe").is_file()
    man = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
    assert man["runtime"]["embedded"] is True


def test_cli_依赖更新时拒绝复用旧包(tmp_path, capsys):
    repo = _make_repo(tmp_path)
    (repo / "requirements.txt").write_text("a==1\nnewdep==2\n", encoding="utf-8")
    src = _make_offline_pack(tmp_path)  # lock 只有 a==1
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(tmp_path / "o"),
                      "--no-tar", "--name", "d",
                      "--items", "offline_wheelhouse", "--offline-pack-dir", str(src)])
    assert rc == 2
    assert "newdep" in capsys.readouterr().err


def test_cli_带_items_但没勾离线时不复制离线包(tmp_path):
    """服务端总是传 --items；此时即使给了 --offline-pack-dir 也不许按"全带"塞进去。"""
    repo = _make_repo(tmp_path)
    src = _make_offline_pack(tmp_path)
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "full", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "d", "--items", "code_backend",
                      "--offline-pack-dir", str(src)])
    assert rc == 0
    pack = dest / "d"
    assert not (pack / "offline" / "wheelhouse").exists()
    assert not (pack / "offline" / "runtime").exists()
    man = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
    assert man["dependencies"]["offline"]["parts"] == []


def test_sqlite_走在线备份并跳过wal_shm(tmp_path):
    """活动库文件级复制会页撕裂；构建必须用 sqlite3 backup，并丢掉旧 -wal/-shm。

    还原时若把旧 WAL 套到新库上，会被当成"未提交事务"重放 ⇒ 必须排除。
    """
    import sqlite3

    P = _cli()
    repo = _make_repo(tmp_path)
    db = repo / "data" / "feedback" / "feedback.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t(a INTEGER)")
    con.executemany("INSERT INTO t(a) VALUES(?)", [(i,) for i in range(50)])
    con.commit()
    con.close()
    (db.parent / "feedback.db-wal").write_bytes(b"stale-wal")
    (db.parent / "feedback.db-shm").write_bytes(b"stale-shm")
    dest = tmp_path / "out"
    rels = ["data/feedback/feedback.db", "data/feedback/feedback.db-wal",
            "data/feedback/feedback.db-shm"]
    n = P._copy_data(str(repo), rels, str(dest),
                     sqlite_bases=["data/feedback/feedback.db"])
    assert n == 1, "只复制库本身；-wal/-shm 必须跳过"
    assert not (dest / "data/feedback/feedback.db-wal").exists()
    assert not (dest / "data/feedback/feedback.db-shm").exists()
    check = sqlite3.connect(dest / "data/feedback/feedback.db")
    assert check.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 50
    check.close()


def test_cli_bundle_json_写进包(tmp_path):
    repo = _make_repo(tmp_path)
    bundle = tmp_path / "bundle.json"
    bundle.write_text('{"identity": {"name": "alice"}}', encoding="utf-8")
    dest = tmp_path / "out"
    rc = _cli().main(["--profile", "clone", "--repo", str(repo), "--dest", str(dest),
                      "--no-tar", "--name", "d", "--bundle-json", str(bundle),
                      "--exclude", "offline_wheelhouse,offline_runtime"])
    assert rc == 0
    saved = json.loads((dest / "d" / "bundle.json").read_text(encoding="utf-8"))
    assert saved["identity"]["name"] == "alice"
