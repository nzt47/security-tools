# -*- coding: utf-8 -*-
"""把隔离草稿**登记**成真实能力（技能 / 工具 / 工作流），可选一并启用。

【为什么需要】#1434 把能力获取收敛成「只出草稿」，但草稿页此前只有一个**假提示**
（"登记去「转化队列」Tab"）—— 转化队列只认 `/api/skills-mgmt/queue` 里的**技能**草稿，
tool/workflow 骨架根本不在那儿，用户按提示走过去只会看到空队列。本模块补上真实的登记口。

【三种形态的落点】

| form | 落点 | 启用后 |
|---|---|---|
| skill | `data/skills_repo/<id>/SKILL.md` + `CARD.md`（文件轨）→ `backfill_file_track` 补主轨 | front matter `status: approved` + `enabled: true` |
| tool | `agent/tools/custom/<name>.py` + `data/tool_definitions/<name>.yaml` + `tests/unit/test_<name>.py` → `persist_dynamic_tool` 台账 | YAML `enabled: true` |
| workflow | `data/learned_workflows.json`（`WorkflowRepository.upsert`） | `enabled=true` + `status=active` |

【边界（与草稿期一致）】
- **默认不启用**：登记 = 进台账，`enable=True` 才改状态。理由同口径：新工具默认 `enabled: false` 先观察；
- 工具登记**必须过验证门**（`persist_dynamic_tool(verify=True)`）；不通过就抛错，本模块**不暴露 force**；
- 只按**目录 listing 等值匹配**定位草稿（不把用户输入拼进路径）；
- 不删草稿：登记后草稿仍在隔离区（manifest 标 `registered`），便于回看与回退。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from . import drafts as drafts_mod

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
SKILLS_REPO = ROOT / "data" / "skills_repo"
CUSTOM_TOOLS = ROOT / "agent" / "tools" / "custom"
TOOL_DEFS = ROOT / "data" / "tool_definitions"
TESTS_DIR = ROOT / "tests" / "unit"

#: 技能 front matter 里「启用」要改的两行（登记 ≠ 上线，只在 enable=True 时改）
_SKILL_ENABLE_PATCH = (("status:", "status: approved"), ("enabled:", "enabled: true"))

#: 技能资产层上限（与 agent/skills_mgmt/file_store.py 一致；只存不执行）
_MAX_ASSET_FILES = 200
_MAX_ASSET_FILE_BYTES = 5 * 1024 * 1024
_MAX_ASSET_TOTAL_BYTES = 20 * 1024 * 1024


class RegisterError(ValueError):
    """登记失败（HTTP 层映射 400/409）。

    带 `message` 自定义属性：HTTP 层只读它（`str(exc)` 会被判 py/stack-trace-exposure，
    见口径 §4 的两种安全出口）。
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = str(message)


