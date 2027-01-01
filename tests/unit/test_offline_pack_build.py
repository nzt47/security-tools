"""离线包后台构建（agent/subagent/offline_pack_build.py）守卫

【为什么单独守卫】这条链路把「产品面按钮」接到「几分钟的 pip 联网任务」上，三类事故最容易出：
  ① 状态谎报：进程死了还显示 running（用户一直以为在构建），或没成功标记却判 done；
  ② 并发放行：同名分身两个 pip 同时写一个 wheelhouse，互相踩成半包；
  ③ 参数失控：把接口做成"随便传命令"。所以只允许「名字 + bundle_python 布尔」。

用例全部用假 spawn / 假 pid，不联网、不真起进程。
"""
from __future__ import annotations

import json
import os

import pytest

from agent.subagent import offline_pack_build as b
from agent.subagent.offline_pack import OfflinePackError


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "build_root", lambda: str(tmp_path / "builds"))
    return tmp_path / "builds"


class _Proc:
    pid = 4321


def _start(tmp_path, **kw):
    def spawn(argv, **kwargs):
        spawn.argv = argv
        spawn.kwargs = kwargs
        return _Proc()

    doc = b.start("sa-1", {"identity": {"name": "sa-1"}},
                  pack_dir=str(tmp_path / "packs"), spawn=spawn,
                  environ={"PATH": "x"}, **kw)
    return doc, spawn


def test_start_落bundle与状态且命令不含任意参数(tmp_path, root):
    doc, spawn = _start(tmp_path)
    assert doc["status"] == "running" and doc["pid"] == 4321
    paths = b.build_paths("sa-1")
    assert json.loads(open(paths["bundle"], encoding="utf-8").read())["identity"]["name"] == "sa-1"
    argv = spawn.argv
    assert argv[1].endswith("build_offline_pack.py")
    assert "--allow-sdist" in argv and "--pack-dir" in argv
    assert argv[argv.index("--pip-timeout") + 1] == "60"
    assert "--bundle-python" not in argv          # 默认不带运行时
    # 子进程必须不弹窗（口径：agent/ 下 Popen 必须带 hidden_kwargs）
    assert spawn.kwargs.get("stdin") is not None
    assert spawn.kwargs.get("env", {}).get("PYTHONIOENCODING") == "utf-8"
    assert spawn.kwargs.get("env", {}).get("PYTHONUTF8") == "1"


def test_bundle_python_开关只加一个布尔参数(tmp_path, root):
    doc, spawn = _start(tmp_path, bundle_python=True)
    assert "--bundle-python" in spawn.argv
    assert doc["bundle_python"] is True


def test_进程活着即_running(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: True)
    assert b.read_status("sa-1")["status"] == "running"


def test_进程没了但有成功标记即_done(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: False)
    paths = b.build_paths("sa-1")
    with open(paths["log"], "a", encoding="utf-8") as fh:
        fh.write("[offline-pack] 已交付到下载目录: x.tar.gz\n")
    st = b.read_status("sa-1")
    assert st["status"] == "done"


def test_进程没了又没有成功标记即_failed(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: False)
    st = b.read_status("sa-1")
    assert st["status"] == "failed"               # 不沿用 running，也不假装成功
    assert "成功标记" in st.get("detail", "")


def test_GBK日志的成功标记也能识别(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: False)
    paths = b.build_paths("sa-1")
    with open(paths["log"], "ab") as fh:
        fh.write("[offline-pack] 已交付到下载目录: x.tar.gz\n".encode("gbk"))
    st = b.read_status("sa-1")
    assert st["status"] == "done"


def test_旧日志的成功标记不算本次(tmp_path, root, monkeypatch):
    paths = b.build_paths("sa-1")
    os.makedirs(paths["root"], exist_ok=True)
    with open(paths["log"], "w", encoding="utf-8") as fh:
        fh.write("[offline-pack] 已交付到下载目录: old.tar.gz\n")
    offset = os.path.getsize(paths["log"])
    _start(tmp_path)                              # 本次从 offset 之后开始
    assert json.loads(open(paths["status"], encoding="utf-8").read())["log_offset"] == offset
    monkeypatch.setattr(b, "pid_alive", lambda pid: False)
    st = b.read_status("sa-1")
    assert st["status"] == "failed" and "成功标记" in st.get("detail", "")


def test_日志里的失败原因要如实带出(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: False)
    paths = b.build_paths("sa-1")
    with open(paths["log"], "a", encoding="utf-8") as fh:
        fh.write("pip download 失败（rc=1）：\nERROR: Could not find a version\n")
    st = b.read_status("sa-1")
    assert st["status"] == "failed"
    assert "Could not find a version" in st["detail"]


