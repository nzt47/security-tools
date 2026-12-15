"""默认 LLM 解析 —— **实例配置优先，环境变量只做兜底**（Owner 2026-12-01 口径）

## 要解决什么

「实例管理」里配好的默认 LLM 实例（provider / model / api_endpoint / 每个实例自己的 API Key）
此前**不决定**默认用哪个模型：`plugins/chat.py` 的母体链路直接读 `.env` 的
`LLM_PROVIDER / LLM_MODEL / LLM_BASE_URL / LLM_API_KEY`，`LifecycleManager.configure_llm`
更是把 `.env` 当"部署级权威"（有值即覆盖调用方）。于是实例页上「设为默认」只改了
`network_config.json` 里的一个字段，**没有任何消费者** —— 界面承诺与实际行为对不上。

## 口径（唯一一份，三个消费者共用）

优先级（高 → 低）：

1. **默认 LLM 实例**（`default_llm_instance` 指向且 `enabled`）——
   provider / model / base_url 取实例字段；API Key 取 `LLM_<实例ID>_API_KEY`
2. 没有默认实例（或默认实例被停用/删掉）⇒ 第一个 `enabled` 的实例；
3. **一个启用实例都没有** ⇒ 退回 `.env`（`LLM_PROVIDER / LLM_MODEL / LLM_BASE_URL / LLM_API_KEY`）；
4. 两者都没有 ⇒ `source="none"`（调用方如实报错，不猜模型）。

实例自己缺哪个字段，就用 `.env` 的**同一字段**补（半配的实例不该让整条链路报错）；
API Key 依次取 `LLM_<实例ID>_API_KEY` → `LLM_API_KEY` → `DEEPSEEK_API_KEY`。

## 为什么是"纯函数 + 调用方给快照"

本模块会被 `plugins/chat.py`（请求热路径）与 `LifecycleManager.apply_to_app`（启动期）同时调用，
所以它**不 import 任何 agent 模块**：

- `apply_to_app` 手里已经有 `config`（`get_raw_config()`），直接传进来；
- 工作台对话取 `app_server._network_config_mgr.get_raw_config()`（进程内单例，只读）；
- 测试用 `config=` 喂快照。

【为什么不在这里 import `agent.network_config`】`apply_to_app` 必须 import 本模块；
若本模块再反过来 import `network_config`，架构规则会判 `no_circular_dependency`（本地实测确认）。
写路径仍在 `NetworkConfigManager`（单一写入方不变）。

## 安全

- 返回值里**有** `api_key`（构造 LLM 要用），但 `to_public_dict()` / `describe()`
  **永远不含密钥**，只给 `api_key_set` 布尔与来源说明；日志一律走 `describe()`。
- 不写 `.env`、不改配置、不缓存（每次现读，切默认实例即时生效）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

#: 来源档（如实回给调用方/日志）
SOURCE_INSTANCE = "instance"
SOURCE_ENV = "env"
SOURCE_NONE = "none"


def _s(value: Any) -> str:
    return str(value or "").strip()


def env_values(environ: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """`.env` 侧的四个字段（**每个键都是字面量**）

    【为什么不用 `environ.get(name)` 循环读】`scripts/audit/scan_settings.py` 的零缺口守卫
    会把"用变量名读环境"记成 `<unresolved>` 动态家族 ⇒ `test_settings_registry` 判红
    （2026-12-01 CI 实测）。这里把键名写成字面量，与注册表逐条对得上。
    """
    env = environ if environ is not None else os.environ
    return {
        "provider": _s(env.get("LLM_PROVIDER")),
        "model": _s(env.get("LLM_MODEL")),
        "base_url": _s(env.get("LLM_BASE_URL") or env.get("DEEPSEEK_BASE_URL")),
        "api_key": _s(env.get("LLM_API_KEY") or env.get("DEEPSEEK_API_KEY")),
    }


def instance_key_env(instance_id: str) -> str:
    """实例专属 API Key 的环境变量名（与 `NetworkConfigManager._key_to_env_var` 同规则）"""
    iid = str(instance_id or "").strip()
    if not iid:
        return "LLM_API_KEY"
    return "LLM_%s_API_KEY" % iid.upper()


def load_config(path: Path) -> Dict[str, Any]:
    """只读加载一份网络配置快照（读不到就空 dict；**不抛**）

    【为什么不在这里解析"配置文件在哪"】路径口径归 `agent.network_config`（单一写入方）。
    本模块**不 import 它** —— 否则 `network_config.apply_to_app → llm_default →
    network_config` 会形成架构规则判定的循环依赖（2026-12-01 本地实测确认）。
    调用方各自把快照传进来：`apply_to_app` 用已在手的 `config`，工作台对话用
    `app_server._network_config_mgr.get_raw_config()`（进程内单例，只读）。
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _enabled(instance: Mapping[str, Any]) -> bool:
    return bool(instance.get("enabled", True))


