"""带走包的**安装布局**单测（2026-12-06，修 §11.84.7 的实伤）。

为什么单列一个文件：上一轮只验收了「构建 + 下载」，从没跑过安装，所以这两个缺陷一直没暴露：

1. 包内是 app/app_server.py，旧安装脚本把 app 目录**整份**拷进 $target ⇒ 目标机得到
   $target/app/app_server.py；启动脚本又不 cd 就 python app_server.py ⇒ 找不到入口。
2. 数据桶被一律 strip 掉 data 前缀 ⇒ 仓库根的 knowledge/、memory_data/ 落到
   $target/data/knowledge/，而运行期读的是根 knowledge/。

本文件钉的是**布局契约**（不看代码、看装完的目录树），并且**真的跑一次安装脚本**
（Windows 跑 install.ps1，POSIX 跑 install.sh）—— 不是断言脚本文本里有没有某句话。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.utils import proc as _proc  # noqa: E402

FILES = {
    "app_server.py": "print('server')\n",
    "config.yaml": "app: yunshu\n",
    "agent/core.py": "VALUE = 1\n",
    "plugins/demo.py": "NAME = 'demo'\n",
    "docs/ui/a.md": "# a\n",
    "static/index.html": "<html></html>\n",
    "static/assets/app.js": "console.log(1)\n",
    "data/ui_settings.json": "{}",
    "data/tool_definitions/x.yaml": "name: x\n",
    "knowledge/k.md": "# k\n",
    "memory_data/md.json": "{}",
}


def _make_repo(tmp: Path) -> Path:
    for rel, text in FILES.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (tmp / ".env").write_text("FLASK_API_TOKEN=old\nMODEL=keep\n", encoding="utf-8")
    return tmp


def _build(repo: Path, dest: Path, profile: str = "full", include_env: bool = False) -> Path:
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_takeaway_pack as CLI  # noqa: PLC0415

    argv = ["--profile", profile, "--repo", str(repo), "--dest", str(dest),
            "--name", "demo", "--no-tar"]
    # 本文件测的是安装布局，不是离线包：排除默认带的离线两条（否则要现造离线包）
    argv += ["--exclude", "offline_wheelhouse,offline_runtime"]
    if include_env:
        argv.append("--include-env")
    rc = CLI.main(argv)
    assert rc == 0
    return dest / "demo"


def _run(cmd, cwd, timeout=180):
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          **_proc.hidden_kwargs())


def _install(pack: Path, target: Path):
    """真的跑一次安装脚本（不是断言脚本文本）"""
    if sys.platform == "win32":
        # -NoServiceTask：单测绝不注册真实计划任务（CI 机器上是管理员时会覆盖 YunshuWorkbench）
        return _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", str(pack / "install.ps1"), "-NoServiceTask", str(target)], cwd=pack)
    return _run(["sh", str(pack / "install.sh"), str(target)], cwd=pack)


class TestPackLayout:
    def test_数据桶按仓库相对路径落盘(self, tmp_path):
        repo = _make_repo(tmp_path / "repo")
        pack = _build(repo, tmp_path / "out")
        assert (pack / "app" / "app_server.py").is_file()
        assert (pack / "data" / "ui_settings.json").is_file()
        # knowledge/ 与 memory_data/ 必须留在**包根**（否则运行期读不到）
        assert (pack / "knowledge" / "k.md").is_file(), "knowledge/ 被塞进了 data/"
        assert (pack / "memory_data" / "md.json").is_file(), "memory_data/ 被塞进了 data/"
        assert not (pack / "data" / "knowledge").exists()
        assert not (pack / "data" / "memory_data").exists()

    def test_安装脚本含计划任务注册与半包自检(self):
        from agent.subagent import takeaway as T  # noqa: PLC0415

        ps1 = T.takeaway_installer_ps1("full")
        assert "service_install.py" in ps1 and "-NoServiceTask" in ps1
        assert "--install --system" not in ps1, "看护注册默认走当前用户 S4U，不再 SYSTEM"
        assert "runtime.embedded" in ps1 and "半包" in ps1
        sh = T.takeaway_installer_sh("clone")
        assert "半包" in sh
        assert "handoff_next.json" in ps1 and "handoff_next.json" in sh

    def test_清单记录条目与密钥(self, tmp_path):
        repo = _make_repo(tmp_path / "repo")
        pack = _build(repo, tmp_path / "out", profile="clone", include_env=True)
        import json  # noqa: PLC0415

        doc = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
        ids = [i.get("id") for i in (doc.get("items") or {}).get("included", [])]
        assert "settings_ui" in ids and "app_server" not in ids
        assert doc["env"]["action"] == "rotate_token"


class TestInstallLayout:
    def test_装完入口在目标根_且没有_target_app(self, tmp_path):
        repo = _make_repo(tmp_path / "repo")
        # full 才带 knowledge/ 与 memory_data/（clone 默认不带知识库/记忆）
        pack = _build(repo, tmp_path / "out", profile="full", include_env=True)
        target = tmp_path / "yunshu"
        proc = _install(pack, target)
        assert proc.returncode == 0, (proc.stdout or "")[-1500:] + (proc.stderr or "")[-1500:]
        # 入口在根：start.ps1 直接 python app_server.py 才能跑起来
        assert (target / "app_server.py").is_file(), "装完目标根没有 app_server.py"
        assert (target / "agent" / "core.py").is_file()
        assert not (target / "app").exists(), "app/ 被整份拷成了 target/app/"
        # 其余桶照旧在各自目录
        assert (target / "data" / "ui_settings.json").is_file()
        assert (target / "static" / "index.html").is_file()
        assert (target / "docs" / "ui" / "a.md").is_file()
        assert (target / "knowledge" / "k.md").is_file(), "knowledge/ 没落在根"
        assert (target / "memory_data" / "md.json").is_file()
        assert (target / ".env").is_file()
        # 备份语义：目标机原有 data 会被备份（再装一次也能看到 data.bak-*）
        again = _install(pack, target)
        assert again.returncode == 0
        assert list(target.glob("data.bak-*")), "重复安装没有备份目标机 data"

    def test_启动脚本会先切到目标根且缺入口时如实报错(self):
        from agent.subagent import takeaway as T  # noqa: PLC0415

        ps1 = T.takeaway_start_ps1()
        # 2026-12-06 起：后台拉起 + -WorkingDirectory 到目标根 + 首跑自检（不再前台阻塞）
        assert "-WorkingDirectory $target" in ps1
        assert "没有 app_server.py" in ps1
        assert "首跑自检" in ps1 and "/api/health" in ps1
        sh = T.takeaway_start_sh()
        assert 'cd "$target"' in sh
        assert "没有 app_server.py" in sh
        assert "首跑自检" in sh and "/api/health" in sh
        # POSIX 脚本不能有 CRLF
        assert "\r" not in T.takeaway_installer_sh("clone")
        assert "\r" not in sh

    def test_安装脚本自检缺入口时失败(self, tmp_path):
        """包不完整（没有 app/）⇒ 安装脚本要**如实失败**，不能静默成功"""
        from agent.subagent import takeaway as T  # noqa: PLC0415

        pack = tmp_path / "broken"
        pack.mkdir()
        target = tmp_path / "target"
        if sys.platform == "win32":
            (pack / "install.ps1").write_text(T.takeaway_installer_ps1("clone"),
                                              encoding="utf-8", newline="\n")
            proc = _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                         "-File", str(pack / "install.ps1"), str(target)], cwd=pack)
        else:
            (pack / "install.sh").write_text(T.takeaway_installer_sh("clone"),
                                             encoding="utf-8", newline="\n")
            proc = _run(["sh", str(pack / "install.sh"), str(target)], cwd=pack)
        assert proc.returncode != 0, "缺 app/ 时安装脚本居然成功了"

    def test_旧包安装保留较新的交接队列_且新机照常带入(self, tmp_path):
        """观察项 handoff-queue-reverted-1210：2026-12-15 起安装脚本不再覆盖目标机已有队列。

        包内 data/handoff_next.json 是旧版（open: a,b）；目标机现有新版（open: a,b,c,d）。
        真实安装后目标机仍保留新版（c,d 不丢），同时 data.bak-* 备份也在；
        而目标机原本没有交接队列时，仍照常安装包内版本（新机可用）。
        """
        import json  # noqa: PLC0415

        repo = _make_repo(tmp_path / 'repo')
        (repo / 'data' / 'handoff_next.json').write_text(json.dumps({
            'updated_at': '2026-12-01',
            'items': [{'id': 'a', 'status': 'open'}, {'id': 'b', 'status': 'open'}],
        }), encoding='utf-8')
        pack = _build(repo, tmp_path / 'out', profile='full')
        target = tmp_path / 'yunshu'
        (target / 'data').mkdir(parents=True)
        newer = {'updated_at': '2026-12-14', 'items': [
            {'id': 'a', 'status': 'open'}, {'id': 'b', 'status': 'open'},
            {'id': 'c', 'status': 'open'}, {'id': 'd', 'status': 'open'}]}
        (target / 'data' / 'handoff_next.json').write_text(
            json.dumps(newer), encoding='utf-8')
        proc = _install(pack, target)
        assert proc.returncode == 0, (proc.stdout or '')[-1500:] + (proc.stderr or '')[-1500:]
        got = json.loads((target / 'data' / 'handoff_next.json').read_text(encoding='utf-8'))
        assert [i['id'] for i in got['items']] == ['a', 'b', 'c', 'd'], \
            '目标机已有的较新交接队列不得被旧包覆盖'
        backups = sorted(target.glob('data.bak-*'))
        assert backups, '安装前必须留下 data.bak-* 备份'
        bak = json.loads((backups[0] / 'handoff_next.json').read_text(encoding='utf-8'))
        assert [i['id'] for i in bak['items']] == ['a', 'b', 'c', 'd'], \
            '备份里应能找回新版'
        # 新机器：目标机没有 data 时，包内 handoff_next.json 照常安装
        fresh = tmp_path / 'fresh'
        proc2 = _install(pack, fresh)
        assert proc2.returncode == 0, (proc2.stdout or '')[-1500:] + (proc2.stderr or '')[-1500:]
        fresh_q = json.loads((fresh / 'data' / 'handoff_next.json').read_text(encoding='utf-8'))
        assert [i['id'] for i in fresh_q['items']] == ['a', 'b']