def test_同名单飞(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: True)
    with pytest.raises(OfflinePackError) as ei:
        _start(tmp_path)
    assert ei.value.code == b.E_PACK_BUILD_RUNNING


def test_未配置交付目录即拒绝(tmp_path, root):
    with pytest.raises(OfflinePackError) as ei:
        b.start("sa-1", {}, pack_dir="")
    assert ei.value.code == "E_OFFLINE_PACK_NOT_CONFIGURED"


@pytest.mark.parametrize("bad", ["", "..", "a/b", "a\\b", "a\x00b"])
def test_非法名字拒绝(bad, root):
    with pytest.raises(OfflinePackError) as ei:
        b.build_paths(bad)
    assert ei.value.code == "E_OFFLINE_PACK_BAD_NAME"


def test_从未构建即_idle(root):
    assert b.read_status("sa-2")["status"] == "idle"


# ── 2026-12-04：阶段提示 / 包版本读面 / 按 pid 取消 ──────────────────────────

def test_阶段从日志尾部推断_取最后出现的标记():
    assert b.infer_stage("") == "下载依赖"
    assert b.infer_stage("Collecting foo\nDownloading foo.whl") == "下载依赖"
    assert b.infer_stage("[offline-pack] wheel 已下载到 x（3 个）") == "打包"
    assert b.infer_stage("[offline-pack] wheel 已下载到 x\n[offline-pack] 离线可装自证: ok") == "自检"
    assert b.infer_stage("[offline-pack] 离线可装自证: ok\n[offline-pack] 已打包: y.tar.gz") == "打包"
    assert b.infer_stage("[offline-pack] 已打包: y\n[offline-pack] 已交付到下载目录: z") == "已交付"


def test_在跑时状态带阶段(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: True)
    paths = b.build_paths("sa-1")
    with open(paths["log"], "a", encoding="utf-8") as fh:
        fh.write("[offline-pack] 离线可装自证: ok\n")
    assert b.read_status("sa-1")["stage"] == "自检"


def test_清单摘要_读构建目录里的pack_manifest(tmp_path, root):
    _start(tmp_path)
    paths = b.build_paths("sa-1")
    os.makedirs(paths["dest"], exist_ok=True)
    manifest = {
        "format": 1, "version": "1", "built_at": "2026-12-04T10:00:00+08:00",
        "counts": {"wheels": 7, "bytes": 1024},
        "coverage": {"declared": 9, "covered": 7, "missing": ["a", "b"]},
        "verify": {"status": "ok"}, "runtime": {"embedded": True},
    }
    with open(os.path.join(paths["dest"], "pack_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    summary = b.read_manifest("sa-1")
    assert summary["version"] == "1"
    assert summary["wheels"] == 7 and summary["covered"] == 7
    assert summary["missing"] == ["a", "b"]
    assert summary["verify_status"] == "ok"
    assert summary["runtime_embedded"] is True


def test_清单不存在即空摘要(root):
    assert b.read_manifest("sa-9") == {}


def test_取消_没有在跑的构建即拒绝(root):
    with pytest.raises(OfflinePackError) as ei:
        b.cancel_build("sa-1")
    assert ei.value.code == b.E_PACK_BUILD_NOT_RUNNING


def test_取消_按pid杀并写成cancelled而不是failed(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: True)
    killed = []

    def killer(pid):
        killed.append(pid)

    res = b.cancel_build("sa-1", killer=killer, alive=lambda pid: False)
    assert killed == [4321]
    assert res["status"] == "cancelled"
    # 取消成功后读面必须显示 cancelled（进程没了但没有成功标记，不能判成 failed）
    assert b.read_status("sa-1")["status"] == "cancelled"


def test_取消_pid太老拒绝且不杀(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: True)
    paths = b.build_paths("sa-1")
    doc = json.loads(open(paths["status"], encoding="utf-8").read())
    doc["started_at"] = "2020-01-01T00:00:00+08:00"
    with open(paths["status"], "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    killed = []
    with pytest.raises(OfflinePackError) as ei:
        b.cancel_build("sa-1", killer=lambda pid: killed.append(pid))
    assert ei.value.code == b.E_PACK_BUILD_STALE
    assert killed == []


def test_取消_杀了还在跑即如实失败(tmp_path, root, monkeypatch):
    _start(tmp_path)
    monkeypatch.setattr(b, "pid_alive", lambda pid: True)
    with pytest.raises(OfflinePackError) as ei:
        b.cancel_build("sa-1", killer=lambda pid: None, alive=lambda pid: True,
                 wait_seconds=0)
    assert ei.value.code == b.E_PACK_BUILD_CANCEL_FAILED