@dataclass(frozen=True)
class DefaultLLM:
    """一次"默认 LLM 该用谁"的解析结果（**含密钥**，只给构造器；公开投影不含）"""

    provider: str = ""
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    source: str = SOURCE_NONE
    instance_id: str = ""
    instance_name: str = ""
    note: str = ""

    def to_llm_kwargs(self) -> Dict[str, str]:
        """给 `LLMService(**kwargs)` 用的四个入参"""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "api_key": self.api_key,
        }

    def to_public_dict(self) -> Dict[str, Any]:
        """可进响应/日志的投影：**不含 api_key**"""
        return {
            "source": self.source,
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "api_key_set": bool(self.api_key),
            "instance_id": self.instance_id,
            "instance_name": self.instance_name,
            "note": self.note,
        }

    def describe(self) -> str:
        """一行人类可读描述（**不含密钥**），用于日志与排障"""
        if self.source == SOURCE_INSTANCE:
            name = self.instance_name or self.instance_id
            return "实例[%s](%s/%s)" % (name, self.provider or "-", self.model or "-")
        if self.source == SOURCE_ENV:
            return "env(LLM_*)(%s/%s)" % (self.provider or "-", self.model or "-")
        return "无（实例与 .env 都没配）"


def _pick_instance(config: Mapping[str, Any]) -> tuple:
    """挑默认实例；返回 (instance, note)"""
    instances = [i for i in (config.get("llm_instances") or [])
                 if isinstance(i, Mapping) and _enabled(i)]
    if not instances:
        return None, "no_enabled_instance"
    wanted = str(config.get("default_llm_instance") or "").strip()
    if wanted:
        for inst in instances:
            if str(inst.get("id") or "") == wanted:
                return inst, ""
        return instances[0], "default_instance_missing→first_enabled"
    return instances[0], "no_default→first_enabled"


def resolve_default_llm(config: Optional[Mapping[str, Any]] = None,
                        environ: Optional[Mapping[str, str]] = None) -> DefaultLLM:
    """解析"默认 LLM"（实例优先，env 兜底；**不抛**）

    Args:
        config: 配置快照（`get_raw_config()` 的返回值；缺省 = 视作没有实例，不要在这里读文件）。
        environ: 环境快照（缺省 `os.environ`）；测试可直接喂。
    """
    env = env_values(environ)
    cfg = dict(config or {})

    instance, note = _pick_instance(cfg)
    if instance is not None:
        iid = str(instance.get("id") or "").strip()
        name = str(instance.get("name") or "").strip()
        provider = str(instance.get("provider") or "").strip().lower() or env["provider"]
        model = str(instance.get("model") or "").strip() or env["model"]
        base_url = str(instance.get("api_endpoint") or "").strip() or env["base_url"]
        # 实例的 Key 由 get_raw_config() 从 `.env` 的 `LLM_<实例ID>_API_KEY` 合并进来
        # （`_save_secure` 的唯一写入口径）；脱敏值不认，缺了才用通用键。
        raw_key = str(instance.get("api_key") or "").strip()
        if raw_key.startswith("***"):
            raw_key = ""
        api_key = raw_key or env["api_key"]
        return DefaultLLM(provider=provider, model=model, base_url=base_url,
                          api_key=api_key, source=SOURCE_INSTANCE,
                          instance_id=iid, instance_name=name, note=note)

    present = any(env.values())
    source = SOURCE_ENV if present else SOURCE_NONE
    return DefaultLLM(provider=env["provider"], model=env["model"],
                      base_url=env["base_url"], api_key=env["api_key"],
                      source=source, note=note)


def resolve_instance_llm(instance_id: str,
                         config: Optional[Mapping[str, Any]] = None,
                         environ: Optional[Mapping[str, str]] = None) -> Optional[DefaultLLM]:
    """解析**会话级选定**的 LLM 实例（2026-12-15 DSH 同款模型选择）。

    与默认解析同一份口径（实例字段优先、缺字段用 env 补、实例 Key 走
    `get_raw_config()` 合并后的 `api_key`，脱敏值不认），只是不再走
    `default_llm_instance` 指针——调用方明确点了哪个实例。不存在 / 已停用返回 None，
    调用方回落 `resolve_default_llm` 并如实提示。纯函数，不读文件、不写 env。
    """
    iid = _s(instance_id)
    if not iid:
        return None
    env = env_values(environ)
    cfg = dict(config or {})
    chosen = None
    for inst in cfg.get("llm_instances") or []:
        if isinstance(inst, Mapping) and _s(inst.get("id")) == iid:
            chosen = inst
            break
    if chosen is None or not _enabled(chosen):
        return None
    provider = _s(chosen.get("provider")).lower() or env["provider"]
    model = _s(chosen.get("model")) or env["model"]
    base_url = _s(chosen.get("api_endpoint")) or env["base_url"]
    raw_key = _s(chosen.get("api_key"))
    if raw_key.startswith("***"):
        raw_key = ""
    api_key = raw_key or env["api_key"]
    return DefaultLLM(provider=provider, model=model, base_url=base_url,
                      api_key=api_key, source=SOURCE_INSTANCE, instance_id=iid,
                      instance_name=_s(chosen.get("name")), note="session_selected")
