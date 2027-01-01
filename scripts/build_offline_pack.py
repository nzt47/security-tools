#!/usr/bin/env python3
"""离线包构建入口 —— 把导出 bundle + wheelhouse 打成一个「真·断网可装」的包（S5 / portability）

【它解决什么（不这样会怎样）】
    裸 JSON 导出只声明依赖清单（environment.items），换机断网时**装不上**：
    offline_ready 只能恒 false。本脚本在**联网机**上把声明依赖的 wheel 下到
    wheelhouse，把 artifacts 段写回 bundle 并重算 offline_ready，再补三样
    「装得起来」必需、以前却没有的东西：

      ① requirements.lock        —— 按 wheelhouse **实际内容**锁定的 name==version 清单；
      ② install_offline.ps1/.sh  —— 目标机一条命令装（--no-index --find-links，严格不出网）；
      ③ pack_manifest.json       —— 包格式版本 + 目标解释器/平台 + 逐文件校验和 + 自证结果。

    最后打成 <dest>.tar.gz（内含以上全部）；--pack-dir 交付到下载目录供
    GET /api/subagent/<name>/offline_pack 取。目标机用 scripts/verify_offline_pack.py
    先自检（缺件清单 / 校验和 / 目标匹配），再跑安装脚本。

【诚实边界】
    · 只有 operator 显式运行本脚本才会联网（pip download）；模块导入期零网络。
    · --only-binary=:all: 是默认：拿不到 wheel 的依赖让 pip 失败并**如实报错**，
      不静默退回 sdist 源码构建（那与「离线可装」不是一回事）。
    · 跨平台/跨解释器（--target-platform / --python-version / --abi / --implementation）
      时**强制** --only-binary（sdist 无法为别的平台构建）；且本机 pip 不能替目标机做
      解析自证 ⇒ 自证记 skipped 并写明原因，不假装验证过。
    · --verify 默认开：本机跑 pip install --dry-run --no-index --find-links 证明
      「不出网也能解析齐」；失败只**如实记录**（verify.status=failed）并继续，
      要让构建直接失败用 --strict-verify。
    · offline_ready 仍要求覆盖全部声明依赖且 python 版本匹配（见
      dependencies.offline_ready）：只带几个 wheel 的包会如实保持 false，覆盖度写在
      pack_manifest.coverage。导出机本机缺包（missing）不再是闸门 —— 目标机离线安装
      看的是 wheelhouse 是否带齐（与 satisfied_locally 是两回事）。

用法：
    python scripts/build_offline_pack.py --bundle bundle.json --dest out/pack
    python scripts/build_offline_pack.py --bundle bundle.json --dest out/pack --only numpy,packaging
    python scripts/build_offline_pack.py --bundle b.json --dest out/pack --target-platform win_amd64 --python-version 3.12
    python scripts/build_offline_pack.py --bundle bundle.json --dest out/pack --skip-download --strict-verify

退出码：0 成功；2 参数/读入错误；3 pip 下载失败；4 生成的包不合法；
        5 按名交付失败；6 严格自证未通过。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tarfile
from datetime import datetime
from typing import Any, Dict, List, Mapping, Sequence


if os.path.dirname(os.path.dirname(os.path.abspath(__file__))) not in sys.path:  # pragma: no cover
    # 直接 `python scripts/xxx.py` 跑时 sys.path[0] 是 scripts/，仓库根不在路径上 ⇒ 补上
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


#: 包清单格式版本（与 agent/subagent/offline_pack.py 的 PACK_FORMAT 一致）
PACK_FORMAT = 1
#: 生成进包里的安装脚本（两个平台各一份；内容只有命令，无任何密钥）
INSTALLERS = ("install_offline.ps1", "install_offline.sh")
#: 生成进包里的说明文件名
README_NAME = "README_离线安装.md"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="构建可带走离线包（bundle + wheelhouse + 安装脚本 + 包清单）")
    parser.add_argument("--bundle", required=True, help="导出的 bundle.json 路径")
    parser.add_argument("--dest", required=True, help="输出目录（会创建）")
    parser.add_argument("--only", default="", help="只给这些分发名打包（逗号分隔）")
    parser.add_argument("--allow-sdist", action="store_true",
                        help="对只有 sdist 的依赖在构建机构建成 wheel（pip wheel；产物仍是 wheelhouse）")
    parser.add_argument("--skip-download", action="store_true",
                        help="跳过 pip download，只扫描已有 wheelhouse")
    parser.add_argument("--no-tar", action="store_true", help="不生成 tar.gz")
    parser.add_argument("--pack-dir", default="",
                        help="把成品复制到该目录的 <分身名>.tar.gz（供 API 下载；"
                             "对应 CP_SUBAGENT_OFFLINE_PACK_DIR）")
    parser.add_argument("--target-platform", default="",
                        help="目标平台标签（如 win_amd64 / manylinux2014_x86_64；默认本机）")
    parser.add_argument("--python-version", default="",
                        help="目标 Python 版本（如 3.12；默认本机）")
    parser.add_argument("--implementation", default="",
                        help="目标解释器实现（默认 cp）")
    parser.add_argument("--abi", default="",
                        help="目标 ABI 标签（如 cp312；默认按目标 Python 推断）")
    parser.add_argument("--no-verify", action="store_true",
                        help="跳过离线可装自证（pip --no-index --dry-run）")
    parser.add_argument("--strict-verify", action="store_true",
                        help="自证未通过即失败（默认只记录，不挡出货）")
    # ── 随包带运行时（2026-12-03：回答「目标机还要不要装 Python」） ──
    parser.add_argument("--reuse-runtime", action="store_true",
                        help="复用 dest/runtime 里已解压的 CPython（配合 --skip-download 组包；不重新下载）")
    parser.add_argument("--bundle-python", action="store_true",
                        help="把 CPython embeddable 运行时打进包（仅 Windows 目标）：目标机无需预装 Python")
    parser.add_argument("--python-runtime-version", default="3.12.10",
                        help="内嵌运行时版本（默认 3.12.10，须与 --python-version 同主次）")
    parser.add_argument("--python-runtime-zip", default="",
                        help="本地 CPython embeddable zip（给了就不联网下载）")
    parser.add_argument("--python-runtime-url", default="",
                        help="自取运行时 zip 的 URL（逗号分隔可给多个，按序尝试；默认官方 + 两个镜像）")
    parser.add_argument("--pip-wheel", default="",
                        help="本地 pip wheel（给了就不联网下载；内嵌运行时需要 pip 才能装依赖）")
    parser.add_argument("--pip-timeout", type=int, default=60,
                        help="pip 单次网络读超时秒数（默认 60；出口不稳时调大）")
    parser.add_argument("--pip-retries", type=int, default=5,
                        help="pip 失败重试次数（默认 5；出口不稳时调大）")
    return parser


# ════════════════════════════════════════════════════════════
#  目标描述 / pip 下载
# ════════════════════════════════════════════════════════════


def _target_python(python_version: str) -> str:
    """--python-version 归一成「主.次」（接受 3.12 / 3.12.0）"""
    raw = str(python_version or "").strip()
    if not raw:
        return "%d.%d" % sys.version_info[:2]
    parts = raw.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else raw


def _current_platform_tag() -> str:
    """本机 pip 平台标签（win_amd64 / manylinux… / macosx…）"""
    import sysconfig

    try:
        return str(sysconfig.get_platform()).replace("-", "_").replace(".", "_")
    except Exception:  # noqa: BLE001 取不到就留空（如实：不知道目标平台）
        return ""


def _target_record(args: argparse.Namespace) -> Dict[str, str]:
    """写进 pack_manifest 的目标描述（始终填满，便于目标机比对）"""
    py = _target_python(args.python_version)
    abi = str(args.abi or "").strip() or ("cp" + py.replace(".", ""))
    return {
        "python": py,
        "platform": (str(args.target_platform or "").strip() or _current_platform_tag()),
        "implementation": (str(args.implementation or "").strip() or "cp"),
        "abi": abi,
        "running": "%d.%d.%d" % sys.version_info[:3],
    }


def _cross_target(args: argparse.Namespace) -> bool:
    """用户是否显式指定了「非本机」目标（四项任一）"""
    return bool(str(args.target_platform or "").strip()
                or str(args.python_version or "").strip()
                or str(args.abi or "").strip()
                or str(args.implementation or "").strip())


def _download(specs: Sequence[str], wheelhouse: str, *, allow_sdist: bool,
              target: Mapping[str, str] | None = None,
              pip_args: Sequence[str] = (), runner=None) -> Dict[str, Any]:
    """取依赖（唯一联网点；runner 可注入便于测试）

    · 默认：pip download --only-binary=:all: —— 只接受现成 wheel，拿不到就失败并如实报错
      （不静默退回 sdist：sdist 到目标机还得再构建，那不是离线可装）。
    · --allow-sdist：改用 pip wheel —— **sdist 在构建机就构建成 wheel**，产物仍是 wheelhouse，
      目标机依然只装 wheel、不需要编译器与网络。只有 sdist 的纯 Python 包（如 pyautogui）
      因此也能进包；需要 C 编译器的 sdist 仍会失败（如实报错，不假装成功）。
    · 跨平台/跨解释器只能取现成 wheel（本机无法为别的平台构建）⇒ 与 --allow-sdist 冲突即拒。
    """
    cross = bool(target)
    if cross and allow_sdist:
        return {"returncode": 2, "stdout": "", "argv": [],
                "stderr": "跨平台/跨解释器打包不能允许 sdist：本机无法为别的平台构建 wheel（去掉 --allow-sdist）"}
    # 【2027-01-02】每次真下载都从**空 wheelhouse** 开始：旧 wheel/旧清单残留会让
    # artifacts 与目录不一致（offline_ready 误判），多版本同名包还会让 lock 取错版本。
    import shutil

    if os.path.isdir(wheelhouse):
        shutil.rmtree(wheelhouse, ignore_errors=True)
    os.makedirs(wheelhouse, exist_ok=True)
    if allow_sdist:
        argv = [sys.executable, "-m", "pip", "wheel", "--wheel-dir", wheelhouse]
    else:
        argv = [sys.executable, "-m", "pip", "download", "--dest", wheelhouse,
                "--only-binary", ":all:"]
    argv += list(pip_args)
    if cross:
        for flag, key in (("--platform", "platform"), ("--python-version", "python"),
                          ("--implementation", "implementation"), ("--abi", "abi")):
            value = str((target or {}).get(key) or "").strip()
            if value:
                argv += [flag, value]
    argv += list(specs)
    run = runner or subprocess.run
    try:
        proc = run(argv, capture_output=True, text=True,
                   encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"returncode": -1, "stdout": "", "stderr": str(exc), "argv": argv}
    return {"returncode": int(getattr(proc, "returncode", 1) or 0),
            "stdout": getattr(proc, "stdout", "") or "",
            "stderr": getattr(proc, "stderr", "") or "", "argv": argv}


# ════════════════════════════════════════════════════════════
#  包内附属物：锁定清单 / 安装脚本 / 说明 / 包清单
# ════════════════════════════════════════════════════════════


def _sha256(path: str) -> str:
    from agent.subagent.offline_pack import sha256_file

    return sha256_file(path)


def _write_lock(wheelhouse: str, path: str) -> List[str]:
    """按 wheelhouse 实际内容写 name==version（去重、排序；供 pip -r 使用）"""
    from agent.subagent.offline_pack import wheel_dist_version

    pinned: Dict[str, str] = {}
    entries = sorted(os.listdir(wheelhouse)) if os.path.isdir(wheelhouse) else []
    for entry in entries:
        if not entry.lower().endswith(".whl"):
            continue
        dist, ver = wheel_dist_version(entry)
        if dist and ver:
            pinned.setdefault(dist, ver)
    lines = ["%s==%s" % (dist, pinned[dist]) for dist in sorted(pinned)]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# 由 scripts/build_offline_pack.py 生成：wheelhouse 内实际版本，勿手改\n")
        for line in lines:
            fh.write(line + "\n")
    return lines


def _installer_ps1(target: Mapping[str, str], *, embedded: bool = False) -> str:
    """Windows 安装脚本（只有 pip 命令，无密钥、无网络）

    embedded=True ⇒ 优先用包内的 runtime/python/python.exe（目标机不需要预装 Python），
    退路才是 PATH 里的 python —— 两头都找不到时不静默，直接报清楚。
    """
    lines = [
        "# 云枢分身离线安装（由 scripts/build_offline_pack.py 生成，勿手改）",
        "# 目标：Python {0} / {1}".format(target.get("python") or "", target.get("platform") or "any"),
        "$ErrorActionPreference = 'Stop'",
        "$here = Split-Path -Parent $MyInvocation.MyCommand.Path",
        "Set-Location $here",
    ]
    if embedded:
        lines += [
            "# 包内自带 CPython 运行时（embeddable）：目标机不需要预装 Python",
            "$py = Join-Path $here 'runtime\\python\\python.exe'",
            "if (-not (Test-Path $py)) { $py = 'python' }",
        ]
    else:
        lines += ["$py = 'python'"]
    lines += [
        "Write-Host '离线安装：pip --no-index --find-links wheelhouse（全程不出网）'",
        r'& $py -m pip install --no-index --find-links "$here\wheelhouse" -r "$here\requirements.lock"',
        "if ($LASTEXITCODE -ne 0) {",
        "  Write-Error '离线安装失败：见上方 pip 输出。wheel 可能不适用于本机平台/版本；先跑 python scripts/verify_offline_pack.py --pack . 看缺件清单'",
        "  exit 1",
        "}",
        "Write-Host '依赖安装完成。下一步：① 在 .env 配好 bundle.secrets.refs 的密钥引用；② 起服务后 POST /api/subagent/import 导入 bundle.json'",
        "",
    ]
    return "\n".join(lines)


def _installer_sh(target: Mapping[str, str]) -> str:
    """POSIX 安装脚本（同上：只有 pip 命令）"""
    return "\n".join([
        "#!/bin/sh",
        "# 云枢分身离线安装（由 scripts/build_offline_pack.py 生成，勿手改）",
        "# 目标：Python {0} / {1}".format(target.get("python") or "", target.get("platform") or "any"),
        "set -eu",
        'here=$(cd "$(dirname "$0")" && pwd)',
        "echo '离线安装：pip --no-index --find-links wheelhouse（全程不出网）'",
        'python3 -m pip install --no-index --find-links "$here/wheelhouse" -r "$here/requirements.lock"',
        "echo '依赖安装完成。下一步：① 在 .env 配好 bundle.secrets.refs 的密钥引用；② 起服务后 POST /api/subagent/import 导入 bundle.json'",
        "",
    ])


def _write_installers(dest: str, target: Mapping[str, str], *,
                      embedded: bool = False) -> List[str]:
    ps1 = os.path.join(dest, "install_offline.ps1")
    sh = os.path.join(dest, "install_offline.sh")
    # 【必须 utf-8-sig（带 BOM）】Windows PowerShell 5.1（新机默认）按 ANSI 读无 BOM 的 UTF-8 脚本，
    # 脚本里的中文会把引号/大括号解析错位 ⇒ 一条命令安装当场 ParserError（2026-12-04 真机实测：
    # pwsh 7 正常、powershell 5.1 报 "Unexpected token '}'"）。BOM 是 5.1 识别 UTF-8 的唯一可靠标记。
    # .sh 不能带 BOM（会破坏 shebang），保持 utf-8。
    with open(ps1, "w", encoding="utf-8-sig", newline="\n") as fh:
        fh.write(_installer_ps1(target, embedded=embedded))
    with open(sh, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_installer_sh(target))
    return list(INSTALLERS)


def _readme(name: str, target: Mapping[str, str], declared: Sequence[str],
            missing: Sequence[str], verify: Mapping[str, Any]) -> str:
    """包内说明（如实写覆盖度与自证状态；不含任何密钥）"""
    covered = len([d for d in declared if d not in missing])
    lines = [
        "# 离线安装包：{0}".format(name or "(未命名分身)"),
        "",
        "> 由 scripts/build_offline_pack.py 生成。包内**不含**云枢代码本体、密钥值、记忆正文；",
        "> bundle.json 里的 secrets 只有环境变量**引用名**。",
        "",
        "## 包里有什么",
        "",
        "| 文件 | 用途 |",
        "|---|---|",
        "| bundle.json | 分身装配/身份/启动协议（POST /api/subagent/import 的入参） |",
        "| wheelhouse/ | 目标平台的全部依赖 wheel（离线安装的唯一来源） |",
        "| wheelhouse_manifest.json | wheel 逐文件 sha256（自检用） |",
        "| requirements.lock | 锁定版本清单（pip install -r 的入参） |",
        "| install_offline.ps1 / .sh | 目标机一条命令安装（--no-index，不出网） |",
        "| pack_manifest.json | 包格式版本 + 目标解释器/平台 + 校验和 + 自证结果 |",
        "| runtime/python/ | **可选**：内嵌 CPython 运行时 + pip（有它就不用目标机预装 Python） |",
        "",
        "## 目标",
        "",
        "- Python {0} / {1} / ABI {2}".format(target.get("python") or "?", target.get("platform") or "?",
                                             target.get("abi") or "?"),
        "- 覆盖度：声明 {0} 条 / 已覆盖 {1} 条 / 缺 {2} 条{3}".format(
            len(declared), covered, len(missing),
            ("（" + ", ".join(list(missing)[:8]) + "）") if missing else ""),
        "- 离线可装自证：{0}{1}".format(
            verify.get("status") or "unknown",
            ("（" + str(verify.get("detail") or "") + "）") if verify.get("detail") else ""),
        "",
        "## 怎么装（断网机器）",
        "",
        "1. 先把包解压到任意目录；",
        "2. 自检（不需要网络）：python scripts/verify_offline_pack.py --pack .",
        "3. Windows：powershell -ExecutionPolicy Bypass -File .\\install_offline.ps1",
        "   Linux/macOS：sh ./install_offline.sh",
        "   等价命令：python -m pip install --no-index --find-links wheelhouse -r requirements.lock",
        "4. 在 .env 配好 bundle.secrets.refs 列出的密钥（值不随包走），起服务后导入 bundle.json。",
        "",
        "## 装不上时怎么判",
        "",
        "- 缺件清单看自检输出的 missing；",
        "- 平台/版本不匹配会直接说「包面向 X，本机 Y」；",
        "- 包内文件损坏会列 corrupt 文件名（sha256 与清单不符）。",
        "",
    ]
    return "\n".join(lines)


def _write_readme(dest: str, name: str, target: Mapping[str, str],
                  declared: Sequence[str], missing: Sequence[str],
                  verify: Mapping[str, Any]) -> str:
    path = os.path.join(dest, README_NAME)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_readme(name, target, declared, missing, verify))
    return path


def _verify_offline(wheelhouse: str, lock_path: str, *, runner=None,
                    timeout: int = 900) -> Dict[str, Any]:
    """离线可装自证：pip install --dry-run --no-index（不安装任何东西、不出网）"""
    argv = [sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed",
            "--no-index", "--find-links", wheelhouse, "--no-input", "-r", lock_path]
    run = runner or subprocess.run
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        proc = run(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "skipped", "detail": "自证超时（%ds）" % timeout,
                "checked_at": stamp, "argv": argv}
    except OSError as exc:  # noqa: BLE001 跑不起来就不是"验证过"
        return {"status": "skipped", "detail": "自证跑不起来（%s）" % type(exc).__name__,
                "checked_at": stamp, "argv": argv}
    code = int(getattr(proc, "returncode", 1) or 0)
    err = str(getattr(proc, "stderr", "") or "")
    if code == 0:
        return {"status": "ok", "detail": "pip --no-index --dry-run 解析通过（未安装、未联网）",
                "checked_at": stamp, "argv": argv}
    if "no such option" in err.lower():
        return {"status": "skipped", "detail": "本机 pip 太旧，没有 --dry-run",
                "checked_at": stamp, "argv": argv}
    tail = (err.strip().splitlines() or ["pip 解析失败"])[-1]
    return {"status": "failed", "detail": tail[:300], "checked_at": stamp, "argv": argv}


#: CPython embeddable 发行包（Windows，免安装运行时）：官方 + 两个国内镜像，按序尝试。
#   【为什么要多个】2026-12-03 实测：某些网络下 python.org 的**正文**传输会被挂住
#   （HEAD 200、GET 卡死），换镜像即可；也可用 --python-runtime-url / --python-runtime-zip 指定。
#: 【2027-01-02 实测】本机 python.org 正文传输只有 ~1MB/min（11MB 跑了 14 分钟），
#: npmmirror 快两个数量级 ⇒ 镜像放前面，python.org 留作最后兜底（仍可用 --python-runtime-url 覆盖）。
DEFAULT_RUNTIME_URLS = (
    "https://registry.npmmirror.com/-/binary/python/{version}/python-{version}-embed-amd64.zip",
    "https://mirrors.huaweicloud.com/python/{version}/python-{version}-embed-amd64.zip",
    "https://www.python.org/ftp/python/{version}/python-{version}-embed-amd64.zip",
)


def _download_file(url: str, path: str, *, timeout: int = 300) -> Dict[str, Any]:
    """下载一个文件（唯一联网点之二；失败如实返回，不抛）"""
    import shutil
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp, open(path, "wb") as fh:
            shutil.copyfileobj(resp, fh)
    except Exception as exc:  # noqa: BLE001 网络异常一律如实返回
        return {"ok": False, "detail": "%s: %s" % (type(exc).__name__, exc)}
    return {"ok": True, "detail": "", "bytes": int(os.path.getsize(path))}


def _patch_pth(python_dir: str) -> Dict[str, Any]:
    """embeddable 的 pythonXY._pth：补 Lib\\site-packages、打开 import site

    官方 embeddable 默认**不**把 Lib/site-packages 放进 sys.path，也不执行 site
    （注释掉的 import site）；不补这两行，装好的依赖 import 不到。
    """
    entries = [e for e in os.listdir(python_dir) if e.endswith("._pth")]
    if not entries:
        return {"ok": False, "detail": "运行时目录里没有 ._pth（不是官方 embeddable 包？）"}
    path = os.path.join(python_dir, entries[0])
    with open(path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    out: List[str] = []
    has_site = False
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.lower() in ("#import site", "import site"):
            has_site = True
            out.append("import site")
        else:
            out.append(line.rstrip())
    if not has_site:
        out.append("import site")
    if not any(ln.strip().lower().replace("/", "\\") == "lib\\site-packages" for ln in out):
        out.append("Lib\\site-packages")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out) + "\n")
    return {"ok": True, "detail": path, "entries": out}


def _extract_pip(pip_wheel: str, site_packages: str) -> Dict[str, Any]:
    """把 pip wheel 解到 site-packages（embeddable 没有 ensurepip，只能这么装 pip）"""
    import zipfile

    try:
        os.makedirs(site_packages, exist_ok=True)
        with zipfile.ZipFile(pip_wheel) as zf:
            zf.extractall(site_packages)
    except (OSError, zipfile.BadZipFile) as exc:
        return {"ok": False, "detail": "解压 pip wheel 失败（%s）" % type(exc).__name__}
    return {"ok": True, "detail": site_packages}


def _bundle_runtime(dest: str, *, version: str, local_zip: str, pip_wheel: str,
                    allow_network: bool,
                    urls: Sequence[str] | None = None) -> Dict[str, Any]:
    """把 CPython embeddable + pip 打进 runtime/python（目标机零预装 Python）"""
    import zipfile

    runtime_dir = os.path.join(dest, "runtime")
    py_dir = os.path.join(runtime_dir, "python")
    os.makedirs(runtime_dir, exist_ok=True)
    zip_path = str(local_zip or "").strip()
    if not zip_path:
        if not allow_network:
            return {"ok": False,
                    "detail": "--skip-download 下要么给 --python-runtime-zip，要么允许联网下载"}
        zip_path = os.path.join(runtime_dir, "python-%s-embed-amd64.zip" % version)
        candidates = [u.format(version=version) for u in (urls or DEFAULT_RUNTIME_URLS)]
        detail = ""
        got = {"ok": False, "detail": "没有可用 URL"}
        for url in candidates:
            got = _download_file(url, zip_path)
            if got.get("ok"):
                break
            detail = "%s（%s）" % (url, got.get("detail"))
        if not got.get("ok"):
            return {"ok": False,
                    "detail": "下载 CPython embeddable 全部失败：%s；也可用 --python-runtime-zip 直接给本地 zip"
                              % (detail or "未知原因")}
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(py_dir)
    except (OSError, zipfile.BadZipFile) as exc:
        return {"ok": False, "detail": "解压内置运行时失败（%s）" % type(exc).__name__}
    patched = _patch_pth(py_dir)
    if not patched["ok"]:
        return patched
    site = os.path.join(py_dir, "Lib", "site-packages")
    wheel = str(pip_wheel or "").strip()
    if not wheel:
        if not allow_network:
            return {"ok": False,
                    "detail": "--skip-download 下要么给 --pip-wheel，要么允许联网下载 pip"}
        wheels_dir = os.path.join(runtime_dir, "wheels")
        os.makedirs(wheels_dir, exist_ok=True)
        proc = subprocess.run([sys.executable, "-m", "pip", "download", "pip", "--no-deps",
                               "--dest", wheels_dir], capture_output=True, text=True)
        if proc.returncode != 0:
            return {"ok": False, "detail": "下载 pip wheel 失败（rc=%s）" % proc.returncode}
        cands = sorted(e for e in os.listdir(wheels_dir)
                       if e.lower().startswith("pip-") and e.lower().endswith(".whl"))
        if not cands:
            return {"ok": False, "detail": "pip wheel 没下到"}
        wheel = os.path.join(wheels_dir, cands[-1])
    extracted = _extract_pip(wheel, site)
    if not extracted["ok"]:
        return extracted
    exe = os.path.join(py_dir, "python.exe")
    if not os.path.isfile(exe):
        return {"ok": False, "detail": "解压后没有 python.exe（这个 zip 不是 Windows embeddable）"}
    return {"ok": True, "detail": "",
            "info": {"python": version, "embedded": True, "platform": "win_amd64",
                     "dir": "runtime/python", "pip": os.path.basename(wheel)}}


def _write_pack_manifest(dest: str, *, name: str, target: Mapping[str, str],
                         artifacts: Mapping[str, Any], lock_lines: Sequence[str],
                         declared: Sequence[str], missing: Sequence[str],
                         verify: Mapping[str, Any],
                         runtime: Mapping[str, Any] | None = None) -> Dict[str, Any]:
    """写包清单（格式版本 + 目标 + 校验和 + 覆盖度 + 自证 + 可选内嵌运行时）"""
    declared_list = list(declared)
    missing_list = list(missing)
    doc: Dict[str, Any] = {
        "format": PACK_FORMAT,
        "version": "1",
        "name": name,
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "script": "scripts/build_offline_pack.py",
        "target": dict(target),
        "counts": {
            "wheels": int(artifacts.get("count") or 0),
            "bytes": int(artifacts.get("total_bytes") or 0),
            "lock_entries": len(list(lock_lines)),
            "declared": len(declared_list),
        },
        "coverage": {
            "declared": len(declared_list),
            "covered": len([d for d in declared_list if d not in missing_list]),
            "missing": missing_list,
            "partial": bool(missing_list),
        },
        "checksums": {
            "bundle.json": _sha256(os.path.join(dest, "bundle.json")),
            "requirements.lock": _sha256(os.path.join(dest, "requirements.lock")),
        },
        "wheelhouse": {
            "manifest": "wheelhouse_manifest.json",
            "digest": str(artifacts.get("digest") or ""),
            "count": int(artifacts.get("count") or 0),
        },
        "verify": dict(verify),
        "runtime": dict(runtime or {}),
        "installers": list(INSTALLERS),
        "secrets": "包内只有环境变量引用名，无任何密钥值",
    }
    with open(os.path.join(dest, "pack_manifest.json"), "w", encoding="utf-8",
              newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return doc


def _make_tar(dest_root: str, out_path: str) -> str:
    """把输出目录打成 tar.gz（arcname = 目录名，解包后自成一个包目录）"""
    arc = os.path.basename(os.path.normpath(dest_root))
    with tarfile.open(out_path, "w:gz") as tar:
        tar.add(dest_root, arcname=arc)
    return out_path


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    from agent.subagent.bundle import (bundle_from_json, bundle_to_json,
                                       validate_bundle)
    from agent.subagent.credentials import assert_manifest_secret_free
    from agent.subagent.dependencies import (apply_artifacts_to_bundle,
                                             scan_wheelhouse,
                                             wheel_specs_from_environment)
    from agent.subagent.offline_pack import declared_distributions, safe_pack_name

    try:
        with open(args.bundle, "r", encoding="utf-8") as fh:
            bundle = bundle_from_json(fh.read())
    except (OSError, ValueError) as exc:
        print("bundle 不可读/不合法: %s" % exc, file=sys.stderr)
        return 2

    environment = bundle.get("environment")
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    specs = wheel_specs_from_environment(environment, only=only)
    if not specs:
        print("environment 段没有可打包的声明依赖（items 为空？）", file=sys.stderr)
        return 2

    target = _target_record(args)
    cross = _cross_target(args)
    wheelhouse = os.path.join(args.dest, "wheelhouse")
    if not args.skip_download:
        result = _download(specs, wheelhouse, allow_sdist=args.allow_sdist,
                           target=(target if cross else None),
                           pip_args=["--timeout", str(max(5, int(args.pip_timeout))),
                                     "--retries", str(max(0, int(args.pip_retries)))])
        if result["returncode"] != 0:
            print("pip download 失败（rc=%s）：\n%s"
                  % (result["returncode"], result["stderr"][-2000:]), file=sys.stderr)
            return 3
        print("[offline-pack] wheel 已下载到 %s（%d 个声明依赖，目标 %s/%s）"
              % (wheelhouse, len(specs), target["python"], target["platform"]))
    else:
        print("[offline-pack] --skip-download：只扫描 %s" % wheelhouse)

    artifacts = scan_wheelhouse(wheelhouse, write_manifest=True)
    packed = apply_artifacts_to_bundle(bundle, artifacts)
    problems = validate_bundle(packed)
    if problems:
        # 不打印也不落盘明细：validate_bundle 的消息可能内联包内字段值（CodeQL 判明文泄漏）
        print("生成包不合法：%d 项（明细请直接调用 validate_bundle 查看）" % len(problems),
              file=sys.stderr)
        return 4
    assert_manifest_secret_free(packed)

    os.makedirs(args.dest, exist_ok=True)
    with open(os.path.join(args.dest, "bundle.json"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write(bundle_to_json(packed))

    lock_lines = _write_lock(wheelhouse, os.path.join(args.dest, "requirements.lock"))
    if not lock_lines:
        print("wheelhouse 里没有可用 wheel（requirements.lock 为空）", file=sys.stderr)
        return 4

    declared, declared_items = declared_distributions(args.dest)
    present = set()
    from agent.subagent.offline_pack import wheel_dist_version
    for entry in sorted(os.listdir(wheelhouse)):
        if entry.lower().endswith(".whl"):
            dist, _ver = wheel_dist_version(entry)
            if dist:
                present.add(dist)
    missing = [d for d in declared if d not in present]

    if args.no_verify:
        verify: Dict[str, Any] = {"status": "skipped", "detail": "--no-verify"}
    elif cross:
        verify = {"status": "skipped",
                  "detail": "跨平台/跨解释器目标：本机 pip 不能替目标机做解析自证"}
    else:
        verify = _verify_offline(wheelhouse, os.path.join(args.dest, "requirements.lock"))

    # ── 可选：把 CPython embeddable + pip 打进包（目标机零预装） ──
    runtime_info: Dict[str, Any] = {}
    reused = bool(getattr(args, "reuse_runtime", False)) and os.path.isfile(
        os.path.join(args.dest, "runtime", "python", "python.exe"))
    if reused:
        # 复用已解压的运行时（例如从旧包整份复制过来）：只登记清单，不再联网下载
        runtime_info = {"python": str(args.python_runtime_version or "3.12.10"),
                        "embedded": True, "platform": "win_amd64",
                        "dir": "runtime/python", "pip": ""}
        print("[offline-pack] 复用已有 CPython 运行时（%s），未重新下载" % runtime_info["python"])
    elif args.bundle_python:
        if not str(target.get("platform") or "").startswith("win"):
            print("--bundle-python 只支持 Windows 目标（当前 %s）：其它平台请用目标机自带解释器"
                  % (target.get("platform") or "?"), file=sys.stderr)
            return 2
        bundled = _bundle_runtime(args.dest,
                                  version=str(args.python_runtime_version or "3.12.10"),
                                  local_zip=args.python_runtime_zip,
                                  pip_wheel=args.pip_wheel,
                                  allow_network=not args.skip_download,
                                  urls=[u.strip() for u in str(args.python_runtime_url or "").split(",")
                                        if u.strip()] or None)
        if not bundled.get("ok"):
            print("内嵌运行时打包失败：%s" % bundled.get("detail"), file=sys.stderr)
            return 2
        runtime_info = dict(bundled.get("info") or {})
        print("[offline-pack] 已内嵌 CPython %s + pip（目标机无需预装 Python）"
              % runtime_info.get("python"))

    name = str((packed.get("identity") or {}).get("name") or "").strip()
    _write_installers(args.dest, target, embedded=bool(runtime_info))
    _write_readme(args.dest, name, target, declared, missing, verify)
    manifest = _write_pack_manifest(args.dest, name=name, target=target,
                                    artifacts=artifacts, lock_lines=lock_lines,
                                    declared=declared, missing=missing, verify=verify,
                                    runtime=runtime_info)

    env_out = packed.get("environment") or {}
    print("[offline-pack] wheels=%d bytes=%s offline_ready=%s（声明 %d 条 / 已覆盖 %d / 缺 %d）"
          % (artifacts.get("count"), artifacts.get("total_bytes"),
             env_out.get("offline_ready"), declared_items,
             manifest["coverage"]["covered"], len(missing)))
    print("[offline-pack] 离线可装自证: %s%s"
          % (verify.get("status"), ("（" + str(verify.get("detail") or "") + "）")
             if verify.get("detail") else ""))
    if not env_out.get("offline_ready"):
        print("[offline-pack] 未达离线就绪：wheelhouse 未覆盖全部声明依赖，"
              "或 python 版本不匹配", file=sys.stderr)
    if verify.get("status") == "failed":
        print("[offline-pack] 警告：自证未通过（包仍会生成；--strict-verify 可让它直接失败）",
              file=sys.stderr)
    if not args.no_tar:
        tar_out = _make_tar(args.dest, os.path.normpath(args.dest) + ".tar.gz")
        print("[offline-pack] 已打包: %s" % tar_out)
        if args.pack_dir:
            import shutil

            safe = safe_pack_name(name)
            if not safe:
                print("identity.name 非法，无法按名交付（--pack-dir 跳过）: %r" % name,
                      file=sys.stderr)
                return 5
            os.makedirs(args.pack_dir, exist_ok=True)
            served = os.path.join(args.pack_dir, safe + ".tar.gz")
            shutil.copy2(tar_out, served)
            print("[offline-pack] 已交付到下载目录: %s" % served)
    if args.strict_verify and verify.get("status") != "ok":
        return 6
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
