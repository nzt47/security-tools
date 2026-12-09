# -*- coding: utf-8 -*-
"""分身模板（Subagent Template）—— P1：可保存、可校验的"分身配方"

## 这条链补的是什么

2026-10-08 的《主权分身·六层二十面》把"组装台"设计成六步向导 + 常驻主权清单，
但**配方本身没有落点**：页面上的四个"起点模板"是前端常量（assembly.tsx），
用户配好一套只活在表单里，关掉页面就没了；也没法把"我调好的这个分身"再开一个。

本模块给模板一个**文件落点 + 校验 + 单一真源**：

    config/subagent_templates/*.yaml   内置模板（随代码评审，只读）
    data/subagent_templates/*.yaml     用户保存的模板（运行期，可改可删）

## 为什么不叫"把主线档案改成模板"

主线档案（agent/lines/models.py::LineProfile）是**权重/装配档案**：母体每轮对话都要读它
（plugins/chat.py 的 assemble / skillpack / context_window / topics），语义是"权重不是分区"。
分身模板是**身份 + 能力 + 治理的声明**，比它大一层。所以 P1 的做法是：

    模板.capability.line → 引用一条既有主线（工具/技能/窗口的单一真源）

**不把主线字段抄进模板** —— 两份都写就会漂移，而主线是母体热路径，漂移的代价是线上行为变化。

## 「字段必须有消费者」是硬规矩（本模块最重要的一条）

二十面里分身真正有消费者的约十面。若模板 Schema 把二十面都做成可填字段，
近一半会变成"填了不生效"——正是设计文档自己批判的 **L1 声明型**。
故：

- validate_template **严格白名单**：出现未声明的键即报错（不静默忽略）；
- FIELD_CONSUMERS 给每个可填字段标出**消费方代码位置**；
- tests/unit/test_subagent_templates.py 钉住两件事：
  ① 每个可填字段都有消费者声明；② 声明的消费方文件真的存在。
  新增一个字段却不接消费者 ⇒ 用例直接红，而不是等用户发现"填了没用"。

## 边界（P1 不做）

- 不做模板版本钉住与"同步到已有分身"（P2）；
- 不做 LLM 生成草稿（P3）；
- 不新增任何"未接线面"的可填字段（记忆域/可带走/本地推理等，等有消费者再加）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]
BUILTIN_DIR = ROOT / "config" / "subagent_templates"
USER_DIR = ROOT / "data" / "subagent_templates"

SCHEMA_VERSION = 1
PERMISSIONS = ("read", "write", "execute", "network", "system")
#: 【P1 只有 none/brokered】scoped 档需要 memory_scope 三要素 + quota，模板里没有这两组字段；
#: 放进来会变成"模板里选了 scoped、组装台只能映射成 none"——又一个填了不生效。P2 再加。
MEMORY_MODES = ("none", "brokered")
ROLE_MODES = ("template", "template+text", "full-system")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")

#: 模板里**可以填**的字段 → 消费它的代码位置（守卫用例会检查文件真的存在）。
#: 不在表里的键一律拒绝（严格白名单）——这是"不许造没消费者的字段"的运行期一半。
FIELD_CONSUMERS: Dict[str, str] = {
    # 2026-12-10 起真的生效：SubagentConfig.line_id → 委派授出前按该线**收窄**
    # （只减不增，见 assembly.narrow_tools_for_line）。不存在"钉一条更宽的线就放大"。
    "capability.line": "agent/subagent/assembly.py",
    "identity.role_template": "agent/subagent/role_templates.py",
    "identity.role_mode": "agent/subagent/role_templates.py",
    "identity.role_text": "agent/subagent/channel.py",
    "governance.permissions": "agent/subagent/toolset.py",
    "governance.memory_mode": "agent/subagent/memory_broker.py",
    "runtime.model_id": "agent/subagent/llm_factory.py",
    "runtime.ttl_seconds": "agent/subagent/lifecycle.py",
}

#: 顶层结构（schema_version / id / version / title / description 是元数据，没有运行时消费方）
#: 【capability.line 为什么能进（2026-12-10）】P1 时 SubagentConfig 没有 line_id，写进模板
#: 就是"填了不生效"。现在 line_id 已接线（创建端点校验 + 委派发车处收窄），消费方是
#: assembly.narrow_tools_for_line。**语义只有收窄**：工具集 = 原本要授的集合 ∩ 该线装配集。
_SECTIONS = ("capability", "identity", "governance", "runtime")
_ALLOWED_KEYS = {
    "capability": ("line",),
    "identity": ("role_template", "role_mode", "role_text"),
    "governance": ("permissions", "memory_mode"),
    "runtime": ("model_id", "ttl_seconds"),
}
_META_KEYS = ("schema_version", "id", "version", "title", "description")
#: 只由存储侧写入的标记（不在用户输入里；validate 不把它当未知字段）
_STORAGE_KEYS = ("builtin",)


def _yaml():
    import yaml  # 惰性：本模块被路由导入时不必付 yaml 的初始化成本

    return yaml


def _load_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = _yaml().safe_load(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 坏文件按"没有这条模板"处理，由 list 侧跳过
        return None
    return data if isinstance(data, dict) else None


def _known_lines() -> set:
    """已注册主线 id（注册表不可用 ⇒ 空集 ⇒ 非空 line 一律判非法，fail-closed）"""
    try:
        from agent.lines import get_line_registry

        return set(get_line_registry().list_ids())
    except Exception:  # noqa: BLE001
        return set()


def _known_roles() -> set:
    try:
        from agent.subagent.role_templates import ROLE_TEMPLATE_IDS

        return set(ROLE_TEMPLATE_IDS)
    except Exception:  # noqa: BLE001
        return set()


def validate_template(payload: Any) -> List[str]:
    """返回问题列表（空 = 合法）。严格白名单：未知键报错，不静默忽略。"""
    issues: List[str] = []
    if not isinstance(payload, Mapping):
        return ["模板必须是对象"]
    for key in payload:
        if key in _STORAGE_KEYS:
            continue  # 存储侧标记（builtin），不是可填字段；save 时由落点决定
        if key not in _META_KEYS and key not in _SECTIONS:
            issues.append("未知顶层字段：%s" % key)
    if int(payload.get("schema_version") or 0) != SCHEMA_VERSION:
        issues.append("schema_version 必须是 %d" % SCHEMA_VERSION)
    tid = str(payload.get("id") or "").strip()
    if not _ID_RE.match(tid):
        issues.append("id 只能是小写字母/数字/下划线/短横线（2-40 位）")
    try:
        if int(payload.get("version") or 0) < 1:
            issues.append("version 必须是 >=1 的整数")
    except Exception:  # noqa: BLE001
        issues.append("version 必须是整数")
    if not str(payload.get("title") or "").strip():
        issues.append("title 不能为空")
    for section in _SECTIONS:
        value = payload.get(section)
        if value is None:
            continue
        if not isinstance(value, Mapping):
            issues.append("%s 必须是对象" % section)
            continue
        for key in value:
            if key not in _ALLOWED_KEYS[section]:
                issues.append("%s.%s 不是可填字段（无消费者或未接线）" % (section, key))

    identity = payload.get("identity") if isinstance(payload.get("identity"), Mapping) else {}
    role = str(identity.get("role_template") or "").strip()
    if role and role not in _known_roles():
        issues.append("identity.role_template 不在受控角色词表：%s" % role)
    mode = str(identity.get("role_mode") or "template").strip()
    if mode not in ROLE_MODES:
        issues.append("identity.role_mode 只能是 %s" % " / ".join(ROLE_MODES))
    text = str(identity.get("role_text") or "").strip()
    if text and mode == "template":
        issues.append("identity.role_text 只有 role_mode 非 template 时才生效（否则等于填了不生效）")

    gov = payload.get("governance") if isinstance(payload.get("governance"), Mapping) else {}
    perms = gov.get("permissions")
    if perms is not None:
        if not isinstance(perms, (list, tuple)):
            issues.append("governance.permissions 必须是数组")
        else:
            for p in perms:
                if str(p) not in PERMISSIONS:
                    issues.append("governance.permissions 含未知权限：%s" % p)
    mem = str(gov.get("memory_mode") or "none").strip()
    if mem not in MEMORY_MODES:
        issues.append("governance.memory_mode 只能是 %s" % " / ".join(MEMORY_MODES))

    rt = payload.get("runtime") if isinstance(payload.get("runtime"), Mapping) else {}
    if rt.get("model_id") is not None and not isinstance(rt.get("model_id"), str):
        issues.append("runtime.model_id 必须是字符串（空 = 跟随母体）")
    ttl = rt.get("ttl_seconds")
    if ttl is not None:
        try:
            if not (0 <= int(ttl) <= 86400):
                issues.append("runtime.ttl_seconds 必须在 0..86400（0 = 永久）")
        except Exception:  # noqa: BLE001
            issues.append("runtime.ttl_seconds 必须是整数")
    cap = payload.get("capability") if isinstance(payload.get("capability"), Mapping) else {}
    line = str(cap.get("line") or "").strip()
    if line and line not in _known_lines():
        issues.append("capability.line 不是已注册的主线：%s（空 = 不钉线）" % line)
    return issues


def _normalize(payload: Mapping[str, Any], *, builtin: bool) -> Dict[str, Any]:
    """补默认值后的规范形态（只补**有默认语义**的字段，不臆造数据）"""
    identity = dict(payload.get("identity") or {})
    governance = dict(payload.get("governance") or {})
    runtime = dict(payload.get("runtime") or {})
    return {
        "schema_version": SCHEMA_VERSION,
        "id": str(payload.get("id") or "").strip(),
        "version": int(payload.get("version") or 1),
        "title": str(payload.get("title") or "").strip(),
        "description": str(payload.get("description") or "").strip(),
        "builtin": builtin,
        "capability": {
            "line": str((payload.get("capability") or {}).get("line") or "").strip(),
        },
        "identity": {
            "role_template": str(identity.get("role_template") or "").strip(),
            "role_mode": str(identity.get("role_mode") or "template").strip(),
            "role_text": str(identity.get("role_text") or ""),
        },
        "governance": {
            "permissions": list(governance.get("permissions") or ["read"]),
            "memory_mode": str(governance.get("memory_mode") or "none").strip(),
        },
        "runtime": {
            "model_id": str(runtime.get("model_id") or "").strip(),
            "ttl_seconds": int(runtime.get("ttl_seconds") or 0),
        },
    }


def _iter_dir(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.is_dir():
        return out
    for item in sorted(path.glob("*.yaml")):
        data = _load_file(item)
        if not data:
            continue
        data = dict(data)
        data.setdefault("id", item.stem)
        out.append(_normalize(data, builtin=(path == BUILTIN_DIR)))
    return out


def list_templates() -> List[Dict[str, Any]]:
    """内置（config，只读）+ 用户（data，可改）—— 同 id 时内置优先展示，保存侧拒绝覆盖"""
    builtin = _iter_dir(BUILTIN_DIR)
    seen = {t["id"] for t in builtin}
    user = [t for t in _iter_dir(USER_DIR) if t["id"] not in seen]
    out = builtin + user
    out.sort(key=lambda t: (0 if t["builtin"] else 1, t["id"]))
    return out


def get_template(template_id: str) -> Optional[Dict[str, Any]]:
    tid = str(template_id or "").strip()
    if not tid or not _ID_RE.match(tid):
        return None
    for path, builtin in ((BUILTIN_DIR / (tid + ".yaml"), True), (USER_DIR / (tid + ".yaml"), False)):
        if path.is_file():
            data = _load_file(path)
            if data:
                data = dict(data)
                data.setdefault("id", tid)
                return _normalize(data, builtin=builtin)
    return None


def save_template(payload: Mapping[str, Any], *, actor: str = "") -> Dict[str, Any]:
    """保存用户模板。校验不过 ⇒ 抛 ValueError（问题列表在异常消息里，调用方转 400）。"""
    issues = validate_template(payload)
    if issues:
        raise ValueError("；".join(issues))
    tid = str(payload.get("id") or "").strip()
    if (BUILTIN_DIR / (tid + ".yaml")).is_file():
        raise ValueError("内置模板只读，不能覆盖：%s（换个 id 或先复制一份）" % tid)
    record = _normalize(payload, builtin=False)
    USER_DIR.mkdir(parents=True, exist_ok=True)
    target = USER_DIR / (tid + ".yaml")
    tmp = target.with_name(target.name + ".tmp")
    body = {k: v for k, v in record.items() if k not in ("builtin",)}
    tmp.write_text(_yaml().safe_dump(body, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.replace(str(tmp), str(target))
    try:  # 审计 best-effort：写失败不影响保存（与既有 offline_pack 下载同姿态）
        from agent.audit.facade import get_audit

        get_audit().record(
            "subagent.template.save",
            actor=actor or "subagent.api",
            detail={"template_id": tid, "version": record["version"]},
        )
    except Exception:  # noqa: BLE001
        pass
    return record


def delete_template(template_id: str, *, actor: str = "") -> bool:
    tid = str(template_id or "").strip()
    if not tid or not _ID_RE.match(tid):
        return False
    if (BUILTIN_DIR / (tid + ".yaml")).is_file():
        raise ValueError("内置模板只读，不能删除：%s" % tid)
    target = USER_DIR / (tid + ".yaml")
    if not target.is_file():
        return False
    target.unlink()
    try:
        from agent.audit.facade import get_audit

        get_audit().record("subagent.template.delete", actor=actor or "subagent.api",
                           detail={"template_id": tid})
    except Exception:  # noqa: BLE001
        pass
    return True


__all__ = [
    "BUILTIN_DIR",
    "USER_DIR",
    "SCHEMA_VERSION",
    "PERMISSIONS",
    "MEMORY_MODES",
    "ROLE_MODES",
    "FIELD_CONSUMERS",
    "validate_template",
    "list_templates",
    "get_template",
    "save_template",
    "delete_template",
]
