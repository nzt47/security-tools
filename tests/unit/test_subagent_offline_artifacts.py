"""离线打包物（wheelhouse）与裁剪脱敏守卫（dependencies.py + scripts/ 两个入口）

【为什么有这份守卫（不这样会怎样）】
    portability 此前的 `offline_ready` 恒 false（未 vendoring wheel）——"可带走"只是
    一句口号。本增量加了 wheelhouse 扫描 / 覆盖判定 / 离线包构建入口；这类"就绪判定"
    最容易退化成**数量在说话**（artifacts.count>0 就 true）。守卫把口径钉死：

      A1 扫描：目录空/不存在 ⇒ mode=none（不谎报有打包物）；有 .whl ⇒ 逐文件 sha256 +
         规范分发名 + 整包 digest（换/少一个 wheel 即变）；清单优先（不重算大 wheel）。
      A2 覆盖：offline_ready 必须"wheelhouse 覆盖**全部**声明依赖"才真；少一个即 false；
         items 被裁掉（无清单）时不得凭空判 true。
      A3 入口：build_offline_pack 的 --skip-download 路径能产出自包含包并把 offline_ready
         翻真；trim_bundle 丢掉密钥引用/依赖版本/metadata，且清 items 时把 offline_ready
         同步置 false。
      A4 契约：validate_environment 认识 artifacts；check_against_bundle 的 offline_ready
         是"包自己的声明"，不再恒 false。

不 import app_server；不联网（--skip-download / 纯函数）。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent.subagent import dependencies as dep
from agent.subagent.bundle import build_bundle, bundle_to_json, validate_bundle
from agent.subagent.container import SubagentConfig

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script(filename):
    path = _REPO_ROOT / "scripts" / filename
    spec = importlib.util.spec_from_file_location(filename[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


trim_script = _load_script("trim_bundle.py")


def _env(declared, installed, *, running="3.12.0", expected=">=3.11", artifacts=None):
    return dep.build_dependency_manifest(
        declared=declared, installed=installed, expected_python=expected,
        running_python=running, captured_at="2026-10-10T00:00:00+00:00",
        artifacts=artifacts)


def _wheelhouse(tmp_path, names):
    root = tmp_path / "wheelhouse"
    root.mkdir(parents=True, exist_ok=True)
    for name in names:
        (root / (name + "-1.0.0-py3-none-any.whl")).write_bytes(b"dummy-wheel")
    return root


def _bundle(tmp_path, environment):
    cfg = SubagentConfig(name="sa-offline", model_id="m")
    return build_bundle(cfg, backend="inproc", generated_at="2026-10-10T00:00:00+00:00",
                        bundle_id="bnd-offline", environment=environment)


class TestA1Scan:
    def test_目录缺失或空即_none(self, tmp_path):
        assert dep.scan_wheelhouse("")["mode"] == dep.ARTIFACTS_MODE_NONE
        assert dep.scan_wheelhouse(str(tmp_path / "nope"))["mode"] == dep.ARTIFACTS_MODE_NONE
        empty = tmp_path / "empty"
        empty.mkdir()
        assert dep.scan_wheelhouse(str(empty))["mode"] == dep.ARTIFACTS_MODE_NONE

    def test_有_wheel_即逐文件摘要(self, tmp_path):
        root = _wheelhouse(tmp_path, ["numpy", "packaging"])
        art = dep.scan_wheelhouse(str(root))
        assert art["mode"] == dep.ARTIFACTS_MODE_WHEELHOUSE
        assert art["count"] == 2 and art["total_bytes"] > 0
        assert len(art["digest"]) == 64
        dists = {f["distribution"] for f in art["files"]}
        assert dists == {"numpy", "packaging"}
        assert all(len(f["sha256"]) == 64 for f in art["files"])

    def test_digest_随内容变化(self, tmp_path):
        root = _wheelhouse(tmp_path, ["a", "b"])
        first = dep.scan_wheelhouse(str(root))["digest"]
        (root / "a-1.0.0-py3-none-any.whl").write_bytes(b"changed")
        assert dep.scan_wheelhouse(str(root))["digest"] != first

    def test_清单优先且可写出(self, tmp_path):
        root = _wheelhouse(tmp_path, ["numpy"])
        art = dep.scan_wheelhouse(str(root), write_manifest=True)
        assert dep.wheelhouse_manifest_path(str(root)).endswith(
            dep.WHEELHOUSE_MANIFEST_NAME)
        assert Path(dep.wheelhouse_manifest_path(str(root))).is_file()
        doc = json.loads(Path(dep.wheelhouse_manifest_path(str(root))).read_text(
            encoding="utf-8"))
        assert doc["files"][0]["name"] == "numpy-1.0.0-py3-none-any.whl"
        assert dep.scan_wheelhouse(str(root))["digest"] == art["digest"]

    def test_清单与目录不一致时以目录为准(self, tmp_path):
        root = _wheelhouse(tmp_path, ["numpy"])
        dep.scan_wheelhouse(str(root), write_manifest=True)  # 旧清单只记 numpy
        (root / "packaging-1.0.0-py3-none-any.whl").write_bytes(b"dummy-wheel")  # 之后新增
        art = dep.scan_wheelhouse(str(root))
        assert {f["distribution"] for f in art["files"]} == {"numpy", "packaging"}
        assert art["count"] == 2
        (root / "numpy-1.0.0-py3-none-any.whl").unlink()  # 清单里的包已不在目录
        art2 = dep.scan_wheelhouse(str(root))
        assert {f["distribution"] for f in art2["files"]} == {"packaging"}

    def test_分发名归一化(self):
        assert dep.wheel_distribution("numpy-1.0.0-py3-none-any.whl") == "numpy"
        assert dep.wheel_distribution("Memory_Optimized-2.0-py3-none-any.whl") == (
            "memory-optimized")
        assert dep.wheel_distribution("not-a-wheel.txt") == ""


class TestA2Coverage:
    def _manifest(self, tmp_path, covered, declared):
        art = dep.scan_wheelhouse(str(_wheelhouse(tmp_path, covered)))
        installed = {dep.canonical_name(n): "1.0.0" for n in declared}
        return _env([{"name": n, "specifier": ""} for n in declared], installed,
                    artifacts=art)

    def test_全覆盖才为真(self, tmp_path):
        m = self._manifest(tmp_path, ["numpy", "packaging"], ["numpy", "packaging"])
        assert dep.offline_ready(m) is True

    def test_少一个即假(self, tmp_path):
        m = self._manifest(tmp_path, ["numpy"], ["numpy", "packaging"])
        assert dep.offline_ready(m) is False, "带一个 wheel 不等于能离线装齐"

    def test_mode_none_恒假(self, tmp_path):
        m = self._manifest(tmp_path, [], ["numpy"])
        assert dep.offline_ready(m) is False

    def test_items_被裁掉不得蒙混(self, tmp_path):
        m = self._manifest(tmp_path, ["numpy"], ["numpy"])
        m["items"] = []
        assert dep.offline_ready(m) is False, "无依赖清单无法复核覆盖，不能判 true"

    def test_python_不匹配即假(self, tmp_path):
        art = dep.scan_wheelhouse(str(_wheelhouse(tmp_path, ["numpy"])))
        m = _env([{"name": "numpy", "specifier": ""}], {"numpy": "1.0.0"},
                 running="3.9.0", expected=">=3.11", artifacts=art)
        assert dep.offline_ready(m) is False

    def test_导出机缺包不影响包自足(self, tmp_path):
        art = dep.scan_wheelhouse(str(_wheelhouse(tmp_path, ["numpy", "packaging"])))
        m = _env([{"name": "numpy", "specifier": ""},
                  {"name": "packaging", "specifier": ""}], {},
                 artifacts=art)
        assert m["counts"][dep.STATUS_MISSING] == 2      # 导出机确实没装
        assert m["satisfied_locally"] is False
        assert dep.offline_ready(m) is True              # wheelhouse 带齐 ⇒ 包能自足


class TestA4Contract:
    def test_校验认识_artifacts(self):
        bad = {"source_status": "ok", "offline_ready": False,
               "artifacts": {"mode": "tarball"}}
        problems = dep.validate_environment(bad)
        assert any("artifacts.mode" in p for p in problems)
        good = {"source_status": "ok", "offline_ready": False,
                "artifacts": {"mode": "wheelhouse", "files": []}}
        assert dep.validate_environment(good) == []

    def test_check_against_bundle_回显声明(self):
        env = {"items": [], "python": {}, "offline_ready": True}
        check = dep.check_against_bundle(env)
        assert check["offline_ready"] is True
        assert check["satisfied"] is True

    def test_wheel_specs_构造与过滤(self):
        env = {"items": [{"name": "numpy", "required": ">=1.0"},
                          {"name": "packaging", "required": ""},
                          {"name": "", "required": ""},
                          "bad"]}
        assert dep.wheel_specs_from_environment(env) == ["numpy>=1.0", "packaging"]
        assert dep.wheel_specs_from_environment(env, only=["numpy"]) == ["numpy>=1.0"]


class TestA3Entries:
    def test_apply_artifacts_不改入参且翻真(self, tmp_path):
        art = dep.scan_wheelhouse(str(_wheelhouse(tmp_path, ["numpy"])))
        bundle = _bundle(tmp_path, _env([{"name": "numpy", "specifier": ""}],
                                        {"numpy": "1.0.0"}))
        packed = dep.apply_artifacts_to_bundle(bundle, art)
        assert bundle["environment"]["offline_ready"] is False, "不得改传入对象"
        assert packed["environment"]["offline_ready"] is True
        assert packed["environment"]["artifacts"]["mode"] == dep.ARTIFACTS_MODE_WHEELHOUSE
        assert validate_bundle(packed) == []

    def test_离线包_skip_download_端到端(self, tmp_path):
        env = _env([{"name": "numpy", "specifier": ""}], {"numpy": "1.0.0"})
        bundle = _bundle(tmp_path, env)
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(bundle_to_json(bundle), encoding="utf-8")
        dest = tmp_path / "out_pack"
        # 预置 wheelhouse（模拟已下载），脚本只扫描不打网络
        wh = dest / "wheelhouse"
        wh.mkdir(parents=True, exist_ok=True)
        (wh / "numpy-1.0.0-py3-none-any.whl").write_bytes(b"dummy")
        packs = tmp_path / "packs"   # 模拟 CP_SUBAGENT_OFFLINE_PACK_DIR
        proc = subprocess.run(
            [sys.executable, str(_REPO_ROOT / "scripts" / "build_offline_pack.py"),
             "--bundle", str(bundle_path), "--dest", str(dest), "--skip-download",
             "--pack-dir", str(packs)],
            capture_output=True, text=True, timeout=180)
        assert proc.returncode == 0, proc.stderr[-1500:]
        out = json.loads((dest / "bundle.json").read_text(encoding="utf-8"))
        assert out["environment"]["offline_ready"] is True
        assert out["environment"]["artifacts"]["mode"] == dep.ARTIFACTS_MODE_WHEELHOUSE
        assert (tmp_path / "out_pack.tar.gz").is_file()
        # 按分身名交付到下载目录 ⇒ 可被 offline_pack.resolve_pack 直接定位（API 下载闭环）
        from agent.subagent.offline_pack import resolve_pack
        served = resolve_pack("sa-offline", pack_dir=str(packs))
        assert served.endswith("sa-offline.tar.gz")
        assert (packs / "sa-offline.tar.gz").is_file()

    def test_trim_丢三类且同步置假(self, tmp_path):
        art = dep.scan_wheelhouse(str(_wheelhouse(tmp_path, ["numpy"])))
        env = _env([{"name": "numpy", "specifier": ""}], {"numpy": "1.0.0"},
                   artifacts=art)
        bundle = _bundle(tmp_path, env)
        bundle["secrets"] = {"refs": [{"source": "env", "name": "K", "env_var": "X"}]}
        bundle["metadata"] = {"internal": "yes"}
        trimmed, report = trim_script.trim_bundle(bundle)
        assert trimmed["secrets"]["refs"] == []
        assert trimmed["environment"]["items"] == []
        assert "metadata" not in trimmed
        assert trimmed["environment"]["offline_ready"] is False
        assert report["refs_dropped"] == 1
        assert report["metadata_dropped"] is True
        assert validate_bundle(trimmed) == []

    def test_trim_可保留(self):
        bundle = {"secrets": {"refs": [{"source": "env", "name": "K", "env_var": "X"}]},
                  "metadata": {"a": 1}}
        kept, report = trim_script.trim_bundle(
            bundle, keep_secrets=True, keep_metadata=True)
        assert kept["secrets"]["refs"] == bundle["secrets"]["refs"]
        assert kept["metadata"] == {"a": 1}
        assert report["refs_dropped"] == 0
        # 不改传入对象
        assert bundle["secrets"]["refs"][0]["env_var"] == "X"



# ═══════════════════════════════════════════════════════════════
#  A5/A6（2026-12-03）：真·断网可装 —— 包内自带安装脚本/锁定清单/包清单 + 自检
# ═══════════════════════════════════════════════════════════════
#
# 【为什么加这两组】此前离线包只有 bundle.json + wheelhouse，目标机要手敲
# pip 命令（Windows 还没有进程替换），也没人能回答"这个包在这台机器上缺什么"。
# A5 钉住"包里必须有可执行安装物 + 锁定清单 + 目标描述"；A6 钉住自检的四类判据
# （清单缺失 / 校验和不符 / 缺件 / 目标不匹配），且必须**逐条给名字**。

def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class TestA5OfflineInstallable:
    def _build(self, tmp_path, declared=("numpy",), wheel_names=("numpy",), extra_args=()):
        env = _env([{"name": n, "specifier": ""} for n in declared],
                   {n: "1.0.0" for n in declared})
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(bundle_to_json(_bundle(tmp_path, env)), encoding="utf-8")
        dest = tmp_path / "out_pack"
        wh = dest / "wheelhouse"
        wh.mkdir(parents=True, exist_ok=True)
        for name in wheel_names:
            (wh / (name + "-1.0.0-py3-none-any.whl")).write_bytes(b"dummy-wheel")
        packs = tmp_path / "packs"
        proc = subprocess.run(
            [sys.executable, str(_REPO_ROOT / "scripts" / "build_offline_pack.py"),
             "--bundle", str(bundle_path), "--dest", str(dest), "--skip-download",
             "--pack-dir", str(packs), *extra_args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=300)
        return proc, dest, packs

    def test_包内自带锁定清单安装脚本与包清单(self, tmp_path):
        proc, dest, packs = self._build(tmp_path)
        assert proc.returncode == 0, proc.stderr[-1500:]
        # ① 锁定清单：按 wheelhouse 实际版本锁死
        assert "numpy==1.0.0" in (dest / "requirements.lock").read_text(encoding="utf-8")
        # ② 安装脚本：只走 --no-index（严格不出网），且不含任何密钥值
        ps1 = (dest / "install_offline.ps1").read_text(encoding="utf-8")
        sh = (dest / "install_offline.sh").read_text(encoding="utf-8")
        # 【2026-12-04 真机】Windows PowerShell 5.1 按 ANSI 读无 BOM 的 UTF-8 脚本 ⇒ 中文把引号/大括号
        # 解析错位，一条命令安装 ParserError。ps1 必须带 BOM；.sh 绝不能带（会破坏 shebang）。
        assert (dest / "install_offline.ps1").read_bytes().startswith(b"\xef\xbb\xbf"), "ps1 必须 UTF-8 BOM"
        assert not (dest / "install_offline.sh").read_bytes().startswith(b"\xef\xbb\xbf"), "sh 不能带 BOM"
        for text in (ps1, sh):
            assert "--no-index" in text and "wheelhouse" in text
            assert "API_KEY" not in text and "SECRET" not in text
        # ③ 包清单：格式版本 + 目标 + 校验和 + 覆盖度 + 自证
        man = json.loads((dest / "pack_manifest.json").read_text(encoding="utf-8"))
        assert man["format"] == 1
        assert man["target"]["python"] and man["target"]["platform"]
        assert man["coverage"]["missing"] == [] and man["coverage"]["partial"] is False
        assert man["checksums"]["bundle.json"] == _sha(dest / "bundle.json")
        assert man["checksums"]["requirements.lock"] == _sha(dest / "requirements.lock")
        assert man["verify"]["status"] in ("ok", "failed", "skipped")
        # ④ tar 里同样齐全（交付的是 tar，不是目录）
        import tarfile
        with tarfile.open(str(packs / "sa-offline.tar.gz"), "r:gz") as tar:
            names = set(tar.getnames())
        for suffix in ("install_offline.ps1", "install_offline.sh",
                       "pack_manifest.json", "requirements.lock", "bundle.json"):
            assert any(n.endswith(suffix) for n in names), suffix

    def test_只打部分依赖时如实标_partial(self, tmp_path):
        proc, dest, _packs = self._build(tmp_path, declared=("numpy", "packaging"),
                                         wheel_names=("numpy",))
        assert proc.returncode == 0, proc.stderr[-1500:]
        man = json.loads((dest / "pack_manifest.json").read_text(encoding="utf-8"))
        assert man["coverage"]["partial"] is True
        assert man["coverage"]["missing"] == ["packaging"]
        assert man["coverage"]["covered"] == 1

    def test_跨平台目标写进清单且自证记_skipped(self, tmp_path):
        proc, dest, _packs = self._build(
            tmp_path, extra_args=("--target-platform", "manylinux2014_x86_64",
                                  "--python-version", "3.12"))
        assert proc.returncode == 0, proc.stderr[-1500:]
        man = json.loads((dest / "pack_manifest.json").read_text(encoding="utf-8"))
        assert man["target"]["platform"] == "manylinux2014_x86_64"
        assert man["verify"]["status"] == "skipped"
        assert "本机" in man["verify"]["detail"]

    def test_跨目标下载传平台参数且禁止_sdist(self):
        mod = _load_script("build_offline_pack.py")
        captured = {}

        class _P:
            returncode = 0
            stdout = ""
            stderr = ""

        def runner(argv, **kw):
            captured["argv"] = list(argv)
            return _P()

        out = mod._download(["numpy==1.0.0"], "wh", allow_sdist=False,
                            target={"platform": "manylinux2014_x86_64",
                                    "python": "3.12", "implementation": "cp",
                                    "abi": "cp312"}, runner=runner)
        assert out["returncode"] == 0
        argv = captured["argv"]
        assert "--only-binary" in argv and ":all:" in argv
        assert "--platform" in argv and "manylinux2014_x86_64" in argv
        assert "--python-version" in argv and "3.12" in argv
        # 跨目标 + 允许 sdist ⇒ 直接拒绝（rc=2），不静默退回源码构建
        bad = mod._download(["numpy"], "wh", allow_sdist=True,
                            target={"platform": "win_amd64"}, runner=runner)
        assert bad["returncode"] == 2


class TestA6VerifyPack:
    def _pack(self, tmp_path, *, declared=("numpy",), wheels=("numpy",), python="3.12"):
        from agent.subagent import offline_pack as op

        root = tmp_path / "pack"
        wh = root / "wheelhouse"
        wh.mkdir(parents=True)
        files = []
        for name in wheels:
            fname = name + "-1.0.0-py3-none-any.whl"
            (wh / fname).write_bytes(b"wheel-bytes")
            files.append({"name": fname, "bytes": 11, "sha256": _sha(wh / fname),
                          "distribution": name})
        (wh / "wheelhouse_manifest.json").write_text(
            json.dumps({"files": files}), encoding="utf-8")
        (root / "bundle.json").write_text(
            json.dumps({"environment": {"items": [{"name": d} for d in declared]}}),
            encoding="utf-8")
        (root / "requirements.lock").write_text("numpy==1.0.0" + "\n", encoding="utf-8")
        man = {"format": op.PACK_FORMAT, "version": "1", "name": "sa-offline",
               "built_at": "2026-12-03T00:00:00+08:00",
               "target": {"python": python, "platform": "win_amd64", "abi": "cp312"},
               "checksums": {"bundle.json": _sha(root / "bundle.json"),
                             "requirements.lock": _sha(root / "requirements.lock")},
               "verify": {"status": "ok"}}
        (root / "pack_manifest.json").write_text(json.dumps(man), encoding="utf-8")
        return root

    def test_完整包自检通过(self, tmp_path):
        from agent.subagent import offline_pack as op

        result = op.verify_pack_dir(self._pack(tmp_path))
        assert result["ok"] is True
        assert result["missing"] == [] and result["corrupt"] == []
        assert result["wheels"] == 1
        assert result["name"] == "sa-offline"

    def test_缺件逐条给名字(self, tmp_path):
        from agent.subagent import offline_pack as op

        result = op.verify_pack_dir(self._pack(tmp_path, declared=("numpy", "packaging")))
        assert result["ok"] is True            # 包本身可用（诚实边界：覆盖度不足）
        assert result["missing"] == ["packaging"]
        assert any("packaging" in w for w in result["warnings"])

    def test_wheel_被篡改报损坏(self, tmp_path):
        from agent.subagent import offline_pack as op

        root = self._pack(tmp_path)
        (root / "wheelhouse" / "numpy-1.0.0-py3-none-any.whl").write_bytes(b"tampered")
        result = op.verify_pack_dir(root)
        assert result["ok"] is False
        assert result["code"] == "E_PACK_INTEGRITY"
        assert result["corrupt"]

    def test_没有包清单的旧包如实说(self, tmp_path):
        from agent.subagent import offline_pack as op

        root = self._pack(tmp_path)
        (root / "pack_manifest.json").unlink()
        result = op.verify_pack_dir(root)
        assert result["ok"] is False
        assert result["code"] == "E_PACK_MANIFEST_MISSING"

    def test_目标版本不匹配_strict_才失败(self, tmp_path):
        from agent.subagent import offline_pack as op

        root = self._pack(tmp_path, python="3.9")
        assert op.verify_pack_dir(root)["target_match"] is False
        assert op.verify_pack_dir(root)["ok"] is True
        strict = op.verify_pack_dir(root, strict_target=True)
        assert strict["ok"] is False
        assert strict["code"] == "E_PACK_TARGET_MISMATCH"

    def test_归档拒绝路径穿越(self, tmp_path):
        import tarfile

        from agent.subagent import offline_pack as op

        bad = tmp_path / "evil.tar.gz"
        payload = tmp_path / "evil.txt"
        payload.write_text("x", encoding="utf-8")
        with tarfile.open(bad, "w:gz") as tar:
            tar.add(payload, arcname="../evil.txt")
        result = op.verify_pack_archive(bad)
        assert result["ok"] is False
        assert result["code"] == "E_PACK_BAD_ARCHIVE"


class TestA7EmbeddedRuntime:
    """2026-12-03：随包带 CPython 运行时（目标机零预装）—— 用假 zip/假 pip wheel，不联网"""

    def _fake_zip(self, tmp_path):
        import zipfile

        path = tmp_path / "runtime.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("python.exe", b"MZ-fake")
            zf.writestr("python312._pth", "python312.zip" + "\n" + "." + "\n#import site" + "\n")
        return path

    def _fake_pip(self, tmp_path):
        import zipfile

        path = tmp_path / "pip-24.0-py3-none-any.whl"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("pip/__init__.py", "__version__ = '24.0'" + "\n")
        return path

    def _build(self, tmp_path, extra_args=()):
        env = _env([{"name": "numpy", "specifier": ""}], {"numpy": "1.0.0"})
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(bundle_to_json(_bundle(tmp_path, env)), encoding="utf-8")
        dest = tmp_path / "out_pack"
        wh = dest / "wheelhouse"
        wh.mkdir(parents=True, exist_ok=True)
        (wh / "numpy-1.0.0-py3-none-any.whl").write_bytes(b"dummy-wheel")
        # 【编码必须钉死】子进程的中文输出按 UTF-8 写、父进程若按本地码页（cp936）解码会
        #   UnicodeDecodeError，读者线程崩掉 ⇒ proc.stderr 直接变 None（2026-12-03 实测）。
        proc = subprocess.run(
            [sys.executable, str(_REPO_ROOT / "scripts" / "build_offline_pack.py"),
             "--bundle", str(bundle_path), "--dest", str(dest), "--skip-download",
             *extra_args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=300)
        return proc, dest

    def test_带运行时_改pth装pip且安装脚本用它(self, tmp_path):
        from agent.subagent import offline_pack as op

        # 显式指定 Windows 目标：这个特性只对 Windows 生效，用例不能依赖"宿主恰好是 Windows"
        proc, dest = self._build(tmp_path, extra_args=(
            "--target-platform", "win_amd64", "--bundle-python",
            "--python-runtime-zip", str(self._fake_zip(tmp_path)),
            "--pip-wheel", str(self._fake_pip(tmp_path))))
        assert proc.returncode == 0, proc.stderr[-1500:]
        py_dir = dest / "runtime" / "python"
        assert (py_dir / "python.exe").is_file()
        pth = list(py_dir.glob("*._pth"))[0].read_text(encoding="utf-8")
        assert "import site" in pth                      # 打开 site（否则装好的依赖 import 不到）
        assert "lib\\site-packages" in pth.lower()      # 把 site-packages 放进 sys.path
        assert (py_dir / "Lib" / "site-packages" / "pip" / "__init__.py").is_file()
        man = json.loads((dest / "pack_manifest.json").read_text(encoding="utf-8"))
        assert man["runtime"]["embedded"] is True
        assert man["runtime"]["python"]
        ps1 = (dest / "install_offline.ps1").read_text(encoding="utf-8")
        assert "runtime" in ps1 and "python.exe" in ps1   # 安装脚本优先用包内解释器
        result = op.verify_pack_dir(str(dest))
        assert result["ok"] is True
        assert result["runtime"]["embedded"] is True

    def test_运行时被删_自检报损坏(self, tmp_path):
        from agent.subagent import offline_pack as op

        proc, dest = self._build(tmp_path, extra_args=(
            "--target-platform", "win_amd64", "--bundle-python",
            "--python-runtime-zip", str(self._fake_zip(tmp_path)),
            "--pip-wheel", str(self._fake_pip(tmp_path))))
        assert proc.returncode == 0, proc.stderr[-1500:]
        (dest / "runtime" / "python" / "python.exe").unlink()
        result = op.verify_pack_dir(str(dest))
        assert result["ok"] is False
        assert result["code"] == "E_PACK_INTEGRITY"
        assert any("runtime" in item for item in result["corrupt"])

    def test_非_windows_目标拒绝带运行时(self, tmp_path):
        proc, _dest = self._build(tmp_path, extra_args=(
            "--target-platform", "manylinux2014_x86_64", "--bundle-python",
            "--python-runtime-zip", str(self._fake_zip(tmp_path)),
            "--pip-wheel", str(self._fake_pip(tmp_path))))
        assert proc.returncode == 2
        assert "只支持 Windows" in proc.stderr

    def test_离线且不给_zip时如实拒绝(self, tmp_path):
        proc, _dest = self._build(tmp_path, extra_args=(
            "--target-platform", "win_amd64", "--bundle-python"))
        assert proc.returncode == 2
        assert "--python-runtime-zip" in proc.stderr


def test_allow_sdist_改为在构建机构建_wheel():
    """2026-12-03：--allow-sdist 不再是"把 sdist 塞进包"（目标机还得编译），而是 pip wheel 现场构建。
    判据：argv 走 pip wheel + --wheel-dir，且不再带 --only-binary。"""
    mod = _load_script("build_offline_pack.py")
    captured = {}

    class _P:
        returncode = 0
        stdout = ""
        stderr = ""

    def runner(argv, **kw):
        captured["argv"] = list(argv)
        return _P()

    out = mod._download(["pyautogui>=0.9.53"], "wh", allow_sdist=True, runner=runner)
    assert out["returncode"] == 0
    argv = captured["argv"]
    assert argv[1:3] == ["-m", "pip"] and "wheel" in argv[:5]
    assert "--wheel-dir" in argv
    assert "--only-binary" not in argv
    # 默认（不 allow-sdist）仍是 download + only-binary
    captured.clear()
    mod._download(["numpy"], "wh", allow_sdist=False, runner=runner)
    argv2 = captured["argv"]
    assert "download" in argv2[:5] and "--only-binary" in argv2
