"""离线包后台构建（agent/subagent/offline_pack_build.py）守卫

【为什么单独守卫】这条链路把「产品面按钮」接到「几分钟的 pip 联网任务」上，三类事故最容易出：
  ① 状态谎报：进程死了还显示 running（用户一直以为在构建），或没成功标记却判 done；
  ② 并发放行：同名分身两个 pip 同时写一个 wheelhouse，互相踩成半包；
  ③ 参数失控：把接口做成"随便传命令"。所以只允许「名字 + bundle_python 布尔」。

用例全部用假 spawn / 假 pid，不联网、不真起进程。
"""
from __future__ import annotations

import json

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