def _patch_front_matter(text: str) -> str:
    """把 front matter 的 status/enabled 改写成已批准 + 启用（只动这两行）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise RegisterError("SKILL.md 缺 front matter，无法登记为技能")
    out, in_fm = [lines[0]], True
    for line in lines[1:]:
        if in_fm and line.strip() == "---":
            in_fm = False
            out.append(line)
            continue
        if in_fm:
            key = line.split(":", 1)[0].strip()
            replaced = dict(_SKILL_ENABLE_PATCH).get(key + ":")
            if replaced:
                out.append(replaced)
                continue
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _skill_id(manifest: Dict[str, Any]) -> str:
    sid = str(manifest.get("skill_id") or "").strip()
    if not sid or "/" in sid or "\\" in sid or sid in (".", ".."):
        raise RegisterError("草稿 manifest 里的 skill_id 不合法：" + repr(sid))
    return sid


def _copy_skill_payload(root: Path, dest: Path) -> Dict[str, List[str]]:
    """把草稿里的 scripts/*.py 与 assets/** 搬进技能目录（2026-12-21 增强）。

    - scripts/：只认顶层 *.py（file_store.list_scripts / skill_script_run 的口径）
    - assets/：相对路径原样保留（references/、examples/、assets/、scripts/*.mjs… 只存不执行）
    - 旧草稿没有这两个目录 ⇒ 不动目标目录（保持增强前行为，不误删已有文件）
    - 覆盖重登记：源目录存在时先清理目标同名子目录，避免残留旧文件
    """
    out: Dict[str, List[str]] = {"scripts": [], "assets": []}
    scripts_src = root / "scripts"
    if scripts_src.is_dir():
        target = dest / "scripts"
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        for f in sorted(scripts_src.glob("*.py")):
            if not f.is_file() or f.is_symlink() or f.name.startswith("."):
                continue
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target / f.name)
            out["scripts"].append(f.name)
    assets_src = root / "assets"
    if assets_src.is_dir():
        target = dest / "assets"
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        count = 0
        total = 0
        for f in sorted(assets_src.rglob("*")):
            if not f.is_file() or f.is_symlink():
                continue
            rel = f.relative_to(assets_src).as_posix()
            safe = drafts_mod.safe_asset_rel(rel)
            if not safe or count >= _MAX_ASSET_FILES:
                continue
            try:
                size = f.stat().st_size
            except OSError:
                continue
            if size > _MAX_ASSET_FILE_BYTES or total + size > _MAX_ASSET_TOTAL_BYTES:
                continue
            target_path = target / Path(*safe.split("/"))
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target_path)
            count += 1
            total += size
            out["assets"].append(safe)
    return out


def _merge_skill_payload(root: Path, dest: Path) -> Dict[str, Any]:
    """把草稿随附的 scripts/*.py 与 assets/** 并入已有技能目录（keep_dst：只补缺）。

    merge_draft 先登记（草稿 payload 进 src 文件轨）再合并主轨并清 src 文件轨 ⇒ 若不显式
    搬运，scripts/assets 会随 src 一起消失。这里从**草稿目录**再搬一份到目标：
    - 只复制目标缺失的文件；同名文件保留目标（与 keep_dst 语义一致），记 skipped；
    - 与 register 同口径：scripts 只认顶层 *.py；assets 相对路径过 safe_asset_rel；
      上限 200 文件 / 单文件 5MB / 合计 20MB（目标已有资产也计入配额）；
    - 目标技能目录不存在时不新建（避免造出没有 skill.md 的孤儿目录），记 errors。
    """
    out: Dict[str, Any] = {"scripts": [], "assets": [], "skipped": [], "errors": []}
    if not dest.is_dir():
        out["errors"].append("目标技能目录不存在，跳过 payload 合并")
        return out
    scripts_src = root / "scripts"
    if scripts_src.is_dir():
        for f in sorted(scripts_src.glob("*.py")):
            if not f.is_file() or f.is_symlink() or f.name.startswith("."):
                continue
            target = dest / "scripts" / f.name
            if target.exists():
                out["skipped"].append("scripts/" + f.name)
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, target)
                out["scripts"].append(f.name)
            except OSError as exc:  # noqa: PERF203 单个文件失败不影响其余
                out["errors"].append("scripts/%s: %s" % (f.name, type(exc).__name__))
    assets_src = root / "assets"
    if assets_src.is_dir():
        assets_dest = dest / "assets"
        count = 0
        total = 0
        existing_rels = set()
        if assets_dest.is_dir():
            for p in sorted(assets_dest.rglob("*")):
                if not p.is_file() or p.is_symlink():
                    continue
                existing_rels.add(p.relative_to(assets_dest).as_posix())
                count += 1
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        for f in sorted(assets_src.rglob("*")):
            if not f.is_file() or f.is_symlink():
                continue
            rel = f.relative_to(assets_src).as_posix()
            safe = drafts_mod.safe_asset_rel(rel)
            if not safe:
                out["skipped"].append("assets/" + rel + "（路径不合法）")
                continue
            if safe in existing_rels:
                out["skipped"].append("assets/" + safe)
                continue
            if count >= _MAX_ASSET_FILES:
                out["errors"].append("assets 文件数已达上限 %d，跳过剩余" % _MAX_ASSET_FILES)
                break
            try:
                size = f.stat().st_size
            except OSError:
                continue
            if size > _MAX_ASSET_FILE_BYTES:
                out["skipped"].append("assets/" + safe + "（>5MB）")
                continue
            if total + size > _MAX_ASSET_TOTAL_BYTES:
                out["errors"].append("assets 合计已达 20MB 上限，跳过剩余")
                break
            target = assets_dest / Path(*safe.split("/"))
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, target)
                count += 1
                total += size
                out["assets"].append(safe)
            except OSError as exc:  # noqa: PERF203
                out["errors"].append("assets/%s: %s" % (safe, type(exc).__name__))
    return out


def register_skill(root: Path, manifest: Dict[str, Any], *, enable: bool = False) -> Dict[str, Any]:
    """技能草稿 → 文件轨 + 主轨（走 backfill_file_track，不手写 JSON 台账）。"""
    sid = _skill_id(manifest)
    src_md = root / "SKILL.md"
    if not src_md.is_file():
        raise RegisterError("草稿里没有 SKILL.md，无法登记为技能")
    text = src_md.read_text(encoding="utf-8", errors="replace")
    if enable:
        text = _patch_front_matter(text)

    dest = SKILLS_REPO / sid
    dest.mkdir(parents=True, exist_ok=True)
    # 【必须是小写 skill.md】文件轨的唯一契约是 `data/skills_repo/<id>/skill.md`
    # （见 agent/skills_mgmt/file_store.py::_SKILL_MD，以及 capability_cards / layered /
    # service.backfill_file_track 里成片的 `dir / "skill.md"`）。此前这里写的是
    # `SKILL.md`：Windows 大小写不敏感 ⇒ 本机一切正常，Linux（CI / 容器）上
    # 该技能对文件轨完全不可见（不入清单、不出能力卡、backfill 找不到）。
    # 2026-11-07 实测：chart-visualization 就是这样只在本机"存在"的。
    (dest / "skill.md").write_text(text, encoding="utf-8")
    card = root / "CARD.md"
    if card.is_file():
        shutil.copyfile(card, dest / "CARD.md")
    payload = _copy_skill_payload(root, dest)

    backfilled: Dict[str, Any] = {}
    try:
        from agent.skills_mgmt import SkillsMgmtService
        svc = SkillsMgmtService()
        backfilled = svc.backfill_file_track(dry_run=False) or {}
    except Exception as exc:  # noqa: BLE001 主轨补登记失败要如实说，但文件轨已落盘
        logger.warning("[register] 主轨补登记失败 skill=%s: %s", sid, exc)
        raise RegisterError("文件轨已写入，但主轨登记失败（" + type(exc).__name__
                            + "，详见服务日志）") from exc
    # 【2026-12-19】写盘走新建 service（读盘最新），但 GET /api/skills-mgmt 走
    # get_skills_mgmt_service() 单例（SkillStore._cache 是进程内缓存）⇒ 不重置的话，
    # 已加载过列表的进程看不到刚登记/启用的技能（实测 文件轨 104/主轨 108，API 仍 68）。
    try:
        from agent.state_manager import reset_skills_mgmt_service
        reset_skills_mgmt_service()
    except Exception:  # noqa: BLE001 清缓存失败不影响登记结果（下一次读盘仍正确）
        logger.debug("[register] 重置技能管理单例失败（忽略） skill=%s", sid)
    return {"form": "skill", "skill_id": sid, "target": str(dest),
            "enabled": bool(enable), "backfill": backfilled,
            "scripts": payload["scripts"], "assets": payload["assets"]}


def _snapshot_files(paths: List[Path]) -> Dict[Path, Optional[bytes]]:
    """记录一组文件的旧内容（不存在记 None），供登记失败时回滚。"""
    snap: Dict[Path, Optional[bytes]] = {}
    for p in paths:
        try:
            snap[p] = p.read_bytes() if p.exists() else None
        except OSError:
            snap[p] = None
    return snap


def _restore_files(snapshot: Dict[Path, Optional[bytes]]) -> None:
    """把 `_snapshot_files` 记录的文件恢复原状（None = 原本不存在，删除）。"""
    for p, old in snapshot.items():
        try:
            if old is None:
                p.unlink(missing_ok=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(old)
        except OSError as exc:  # noqa: BLE001 回滚失败只告警，不能盖住原始登记错误
            logger.warning("[register] 回滚文件失败 %s: %s", p, exc)


def register_tool(root: Path, manifest: Dict[str, Any], *, enable: bool = False) -> Dict[str, Any]:
    """工具草稿 → 动态工具目录 + 治理 YAML + 单测；过验证门后进台账。"""
    py_files = sorted((root / "agent" / "tools").glob("*.py")) if (root / "agent" / "tools").is_dir() else []
    yaml_files = sorted((root / "data" / "tool_definitions").glob("*.yaml")) if (root / "data" / "tool_definitions").is_dir() else []
    if not py_files or not yaml_files:
        raise RegisterError("工具草稿缺 agent/tools/*.py 或 data/tool_definitions/*.yaml（先点「AI 实现」）")
    src_py, src_yaml = py_files[0], yaml_files[0]
    declared = yaml.safe_load(src_yaml.read_text(encoding="utf-8", errors="replace")) or {}
    name = str(declared.get("name") or src_py.stem).strip()
    if not name or "/" in name or "\\" in name:
        raise RegisterError("工具名不合法：" + repr(name))

    CUSTOM_TOOLS.mkdir(parents=True, exist_ok=True)
    dest_py = CUSTOM_TOOLS / (name + ".py")
    dest_yaml = TOOL_DEFS / (name + ".yaml")
    tests = sorted((root / "tests" / "unit").glob("test_*.py")) if (root / "tests" / "unit").is_dir() else []
    dest_test = TESTS_DIR / tests[0].name if tests else None

    # 【2026-12-25】验证门不过 / 模块写不出来时**回滚**刚拷进加载目录的三个文件，
    # 否则被拒的骨架会留在 agent/tools/custom/、data/tool_definitions/、tests/unit/
    # （QuickNote c2b8e60b 实测：登记被拒后留下 skill_creator 三个文件，下次
    # 重跑盘点/测试时多出一个跑不起来的工具）。已有同名文件则恢复原内容。
    _backup = _snapshot_files([p for p in (dest_py, dest_yaml, dest_test) if p is not None])
    try:
        shutil.copyfile(src_py, dest_py)

        declared["enabled"] = bool(enable)
        if not enable:
            declared.setdefault("enabled", False)
        dest_yaml.parent.mkdir(parents=True, exist_ok=True)
        dest_yaml.write_text(
            yaml.safe_dump(declared, allow_unicode=True, sort_keys=False), encoding="utf-8")

        if dest_test is not None:
            TESTS_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tests[0], dest_test)

        added_shim = _ensure_register_all(dest_py, name, str(declared.get("description") or ""))
        code = dest_py.read_text(encoding="utf-8", errors="replace")
        from agent.tools import persistence
        ok = persistence.persist_dynamic_tool(
            name,
            str(declared.get("description") or ""),
            (declared.get("schema") or None),
            source="ingestion:" + str(manifest.get("draft_id") or ""),
            module_path=str(dest_py),
            plane=str(declared.get("plane") or persistence.DEFAULT_PLANE),
            effect=str(declared.get("effect") or persistence.DEFAULT_EFFECT),
            risk=str(declared.get("risk") or persistence.DEFAULT_RISK),
            category=str(declared.get("category") or "custom"),
            code=code,
        )
        if not ok:
            # 把验证门的具体原因带回来（此前只说「详见服务日志」，用户无从判断是骨架未实现
            # 还是代码有错）。persist_dynamic_tool 被拒时会把 reason 记进台账 rejected。
            reason = ""
            try:
                reason = str(((persistence._read_ledger().get("rejected") or {}).get(name) or {}).get("reason") or "")
            except Exception:  # noqa: BLE001 读不到原因不影响拒绝
                reason = ""
            msg = "工具未通过验证门（导入/调用探针失败），已拒绝登记"
            if reason:
                msg += "：" + reason[:200]
            msg += "；详见服务日志"
            raise RegisterError(msg)
    except Exception:
        _restore_files(_backup)
        raise
    loaded = 0
    try:
        loaded = int(persistence.load_dynamic_tools() or 0)
    except Exception as exc:  # noqa: BLE001 运行时加载失败不回滚文件（重启即加载）
        logger.warning("[register] 运行时加载动态工具失败: %s", exc)

    # 【回读校验】台账/文件写成功 ≠ 注册表里有它。2026-11-07 实测过一条"registered 但
    # 工具根本不在 /api/tools/config"的错账（模块没进 custom/、也没 register_all）——
    # 队列据此显示「去工具页启用」，点过去必然是「未找到工具」。所以这里必须回读：
    registered = False
    try:
        from agent import tools as _tools
        registered = name in getattr(_tools, "_registry", {})
    except Exception as exc:  # noqa: BLE001
        logger.warning("[register] 回读注册表失败 tool=%s: %s", name, exc)
    if not registered:
        raise RegisterError(
            "工具文件已写入 agent/tools/custom/，但回读注册表里没有它（未真正可调用）"
            "；请检查模块能否导入、是否导出 register_all、依赖是否齐备"
        )
    return {"form": "tool", "tool_name": name, "target": str(dest_py),
            "test_file": str(dest_test) if dest_test else "", "enabled": bool(enable),
            "register_all_added": added_shim, "loaded": loaded}


def _ensure_register_all(path: Path, name: str, description: str) -> bool:
    """给拷贝过去的动态工具补一个 `register_all`（返回是否补了）。

    【为什么必须】`persistence.load_dynamic_tools()` 逐个 import 后只认 `register_all()`
    （见其 docstring：「每个 agent/tools/custom/**/*.py 都应导出 register_all」）。
    AI 实现产出的是 `TOOL_SCHEMA` + 函数，没有这个壳 ⇒ 加载器直接跳过，
    结果是**台账里有、注册表里没有**：`/api/tools/config` 数不到它，模型也调不到。
    （2026-11-07 实测：登记成功、审批闸也拦得住，但 config 里始终不出现。）
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    if "def register_all" in text:
        return False
    handler = name if ("def %s(" % name) in text else ""
    if not handler:
        m = re.search(r"^def ([A-Za-z_][A-Za-z0-9_]*)\(", text, re.M)
        handler = m.group(1) if m else ""
    if not handler:
        raise RegisterError("工具模块里找不到可注册的处理函数（先「AI 实现」）")
    safe_desc = description.replace("\\", " ").replace('"', "'")[:200]
    shim = (
        "\n\n"
        "def register_all(dl=None):  # noqa: ARG001 动态加载器契约\n"
        '    """把本模块注册进全局注册表（persistence.load_dynamic_tools 要求导出本函数）。"""\n'
        "    from agent import tools as _tools\n"
        "    _tools.register_dynamic(\n"
        '        "{name}", "{desc}",\n'
        "        handler={handler}, schema=TOOL_SCHEMA,\n"
        '        source="generated", source_id="ingestion_{name}",\n'
        "    )\n"
    ).format(name=name, desc=safe_desc, handler=handler)
    path.write_text(text + shim, encoding="utf-8")
    return True

