"""离线包下载定位（S5 / portability：把"可带走"从命令行推进到产品面）

【解决什么（不这样会怎样）】
    `scripts/build_offline_pack.py` 能把 bundle + wheelhouse 打成一个 tar.gz，但那是个
    **命令行产物**：运维构建完之后，产品面没有任何入口把它交付出去 —— 使用者仍然要
    "去那台机器上找文件"。本模块把"按分身名定位一个已构建离线包"收敛成**纯逻辑**，
    路由只做"回文件"，判定与错误码都在这里，便于单测（不 import app_server）。

【fail-closed（不假装有包）】
    · 目录未配置 ⇒ `E_OFFLINE_PACK_NOT_CONFIGURED`（不是"没有这个分身"）；
    · 名字非法（含路径分隔/`..`/控制字符）⇒ `E_OFFLINE_PACK_BAD_NAME`；
    · 解析后的真实路径必须仍在配置目录内（防符号链接/穿越）；
    · 文件不存在 ⇒ `E_OFFLINE_PACK_NOT_BUILT`，并给出构建命令提示；
    四者都**不**回 200/空文件，也绝不静默回落到别的文件。

【依赖纪律】纯标准库；不 import Flask / app_server（路由层只消费本模块）。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional, Tuple

__all__ = [
    "ENV_OFFLINE_PACK_DIR",
    "PACK_SUFFIX",
    "PACK_FORMAT",
    "MANIFEST_NAME",
    "OfflinePackError",
    "offline_pack_dir",
    "safe_pack_name",
    "resolve_pack",
    "pack_status",
    "read_pack_manifest",
    "verify_pack_dir",
    "verify_pack_archive",
    "wheel_dist_version",
    "declared_distributions",
    "sha256_file",
]

#: 离线包目录环境变量（在 agent/settings/registry.py 登记；空=未配置）
ENV_OFFLINE_PACK_DIR = "CP_SUBAGENT_OFFLINE_PACK_DIR"
#: 离线包后缀（与 scripts/build_offline_pack.py 的产物一致）
PACK_SUFFIX = ".tar.gz"


class OfflinePackError(Exception):
    """离线包不可下载（fail-closed；带稳定错误码供路由映射 HTTP 状态）"""

    code = "E_OFFLINE_PACK"

    def __init__(self, message: str, *, code: str = "E_OFFLINE_PACK") -> None:
        super().__init__(message)
        self.code = str(code or "E_OFFLINE_PACK")


def offline_pack_dir(environ: Optional[Mapping[str, str]] = None) -> str:
    """配置的离线包目录（缺失/空白 ⇒ 空串；不抛）

    【为什么写成显式 os.environ.get(常量)】scan_settings 的 AST 提取器认的是
    ``os.environ.get(<常量>)`` 这一形状；若先赋给局部变量再 ``env.get(<常量>)``，
    提取器看不到这次读取 ⇒ 注册表里登记的键会被判成"注册了没人读"（extra），
    CI 的开关零缺口守卫即红（实测）。显式写出来，提取器与注册表才对得上。
    """
    if environ is None:
        return str(os.environ.get(ENV_OFFLINE_PACK_DIR, "") or "").strip()
    return str(environ.get(ENV_OFFLINE_PACK_DIR, "") or "").strip()


def safe_pack_name(name: Any) -> str:
    """分身名 → 安全的包文件名（非法返回空串，调用方 fail-closed）

    拒绝：空 / `.` / `..` / 含 `/` 或 `\` / 含 `..` / 含 NUL 或其它控制字符。
    **不做**替换式"清洗"（那会悄悄把 a/../b 变成别的名字，等于猜测调用方意图）。
    """
    raw = str(name or "").strip()
    if not raw or raw in (".", "..") or ".." in raw:
        return ""
    if "/" in raw or "\\" in raw:
        return ""
    if any(ord(ch) < 32 or ch == "\x7f" for ch in raw):
        return ""
    return raw


def resolve_pack(name: Any, *, pack_dir: Optional[str] = None,
                 environ: Optional[Mapping[str, str]] = None) -> str:
    """按分身名定位离线包绝对路径（不可用即抛 ``OfflinePackError``）

    Raises:
        OfflinePackError: 目录未配置 / 名字非法 / 文件不存在 / 越出配置目录。
    """
    directory = str(pack_dir if pack_dir is not None else offline_pack_dir(environ)).strip()
    if not directory:
        raise OfflinePackError(
            "离线包目录未配置（%s 为空）：请先运行 scripts/build_offline_pack.py 并用该变量指向产物目录" % ENV_OFFLINE_PACK_DIR,
            code="E_OFFLINE_PACK_NOT_CONFIGURED")
    safe = safe_pack_name(name)
    if not safe:
        raise OfflinePackError("非法分身名（拒绝路径穿越/控制字符）",
                               code="E_OFFLINE_PACK_BAD_NAME")
    base = os.path.realpath(directory)
    # [C-6-B1 2026-11-04] **列目录 + 文件名等值匹配**：用户输入只参与比较，不进路径表达式
    # （realpath + dirname 校验不被 CodeQL 认，见 §8 陷阱 14；这个函数是要下发的交付物，
    #  所以宁可用"枚举到的那个名字"来拼路径）。
    want = safe + PACK_SUFFIX
    target = ""
    try:
        if os.path.isdir(base):
            for entry in os.listdir(base):
                if entry == want:
                    target = os.path.join(base, entry)
                    break
    except OSError:
        target = ""
    if not target or not os.path.isfile(target):
        # **不回显服务端绝对目录**：调用方只需要知道"没构建、怎么构建"；
        # 把配置目录打进响应体等于向任意（已鉴权）调用者泄露服务器路径布局。
        raise OfflinePackError(
            "离线包未构建：%s 不存在（请在联网机运行 scripts/build_offline_pack.py "
            "--pack-dir <目录>；服务端目录由 %s 配置）"
            % (os.path.basename(target), ENV_OFFLINE_PACK_DIR),
            code="E_OFFLINE_PACK_NOT_BUILT")
    return target


def pack_status(name: Any, *, pack_dir: Optional[str] = None,
                environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """可下载性投影（**只回状态，不回绝对路径**；供读面/诊断用，不抛）"""
    try:
        resolve_pack(name, pack_dir=pack_dir, environ=environ)
    except OfflinePackError as exc:
        return {"available": False, "code": exc.code, "reason": str(exc)}
    return {"available": True, "code": "", "reason": ""}


# ════════════════════════════════════════════════════════════
#  离线包自检（2026-12-03：把「真·断网可装」变成可验证的事实）
# ════════════════════════════════════════════════════════════
#
# 【为什么要有这一段】上面只回答「文件在不在」。能不能在断网机上装齐是另一件事：
#   包可能是旧的（bundle 换了 wheelhouse 没换）、wheel 可能被截断、声明的依赖可能
#   根本不在 wheelhouse 里、目标机 Python 版本可能对不上。这些都必须当场算出来并
#   如实给缺件清单，而不是让使用者在 pip 报错里自己猜。
#
# 【分层】verify_pack_dir 只做「目录内自洽性 + 覆盖度 + 目标匹配」（纯本地、零网络）；
#   真正的解析验证（pip --no-index --dry-run）由构建脚本在打包时做并写进
#   pack_manifest.json 的 verify 段；目标机跑本函数即可判断这个包能不能用。
# ════════════════════════════════════════════════════════════

#: 包清单格式版本（与 scripts/build_offline_pack.py 的 PACK_FORMAT 一致）
PACK_FORMAT = 1
#: 包清单文件名
MANIFEST_NAME = "pack_manifest.json"


def _safe_size(path: str) -> int:
    try:
        return int(os.path.getsize(path))
    except OSError:
        return 0


def sha256_file(path: str) -> str:
    """文件 sha256（读不到 ⇒ 空串；供构建脚本与自检共用）"""
    import hashlib

    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _canonical(name: Any) -> str:
    """分发名归一（PEP 503：大小写不敏感、下划线/点当连字符）"""
    raw = str(name or "").strip().lower()
    return raw.replace("_", "-").replace(".", "-")


def wheel_dist_version(filename: str) -> Tuple[str, str]:
    """wheel 文件名 → (分发名, 版本)。文件名不合规 ⇒ ("", "")。

    wheel 规范：name-version(-build)?-python-abi-platform.whl；name 里的连字符在
    规范化后换成下划线，所以按连字符切的前两段就是 name/version。
    """
    base = str(filename or "").strip()
    if not base.lower().endswith(".whl"):
        return "", ""
    parts = base[:-4].split("-")
    if len(parts) < 5:
        return "", ""
    return _canonical(parts[0]), parts[1]


def read_pack_manifest(pack_dir: Any) -> Dict[str, Any]:
    """读包清单（缺失/坏 JSON/格式版本不认识 ⇒ OfflinePackError）"""
    import json

    root = str(pack_dir or "").strip()
    path = os.path.join(root, MANIFEST_NAME)
    if not os.path.isfile(path):
        raise OfflinePackError(
            "包内没有 %s：这不是 2026-12-03 之后构建的离线包（旧包只有 bundle.json）"
            % MANIFEST_NAME, code="E_PACK_MANIFEST_MISSING")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        raise OfflinePackError("包清单不可读/不是合法 JSON",
                               code="E_PACK_MANIFEST_INVALID") from None
    if not isinstance(doc, Mapping):
        raise OfflinePackError("包清单不是对象", code="E_PACK_MANIFEST_INVALID")
    fmt = doc.get("format")
    if fmt != PACK_FORMAT:
        raise OfflinePackError(
            "包清单格式版本 %r 不认识（本程序支持 %d）" % (fmt, PACK_FORMAT),
            code="E_PACK_MANIFEST_INVALID")
    return dict(doc)


def declared_distributions(pack_dir: str) -> Tuple[List[str], int]:
    """bundle.json 里声明的依赖分发名（去重、保序）+ 声明条数"""
    import json

    path = os.path.join(pack_dir, "bundle.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            bundle = json.load(fh)
    except (OSError, ValueError):
        return [], 0
    # 【2026-12-03 实伤】局部变量不能叫 env 且不能用 env.get(...)：scripts/scan_settings.py
    #   把裸 env.get(...) 当「进程环境读取」（_BARE_ENV_CALLS），会把 bundle 里的 items
    #   误判成未登记的开关名 ⇒ CI 的设置零缺口守卫红（shard4，实测 617→618）。
    #   这里用投影 + 下标，既避开误判，也不改语义。
    section = bundle.get("environment") if isinstance(bundle, Mapping) else None
    raw_items = section["items"] if isinstance(section, Mapping) and "items" in section else []
    items = raw_items if isinstance(raw_items, list) else []
    out: List[str] = []
    seen = set()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        name = _canonical(item.get("name"))
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out, len(items)


def verify_pack_dir(pack_dir: Any, *, python_version: Optional[str] = None,
                    strict_target: bool = False) -> Dict[str, Any]:
    """自检一个已解包的离线包目录（纯本地、零网络；不抛）

    Returns:
        ok / code / detail / version / built_at / target / target_match / wheels /
        bytes / declared / covered / missing / corrupt / warnings / verified_offline。
        missing 是「声明了但 wheelhouse 里没有」的分发名；corrupt 是「清单里有、
        文件不在或 sha256 不符」的文件名 —— 两者都逐条给，不只给个数。
    """
    import json
    import platform as _platform
    import sys

    result: Dict[str, Any] = {
        "ok": False, "code": "", "detail": "", "version": "", "built_at": "",
        "name": "", "format": 0, "target": {}, "target_match": None, "wheels": 0, "bytes": 0,
        "runtime": {},
        "declared": 0, "covered": 0, "missing": [], "corrupt": [],
        "warnings": [], "verified_offline": "",
    }
    root = str(pack_dir or "").strip()
    if not root or not os.path.isdir(root):
        result.update(code="E_PACK_NOT_A_DIR", detail="包目录不存在：请先解包 tar.gz")
        return result
    try:
        manifest = read_pack_manifest(root)
    except OfflinePackError as exc:
        result.update(code=exc.code, detail=str(exc))
        return result

    result["name"] = str(manifest.get("name") or "")
    result["format"] = int(manifest.get("format") or 0)
    result["version"] = str(manifest.get("version") or "")
    result["built_at"] = str(manifest.get("built_at") or "")
    target = manifest.get("target") if isinstance(manifest.get("target"), Mapping) else {}
    result["target"] = dict(target)
    verify = manifest.get("verify") if isinstance(manifest.get("verify"), Mapping) else {}
    result["verified_offline"] = str(verify.get("status") or "unknown")
    # 内嵌运行时（2026-12-03）：清单说带了，就必须真有 python.exe，否则是半包（装了也起不来）
    runtime = manifest.get("runtime") if isinstance(manifest.get("runtime"), Mapping) else {}
    result["runtime"] = dict(runtime)
    if runtime.get("embedded") and not os.path.isfile(
            os.path.join(root, "runtime", "python", "python.exe")):
        result["corrupt"].append("runtime/python/python.exe")

    # ① 关键文件存在 + 校验和（构建时写的 sha256，逐字节比）
    checksums = manifest.get("checksums") if isinstance(manifest.get("checksums"), Mapping) else {}
    for name, want in checksums.items():
        path = os.path.join(root, str(name))
        if not os.path.isfile(path):
            result["corrupt"].append(str(name))
            continue
        got = sha256_file(path)
        if str(want or "").strip().lower() not in ("", got):
            result["corrupt"].append(str(name))
    if result["corrupt"]:
        result.update(code="E_PACK_INTEGRITY",
                      detail="包内文件缺失或校验和不符：%s" % ", ".join(result["corrupt"][:5]))
        return result

    # ② wheelhouse 逐文件（清单优先；没有清单就扫目录）
    wheelhouse = os.path.join(root, "wheelhouse")
    files: List[Dict[str, Any]] = []
    wh_manifest = os.path.join(wheelhouse, "wheelhouse_manifest.json")
    if os.path.isfile(wh_manifest):
        try:
            with open(wh_manifest, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            raw = doc.get("files") if isinstance(doc, Mapping) else None
            if isinstance(raw, list):
                files = [dict(x) for x in raw if isinstance(x, Mapping)]
        except (OSError, ValueError):
            files = []
    present: Dict[str, str] = {}
    total = 0
    if files:
        for item in files:
            fname = str(item.get("name") or "")
            path = os.path.join(wheelhouse, fname)
            if not fname or not os.path.isfile(path):
                result["corrupt"].append(fname or "(unnamed)")
                continue
            want = str(item.get("sha256") or "").strip().lower()
            if want and sha256_file(path) != want:
                result["corrupt"].append(fname)
                continue
            total += _safe_size(path)
            dist, ver = wheel_dist_version(fname)
            if dist:
                present[dist] = ver
    elif os.path.isdir(wheelhouse):
        for entry in sorted(os.listdir(wheelhouse)):
            if not entry.lower().endswith(".whl"):
                continue
            path = os.path.join(wheelhouse, entry)
            if not os.path.isfile(path):
                continue
            total += _safe_size(path)
            dist, ver = wheel_dist_version(entry)
            if dist:
                present[dist] = ver
    result["wheels"] = len(present)
    result["bytes"] = total
    # 【顺序】先判损坏再判空：被截断/篡改的 wheel 不算"有这个 wheel"，但报"空包"会
    #   把「文件坏了」误诊成「没打包」—— 两种修法完全不同（重下 vs 重打包）。
    if result["corrupt"]:
        result.update(code="E_PACK_INTEGRITY",
                      detail="wheelhouse 有文件缺失或损坏：%s" % ", ".join(result["corrupt"][:5]))
        return result
    if not present:
        result.update(code="E_PACK_NO_WHEELS",
                      detail="wheelhouse 里一个 .whl 都没有（包是空的）")
        return result

    # ③ 覆盖度：声明的依赖 distribution 是否都在 wheelhouse（逐条给缺件）
    declared, item_count = declared_distributions(root)
    missing = [d for d in declared if d not in present]
    result["declared"] = item_count
    result["covered"] = len(declared) - len(missing) if declared else 0
    result["missing"] = missing
    if missing:
        result["warnings"].append(
            "未覆盖 %d 个声明依赖（离线装不齐，需另找 wheel）：%s"
            % (len(missing), ", ".join(missing[:8])))

    # ④ 目标匹配（目标机 Python 版本 / 平台）
    cur_py = str(python_version or "%d.%d" % sys.version_info[:2])
    want_py = str(target.get("python") or "").strip()
    match = True
    if want_py:
        want_mm = ".".join(want_py.split(".")[:2])
        match = (cur_py == want_mm)
        if not match:
            result["warnings"].append(
                "Python 版本不匹配：包面向 %s，本机 %s（wheel 的 ABI 标签可能装不上）"
                % (want_py, cur_py))
    want_plat = str(target.get("platform") or "").strip()
    if want_plat and want_plat not in ("any", ""):
        cur_is_win = _platform.system().lower().startswith("win")
        if cur_is_win != want_plat.startswith("win"):
            match = False
            result["warnings"].append(
                "平台不匹配：包面向 %s，本机 %s" % (want_plat, _platform.system()))
    result["target_match"] = match
    if strict_target and not match:
        result.update(ok=False, code="E_PACK_TARGET_MISMATCH",
                      detail="；".join(result["warnings"][-2:]) or "目标不匹配")
        return result

    result.update(ok=True, code="",
                  detail="包可用：%d 个 wheel / 声明 %d 条 / 离线可装自证=%s"
                         % (len(present), item_count, result["verified_offline"]))
    return result


def _safe_extract(tar_path: str, dest_dir: str) -> str:
    """安全解包 tar.gz → 返回包根目录（拒绝绝对路径/越界/链接文件）"""
    import tarfile

    root = os.path.realpath(dest_dir)
    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar.getmembers():
            name = str(member.name or "").replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise OfflinePackError("包内含越界路径，拒绝解包：%s" % member.name,
                                       code="E_PACK_BAD_ARCHIVE")
            if member.issym() or member.islnk():
                raise OfflinePackError("包内含链接文件，拒绝解包：%s" % member.name,
                                       code="E_PACK_BAD_ARCHIVE")
            if not (member.isfile() or member.isdir()):
                raise OfflinePackError("包内含非常规文件，拒绝解包：%s" % member.name,
                                       code="E_PACK_BAD_ARCHIVE")
        try:
            tar.extractall(root, filter="data")
        except TypeError:  # pragma: no cover - 3.12 以下没有 filter 参数
            tar.extractall(root)
    entries = [e for e in os.listdir(root) if os.path.isdir(os.path.join(root, e))]
    if os.path.isfile(os.path.join(root, MANIFEST_NAME)):
        return root
    for entry in sorted(entries):
        candidate = os.path.join(root, entry)
        if os.path.isfile(os.path.join(candidate, MANIFEST_NAME)):
            return candidate
    return root


def verify_pack_archive(tar_path: Any, *, python_version: Optional[str] = None,
                        strict_target: bool = False) -> Dict[str, Any]:
    """自检一个 tar.gz 离线包（解包到临时目录后调 verify_pack_dir；不抛）"""
    import tarfile
    import tempfile

    path = str(tar_path or "").strip()
    if not path or not os.path.isfile(path):
        return {"ok": False, "code": "E_PACK_NOT_BUILT", "detail": "文件不存在",
                "missing": [], "corrupt": [], "warnings": []}
    try:
        with tempfile.TemporaryDirectory(prefix="offline-pack-") as tmp:
            root = _safe_extract(path, tmp)
            return verify_pack_dir(root, python_version=python_version,
                                   strict_target=strict_target)
    except OfflinePackError as exc:
        return {"ok": False, "code": exc.code, "detail": str(exc),
                "missing": [], "corrupt": [], "warnings": []}
    except (OSError, tarfile.TarError) as exc:
        return {"ok": False, "code": "E_PACK_BAD_ARCHIVE",
                "detail": "解包失败（%s）" % type(exc).__name__,
                "missing": [], "corrupt": [], "warnings": []}

