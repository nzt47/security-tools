"""技能路由元数据（when_not_to_use / side_effects）确定性补齐（2026-12-28）。

【原则】只补缺失字段，已有值原样保留；不编造具体业务承诺：
  - when_not_to_use：优先取正文已有的「何时不该用/不适用」小节；否则用通用边界措辞；
  - side_effects：按技能目录结构/内容类型推导（有 scripts → 可能运行本地脚本；
    reference/manual → 只读资料；其余 → 仅提示词指引，实际工具调用仍受审批闸门约束）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .file_store import SkillMDParser

GENERIC_WHEN_NOT = ("与「{name}」的适用场景不匹配、缺少必要输入/权限，或用户要求直接执行高风险操作时不要用本技能。")

SIDE_EFFECTS_SCRIPTS = "可能运行本地脚本并读写文件；执行前确认路径、权限与影响范围。"
SIDE_EFFECTS_REFERENCE = "只读参考资料，不写入也不执行操作。"
SIDE_EFFECTS_PROMPT = "仅提供提示词指引，不直接写入或调用外部服务；实际工具调用仍受审批与权限闸门约束。"

_NEG_HEADERS = ("何时不该用", "何时不用", "不适用场景", "不适用", "when not to use")


def _split_body(content: str) -> Tuple[Dict[str, Any], str]:
    try:
        return SkillMDParser.parse(content)
    except Exception:  # noqa: BLE001
        return {}, content


def extract_negative_section(body: str, max_len: int = 120) -> str:
    """从正文中提取「何时不该用 / 不适用」小节文本（无则空串）。"""
    lines = str(body or "").splitlines()
    out: list = []
    capturing = False
    for line in lines:
        s = line.strip()
        if s.startswith("#"):
            heading = s.lstrip("#").strip().lower()
            capturing = any(k.lower() in heading for k in _NEG_HEADERS)
            continue
        if capturing and s:
            cleaned = s.lstrip("-* 0123456789.、）)").strip()
            if cleaned:
                out.append(cleaned)
    text = "；".join(out)
    if len(text) > max_len:
        text = text[:max_len].rstrip("；，, ") + "…"
    return text


def _has_scripts(skill_dir: Path) -> bool:
    try:
        for p in (skill_dir / "scripts", skill_dir / "assets" / "scripts"):
            if p.is_dir() and any(x.is_file() for x in p.rglob("*")):
                return True
    except OSError:
        pass
    return False


def infer_side_effects(skill_dir: Path, meta: Dict[str, Any]) -> str:
    if _has_scripts(skill_dir):
        return SIDE_EFFECTS_SCRIPTS
    ctype = str((meta or {}).get("content_type") or "").strip().lower()
    if ctype in ("reference", "manual", "handbook"):
        return SIDE_EFFECTS_REFERENCE
    return SIDE_EFFECTS_PROMPT


def infer_when_not_to_use(meta: Dict[str, Any], body: str) -> str:
    sec = extract_negative_section(body)
    if sec:
        return sec
    name = str((meta or {}).get("name") or (meta or {}).get("id") or "本技能").strip()
    return GENERIC_WHEN_NOT.format(name=name)


def plan_backfill(path: Path, *, skill_dir: Optional[Path] = None,
                  skill_id: Optional[str] = None) -> Dict[str, Any]:
    """返回某 skill.md 的缺失字段补丁计划（不写盘）。"""
    p = Path(path)
    content = p.read_text(encoding="utf-8")
    meta, body = _split_body(content)
    folder = Path(skill_dir) if skill_dir else p.parent
    sid = skill_id or folder.name
    patch: Dict[str, Any] = {}
    if not str((meta or {}).get("when_not_to_use") or "").strip():
        meta_for_name = dict(meta or {})
        meta_for_name.setdefault("name", sid)
        patch["when_not_to_use"] = infer_when_not_to_use(meta_for_name, body)
    if not str((meta or {}).get("side_effects") or "").strip():
        patch["side_effects"] = infer_side_effects(folder, meta or {})
    return {"path": str(p), "skill_id": sid, "patch": patch, "content": content}


def backfill_file(path: Path, *, write: bool = False,
                  skill_dir: Optional[Path] = None, skill_id: Optional[str] = None) -> Dict[str, Any]:
    plan = plan_backfill(path, skill_dir=skill_dir, skill_id=skill_id)
    if not plan["patch"]:
        return {**plan, "changed": False}
    new_content = SkillMDParser.patch_front_matter(plan["content"], plan["patch"])
    changed = new_content != plan["content"]
    if write and changed:
        Path(path).write_text(new_content, encoding="utf-8")
    return {**plan, "new_content": new_content, "changed": changed}


__all__ = [
    "GENERIC_WHEN_NOT", "SIDE_EFFECTS_SCRIPTS", "SIDE_EFFECTS_REFERENCE", "SIDE_EFFECTS_PROMPT",
    "extract_negative_section", "infer_side_effects", "infer_when_not_to_use",
    "plan_backfill", "backfill_file",
]