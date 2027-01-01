"""bundle 离线依赖清单（P5 / portability：可带走要能说清"缺什么、能不能断网跑"）

【解决什么（不这样会怎样）】
    `bundle` 此前只回答"这个分身是谁、怎么装、密钥引用长什么样"，不回答
    **"把它拿到另一台机器上，依赖够不够"**。于是"可带走"只是一句口号：
    换机/断网时才发现缺包，而 bundle 本身没有任何证据说它缺。

    本模块采集**声明依赖（pyproject.toml）**与**本机实装（importlib.metadata）**，
    产出一份诚实的 `environment` 段，由导出端点注入 bundle、由导入端点对拍回显。

【三条"不谎报"硬纪律（每条都有守卫）】
    1. **包名绝不作为 dict 键**：一律 `list[{name, required, installed, status}]`。
       否则 `tokenizers` 这类真实包名会命中 `credentials.py` 的"可疑键名"正则
       （含 token）⇒ 导出被密钥闸误判为 `ManifestSecretLeak`。这是本模块第一风险。
    2. **判不了就标 unknown / missing，永不默认 ok**：没查到实装 ⇒ `missing`；
       没有 packaging 或版本区间解析失败 ⇒ `unknown`；pyproject 读不到 ⇒ `unreadable`。
    3. **`offline_ready` 只在包里真带了"覆盖全部声明依赖"的 wheelhouse 时才为 true**：
       `artifacts.mode="wheelhouse"` 且 count>0、逐文件覆盖 items（`covered_distributions`）、
       python 版本匹配，缺一即 false。`counts.missing/version_mismatch` 是**导出机本机**
       实装状态（`satisfied_locally`），与目标机能否离线安装是两件事：wheelhouse 已经把
       缺的 wheel 带齐时，目标机可离线装齐，不能因为导出机没装就判"不齐"。
       裸 JSON 导出（artifacts.mode=none）恒 false，只有离线包
       （`scripts/build_offline_pack.py` 产出自带 wheelhouse 的包）才可能为 true。

【不联网、不 subprocess、不 import 被测包】
    只读 pyproject.toml + importlib.metadata；不调 pip、不 HTTP、不 import 依赖本身。
    `scripts/predownload_model.py`（会下载 HF 模型）**不得**被本模块调用。

【依赖纪律】标准库 + 惰性 `packaging`（缺失即降级为 unknown，不抛）。
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
from importlib import metadata as importlib_metadata
from typing import (Any, Dict, List, Mapping, Optional, Sequence, Set,
                    Tuple)

logger = logging.getLogger(__name__)

__all__ = [
    "CANONICAL_SOURCE",
    "PYPROJECT_PATH",
    "ARTIFACTS_MODE_NONE",
    "ARTIFACTS_MODE_WHEELHOUSE",
    "ARTIFACTS_SCHEMA_VERSION",
    "WHEELHOUSE_MANIFEST_NAME",
    "STATUS_OK",
    "STATUS_MISSING",
    "STATUS_VERSION_MISMATCH",
    "STATUS_UNKNOWN",
    "canonical_name",
    "read_declared_dependencies",
    "read_python_requirement",
    "installed_versions",
    "satisfies",
    "build_dependency_manifest",
    "wheel_specs_from_environment",
    "apply_artifacts_to_bundle",
    "scan_wheelhouse",
    "wheelhouse_manifest_path",
    "wheel_distribution",
    "covered_distributions",
    "offline_ready",
    "check_against_bundle",
    "validate_environment",
]

#: 声明依赖的权威来源（requirements.txt 仓内自认残缺，不作权威）
CANONICAL_SOURCE = "pyproject.toml [project].dependencies"

#: 无打包物（未 vendoring wheel）——裸 JSON 导出的诚实取值
ARTIFACTS_MODE_NONE = "none"
#: 已 vendoring wheelhouse（离线包自带可安装物）——offline_ready 才**可能**为真
ARTIFACTS_MODE_WHEELHOUSE = "wheelhouse"
#: wheelhouse 清单文件名（构建脚本产出；扫描优先读它，避免每次重算大 wheel 的 sha256）
WHEELHOUSE_MANIFEST_NAME = "wheelhouse_manifest.json"
#: artifacts 段结构版本
ARTIFACTS_SCHEMA_VERSION = 1

STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_VERSION_MISMATCH = "version_mismatch"
STATUS_UNKNOWN = "unknown"

#: 仓库根：本文件在 agent/subagent/ 下 ⇒ 上溯三层
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PYPROJECT_PATH = os.path.join(_REPO_ROOT, "pyproject.toml")

_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.\-]*)\s*(.*)$")


def canonical_name(name: str) -> str:
    """PEP 503 归一化：小写、把 [-_.] 连续段折叠成单个 "-"（与 metadata 对拍用）"""
    return re.sub(r"[-_.]+", "-", str(name or "").strip().lower())


# ════════════════════════════════════════════════════════════
#  读取声明 / 实装
# ════════════════════════════════════════════════════════════


def read_declared_dependencies(pyproject_path: Optional[str] = None
                               ) -> Tuple[List[Dict[str, str]], str]:
    """读 pyproject `[project].dependencies` → (`[{name, specifier}]`, source_status)

    读不到 / 解析失败 ⇒ `([], "unreadable")`，**绝不抛**（导出不能因此 500）。
    """
    path = pyproject_path or PYPROJECT_PATH
    try:
        import tomllib
    except Exception as e:  # noqa: BLE001 Python<3.11
        logger.warning("[Dependencies] tomllib 不可用（按 unreadable 处理）: %s", e)
        return [], "unreadable"
    try:
        with open(path, "rb") as fh:
            doc = tomllib.load(fh)
        deps = doc["project"]["dependencies"]
    except Exception as e:  # noqa: BLE001 文件缺失/结构不符
        logger.warning("[Dependencies] 读取声明依赖失败（按 unreadable 处理）: %s", e)
        return [], "unreadable"
    if not isinstance(deps, list):
        return [], "unreadable"
    out: List[Dict[str, str]] = []
    for item in deps:
        text = str(item or "").strip()
        if not text:
            continue
        match = _NAME_RE.match(text)
        if not match:
            continue
        out.append({"name": match.group(1), "specifier": match.group(2).strip()})
    return out, "ok"


def read_python_requirement(pyproject_path: Optional[str] = None) -> str:
    """读 `[project].requires-python`；读不到返回空串（不猜）"""
    path = pyproject_path or PYPROJECT_PATH
    try:
        import tomllib
        with open(path, "rb") as fh:
            doc = tomllib.load(fh)
        return str(doc["project"].get("requires-python") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def installed_versions() -> Dict[str, str]:
    """本机实装分布 → `{canonical_name: version}`（不 import 被测包、不联网）"""
    out: Dict[str, str] = {}
    try:
        for dist in importlib_metadata.distributions():
            meta = getattr(dist, "metadata", None)
            name = meta["Name"] if meta is not None else None
            if not name:
                continue
            out[canonical_name(str(name))] = str(getattr(dist, "version", "") or "")
    except Exception as e:  # noqa: BLE001 环境异常按"查不到"处理
        logger.warning("[Dependencies] 枚举实装分布失败（按空表处理）: %s", e)
    return out


def satisfies(version: str, specifier: str) -> Optional[bool]:
    """`version` 是否满足 PEP 440 区间 `specifier`

    `None` = **判不了**（packaging 缺失 / 区间含环境标记 / 版本非法）——调用方必须把它
    标成 `unknown`，不得当成 ok。
    """
    spec = str(specifier or "").split(";")[0].strip()
    if not spec:
        return True
    try:
        from packaging.specifiers import SpecifierSet
        from packaging.version import Version
    except Exception:  # noqa: BLE001 packaging 未装
        return None
    try:
        return Version(str(version)) in SpecifierSet(spec)
    except Exception:  # noqa: BLE001 解析失败
        return None


# ════════════════════════════════════════════════════════════
#  离线打包物（wheelhouse）：扫描 / 覆盖判定 / 写回 bundle
# ════════════════════════════════════════════════════════════


def _none_artifacts() -> Dict[str, Any]:
    """无打包物的**完整**形状（键集固定，UI/校验不必分支处理"有没有 files"）"""
    return {"version": ARTIFACTS_SCHEMA_VERSION, "mode": ARTIFACTS_MODE_NONE,
            "count": 0, "total_bytes": 0, "digest": "", "files": []}


def wheelhouse_manifest_path(directory: str) -> str:
    """wheelhouse 目录里的清单路径（构建脚本产出、扫描优先读）"""
    return os.path.join(str(directory), WHEELHOUSE_MANIFEST_NAME)


def _sha256_file(path: str) -> str:
    """文件 sha256（分块读，避免把数百 MB 的 wheel 整个读进内存）"""
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def wheel_distribution(filename: str) -> str:
    """wheel 文件名 → 规范分发名（PEP 427：``{dist}-{ver}-...whl``，dist 内的 ``-`` 已转 ``_``）

    只取第一段并做 PEP 503 归一化；解析不出返回空串 —— 调用方按"未覆盖"处理。
    宁可判不覆盖，也不臆造一个能对上的名字（那会让离线就绪判定说谎）。
    """
    name = str(filename or "").strip()
    if not name.lower().endswith(".whl"):
        return ""
    return canonical_name(name.split("-", 1)[0])


def covered_distributions(artifacts: Any) -> Set[str]:
    """artifacts 覆盖的分发名集合（规范名；解析不出即不计入）"""
    if not isinstance(artifacts, Mapping):
        return set()
    files = artifacts.get("files")
    if not isinstance(files, list):
        return set()
    out: Set[str] = set()
    for item in files:
        if not isinstance(item, Mapping):
            continue
        dist = canonical_name(str(item.get("distribution") or ""))
        if not dist:
            dist = wheel_distribution(str(item.get("name") or ""))
        if dist:
            out.add(dist)
    return out


def _pack_digest(files: Sequence[Mapping[str, Any]]) -> str:
    """整包摘要：对排序后的 ``name:sha256`` 行做 sha256（换/少一个 wheel 即变）"""
    import hashlib

    lines = ["%s:%s" % (str(f.get("name") or ""), str(f.get("sha256") or ""))
             for f in sorted(files, key=lambda x: str(x.get("name") or ""))]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def write_wheelhouse_manifest(directory: str,
                              artifacts: Mapping[str, Any]) -> bool:
    """把 artifacts 写成目录里的清单（临时文件 + ``os.replace``，best-effort）"""
    target = wheelhouse_manifest_path(directory)
    try:
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dict(artifacts), fh, ensure_ascii=False, indent=2,
                      sort_keys=True)
        os.replace(tmp, target)
        return True
    except OSError:
        return False


def _wheelhouse_entries(directory: str) -> List[str]:
    """目录里实际存在的 .whl 文件名（排序；读不了 ⇒ []）"""
    try:
        entries = sorted(os.listdir(directory))
    except OSError:
        return []
    return [e for e in entries
            if e.lower().endswith(".whl") and os.path.isfile(os.path.join(directory, e))]


def scan_wheelhouse(directory: str, *, write_manifest: bool = False
                    ) -> Dict[str, Any]:
    """扫描 wheelhouse 目录 → ``environment.artifacts`` 段（只读 + 可选写清单）

    优先读目录里的 ``wheelhouse_manifest.json``（构建脚本产出，含逐文件 sha256）
    复用大 wheel 的摘要 —— 但**目录是权威**：清单之后新增/删除的 wheel 会补算/剔除，
    不能沿用与目录不一致的旧清单。增量重建曾出现新 wheel 已下载、旧清单没记 ⇒
    覆盖度被误判、offline_ready 恒 false。
    目录不存在 / 没有 ``.whl`` ⇒ ``mode="none"``（**不谎报**有打包物）。
    """
    root = str(directory or "").strip()
    if not root or not os.path.isdir(root):
        return _none_artifacts()
    entries = _wheelhouse_entries(root)
    if not entries:
        return _none_artifacts()
    cached: Dict[str, Dict[str, Any]] = {}
    manifest_file = wheelhouse_manifest_path(root)
    if os.path.isfile(manifest_file):
        try:
            with open(manifest_file, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            raw = doc.get("files") if isinstance(doc, Mapping) else None
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, Mapping) and str(item.get("name") or ""):
                        cached[str(item["name"])] = dict(item)
        except (OSError, ValueError):
            cached = {}
    files: List[Dict[str, Any]] = []
    for entry in entries:
        full = os.path.join(root, entry)
        try:
            size = os.path.getsize(full)
        except OSError:
            continue
        hit = cached.get(entry)
        same_size = False
        if hit is not None:
            try:
                same_size = int(hit.get("bytes")) == int(size)
            except (TypeError, ValueError):
                same_size = False
        if same_size and str((hit or {}).get("sha256") or ""):
            files.append(dict(hit or {}))
        else:
            files.append({"name": entry, "bytes": size,
                          "sha256": _sha256_file(full),
                          "distribution": wheel_distribution(entry)})
    if not files:
        return _none_artifacts()
    for item in files:
        if not item.get("distribution"):
            item["distribution"] = wheel_distribution(str(item.get("name") or ""))
    total = 0
    for item in files:
        try:
            total += int(item.get("bytes") or 0)
        except (TypeError, ValueError):
            pass
    artifacts = {"version": ARTIFACTS_SCHEMA_VERSION,
                 "mode": ARTIFACTS_MODE_WHEELHOUSE, "count": len(files),
                 "total_bytes": total, "digest": _pack_digest(files),
                 "files": files}
    if write_manifest:
        write_wheelhouse_manifest(root, artifacts)
    return artifacts


def wheel_specs_from_environment(environment: Any,
                                 *, only: Optional[Sequence[str]] = None
                                 ) -> List[str]:
    """从 bundle 的 environment 段取 pip 规格串（``name+specifier``）

    ``only``（分发名，区分大小写不敏感）用于只给部分依赖打包（例如 CI 只打轻量集）。
    非列表 / 空名一律跳过；返回顺序即声明顺序（可复现）。
    """
    section = environment if isinstance(environment, Mapping) else {}
    items = section.get("items") if isinstance(section.get("items"), list) else []
    wanted = {canonical_name(str(x)) for x in (only or ())} if only else None
    out: List[str] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        if wanted is not None and canonical_name(name) not in wanted:
            continue
        out.append(name + str(item.get("required") or "").strip())
    return out


def apply_artifacts_to_bundle(bundle: Mapping[str, Any], artifacts: Mapping[str, Any]
                              ) -> Dict[str, Any]:
    """把 wheelhouse artifacts 写回 bundle 的 environment 段并**重算** offline_ready

    只改 ``environment.artifacts`` 与 ``environment.offline_ready`` 两个叶子，其余键
    逐字保留（bundle 的其他字段权威仍在 build_bundle）；不改传入对象（返回新 dict）。
    """
    import copy

    out = copy.deepcopy(dict(bundle))
    env = out.get("environment")
    if not isinstance(env, dict):
        env = {}
        out["environment"] = env
    env["artifacts"] = dict(artifacts) if isinstance(artifacts, Mapping) \
        else _none_artifacts()
    env["offline_ready"] = offline_ready(env)
    env["reason"] = (
        "离线包已含 wheelhouse（artifacts.mode=wheelhouse）且覆盖全部声明依赖：可离线安装"
        if env["offline_ready"] else
        "环境未达离线就绪：需 wheelhouse 覆盖全部声明依赖且 python 版本匹配"
        "（见 artifacts/items/python）")
    return out


# ════════════════════════════════════════════════════════════
#  构造 environment 段
# ════════════════════════════════════════════════════════════


def _python_section(required: str, running: str) -> Dict[str, Any]:
    verdict = satisfies(running, required) if required else None
    if not required:
        status = STATUS_UNKNOWN
    elif verdict is True:
        status = STATUS_OK
    elif verdict is False:
        status = STATUS_VERSION_MISMATCH
    else:
        status = STATUS_UNKNOWN
    return {"required": str(required or ""), "running": str(running or ""), "status": status}


def build_dependency_manifest(*, declared: Optional[List[Mapping[str, Any]]] = None,
                              installed: Optional[Mapping[str, str]] = None,
                              expected_python: str = "",
                              running_python: str = "",
                              captured_at: str = "",
                              source_status: str = "",
                              artifacts: Optional[Mapping[str, Any]] = None
                              ) -> Dict[str, Any]:
    """构造 `environment` 段（纯函数；可注入 declared/installed 便于测试）

    结构见模块 docstring。**任何异常都收敛为 unreadable/unknown，绝不抛到导出层。**
    """
    if declared is None:
        declared, read_status = read_declared_dependencies()
    else:
        read_status = str(source_status or "ok")
    inst = dict(installed) if installed is not None else installed_versions()
    expected = str(expected_python or read_python_requirement() or "")
    running = str(running_python or platform.python_version())

    items: List[Dict[str, Any]] = []
    counts = {"declared": 0, STATUS_OK: 0, STATUS_MISSING: 0,
              STATUS_VERSION_MISMATCH: 0, STATUS_UNKNOWN: 0}
    for dep in declared or ():
        name = str(dep.get("name") or "").strip()
        if not name:
            continue
        spec = str(dep.get("specifier") or "")
        got = inst.get(canonical_name(name))
        if not got:
            status, installed_value = STATUS_MISSING, None
        else:
            verdict = satisfies(str(got), spec)
            if verdict is True:
                status = STATUS_OK
            elif verdict is False:
                status = STATUS_VERSION_MISMATCH
            else:
                status = STATUS_UNKNOWN
            installed_value = str(got)
        items.append({"name": name, "required": spec,
                      "installed": installed_value, "status": status})
        counts["declared"] += 1
        counts[status] = counts.get(status, 0) + 1

    from datetime import datetime, timezone

    manifest: Dict[str, Any] = {
        "source": CANONICAL_SOURCE,
        "source_status": read_status,
        "captured_at": str(captured_at or datetime.now(timezone.utc).isoformat(timespec="seconds")),
        "python": _python_section(expected, running),
        "items": items,
        "counts": counts,
        "satisfied_locally": (counts[STATUS_MISSING] == 0
                              and counts[STATUS_VERSION_MISMATCH] == 0),
        "artifacts": (dict(artifacts) if isinstance(artifacts, Mapping)
                      else _none_artifacts()),
        "offline_ready": False,
        "reason": ("仅采集声明依赖与本机实装，未打包 wheel：不代表目标机可离线安装；"
                   "satisfied_locally 只说明导出机装了，不等于可带走"),
    }
    manifest["offline_ready"] = offline_ready(manifest)
    return manifest


def offline_ready(manifest: Mapping[str, Any]) -> bool:
    """离线就绪判定（**硬判**）：包里没有可安装物（artifacts.mode=none）即恒 false

    只有"真带了 wheelhouse（mode!=none 且 count>0）、覆盖全部声明依赖
    且 python 版本匹配"时才是 true。counts.missing/version_mismatch 是导出机本机
    实装状态（与 satisfied_locally 同源），不参与"包能否自足"的判定。
    """
    section = manifest if isinstance(manifest, Mapping) else {}
    artifacts = (section.get("artifacts")
                 if isinstance(section.get("artifacts"), Mapping) else {})
    if str(artifacts.get("mode") or ARTIFACTS_MODE_NONE) == ARTIFACTS_MODE_NONE:
        return False
    try:
        if int(artifacts.get("count") or 0) <= 0:
            return False
    except (TypeError, ValueError):
        return False
    python = section.get("python") if isinstance(section.get("python"), Mapping) else {}
    if str(python.get("status") or "") != STATUS_OK:
        return False
    # wheelhouse 必须覆盖**全部声明依赖**：带三个 wheel 不等于"能离线装齐"。
    # 少了这一条，offline_ready 会只看 artifacts.count>0 —— 那是数量在说话，不是覆盖在说话。
    items = section.get("items") if isinstance(section.get("items"), list) else []
    declared = {canonical_name(str(it.get("name") or ""))
                for it in items
                if isinstance(it, Mapping) and str(it.get("name") or "").strip()}
    counts = section.get("counts") if isinstance(section.get("counts"), Mapping) else {}
    try:
        declared_count = int(counts.get("declared") or 0)
    except (TypeError, ValueError):
        declared_count = 0
    if declared_count > 0 and not declared:
        # items 被裁剪掉时，空集合的"覆盖"是假的 —— 不能凭"没声明"蒙混成离线就绪
        return False
    return declared <= covered_distributions(artifacts)


def check_against_bundle(environment: Any) -> Dict[str, Any]:
    """导入端对拍：在**到达端**核对 bundle 声明的依赖是否满足（只读、fail-soft）

    返回 `{satisfied, missing, version_mismatch, python_ok, offline_ready, reason}`。
    导入成功 ≠ 可离线跑：`offline_ready` 是**包自己的声明**（裸 JSON 导出恒 false，
    仅自带 wheelhouse 的离线包可为 true），`satisfied` 只说明到达端这台机器装齐了。
    """
    section = environment if isinstance(environment, Mapping) else {}
    items = section.get("items") if isinstance(section.get("items"), list) else []
    inst = installed_versions()
    missing: List[str] = []
    mismatch: List[str] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        got = inst.get(canonical_name(name))
        if not got:
            missing.append(name)
            continue
        verdict = satisfies(str(got), str(item.get("required") or ""))
        if verdict is False:
            mismatch.append(name)
    python = section.get("python") if isinstance(section.get("python"), Mapping) else {}
    required = str(python.get("required") or "")
    running = platform.python_version()
    py_verdict = satisfies(running, required) if required else None
    python_ok = py_verdict is not False
    satisfied = (not missing) and (not mismatch) and python_ok
    reason = ("到达端依赖满足" if satisfied else
              "到达端缺失/版本不符：missing=%s mismatch=%s python_ok=%s"
              % (missing, mismatch, python_ok))
    return {"satisfied": bool(satisfied), "missing": missing,
            "version_mismatch": mismatch, "python_ok": bool(python_ok),
            # 【口径】offline_ready 是**包自己的声明**（包内是否带了覆盖全部依赖的
            # wheelhouse）；satisfied 是**到达端这台机器**装没装齐。两者互不推论。
            "offline_ready": bool(section.get("offline_ready")),
            "reason": reason}


def validate_environment(environment: Any) -> List[str]:
    """校验 `environment` 段（问题清单，空 = 通过）；供 bundle.validate_bundle 复用"""
    if not isinstance(environment, Mapping):
        return ["environment 必须是对象"]
    problems: List[str] = []
    if environment.get("source_status") not in ("ok", "unreadable"):
        problems.append("environment.source_status 必须是 ok / unreadable")
    if "offline_ready" in environment and not isinstance(environment["offline_ready"], bool):
        problems.append("environment.offline_ready 必须是布尔")
    artifacts = environment.get("artifacts")
    if artifacts is not None:
        if not isinstance(artifacts, Mapping):
            problems.append("environment.artifacts 必须是对象")
        else:
            if artifacts.get("mode") not in (ARTIFACTS_MODE_NONE,
                                             ARTIFACTS_MODE_WHEELHOUSE):
                problems.append(
                    "environment.artifacts.mode 必须是 none / wheelhouse")
            if "files" in artifacts and not isinstance(artifacts["files"], list):
                problems.append("environment.artifacts.files 必须是列表")
    items = environment.get("items")
    if items is not None:
        if not isinstance(items, list):
            problems.append("environment.items 必须是列表")
        else:
            for idx, item in enumerate(items):
                if not isinstance(item, Mapping):
                    problems.append("environment.items[%d] 必须是对象" % idx)
                    continue
                for key in ("name", "status"):
                    if not str(item.get(key) or "").strip():
                        problems.append("environment.items[%d].%s 不得为空" % (idx, key))
    return problems
