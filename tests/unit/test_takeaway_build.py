"""带走包后台构建（takeaway_build）单测（2026-12-05）。

判据（fail-closed）：
  · 没有状态文件 ⇒ idle；pid 活着 ⇒ running；pid 没了 ⇒ 看日志：
    有「已交付」且**真找到 tar** ⇒ done；有「已交付」但没产物 ⇒ failed（半包要如实）；
    没成功标记 ⇒ failed；
  · 同一 profile 单飞（running 时再提交 ⇒ E_TAKEAWAY_RUNNING）；
  · 取消成功记 cancelled（不显示成 failed）；不在跑 ⇒ 拒绝。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.subagent import takeaway_build as B  # noqa: E402
from agent.subagent import takeaway_catalog as C  # noqa: E402


@pytest.fixture()
def env(tmp_path: Path):
    return {"CP_TAKEAWAY_PACK_DIR": str(tmp_path)}


def _write_status(env, profile, doc):
    paths = B.pack_paths(profile, environ=env)
    os.makedirs(paths["root"], exist_ok=True)
    Path(paths["status"]).write_text(json.dumps(doc), encoding="utf-8")
    return paths


def _write_log(paths, text):
    os.makedirs(paths["root"], exist_ok=True)
    Path(paths["log"]).write_text(text, encoding="utf-8")


def _touch_artifact(paths, name="clone-x.tar.gz", body=b"x" * 32):
    os.makedirs(paths["dest"], exist_ok=True)
    p = Path(paths["dest"]) / name
    p.write_bytes(body)
    return p


class TestStatus:
    def test_没有状态文件是_idle(self, env):
        doc = B.read_status("full", environ=env)
        assert doc["status"] == "idle"

    def test_pid_活着是_running(self, env):
        _write_status(env, "full", {"status": "running", "pid": os.getpid(),
                                    "started_at": "2026-12-05T00:00:00+08:00"})
        assert B.read_status("full", environ=env)["status"] == "running"

    def test_日志说已交付且产物存在才算_done(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        _write_log(paths, "[takeaway] 已打包：x\n[takeaway] 已交付到下载目录\n")
        _touch_artifact(paths)
        doc = B.read_status("clone", environ=env)
        assert doc["status"] == "done"
        assert doc["artifact_name"] == "clone-x.tar.gz"
        assert doc["size_bytes"] == 32

    def test_产物带_manifest_摘要_装了几项_原始多大_含不含离线包(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        _write_log(paths, "[takeaway] 已交付到下载目录\n")
        _touch_artifact(paths)
        pack = Path(paths["dest"]) / "clone-x"
        pack.mkdir(parents=True, exist_ok=True)
        (pack / "pack_manifest.json").write_text(json.dumps({
            "built_at": "2026-12-07T08:59:34+08:00",
            "bytes": {"total": 518 * 1024 * 1024},
            "items": {"included": [{"id": "code_backend"}, {"id": "offline_wheelhouse"}]},
            "dependencies": {"offline": {"embedded": True, "parts": ["wheelhouse", "runtime"]}},
        }), encoding="utf-8")
        doc = B.read_status("clone", environ=env)
        assert doc["status"] == "done"
        m = doc["manifest"]
        # 判据：界面要能回答"已生成和已选是否一致"——项数、原始体积、是否含离线包
        assert m["included_count"] == 2
        assert m["raw_bytes"] == 518 * 1024 * 1024
        assert m["contains_offline"] is True
        assert m["offline_parts"] == ["wheelhouse", "runtime"]

    def test_没有_manifest_时摘要为空_不猜(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        _write_log(paths, "[takeaway] 已交付到下载目录\n")
        _touch_artifact(paths)
        doc = B.read_status("clone", environ=env)
        assert doc["status"] == "done"
        assert doc["manifest"] == {}

    def test_日志说已交付但没产物是_failed(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        _write_log(paths, "[takeaway] 已交付到下载目录\n")
        doc = B.read_status("clone", environ=env)
        assert doc["status"] == "failed"
        assert "找不到" in doc["detail"]

    def test_没有成功标记是_failed(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        _write_log(paths, "[takeaway] 复制失败 xxx\n")
        doc = B.read_status("clone", environ=env)
        assert doc["status"] == "failed"
        assert "复制失败" in doc["detail"]

    def test_GBK日志的成功标记也能识别(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        with open(paths["log"], "wb") as fh:
            fh.write("[takeaway] 已打包：x\n[takeaway] 已交付到下载目录\n".encode("gbk"))
        _touch_artifact(paths)
        assert B.read_status("clone", environ=env)["status"] == "done"

    def test_旧日志的成功标记不算本次(self, env):
        paths = _write_status(env, "clone", {"status": "running", "pid": 999999999})
        _write_log(paths, "[takeaway] 已交付到下载目录\n")
        offset = os.path.getsize(paths["log"])
        with open(paths["log"], "a", encoding="utf-8") as fh:
            fh.write("[takeaway] 复制失败 foo\n")
        _write_status(env, "clone", {"status": "running", "pid": 999999999,
                                      "log_offset": offset})
        doc = B.read_status("clone", environ=env)
        assert doc["status"] == "failed"
        assert "复制失败" in doc["detail"]
        assert "已交付" not in doc["detail"]

    def test_未知_profile_是_invalid(self, env):
        assert B.read_status("shard", environ=env)["status"] == "invalid"


class TestStart:
    def test_单飞_running_时拒绝再次提交(self, env):
        _write_status(env, "full", {"status": "running", "pid": os.getpid()})
        with pytest.raises(B.TakeawayBuildError) as ei:
            B.start("full", environ=env)
        assert ei.value.code == B.E_TAKEAWAY_RUNNING

    def test_提交会拉起_detached_子进程并写状态(self, env):
        captured = {}

        class _Proc:
            pid = 424242

        def _spawn(argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            return _Proc()

        # clone 默认带离线依赖/运行时（2026-12-09）⇒ 本机装了离线包时能过、CI 上没有就会报
        # E_TAKEAWAY_OFFLINE_REQUIRED（用例本身不该依赖本机产物）。显式排除离线两条。
        doc = B.start("clone", options={
                          "items": {"env": True, "lifetrace": False},
                          "exclude": ["offline_wheelhouse", "offline_runtime"],
                      },
                      environ=env, spawn=_spawn)
        assert doc["status"] == "running" and doc["pid"] == 424242
        argv = captured["argv"]
        assert "--profile" in argv and "clone" in argv
        # 条目化选择：给子进程的是**完整选择**（不是一堆 --with-* 开关）
        assert "--items" in argv
        selected = str(argv[argv.index("--items") + 1]).split(",")
        assert "env" in selected and "lifetrace" not in selected
        assert set(C.REQUIRED_IDS) <= set(selected), "必须项必须始终在包里"
        # 状态文件可被读回（pid 不在 ⇒ failed 是正常的；这里只验证落盘）
        paths = B.pack_paths("clone", environ=env)
        saved = json.loads(Path(paths["status"]).read_text(encoding="utf-8"))
        assert saved["pid"] == 424242
        assert saved["options"]["items"] == selected

    def test_必选项被排除时提交前就报错(self, env):
        called = []
        with pytest.raises(C.SelectionError) as ei:
            B.start("full", options={"exclude": ["code_backend"]}, environ=env,
                    spawn=lambda *a, **k: called.append(a))
        assert ei.value.code == "E_TAKEAWAY_REQUIRED"
        assert not called, "非法选择不许拉起子进程"

    def test_未知条目直接拒绝(self, env):
        with pytest.raises(C.SelectionError) as ei:
            B.start("full", options={"items": ["nope"]}, environ=env,
                    spawn=lambda *a, **k: None)
        assert ei.value.code == "E_TAKEAWAY_BAD_ITEM"

    def test_勾了离线条目且没有可用包时拒绝(self, env, monkeypatch):
        called = []
        monkeypatch.setattr(B, "pick_offline_pack", lambda ids, **k: None)
        with pytest.raises(B.TakeawayBuildError) as ei:
            B.start("full", options={"items": ["offline_wheelhouse"]}, environ=env,
                    spawn=lambda *a, **k: called.append(a))
        assert ei.value.code == B.E_TAKEAWAY_OFFLINE_REQUIRED
        assert not called, "缺离线包时不许拉起子进程（那是半包）"

    def test_full_默认自动复用最新可用离线包(self, env, tmp_path, monkeypatch):
        """full 默认带依赖+运行时 ⇒ 不用手选包，自动复用满足要求的那个。"""
        monkeypatch.setattr(B, "offline_pack_requirement_gap", lambda *a, **k: [])
        build = tmp_path / "build"
        pack = build / "alice" / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "wheelhouse" / "a.whl").write_bytes(b"x")
        (pack / "requirements.lock").write_bytes(b"a==1\n")
        (pack / "runtime" / "python").mkdir(parents=True)
        (pack / "runtime" / "python" / "python.exe").write_bytes(b"MZ")
        (pack / "pack_manifest.json").write_text(json.dumps({
            "built_at": "2026-12-06T00:00:00+08:00", "version": "1",
            "runtime": {"embedded": True},
        }), encoding="utf-8")
        monkeypatch.setattr(B, "_offline_root", lambda root=None: str(build))
        captured = {}

        class _Proc:
            pid = 11

        def _spawn(argv, **kwargs):
            captured["argv"] = argv
            return _Proc()

        doc = B.start("full", environ=env, spawn=_spawn)
        argv = captured["argv"]
        assert argv[argv.index("--offline-pack-dir") + 1] == str(pack)
        selected = str(argv[argv.index("--items") + 1]).split(",")
        assert "offline_wheelhouse" in selected and "offline_runtime" in selected
        assert doc["options"]["offline_pack"] == "alice"

    def test_离线包目录与_bundle_透传给子进程(self, env, tmp_path, monkeypatch):
        monkeypatch.setattr(B, "offline_pack_requirement_gap", lambda *a, **k: [])
        captured = {}

        class _Proc:
            pid = 7

        def _spawn(argv, **kwargs):
            captured["argv"] = argv
            return _Proc()

        pack = tmp_path / "pack"
        pack.mkdir()
        B.start("full", options={"items": {"offline_wheelhouse": True},
                                 "offline_pack_dir": str(pack),
                                 "bundle_text": '{"identity": {"name": "alice"}}'},
                environ=env, spawn=_spawn)
        argv = captured["argv"]
        assert argv[argv.index("--offline-pack-dir") + 1] == str(pack)
        saved = Path(argv[argv.index("--bundle-json") + 1])
        assert json.loads(saved.read_text(encoding="utf-8"))["identity"]["name"] == "alice"

    def test_非法_bundle_文本拒绝(self, env):
        # 同上：排除默认带的离线两条，否则先报 OFFLINE_REQUIRED，测不到 bundle 校验
        base = {"exclude": ["offline_wheelhouse", "offline_runtime"]}
        with pytest.raises(B.TakeawayBuildError) as ei:
            B.start("clone", options={**base, "bundle_text": "["}, environ=env,
                    spawn=lambda *a, **k: None)
        assert ei.value.code == B.E_TAKEAWAY_BAD_BUNDLE
        with pytest.raises(B.TakeawayBuildError) as ei2:
            B.start("clone", options={**base, "bundle_text": "[1, 2]"}, environ=env,
                    spawn=lambda *a, **k: None)
        assert ei2.value.code == B.E_TAKEAWAY_BAD_BUNDLE

    def test_依赖有更新时拒绝构建(self, env, tmp_path, monkeypatch):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "requirements.txt").write_text("a==1\nc==2\n", encoding="utf-8")
        pack = tmp_path / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "requirements.lock").write_text("a==1\n", encoding="utf-8")
        monkeypatch.setattr(B, "_REPO_ROOT", repo)
        called = []
        with pytest.raises(B.TakeawayBuildError) as ei:
            B.start("full", options={"items": ["offline_wheelhouse"],
                                     "offline_pack_dir": str(pack)},
                    environ=env, spawn=lambda *a, **k: called.append(a))
        assert ei.value.code == B.E_TAKEAWAY_OFFLINE_STALE
        assert not called, "依赖不新鲜时不许拉起子进程"

    def test_依赖未变时放行(self, env, tmp_path, monkeypatch):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "requirements.txt").write_text("Flask>=2\nfoo_bar==1\n", encoding="utf-8")
        pack = tmp_path / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "requirements.lock").write_text("flask==2.0\nfoo-bar==1\n", encoding="utf-8")
        monkeypatch.setattr(B, "_REPO_ROOT", repo)
        captured = {}

        class _Proc:
            pid = 21

        def _spawn(argv, **kwargs):
            captured["argv"] = argv
            return _Proc()

        doc = B.start("full", options={"items": ["offline_wheelhouse"],
                                       "offline_pack_dir": str(pack)},
                      environ=env, spawn=_spawn)
        assert doc["status"] == "running"
        assert captured["argv"][captured["argv"].index("--offline-pack-dir") + 1] == str(pack)

    def test_离线包名拒绝路径穿越(self):
        for bad in ("", ".", "..", "../x", "a/b", "a\\b"):
            assert B.offline_pack_path(bad) == "", bad


def test_requirement_gap_归一包名并忽略注释选项(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text(
        "Flask>=2\nfoo_bar==1\n# c\n-r base.txt\n", encoding="utf-8")
    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "requirements.lock").write_text("flask==2.0\nfoo-bar==1\n", encoding="utf-8")
    assert B.offline_pack_requirement_gap(str(pack), str(repo)) == []
    (repo / "requirements.txt").write_text("flask\nnewdep\n", encoding="utf-8")
    assert B.offline_pack_requirement_gap(str(pack), str(repo)) == ["newdep"]


class TestCancel:
    def test_不在跑时拒绝(self, env):
        with pytest.raises(B.TakeawayBuildError) as ei:
            B.cancel("full", environ=env)
        assert ei.value.code == B.E_TAKEAWAY_NOT_RUNNING

    def test_取消成功记_cancelled(self, env):
        _write_status(env, "full", {"status": "running", "pid": os.getpid(),
                                    "started_at": B.datetime.now().astimezone().isoformat()})
        killed = []
        doc = B.cancel("full", environ=env, killer=killed.append, alive=lambda pid: True)
        assert doc["status"] == "cancelled" and killed == [os.getpid()]


class TestOfflinePacks:
    def test_识别_pack_根的_wheelhouse_与_runtime(self, tmp_path, monkeypatch):
        """构建工作区的 <name>/pack 就是离线包根（wheelhouse 直接在 pack 下）。

        2026-12-06 真机端到端实伤：按 pack/offline/ 判会把刚构建好的包报成"依赖不完整"。
        """
        root = tmp_path / "build"
        pack = root / "alice" / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "wheelhouse" / "a.whl").write_bytes(b"x" * 8)
        (pack / "requirements.lock").write_text("a==1\n", encoding="utf-8")
        (pack / "runtime" / "python").mkdir(parents=True)
        (pack / "runtime" / "python" / "python.exe").write_bytes(b"MZ")
        (pack / "pack_manifest.json").write_text(json.dumps({
            "built_at": "2026-12-06T00:00:00+08:00", "version": "1",
            "runtime": {"embedded": True},
        }), encoding="utf-8")
        monkeypatch.setattr(B, "_offline_root", lambda root=None: str(root or tmp_path / "build"))
        monkeypatch.setattr(B, "offline_pack_requirement_gap", lambda *a, **k: [])
        packs = B.offline_packs()
        assert len(packs) == 1
        assert packs[0]["name"] == "alice"
        assert packs[0]["wheelhouse_ready"] is True
        assert packs[0]["runtime_embedded"] is True
        assert packs[0]["bytes"] > 0
        # 没有 requirements.txt 的仓库根 ⇒ 不判 stale（不假装缺依赖）
        assert packs[0]["stale"] is False

    def test_stale_按仓库根的_requirements_判定(self, tmp_path):
        """root 参数是仓库根：stale 必须对着它的 requirements.txt，别被工作区目录换掉"""
        repo = tmp_path / "repo"
        pack = repo / "data" / "exports" / "_offline_build" / "demo" / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "wheelhouse" / "a.whl").write_bytes(b"x")
        (pack / "requirements.lock").write_text("a==1\n", encoding="utf-8")
        (pack / "pack_manifest.json").write_text(json.dumps({
            "built_at": "2026-12-06T17:36:57+08:00", "version": "1",
        }), encoding="utf-8")
        (repo / "requirements.txt").write_text("a\nsix\n", encoding="utf-8")
        packs = B.offline_packs(root=str(repo))
        assert packs[0]["stale"] is True
        assert packs[0]["gap"] == ["six"]

    def test_pack_带依赖缺口标记_stale(self, tmp_path, monkeypatch):
        """UI 要靠 stale 把"后建但缺依赖"的分身包从 full 默认里排除"""
        root = tmp_path / "build"
        pack = root / "demo" / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "wheelhouse" / "a.whl").write_bytes(b"x")
        (pack / "requirements.lock").write_text("a==1\n", encoding="utf-8")
        (pack / "pack_manifest.json").write_text(json.dumps({
            "built_at": "2026-12-06T17:36:57+08:00", "version": "1",
        }), encoding="utf-8")
        monkeypatch.setattr(B, "_offline_root", lambda root=None: str(root or tmp_path / "build"))
        monkeypatch.setattr(B, "offline_pack_requirement_gap", lambda *a, **k: ["six"])
        packs = B.offline_packs()
        assert packs[0]["stale"] is True
        assert packs[0]["gap"] == ["six"]

    def test_自动复用优先依赖新鲜而不是最新(self, tmp_path, monkeypatch):
        """分身包后建（built_at 更新）但只声明 48 个依赖 ⇒ 不能压过覆盖 requirements 的仓库包。

        2026-12-06 真机：demo-verify 17:36 重建后压过 repo（14:37），full 默认自动复用
        挑到它，依赖闸把整包备份打成 E_BACKUP_OFFLINE_STALE（第二次踩）。
        """
        root = tmp_path / "build"

        def mk(name: str, built_at: str):
            pack = root / name / "pack"
            (pack / "wheelhouse").mkdir(parents=True)
            (pack / "wheelhouse" / "a.whl").write_bytes(b"x")
            (pack / "requirements.lock").write_text("a==1\n", encoding="utf-8")
            (pack / "pack_manifest.json").write_text(json.dumps({
                "built_at": built_at, "version": "1",
            }), encoding="utf-8")
            return pack

        fresh = mk("repo", "2026-12-06T14:37:05+08:00")
        mk("demo", "2026-12-06T17:36:57+08:00")  # 更新，但缺 six
        monkeypatch.setattr(B, "_offline_root", lambda root=None: str(root or tmp_path / "build"))
        monkeypatch.setattr(
            B, "offline_pack_requirement_gap",
            lambda pack_dir, repo: [] if str(pack_dir) == str(fresh) else ["six"],
        )
        assert B.pick_offline_pack(["offline_wheelhouse"])["name"] == "repo"

        # 全都不新鲜 ⇒ 保持原行为（最新优先），交给依赖闸如实报错
        monkeypatch.setattr(B, "offline_pack_requirement_gap", lambda *a, **k: ["six"])
        assert B.pick_offline_pack(["offline_wheelhouse"])["name"] == "demo"

    def test_失败构建留下的空_pack_不列出(self, tmp_path, monkeypatch):
        root = tmp_path / "build"
        (root / "alice" / "pack").mkdir(parents=True)  # 没有 manifest / wheelhouse
        monkeypatch.setattr(B, "_offline_root", lambda root=None: str(root or tmp_path / "build"))
        assert B.offline_packs() == []


class TestArtifact:
    def test_取最新_tar(self, env):
        paths = _write_status(env, "full", {"status": "idle"})
        old = _touch_artifact(paths, "old.tar.gz")
        new = _touch_artifact(paths, "new.tar.gz")
        # 基准取**文件系统时钟**（另一个文件的真实 mtime），不混入 datetime.now()/time.time()
        # —— 后者不被日期平移，"旧文件/过期"判据会被守卫判成盲区（2026-12-05 实伤）。
        base = os.path.getmtime(new)
        os.utime(old, (base - 100, base - 100))
        found = B.artifact("full", environ=env)
        assert found["artifact_name"] == "new.tar.gz"

    def test_没有产物返回空(self, env):
        assert B.artifact("full", environ=env) == {}
