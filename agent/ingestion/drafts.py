"""P4 代码工具/工作流骨架草稿（不自动启用）

用途：当用户显式选择 form=tool / form=workflow 时，把吞噬得到的技能
落成本地可审阅的 PR 草稿目录：

    data/ingestion/drafts/<draft_id>/
        manifest.json
        README.md
        agent/tools/<name>.py             # tool 骨架
        data/tool_definitions/<name>.yaml # tool 声明
        tests/unit/test_<name>.py
        workflows/<id>.json               # workflow 骨架

**边界**：只写草稿目录，绝不写真实的 agent/tools / data/tool_definitions /
tests/，也不注册/启用任何工具；所有产物 status=draft、enabled=false。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import yaml

from .adapters.base import slugify
from .models import IngestPlan, InvalidSource, NormalizedSkill
from .step_binding import step_is_bound

DEFAULT_DRAFT_DIR = Path(__file__).resolve().parents[2] / "data" / "ingestion" / "drafts"
_STEP_RE = re.compile(r"^(?:\d+[.、)]|[-*])\s+(.+)$")
_PY_KEYWORDS = {
    "False", "None", "True", "and", "as", "assert", "async", "await", "break",
    "class", "continue", "def", "del", "elif", "else", "except", "finally",
    "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
    "not", "or", "pass", "raise", "return", "try", "while", "with", "yield",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().replace(microsecond=0).isoformat()


def draft_id_for(plan_id: str, form: str) -> str:
    return "ing_" + hashlib.sha256(f"{plan_id}|{form}".encode("utf-8")).hexdigest()[:16]


def _tool_name(skill: NormalizedSkill) -> str:
    base = (slugify(skill.id) or "ingested_tool").replace("-", "_")
    if base in _PY_KEYWORDS or not base[0].isalpha():
        base = "t_" + base
    return base


def _extract_steps(body: str) -> List[str]:
    lines = str(body or "").splitlines()
    steps: List[str] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            title = stripped.lstrip("#").strip().lower()
            in_section = title in ("步骤", "steps", "执行步骤", "workflow")
            continue
        if in_section:
            match = _STEP_RE.match(stripped)
            if match:
                steps.append(match.group(1).strip())
    if not steps:
        for line in lines:
            match = re.match(r"^\s*\d+[.、)]\s+(.+)$", line)
            if match:
                steps.append(match.group(1).strip())
    return steps[:20]


def _tool_schema(skill: NormalizedSkill) -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "input": {"type": "string", "description": "工具输入；具体参数待人工补全"},
        },
        "required": [],
        "additionalProperties": True,
        "description": skill.description or skill.name,
    }


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


# ── 2026-12-21 增强：技能草稿随附 scripts/ 与 assets/ ─────────────────────
_DRAFT_SCRIPTS_DIR = "scripts"
_DRAFT_ASSETS_DIR = "assets"


def safe_asset_rel(rel: Any) -> str:
    """资产相对路径归一成 posix；绝对路径 / 空段 / '.' / '..' / 盘符返回 ""。"""
    text = str(rel if rel is not None else "").replace("\\", "/").strip()
    if not text or "\x00" in text or text.startswith("/"):
        return ""
    parts = text.split("/")
    if ":" in parts[0] or any(p in ("", ".", "..") for p in parts):
        return ""
    return "/".join(parts)


def _write_skill_payload(root: Path, skill: NormalizedSkill) -> List[str]:
    """把来源的 scripts/*.py 与资产层（references/examples/assets、scripts 非 .py、顶层说明）
    按 skills_repo 的最终布局写进草稿：scripts/（可执行）与 assets/（只存不执行）。

    此前 write_skill_draft 只写 SKILL.md / CARD.md / README.md / manifest.json，
    ZIP/URL 来源的脚本与 references 全部丢失（登记后技能只剩 markdown）。
    这里只复制 plan 里已经由适配器收集好的内容（不重新读源、不执行）。
    """
    written: List[str] = []
    for name, text in sorted((getattr(skill, "scripts", None) or {}).items()):
        safe = Path(str(name)).name
        if not safe or safe.startswith(".") or not safe.lower().endswith(".py"):
            continue
        target = root / _DRAFT_SCRIPTS_DIR / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(str(text).encode("utf-8"))
        written.append(f"{_DRAFT_SCRIPTS_DIR}/{safe}")
    for rel, data in sorted((getattr(skill, "assets", None) or {}).items()):
        safe = safe_asset_rel(rel)
        if not safe or not isinstance(data, (bytes, bytearray)):
            continue
        target = root / _DRAFT_ASSETS_DIR / Path(*safe.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bytes(data))
        written.append(f"{_DRAFT_ASSETS_DIR}/{safe}")
    return written


def _manifest(draft_id: str, form: str, plan: IngestPlan, skill: NormalizedSkill,
              files: List[str], warnings: List[str]) -> Dict[str, Any]:
    return {
        "schema_version": 1,
        "draft_id": draft_id,
        "form": form,
        "status": "draft",
        "enabled": False,
        "plan_id": plan.plan_id,
        "source_ref": plan.source_ref,
        "adapter": plan.adapter,
        "skill_id": skill.id,
        "skill_name": skill.name,
        "created_at": _now_iso(),
        "files": files,
        "warnings": warnings,
        "security": plan.security or {},
        "conversion": plan.conversion or {},
        "capability_card": plan.capability_card or {},
        "review": (
            ["人工审阅 SKILL.md / CARD.md（内容是否可内化）",
             "补测试并跑通",
             "按需登记到技能库（转化队列 → 登记）",
             "走审批后再启用（本页不自动注册）"]
            if form == "skill" else
            ["人工补全实现/步骤绑定与参数 schema",
             "补测试并跑通",
             "按需登记到 tool_definitions / workflow 加载目录",
             "走审批后再启用（P4 不自动注册）"]
        ),
    }


def _readme(draft_id: str, form: str, plan: IngestPlan, skill: NormalizedSkill,
            warnings: List[str]) -> str:
    lines = [
        "# 吞噬草稿 " + draft_id,
        "",
        "- 形态：" + form,
        "- 来源：" + plan.source_ref,
        "- 技能 id：" + skill.id,
        "- 计划 id：" + plan.plan_id,
        "",
        "## 说明",
        "",
        skill.description or "（来源未提供说明）",
        "",
        "## 审阅步骤",
        "",
        "1. 补全实现/步骤绑定与参数 schema。",
        "2. 补测试并跑通。",
        "3. 按需登记到真实加载目录（本目录不会被自动加载）。",
        "4. 走审批后再启用。",
        "",
    ]
    if warnings:
        lines.extend(["## 警告", ""] + ["- " + w for w in warnings] + [""])
    return "\n".join(lines)


def _copy_source_scripts(root: Path, plan: IngestPlan) -> List[str]:
    """把来源目录的 scripts/* 复制进草稿的 source/scripts/（只读来源、只写隔离区）。

    Why：tool 骨架只有签名，没有实现材料；来源脚本（.sh/.py）才是人类的实现依据。
    复制不是执行，也不改变"未实现/未启用"的判定。
    """
    ref = str(getattr(plan, "source_ref", "") or "")
    if not ref.startswith("path:"):
        return []
    src = Path(ref[5:].strip()) / "scripts"
    if not src.is_dir():
        return []
    out: List[str] = []
    for f in sorted(src.glob("*")):
        if not f.is_file():
            continue
        dst = root / "source" / "scripts" / f.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
        out.append(f"source/scripts/{f.name}")
    return out


def write_tool_draft(skill: NormalizedSkill, plan: IngestPlan, *,
                     draft_dir: Any = None) -> Dict[str, Any]:
    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    did = draft_id_for(plan.plan_id, "tool")
    root = base / did
    name = _tool_name(skill)
    schema = _tool_schema(skill)
    description = skill.description or skill.name

    # 【2026-12-25】TOOL_SCHEMA 必须写成 **Python 字面量**：此前用 json.dumps 拼进源码，
    # schema 的 additionalProperties: true 会生成小写 true ⇒ 生成的模块一导入就
    # NameError: name 'true' is not defined，登记时被验证门拒绝（QuickNote c2b8e60b：
    # 技能转工具后登记失败）。repr() 产出 True/False/None 与带引号的键，是合法 Python。
    # 同时不再对整段源码做 replace 展开转义换行（会把字符串里的转义换行也展开），
    # 各段直接写真实换行。
    tool_py = (
        '"""由吞噬 P4 生成的工具骨架（未启用）。\n\n' + description[:500].replace('"""', "'''") + '\n"""\n\n'
        "from __future__ import annotations\n\n"
        "from typing import Any, Dict\n\n"
        f"TOOL_NAME = {name!r}\n"
        "TOOL_SCHEMA: Dict[str, Any] = " + repr(schema) + "\n\n\n"
        f"def {name}(**kwargs: Any) -> Dict[str, Any]:\n"
        '    """' + description[:300].replace('"""', "'''") + '"""\n'
        '    raise NotImplementedError("吞噬 P4 工具骨架：请人工实现、补测试并通过审批后启用")\n'
    )

    tool_yaml = {
        "name": name,
        "category": "custom",
        "description": description,
        "deprecated": False,
        "version": "0.1.0",
        "location": "local",
        "plane": "act",
        "effect": "write",
        "risk": "medium",
        "tool_type": "tool",
        "llm_callable": True,
        "callable_mode": "auto",
        "permission_level": "restricted",
        "sandbox_allowed": False,
        "tags": ["ingested", "draft"],
        "status": "draft",
        "enabled": False,
        "schema": schema,
    }
    # 注意：这里是真正的换行（"\n"），不是字面量 "\\n"。
    # 2026-10-26 修复：此前用成了 "\\n"，生成的测试文件是一行且 py_compile 直接 SyntaxError。
    test_py = (
        "import pytest\n"
        f"from agent.tools.{name} import {name}, TOOL_SCHEMA\n\n\n"
        "def test_tool_schema_is_object():\n"
        "    assert TOOL_SCHEMA.get('type') == 'object'\n\n\n"
        "@pytest.mark.skip(reason='P4 skeleton: implement behavior before enabling')\n"
        "def test_tool_behavior():\n"
        f"    assert {name}() is not None\n"
    )

    files = [
        "manifest.json",
        "README.md",
        f"agent/tools/{name}.py",
        f"data/tool_definitions/{name}.yaml",
        f"tests/unit/test_{name}.py",
    ]
    warnings = [
        "工具骨架未实现：调用会抛 NotImplementedError",
        "本目录不会被工具加载器扫描；启用前必须人工实现/测试/审批",
    ]
    copied = _copy_source_scripts(root, plan)
    if copied:
        files.extend(copied)
        warnings.append("来源 scripts 已复制到 source/scripts/（供实现时参考/包装；不会自动执行）")
    _write(root / f"agent/tools/{name}.py", tool_py)
    _write(root / f"data/tool_definitions/{name}.yaml",
           yaml.safe_dump(tool_yaml, allow_unicode=True, sort_keys=False))
    _write(root / f"tests/unit/test_{name}.py", test_py)
    _write(root / "README.md", _readme(did, "tool", plan, skill, warnings))
    _write(root / "manifest.json",
           json.dumps(_manifest(did, "tool", plan, skill, files, warnings),
                      ensure_ascii=False, indent=2) + "\n")
    return {"draft_id": did, "draft_dir": str(root), "form": "tool",
            "files": files, "warnings": warnings}


def write_workflow_draft(skill: NormalizedSkill, plan: IngestPlan, *,
                         draft_dir: Any = None) -> Dict[str, Any]:
    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    did = draft_id_for(plan.plan_id, "workflow")
    root = base / did
    steps = _extract_steps(skill.body)
    if not steps:
        # 【2026-11-07 实测】来源可能**根本没有步骤**（如 trae/document-skill：正文只有
        # "When to Run" + 一句"仅用于技能搜索展示，无执行命令"）。这种来源产出 0 步骨架
        # 一定是死草稿（requires_binding=true、不能执行），以前只是写个 warning 照样落盘，
        # 用户拿着一个"生成成功"的空工作流无从下手 ⇒ 改为**当场拒绝**并给替代形态。
        raise InvalidSource(
            "该来源没有可抽取的编号步骤（0 步），不能生成工作流草稿",
            detail="工作流需要 ≥3 步且每步能绑到云枢工具。请改用 form=skill 吸收；"
                   "或先在来源正文里补编号步骤（1. / 2. ...）后重新预览。",
        )
    warnings: List[str] = []
    if len(steps) < 3:
        warnings.append(f"正文只提取到 {len(steps)} 个编号步骤（建议 ≥3）；需人工补全步骤")
    workflow = {
        "id": (slugify(skill.id) or did) + "-workflow",
        "name": skill.name,
        "description": skill.description or skill.name,
        "version": "0.1.0",
        "status": "draft",
        "enabled": False,
        "source": "ingestion",
        "source_ref": plan.source_ref,
        "plan_id": plan.plan_id,
        "requires_binding": True,
        "trigger_patterns": [skill.name],
        "steps": [
            {
                "step_id": f"step_{i}",
                "description": text,
                "tool_name": "",
                "params_template": {},
                "output_key": f"step_{i}_output",
                "need_llm": False,
                "timeout_ms": 30000,
            }
            for i, text in enumerate(steps, start=1)
        ],
    }
    warnings.extend([
        f"草稿只是骨架：{len(steps)} 个步骤的 tool_name / params_template 都是空的"
        "（requires_binding=true），不能直接执行。",
        f"下一步：编辑 workflows/{workflow['id']}.json，给每步填 tool_name 与 params_template"
        "（可引用上一步的 output_key），补测试跑通后再登记到工作流加载目录。",
        "本目录（data/ingestion/drafts/）不会被任何加载器扫描：不登记就不会出现在技能/工作流列表里。",
    ])
    files = ["manifest.json", "README.md", f"workflows/{workflow['id']}.json"]
    _write(root / f"workflows/{workflow['id']}.json",
           json.dumps(workflow, ensure_ascii=False, indent=2) + "\n")
    _write(root / "README.md", _readme(did, "workflow", plan, skill, warnings))
    _write(root / "manifest.json",
           json.dumps(_manifest(did, "workflow", plan, skill, files, warnings),
                      ensure_ascii=False, indent=2) + "\n")
    return {"draft_id": did, "draft_dir": str(root), "form": "workflow",
            "files": files, "warnings": warnings,
            "workflow": workflow}


def _yaml_scalar(value: object) -> str:
    """把值写成 YAML 双引号标量（转义 \\ 与 \"、折掉换行）

    【为什么必须加引号（2026-12-05 实伤）】原先直写 `description: {文本}`：描述里出现
    `": "`（如 `Use when: (1) ...`）时整段 front matter **非法** ⇒ 解析器报 ScannerError、
    文件轨索引跳过该技能 ⇒ 双轨报「孤儿」、能力卡里也看不到它。
    实例：data/skills_repo/self-improving-agent/skill.md。
    """
    text = str(value if value is not None else "")
    text = (text.replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", " ").replace("\r", " "))
    return '"' + text + '"'


def _skill_front_matter(skill: NormalizedSkill) -> str:
    """SKILL.md 的 front matter（9 个必填键齐全；status=draft / enabled=false）"""
    tags = ", ".join(str(t) for t in (skill.tags or []) if str(t).strip())
    return (
        "---\n"
        f"id: {_yaml_scalar(skill.id)}\n"
        f"name: {_yaml_scalar(skill.name)}\n"
        f"description: {_yaml_scalar((skill.description or skill.name)[:200])}\n"
        f"author: {_yaml_scalar(skill.author or 'yunshu-ingestion')}\n"
        f"category: {_yaml_scalar(skill.category or 'custom')}\n"
        f"source: {_yaml_scalar(skill.source or 'ingestion')}\n"
        f"tags: [{tags}]\n"
        f"content_type: {_yaml_scalar(skill.content_type or 'markdown')}\n"
        "enabled: false\n"
        f"version: {_yaml_scalar(skill.version or '0.1.0')}\n"
        "status: draft\n"
        "---\n\n"
    )


def write_skill_draft(skill: NormalizedSkill, plan: IngestPlan, *,
                      draft_dir: Any = None) -> Dict[str, Any]:
    """技能草稿：只写隔离区（SKILL.md + CARD.md + manifest），**不注册、不启用**

    S5 口径：能力获取页只做「摄取 + 预览 + 生成草稿」；登记/启用统一进转化队列。
    所以技能形态也从"直接安装"改成"先落草稿"，安装走既有 intake / 队列动作。
    """
    from agent.skills_mgmt.transform.facets import extract_facets

    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    did = draft_id_for(plan.plan_id, "skill")
    root = base / did
    body = str(skill.body or "")
    skill_md = _skill_front_matter(skill) + body
    facets = extract_facets(skill_md)

    def _section(title: str, key: str) -> str:
        text = str(facets.get(key) or "").strip()
        return "## " + title + "\n\n" + (text or "（原文没有这一节）") + "\n\n"

    card_md = ("# " + (skill.name or skill.id) + "\n\n"
               + (skill.description or "（来源未提供说明）") + "\n\n"
               + _section("何时使用", "trigger") + _section("步骤", "steps")
               + _section("参数", "params") + _section("约束 / 反例", "guard")
               + _section("示例", "example"))

    warnings = [
        "本目录（data/ingestion/drafts/）不会被任何加载器扫描：不登记就不会出现在技能列表里。",
        "登记/启用请走「转化队列」：先人工审阅 CARD.md 与 SKILL.md，再按需登记。",
    ]
    files = ["manifest.json", "README.md", "SKILL.md", "CARD.md"]
    copied = _copy_source_scripts(root, plan)
    if copied:
        files.extend(copied)
        warnings.append("来源 scripts 已复制到 source/scripts/（供人工参考；不会自动执行）")
    payload = _write_skill_payload(root, skill)
    if payload:
        files.extend(payload)
        warnings.append("来源 scripts/*.py 与资产层已随草稿保存（scripts/ 可执行；assets/ 只存不执行；登记时随技能入库）")

    _write(root / "SKILL.md", skill_md)
    _write(root / "CARD.md", card_md)
    _write(root / "README.md", _readme(did, "skill", plan, skill, warnings))
    _write(root / "manifest.json",
           json.dumps(_manifest(did, "skill", plan, skill, files, warnings),
                      ensure_ascii=False, indent=2) + "\n")
    return {"draft_id": did, "draft_dir": str(root), "form": "skill",
            "files": files, "warnings": warnings}


def _compact_card(card: Any) -> Any:
    """列表返回的能力卡：assets.names 截前 30 个，避免响应过大。"""
    if not isinstance(card, dict):
        return None
    out = dict(card)
    assets = dict(out.get("assets") or {})
    names = list(assets.get("names") or [])
    assets["names"] = names[:30]
    assets["names_truncated"] = len(names) > 30
    out["assets"] = assets
    return out


def list_drafts(draft_dir: Any = None) -> List[Dict[str, Any]]:
    """列出隔离区里已生成的骨架草稿（只读 manifest，按 created_at 倒序）。

    为什么需要它：tool/workflow 草稿**不注册、不进技能队列**，用户生成后去「草稿评审」
    看不到任何东西（那里读的是 /api/skills-mgmt/queue），会误以为生成失败。
    这里把隔离区的真实内容摊开给界面，附带 warnings 与目录，避免"看不见 = 没生成"。
    """
    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    if not base.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        manifest_path = child / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict):
            continue
        bound = total = 0
        implemented = None
        if str(manifest.get("form") or "") == "tool":
            tool_dir = child / "agent" / "tools"
            try:
                implemented = False
                if tool_dir.is_dir():
                    for f in sorted(tool_dir.glob("*.py")):
                        if "NotImplementedError" not in f.read_text(encoding="utf-8", errors="replace"):
                            implemented = True
                            break
            except OSError:
                implemented = False
        wf_path = _workflow_file(child)
        if wf_path is not None:
            try:
                wf = json.loads(wf_path.read_text(encoding="utf-8"))
                steps = wf.get("steps") or []
                total = len(steps)
                # 「已落地」= 有工具 **或** 标了 need_llm（口径见 step_binding 模块文档）
                bound = sum(1 for s in steps if step_is_bound(s))
            except (OSError, ValueError):
                pass
        out.append({
            "draft_id": str(manifest.get("draft_id") or child.name),
            "bound_steps": bound,
            "total_steps": total,
            "implemented": implemented,
            "form": str(manifest.get("form") or ""),
            "status": str(manifest.get("status") or "draft"),
            "enabled": bool(manifest.get("enabled")),
            "skill_id": str(manifest.get("skill_id") or ""),
            "skill_name": str(manifest.get("skill_name") or ""),
            "plan_id": str(manifest.get("plan_id") or ""),
            "source_ref": str(manifest.get("source_ref") or ""),
            "created_at": str(manifest.get("created_at") or ""),
            "warnings": [str(w) for w in (manifest.get("warnings") or []) if str(w).strip()],
            "files": [str(f) for f in (manifest.get("files") or [])],
            "security": manifest.get("security") or None,
            "conversion": manifest.get("conversion") or None,
            "capability_card": _compact_card(manifest.get("capability_card")),
            "draft_dir": str(child),
        })
    out.sort(key=lambda d: d.get("created_at") or "", reverse=True)
    return out


def _workflow_file(root: Path) -> Any:
    wf_dir = root / "workflows"
    if not wf_dir.is_dir():
        return None
    files = sorted(wf_dir.glob("*.json"))
    return files[0] if files else None


def _find_draft(draft_id: str, base: Path) -> Any:
    """按目录 listing 等值匹配草稿（不把用户输入拼进路径）。"""
    if not base.is_dir():
        return None
    for child in base.iterdir():
        if child.is_dir() and child.name == draft_id and (child / "manifest.json").is_file():
            return child
    return None


def load_manifest(draft_id: str, *, draft_dir: Any = None) -> Dict[str, Any]:
    """读取草稿 manifest（不存在则抛 FileNotFoundError）。"""
    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    root = _find_draft(draft_id, base)
    if root is None:
        raise FileNotFoundError("草稿不存在: " + str(draft_id))
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    return {"root": root, "manifest": manifest}


#: 草稿正文预览允许读的文件（只读、固定白名单，不接受路径）
PREVIEW_FILES = ("SKILL.md", "CARD.md", "README.md")
#: 单次正文预览上限（字节）—— 超了截断并标 truncated，不拖垮响应
_MAX_TEXT_PREVIEW_BYTES = 512 * 1024


def read_draft_text(draft_id: str, filename: str = "SKILL.md", *,
                    draft_dir: Any = None) -> Dict[str, Any]:
    """读草稿的正文文件（2026-12-20 转化评审详情抽屉）。

    只允许 PREVIEW_FILES 白名单里的顶层文件；不接受路径（防穿越）；
    只读、不改任何状态。文件不存在 -> FileNotFoundError，非法文件名 -> ValueError。
    """
    name = str(filename or "SKILL.md").strip()
    if name not in PREVIEW_FILES:
        raise ValueError("只支持预览 " + " / ".join(PREVIEW_FILES))
    base = Path(draft_dir) if draft_dir else DEFAULT_DRAFT_DIR
    root = _find_draft(draft_id, base)
    if root is None:
        raise FileNotFoundError("草稿不存在: " + str(draft_id))
    target = root / name
    try:
        if target.resolve().parent != root.resolve():
            raise ValueError("非法草稿文件路径")
    except OSError as exc:  # noqa: BLE001
        raise ValueError("非法草稿文件路径") from exc
    if not target.is_file():
        raise FileNotFoundError("草稿没有 " + name)
    data = target.read_bytes()
    truncated = len(data) > _MAX_TEXT_PREVIEW_BYTES
    text = data[:_MAX_TEXT_PREVIEW_BYTES].decode("utf-8", errors="replace")
    return {"draft_id": str(draft_id), "file": name, "text": text,
            "bytes": len(data), "truncated": truncated}


def load_workflow(draft_id: str, *, draft_dir: Any = None) -> Dict[str, Any]:
    """读取草稿的 workflow JSON 与 manifest（不存在则抛 FileNotFoundError）。"""
    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    root = _find_draft(draft_id, base)
    if root is None:
        raise FileNotFoundError("草稿不存在: " + str(draft_id))
    path = _workflow_file(root)
    if path is None:
        raise FileNotFoundError("该草稿不是工作流形态（没有 workflows/*.json）")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    workflow = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(workflow, dict):
        raise ValueError("workflow JSON 根节点必须是对象")
    return {"root": root, "manifest": manifest, "workflow": workflow, "path": path}


def save_workflow(draft_id: str, workflow: Dict[str, Any], *, warnings: Any = None,
                  draft_dir: Any = None) -> Dict[str, Any]:
    """把绑定后的 workflow 写回草稿，并同步 manifest（requires_binding / warnings / meta）。"""
    data = load_workflow(draft_id, draft_dir=draft_dir)
    root, manifest, path = data["root"], data["manifest"], data["path"]
    steps = workflow.get("steps") or []
    bound = sum(1 for s in steps if step_is_bound(s))
    total = len(steps)
    workflow["requires_binding"] = bound < total
    path.write_text(json.dumps(workflow, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest["requires_binding"] = bound < total
    manifest["binding"] = {"bound": bound, "total": total,
                           "model": (workflow.get("binding_meta") or {}).get("model", "")}
    if warnings is not None:
        manifest["warnings"] = [str(w) for w in warnings]
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"draft_dir": str(root), "bound": bound, "total": total}


def delete_draft(draft_id: str, *, draft_dir: Any = None) -> bool:
    """删除一个骨架草稿目录（仅隔离区，且只接受 listing 里真实存在的名字）。

    安全：**不把用户输入拼进路径** —— 先列目录、再按等值比较选目标（同 #1283 的
    CodeQL 收口口径），删除对象因此只可能是 data/ingestion/drafts/ 下的子目录。
    """
    base = Path(draft_dir) if draft_dir else Path(DEFAULT_DRAFT_DIR)
    if not base.is_dir():
        return False
    target = None
    for child in base.iterdir():
        if child.is_dir() and child.name == draft_id and (child / "manifest.json").is_file():
            target = child
            break
    if target is None:
        return False
    shutil.rmtree(target)
    return True


def write_draft(skill: NormalizedSkill, plan: IngestPlan, form: str, *,
                draft_dir: Any = None) -> Dict[str, Any]:
    if form == "tool":
        return write_tool_draft(skill, plan, draft_dir=draft_dir)
    if form == "workflow":
        return write_workflow_draft(skill, plan, draft_dir=draft_dir)
    if form == "skill":
        return write_skill_draft(skill, plan, draft_dir=draft_dir)
    raise ValueError(f"未知草稿形态: {form!r}")


#: 公开别名（service.recommend 用来数步骤，避免复制解析口径）
extract_steps = _extract_steps


__all__ = [
    "DEFAULT_DRAFT_DIR",
    "delete_draft",
    "draft_id_for",
    "extract_steps",
    "list_drafts",
    "load_manifest",
    "read_draft_text",
    "load_workflow",
    "save_workflow",
    "write_draft",
    "write_skill_draft",
    "write_tool_draft",
    "write_workflow_draft",
]