def register_workflow(root: Path, manifest: Dict[str, Any], *, enable: bool = False) -> Dict[str, Any]:
    """工作流草稿 → data/learned_workflows.json（必须已绑定步骤）。"""
    wf_path = drafts_mod._workflow_file(root)  # noqa: SLF001 同包内共用解析
    if wf_path is None:
        raise RegisterError("草稿里没有 workflows/*.json")
    raw = json.loads(wf_path.read_text(encoding="utf-8", errors="replace"))
    steps = raw.get("steps") or []
    if not steps:
        raise RegisterError("工作流草稿 0 步，不能登记（先补步骤或改用技能形态）")

    # 【工具步 vs LLM 步】没绑到工具的步骤**不是废步**：它们本来就是「需要判断的步骤」
    # （读 diff、看方案是否合理…），云枢的工作流模型支持 need_llm=True + prompt_template。
    # 登记时把它们就地补成 LLM 步（prompt 用**原描述原文**，不编造），并如实回报两类步数；
    # 这样「绑上 8 步、剩 11 步靠模型判断」的工作流才登记得进去、也跑得起来。
    tool_steps = llm_steps = 0
    for s in steps:
        if str(s.get("tool_name") or "").strip():
            tool_steps += 1
            continue
        if s.get("need_llm") and str(s.get("prompt_template") or "").strip():
            llm_steps += 1
            continue
        prompt = str(s.get("description") or s.get("action") or "").strip()
        if not prompt:
            raise RegisterError("步骤 %s 既没绑工具也没描述，无法登记" % s.get("step_id"))
        s["need_llm"] = True
        s["prompt_template"] = prompt
        llm_steps += 1

    from agent.workflow_learning.models import LearnedWorkflow, WorkflowStep, WorkflowStatus
    from agent.workflow_learning.repository import WorkflowRepository

    # 模板 Owner：来源技能可追溯时记 `skill:<id>`，否则归 `ingestion`。空 owner 会让治理报告
    # 一直报 owner_unassigned（2026-12-27 实测 3 个 active 已启用工作流均缺 owner）。
    _skill_id = str(manifest.get("skill_id") or "").strip()
    _owner = ("skill:" + _skill_id) if _skill_id else "ingestion"
    wf = LearnedWorkflow(
        id=str(raw.get("id") or manifest.get("skill_id") or "").strip(),
        name=str(raw.get("name") or "").strip() or str(manifest.get("skill_name") or ""),
        description=str(raw.get("description") or ""),
        task_signature=str(raw.get("task_signature") or raw.get("id") or ""),
        trigger_patterns=[str(x) for x in (raw.get("trigger_patterns") or [])],
        steps=[WorkflowStep(**s) for s in steps],
        enabled=bool(enable),
        status=WorkflowStatus.ACTIVE if enable else WorkflowStatus.DRAFT,
        # 有 LLM 步就必须声明 hybrid（模型里 toolchain 禁含 need_llm 步骤）；这条校验
        # 是模型自己抛的，不靠调用方记得 —— 这里只按实际步型如实声明。
        workflow_type="hybrid" if llm_steps else "toolchain",
        owner=_owner,
        tags=["ingestion", "ingested"],
    )
    repo = WorkflowRepository()
    repo.upsert(wf)
    # 【2026-12-25】写盘用新建 repo，但运行中的工作流学习服务单例自带
    # WorkflowRepository._cache（进程内）：不刷新的话，工作流页 GET
    # /api/workflow-learning/workflows 看不到刚登记的条目（实测磁盘 18 条、
    # API 仍 16 条，Owner 报「登记成工作流后去工作流页找不到」）。
    # 只让单例重载仓库并重建索引，不重建服务（不丢已注入的执行器）。
    try:
        from agent.state_manager import refresh_workflow_learning_service
        refresh_workflow_learning_service()
    except Exception as exc:  # noqa: BLE001 刷新失败不影响登记（下次重启即最新）
        logger.debug("[register] 刷新工作流学习服务缓存失败（忽略）: %s", exc)
    return {"form": "workflow", "workflow_id": wf.id, "steps": len(steps),
            "tool_steps": tool_steps, "llm_steps": llm_steps,
            "target": "data/learned_workflows.json", "enabled": bool(enable)}


