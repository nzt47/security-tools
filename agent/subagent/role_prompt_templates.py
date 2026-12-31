# -*- coding: utf-8 -*-
"""分身身份提示词模板库（用户可手动创建多个自定义模板，供分身 role_text 选用）。

【它是什么】区别于静态方案库 `role_prompt_library.ROLE_PROMPT_SETS`（随代码评审进仓、只读）：
本模块存**用户自定义**的身份提示词模板，落在 `data/role_prompt_templates.json`（运行期数据，
不入库），按角色类型分组，供提示词实验室「身份提示词 → 分身角色方案」与分身角色编辑器选用。

【安全边界】模板正文最终会被填入分身 role_text（可能进 system prompt，full-system 档需审计）；
因此与静态方案库同一套约束：非空、≤ ROLE_TEXT_MAX_CHARS(2000)、不含 `{}` 占位符。
本模块只管存储与校验，不直接写分身配置 —— 写入分身仍走既有的 reload 链路与审计。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent.subagent.role_templates import ROLE_TEMPLATE_IDS, ROLE_TEXT_MAX_CHARS

logger = logging.getLogger(__name__)

__all__ = [
    "TEMPLATES_FILE",
    "list_templates",
    "get_template",
    "create_template",
    "update_template",
    "delete_template",
    "templates_as_prompt_sets",
]

_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_FILE = _ROOT / "data" / "role_prompt_templates.json"
_LOCK = threading.Lock()
_TITLE_MAX = 80
_SCENE_MAX = 200


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load() -> List[Dict[str, Any]]:
    """读模板列表；文件缺失/损坏时返回 []（提示词面板只是少一块，不因此 500）。"""
    try:
        raw = json.loads(TEMPLATES_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as exc:  # noqa: BLE001
        logger.warning("[role-prompt-templates] 模板文件不可读，按空处理: %s", exc)
        return []
    items = raw.get("templates") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    return [it for it in items if isinstance(it, dict) and it.get("id") and it.get("role_id")]


def _save(items: List[Dict[str, Any]]) -> None:
    TEMPLATES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = TEMPLATES_FILE.with_suffix(TEMPLATES_FILE.suffix + ".tmp")
    payload = {"schema_version": 1, "templates": items}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, TEMPLATES_FILE)


def _validate(role_id: Any, title: Any, scene: Any, body: Any) -> Dict[str, str]:
    """校验并归一；返回规范化字段，非法抛 ValueError（message 直接回给用户）。"""
    rid = str(role_id or "").strip()
    if rid not in ROLE_TEMPLATE_IDS:
        raise ValueError("未知角色类型: %r（允许: %s）" % (rid, ", ".join(ROLE_TEMPLATE_IDS)))
    t = str(title or "").strip()
    if not t:
        raise ValueError("模板标题不能为空")
    if len(t) > _TITLE_MAX:
        raise ValueError("模板标题过长（%d > %d）" % (len(t), _TITLE_MAX))
    sc = str(scene or "").strip()
    if len(sc) > _SCENE_MAX:
        raise ValueError("适用场景过长（%d > %d）" % (len(sc), _SCENE_MAX))
    b = str(body or "").strip()
    if not b:
        raise ValueError("模板正文不能为空")
    if len(b) > ROLE_TEXT_MAX_CHARS:
        raise ValueError("模板正文超长（%d > %d 字符）" % (len(b), ROLE_TEXT_MAX_CHARS))
    if "{" in b or "}" in b:
        raise ValueError("模板正文不能含 {} 占位符（role_text 不做插值）")
    return {"role_id": rid, "title": t, "scene": sc, "body": b}


def list_templates(role_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with _LOCK:
        items = _load()
    if role_id:
        items = [it for it in items if it.get("role_id") == role_id]
    return [dict(it) for it in items]


def get_template(template_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        for it in _load():
            if it.get("id") == template_id:
                return dict(it)
    return None


def create_template(role_id: str, title: str, scene: str = "", body: str = "") -> Dict[str, Any]:
    fields = _validate(role_id, title, scene, body)
    with _LOCK:
        items = _load()
        for it in items:
            if it.get("role_id") == fields["role_id"] and it.get("title") == fields["title"]:
                raise ValueError("同一角色下已有同名模板: %s" % fields["title"])
        now = _now()
        rec = {"id": "custom-" + uuid.uuid4().hex[:10], **fields,
               "created_at": now, "updated_at": now}
        items.append(rec)
        _save(items)
    return dict(rec)


def update_template(template_id: str, *, title: Optional[str] = None,
                    scene: Optional[str] = None, body: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with _LOCK:
        items = _load()
        target = None
        for it in items:
            if it.get("id") == template_id:
                target = it
                break
        if target is None:
            return None
        fields = _validate(target.get("role_id"), title if title is not None else target.get("title"),
                           scene if scene is not None else target.get("scene"),
                           body if body is not None else target.get("body"))
        for it in items:
            if (it is not target and it.get("role_id") == fields["role_id"]
                    and it.get("title") == fields["title"]):
                raise ValueError("同一角色下已有同名模板: %s" % fields["title"])
        target.update(fields)
        target["updated_at"] = _now()
        _save(items)
        return dict(target)


def delete_template(template_id: str) -> bool:
    with _LOCK:
        items = _load()
        kept = [it for it in items if it.get("id") != template_id]
        if len(kept) == len(items):
            return False
        _save(kept)
    return True


def templates_as_prompt_sets() -> Dict[str, List[Dict[str, Any]]]:
    """投给 prompt_sets_catalog 的形状：role_id → [{id,title,scene,body,chars,custom}]。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for it in list_templates():
        body = str(it.get("body") or "")
        out.setdefault(it["role_id"], []).append({
            "id": it["id"], "title": it.get("title", ""), "scene": it.get("scene", ""),
            "body": body, "chars": len(body), "custom": True,
            "created_at": it.get("created_at", ""), "updated_at": it.get("updated_at", ""),
        })
    return out
