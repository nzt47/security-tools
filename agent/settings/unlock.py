"""开关中心 · 解锁 A/B 级（把「被 .env 锁定」变成可改）

【一句话】解锁 = **值先写进覆盖层 → 再注释 .env 那一行 → 复核生效值没变**。
.env 是权威来源，只要那一行在，UI 就改不动；所以"解锁"必然要动 .env ——
本模块因此是全仓**第二个** .env 写者，规矩是：

1. **只经由 EnvConfigManager**（备份 / 跨进程锁 / 审计 / 测试期 fail-closed 都在它那里）；
2. **只注释不删值**：原行变成 "#[unlocked] KEY=value"，lock_back 原样恢复；
3. **顺序不可颠倒**：先写覆盖层（此时还被 env 压着、完全不生效），再注释行（覆盖层接手），
   中间不存在"两边都没有 ⇒ 掉回默认值"的窗口；
4. **解锁前后复核**：拿不到同一个值就回滚（恢复 .env 行 + 删覆盖）并报错，绝不留在半解锁态；
5. **只对 A/B 级 + 被 .env 锁定**：C 级永久只读、动态族没有可注释的行（判据见
   ResolvedSetting.unlockable，路由与前端共用同一份）。

【不易】并发：解析 → 写覆盖 → 注释 → 复核四步之间有锁（本模块 _LOCK），
不同键的解锁也串行（同一份 .env 文件，宁可慢一点）。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Optional

import os

from agent.env_config_manager import get_env_config_manager
from agent.settings.overrides import get_override_store
from agent.settings.resolver import apply_override_to_runtime, resolve

logger = logging.getLogger(__name__)

#: 解锁范围的唯一判据（改这里 = 改口径）
UNLOCK_RISKS = ("A", "B")

#: 解锁/回滚串行（同一份 .env，且要"解析-写-注释-复核"四步连起来）
_LOCK = threading.RLock()

_ACTOR_DEFAULT = "human:webui"


def _resolve(key: str):
    """用**同一份覆盖层**解析（否则写入的覆盖与解析读到的不是同一个文件）"""
    return resolve(key, store=get_override_store())


def _value_key(value: Any) -> str:
    """取值比较用的稳定表示（bool/int 与字符串不混为一谈）"""
    if isinstance(value, bool):
        return "bool:" + ("1" if value else "0")
    if isinstance(value, (int, float)):
        return "num:" + repr(float(value))
    return "str:" + ("" if value is None else str(value))


def unlocked_keys(env_file: Optional[str] = None) -> set:
    """当前处于"已解锁"状态的开关键集合（.env 里被 comment_out 注释掉的那些行）

    读一遍 .env、按 #[unlocked] 前缀匹配 KEY=，O(行数)；设置页每渲染一次调一次可接受。
    读不到文件 ⇒ 空集（fail-soft：界面上少一个「重新锁定」按钮，不影响其它功能）。
    """
    path = env_file or str(get_env_config_manager().env_file)
    keys = set()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text.startswith("#[unlocked] ") or "=" not in text:
                    continue
                body = text[len("#[unlocked] "):]
                env_name = body.split("=", 1)[0].strip()
                if env_name:
                    keys.add(env_name)
    except OSError:
        return set()
    return keys


def plan(key: str) -> Dict[str, Any]:
    """该开关能不能解锁 / 为什么（只读，前端按钮的显隐就按它）"""
    resolved = _resolve(key)
    if resolved is None:
        return {"ok": False, "code": "unknown_key", "error": "未登记的开关（fail-closed）：%s" % key}
    spec = resolved.spec
    return {
        "ok": True,
        "key": spec.key,
        "risk": spec.risk,
        "locked_kind": resolved.locked_kind(),
        "unlockable": resolved.unlockable(),
        "unlock_hint": resolved.unlock_hint(),
        "env_name": getattr(spec, "env_name", "") or "",
        "editable": resolved.editable,
    }


def unlock(key: str, *, actor: str = _ACTOR_DEFAULT,
           note: str = "") -> Dict[str, Any]:
    """解锁一个 A/B 级、被 .env 锁定的开关（返回解锁后的 plan + 生效值是否不变）"""
    resolved = _resolve(key)
    if resolved is None:
        return {"ok": False, "code": "unknown_key", "error": "未登记的开关（fail-closed）：%s" % key}
    spec = resolved.spec
    if not resolved.unlockable():
        # 三种"不能解锁"要说清是哪一种（真机踩到：已解锁的 A 级键再点解锁，
        # 却回 "C 级永久只读"，误导）
        if resolved.editable:
            return {"ok": False, "code": "already_editable",
                    "error": "该开关当前已可改（无需解锁）"}
        return {"ok": False, "code": "not_unlockable",
                "error": resolved.unlock_hint() or "该开关不可解锁（C 级永久只读）"}
    env_name = str(getattr(spec, "env_name", "") or "").strip()
    if not env_name:
        return {"ok": False, "code": "no_env_name",
                "error": "该开关没有 env 名，无法定位 .env 行"}

    before = _value_key(resolved.value)
    reason = note or ("解锁 %s 级：值写覆盖层 + 注释 .env 行（原值保留在注释里）" % spec.risk)
    with _LOCK:
        store = get_override_store()
        env_mgr = get_env_config_manager()
        store.set(spec.key, resolved.value, actor=actor, risk=spec.risk, reason=reason)
        commented: Optional[str] = None
        try:
            commented = env_mgr.comment_out(env_name)
        except Exception as exc:  # noqa: BLE001 注释失败 ⇒ 撤掉覆盖层，保持原状
            store.clear(spec.key)
            logger.warning("[Settings] 解锁失败（.env 注释被拒）: %s", type(exc).__name__)
            return {"ok": False, "code": "env_write_failed",
                    "error": "写 .env 失败（已回滚覆盖层），详见服务日志"}
        if commented is None:
            store.clear(spec.key)
            return {"ok": False, "code": "env_line_missing",
                    "error": ".env 里没有这一行（可能已被注释或从未写入）"}

        after_resolved = _resolve(key)
        after = _value_key(after_resolved.value) if after_resolved else "none"
        if after != before:
            # 复核不过 ⇒ 回滚到解锁前（恢复 .env 行 + 删覆盖），绝不留在半解锁态
            try:
                env_mgr.uncomment(env_name)
            finally:
                store.clear(spec.key)
            return {"ok": False, "code": "value_changed",
                    "error": "解锁后生效值发生变化（已回滚）；该键请人工核对"}

        # 【关键】注释掉 .env 行会把变量从 os.environ 弹掉，而**直接读 env 的消费者**
        # 不会去看覆盖层 ⇒ 必须把值落回运行态，否则"解锁"等于把配置删了。
        # needs_restart 类没有热落点（apply 会返回 applied=False）⇒ 这里也把本进程的
        # env 恢复成解锁前的值并记账（下一进程启动由 bootstrap 再应用一次）。
        landing = apply_override_to_runtime(after_resolved, store=store) if after_resolved else {}
        if after_resolved is not None and not landing.get("applied"):
            os.environ[env_name] = str(commented)
            store.mark_env_applied(env_name, str(commented))

        logger.info("[Settings] 已解锁 %s（%s 级，值不变）by=%s", spec.key, spec.risk, actor)
        return {
            "ok": True,
            "key": spec.key,
            "risk": spec.risk,
            "env_name": env_name,
            "runtime_applied": bool(landing.get("applied")),
            "value_unchanged": True,
            "editable": bool(after_resolved.editable) if after_resolved else False,
            "locked_kind": after_resolved.locked_kind() if after_resolved else "",
        }


def lock_back(key: str, *, actor: str = _ACTOR_DEFAULT) -> Dict[str, Any]:
    """重新锁定：恢复 .env 行 + 删掉覆盖层（回到解锁前）"""
    resolved = _resolve(key)
    if resolved is None:
        return {"ok": False, "code": "unknown_key", "error": "未登记的开关（fail-closed）：%s" % key}
    spec = resolved.spec
    env_name = str(getattr(spec, "env_name", "") or "").strip()
    with _LOCK:
        env_mgr = get_env_config_manager()
        store = get_override_store()
        restored = env_mgr.uncomment(env_name) if env_name else None
        # 取消"本进程应用过"的记账，否则解析层仍把 env 当成"覆盖层的镜像"而忽略它
        # ⇒ 重新锁定后 editable 还是 True（灰项没回来）
        if env_name:
            store.forget_env_applied(env_name)
        store.clear(spec.key)
        after = _resolve(key)
        logger.info("[Settings] 已重新锁定 %s by=%s", spec.key, actor)
        return {
            "ok": True,
            "key": spec.key,
            "restored_env_line": bool(restored),
            "editable": bool(after.editable) if after else False,
            "locked_kind": after.locked_kind() if after else "",
        }