_HANDLERS = {"skill": register_skill, "tool": register_tool, "workflow": register_workflow}


def register_draft(draft_id: str, *, enable: bool = False,
                   draft_dir: Optional[Any] = None) -> Dict[str, Any]:
    """按 manifest.form 分派；返回登记结果（HTTP 层直接回给前端）。"""
    data = drafts_mod.load_manifest(draft_id, draft_dir=draft_dir)
    root, manifest = data["root"], data["manifest"]
    sec = manifest.get("security") or {}
    if isinstance(sec, dict) and sec.get("blocked"):
        raise RegisterError("安全体检有 critical 项：先修安全项，再登记/启用（详见草稿 manifest.security）")
    form = str(manifest.get("form") or "").strip().lower()
    handler = _HANDLERS.get(form)
    if handler is None:
        raise RegisterError("未知草稿形态：" + repr(form))
    result = handler(root, manifest, enable=enable)
    manifest["status"] = "registered"
    manifest["registered_at"] = drafts_mod._now_iso()  # noqa: SLF001 同包
    manifest["enabled"] = bool(enable)
    manifest["registered"] = result
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result




def merge_draft(draft_id: str, *, target_id: str = "", draft_dir: Optional[Any] = None) -> Dict[str, Any]:
    """把 skill 草稿合并进既有技能（草稿评审的「合并到建议目标」）。

    S5 后能力获取只出草稿 ⇒ preview 的 merge 建议必须有可执行口。做法：
      1) 草稿还未登记 → 先 register_draft(enable=False)（register_skill 的 backfill 让主轨有 src 记录）；
      2) SkillsMgmtService().merge_duplicate_skills(src, target, strategy="keep_dst") —— keep_dst
         保证并入「建议目标」，不会因 auto 比较 status/usage 反过来把目标并走；
      3) cleanup.remove_skill_everywhere(svc, src) 清掉被并方的文件轨（store.merge_skills 只改主轨）；
      4) manifest.status = "merged"（merged_into / merged_at / merged_result）。
    """
    data = drafts_mod.load_manifest(draft_id, draft_dir=draft_dir)
    root = data["root"]
    manifest = data["manifest"]
    if str(manifest.get("form") or "").strip().lower() != "skill":
        raise RegisterError("只有 skill 草稿可以合并（tool / workflow 不支持合并）")
    if str(manifest.get("status") or "") == "merged":
        raise RegisterError("该草稿已合并到 %s" % (manifest.get("merged_into") or "?"))
    conv = manifest.get("conversion") or {}
    target = str(target_id or (conv.get("target_id") if isinstance(conv, dict) else "") or "").strip()
    if not target:
        raise RegisterError("没有合并目标：请显式给 target_id，或先看 preview 的 merge_suggestion")
    src_id = _skill_id(manifest)
    if target == src_id:
        raise RegisterError("合并目标不能是草稿自己的 skill_id")
    sec = manifest.get("security") or {}
    if isinstance(sec, dict) and sec.get("blocked"):
        raise RegisterError("安全体检有 critical 项：不能合并（先修安全项）")

    # ① 草稿还没登记 → 登记（不启用），主轨 backfill 后才有 src 记录可合并
    if str(manifest.get("status") or "") == "draft":
        register_draft(draft_id, enable=False, draft_dir=draft_dir)
        manifest = drafts_mod.load_manifest(draft_id, draft_dir=draft_dir)["manifest"]

    # ② 合并（keep_dst：保留目标，把草稿并进去）
    from agent.skills_mgmt.service import SkillsMgmtService
    svc = SkillsMgmtService()
    try:
        merged = svc.merge_duplicate_skills(src_id, target, strategy="keep_dst")
    except Exception as exc:  # noqa: BLE001 目标不存在 / 合并失败都如实说
        raise RegisterError("合并失败：%s: %s" % (type(exc).__name__, exc)) from exc
    if not isinstance(merged, dict):
        merged = {}
    merged_id = str(merged.get("merged_id") or target)

    # 【2026-12-22】草稿随附 payload（scripts/*.py + assets/**）也要并进目标（keep_dst 只补缺）：
    # cleanup 会清掉 src 文件轨，不先搬就丢。老草稿没有这两个目录 ⇒ 不尝试、不报错。
    payload: Dict[str, Any] = {"scripts": [], "assets": [], "skipped": [], "errors": []}
    if (root / "scripts").is_dir() or (root / "assets").is_dir():
        if (not merged_id or "/" in merged_id or "\\" in merged_id
                or merged_id in (".", "..")):
            payload["errors"].append("合并结果 merged_id 不合法，跳过 payload 合并")
        else:
            try:
                payload = _merge_skill_payload(root, SKILLS_REPO / merged_id)
            except Exception as exc:  # noqa: BLE001 主轨已合并成功，payload 失败只记不抛
                payload["errors"].append("%s: %s" % (type(exc).__name__, exc))
                logger.warning("[register] 合并 payload 到 %s 失败: %s", merged_id, exc)

    # ③ 清被并方文件轨（merge_skills 只改主轨，不清 skills_repo/<src>）
    cleanup_error = ""
    try:
        from agent.skills_mgmt.cleanup import remove_skill_everywhere
        remove_skill_everywhere(svc, src_id)
    except Exception as exc:  # noqa: BLE001 主轨已合并成功，清文件轨失败只记不抛出
        cleanup_error = "%s: %s" % (type(exc).__name__, exc)
        logger.warning("[register] 合并后清 %s 文件轨失败: %s", src_id, exc)

    manifest["status"] = "merged"
    manifest["enabled"] = False
    manifest["merged_into"] = merged_id
    manifest["merged_at"] = drafts_mod._now_iso()  # noqa: SLF001 同包
    manifest["merged_result"] = {
        "removed_id": src_id, "merged_fields": list(merged.get("merged_fields") or []),
        "version_added": merged.get("version_added"),
        "cleanup_error": cleanup_error,
        "scripts": list(payload["scripts"]), "assets": list(payload["assets"]),
        "payload_skipped": list(payload["skipped"]), "payload_errors": list(payload["errors"]),
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    try:
        from agent.state_manager import reset_skills_mgmt_service
        reset_skills_mgmt_service()
    except Exception:  # noqa: BLE001 清缓存失败不影响合并结果
        pass

    return {"form": "skill", "merged": True, "merged_into": merged_id,
            "removed_id": src_id, "merged_fields": list(merged.get("merged_fields") or []),
            "version_added": merged.get("version_added"),
            "cleanup_error": cleanup_error,
            "scripts": list(payload["scripts"]), "assets": list(payload["assets"]),
            "payload_skipped": list(payload["skipped"]),
            "payload_errors": list(payload["errors"])}


__all__ = ["RegisterError", "register_draft", "merge_draft"]
