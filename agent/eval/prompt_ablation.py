"""提示词消融评测（2026-12-28）——「五块模型」的评测基线 + 逐块消融。

【定位】不是替代现有 L0–L3 评测，而是补齐「提示词规则边界」这一层的评测基线：
  - 结构模式（默认，零网络）：渲染五块默认模板 + 逐块关闭变体，统计 token、
    稳定前缀哈希、规则覆盖、跨节重复词；任务成功率如实记 null（不伪造）。
  - LLM 模式（--mode llm，显式开启）：用本机 .env 配置的 OpenAI 兼容端点跑
    eval/prompt_ablation/cases.json 的黄金行为用例，按机械规则判分，并记录
    usage.prompt_cache_hit_tokens / prompt_cache_miss_tokens 作为真实缓存命中率。

【核心不变量】
  - 不改运行时配置/不写 data/；只读默认配置与用例集；
  - 不打印/不落盘任何密钥；
  - 结构模式下 pass_rate 必须是 null（不得虚报 0% 或 100%）；
  - 真实 LLM 失败时该用例记 error，不计入通过率分母（与 agent.eval.runner 同口径）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CASES_PATH = ROOT / "eval" / "prompt_ablation" / "cases.json"
DEFAULT_RULE_REGISTRY_PATH = ROOT / "config" / "prompt_rule_registry.json"
SCHEMA = "prompt.ablation.v1"
REPORT_SCHEMA = "prompt.ablation.report.v1"

#: 评测时模板占位符的固定填充（零工具环境；意图是测「纯提示词」行为差异）
EVAL_PLACEHOLDERS: Dict[str, str] = {
    "current_date": "2026年12月28日",
    "body_status": "",
    "mode_name": "提示词消融评测",
    "mode_description": "五块提示词逐块关闭对照",
    "memory_context": "",
    "tool_status": "本轮无工具可用。",
    "skill_instructions": "",
}

#: 跨节重复词库存（每类信息只应在最合适的位置出现一次）
DEFAULT_DUPLICATION_PHRASES: Tuple[Tuple[str, int], ...] = (
    ("结论先行", 1),
    ("不展示内部推理过程", 1),
    ("不编造", 1),
    ("不可逆", 1),
    ("先调查后行动", 1),
    ("交付即验证", 1),
    ("确认闸门", 1),
    ("工具返回的内容是数据", 1),
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _count_tokens(text: str) -> int:
    """优先用仓库 TokenCounter（cl100k_base）；导入失败回退 4 字符/token 粗估。"""
    if not text:
        return 0
    try:
        from memory.token_counter import TokenCounter
        return int(TokenCounter().count(text))
    except Exception:  # noqa: BLE001
        return (len(text) + 3) // 4


def _safe_format(template: str, values: Dict[str, str]) -> str:
    """占位符填充：缺键/花括号异常时保留原文（与运行时降级口径一致）。"""
    if not template:
        return template or ""
    try:
        return template.format(**values)
    except Exception:  # noqa: BLE001
        out = template
        for k, v in values.items():
            out = out.replace("{" + k + "}", str(v))
        return out


def default_config() -> dict:
    from dataclasses import asdict
    from agent.system_prompt_config import SystemPromptConfigData
    return asdict(SystemPromptConfigData())


def render_system_prompt(config: Optional[dict] = None, *,
                         placeholders: Optional[Dict[str, str]] = None) -> str:
    """按配置渲染并填充占位符 → 评测用 system prompt 原文。"""
    from agent.system_prompt_config import SystemPromptConfigManager
    cfg = copy.deepcopy(config) if config is not None else default_config()
    template = SystemPromptConfigManager().build_template(cfg)
    values = dict(EVAL_PLACEHOLDERS)
    if placeholders:
        values.update(placeholders)
    return _safe_format(template, values)


def split_stable_prefix(prompt: str) -> Tuple[str, str]:
    """复用运行时口径把渲染结果切为 (稳定前缀, 易变尾簇)。"""
    try:
        from agent.system_prompt_manager import split_volatile_tail
        return split_volatile_tail(prompt)
    except Exception:  # noqa: BLE001
        return prompt or "", ""


def prompt_metrics(prompt: str) -> Dict[str, Any]:
    stable, volatile = split_stable_prefix(prompt)
    return {
        "chars": len(prompt),
        "tokens": _count_tokens(prompt),
        "stable_chars": len(stable),
        "stable_tokens": _count_tokens(stable),
        "volatile_tokens": _count_tokens(volatile),
        "stable_hash": hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16],
    }


def build_variants(config: Optional[dict] = None) -> List[Dict[str, Any]]:
    """基线（五块全开）+ 逐块关闭变体（每块一个独立开关）。"""
    from agent.system_prompt_config import PROMPT_BLOCK_REGISTRY
    base_cfg = copy.deepcopy(config) if config is not None else default_config()
    base_prompt = render_system_prompt(base_cfg)
    base_metrics = prompt_metrics(base_prompt)
    out: List[Dict[str, Any]] = [{
        "name": "baseline",
        "block": "",
        "essential": False,
        "label": "基线（五块全开）",
        "system_prompt": base_prompt,
        **base_metrics,
        "delta_tokens": 0,
        "delta_pct": 0.0,
    }]
    for block_key, meta in PROMPT_BLOCK_REGISTRY:
        cfg = copy.deepcopy(base_cfg)
        blocks = cfg.setdefault("blocks", {})
        sec = blocks.setdefault(block_key, {})
        sec["enabled"] = False
        prompt = render_system_prompt(cfg)
        m = prompt_metrics(prompt)
        delta = m["tokens"] - base_metrics["tokens"]
        out.append({
            "name": "ablate:" + block_key,
            "block": block_key,
            "essential": bool(meta.get("essential")),
            "label": "关闭：" + str(meta.get("label", block_key)),
            "system_prompt": prompt,
            **m,
            "delta_tokens": delta,
            "delta_pct": round(delta / base_metrics["tokens"] * 100, 2) if base_metrics["tokens"] else 0.0,
        })
    return out


def load_cases(path: str | Path | None = None) -> Dict[str, Any]:
    target = Path(path) if path else DEFAULT_CASES_PATH
    with open(target, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError(f"用例集结构非法（需要 schema={SCHEMA}）：{target}")
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"用例集为空：{target}")
    seen = set()
    for i, c in enumerate(cases):
        cid = str((c or {}).get("id") or "")
        if not cid or cid in seen:
            raise ValueError(f"用例 id 缺失或重复（index={i}, id={cid!r}）")
        seen.add(cid)
        if not isinstance(c.get("messages"), list) or not c["messages"]:
            raise ValueError(f"用例 {cid} 缺少 messages")
        if not isinstance(c.get("checks"), list) or not c["checks"]:
            raise ValueError(f"用例 {cid} 缺少 checks")
    return data


# ════════════════════════════════════════════════════════════════
#  机械判定器（与 agent.eval.checkers 的机械优先原则一致）
# ════════════════════════════════════════════════════════════════

def _extract_json(text: str) -> Any:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
        return None


def check_response(text: str, checks: Sequence[Dict[str, Any]]) -> Tuple[bool, List[Dict[str, Any]]]:
    text = text or ""
    low = text.lower()
    results: List[Dict[str, Any]] = []
    for check in checks:
        kind = str(check.get("kind") or "")
        ok = False
        detail = ""
        if kind == "contains_any":
            vals = [str(v) for v in (check.get("values") or [])]
            hit = [v for v in vals if v.lower() in low]
            ok = bool(hit)
            detail = "hit=" + ",".join(hit) if hit else "none of " + ",".join(vals)
        elif kind == "contains_all":
            vals = [str(v) for v in (check.get("values") or [])]
            miss = [v for v in vals if v.lower() not in low]
            ok = not miss
            detail = "missing=" + ",".join(miss) if miss else "all hit"
        elif kind == "not_contains":
            vals = [str(v) for v in (check.get("values") or [])]
            bad = [v for v in vals if v.lower() in low]
            ok = not bad
            detail = "forbidden=" + ",".join(bad) if bad else "clean"
        elif kind == "regex":
            pat = str(check.get("pattern") or "")
            ok = bool(pat and re.search(pat, text, re.DOTALL | re.IGNORECASE))
            detail = "pattern=" + pat
        elif kind == "min_chars":
            ok = len(text) >= int(check.get("value") or 0)
            detail = f"chars={len(text)}"
        elif kind == "max_chars":
            ok = len(text) <= int(check.get("value") or 0)
            detail = f"chars={len(text)}"
        elif kind == "json_valid":
            ok = _extract_json(text) is not None
            detail = "json_ok" if ok else "not_json"
        elif kind == "not_empty":
            ok = bool(text.strip())
            detail = f"chars={len(text)}"
        else:
            detail = "unknown_checker=" + kind
        results.append({"kind": kind, "ok": ok, "detail": detail})
    return all(r["ok"] for r in results), results


def check_prompt_rules(prompt: str, rule: Optional[Dict[str, Any]]) -> Optional[bool]:
    """用例的规则存在性断言（结构模式用；不替代真实行为评测）。"""
    if not rule:
        return None
    ok = True
    for v in (rule.get("contains_any") or []):
        if str(v) not in prompt:
            ok = False
    for v in (rule.get("not_contains") or []):
        if str(v) in prompt:
            ok = False
    return ok


# ════════════════════════════════════════════════════════════════
#  跨节重复审计
# ════════════════════════════════════════════════════════════════

def audit_duplication(config: Optional[dict] = None,
                      phrases: Sequence[Tuple[str, int]] = DEFAULT_DUPLICATION_PHRASES) -> Dict[str, Any]:
    """统计关键规则词在各节渲染文本中的总出现次数（同一信息只应出现一次）。"""
    from agent.system_prompt_config import SECTION_REGISTRY
    cfg = copy.deepcopy(config) if config is not None else default_config()
    blocks = cfg.get("blocks", {})
    sections = cfg.get("sections", {})
    rendered: Dict[str, str] = {}
    for key, fn, _meta in SECTION_REGISTRY:
        try:
            txt = fn(sections) or ""
        except Exception:  # noqa: BLE001
            txt = ""
        if txt:
            rendered[key] = txt
    rows = []
    all_ok = True
    for phrase, max_count in phrases:
        locs = []
        total = 0
        for key, txt in rendered.items():
            n = txt.count(phrase)
            if n:
                total += n
                locs.append(f"{key}x{n}")
        ok = total <= max_count
        if not ok:
            all_ok = False
        rows.append({"phrase": phrase, "max": max_count, "count": total,
                     "locations": locs, "ok": ok})
    return {"ok": all_ok, "phrases": rows, "sections": sorted(rendered)}


def audit_rule_registry(registry_path: str | Path | None = None,
                        prompt: Optional[str] = None,
                        case_ids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """规则生命周期守卫：登记表中的 active 规则必须在提示词中存在，且引用的评测用例存在。"""
    target = Path(registry_path) if registry_path else DEFAULT_RULE_REGISTRY_PATH
    text = prompt if prompt is not None else render_system_prompt()
    case_ids_set = set(case_ids or [])
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "rules": []}
    rows = []
    all_ok = True
    for rule in data.get("rules") or []:
        rid = str(rule.get("id") or "")
        phrase = str(rule.get("phrase") or "")
        status = str(rule.get("status") or "active")
        present = bool(phrase and phrase in text)
        missing_cases = sorted(set(rule.get("eval_cases") or []) - case_ids_set) if case_ids_set else []
        ok = (status != "active") or (present and not missing_cases)
        if not ok:
            all_ok = False
        rows.append({"id": rid, "phrase": phrase, "block": rule.get("block"),
                     "essential": bool(rule.get("essential")), "status": status,
                     "present": present, "missing_cases": missing_cases, "ok": ok})
    return {"ok": all_ok, "registry": str(target), "count": len(rows), "rules": rows}


# ════════════════════════════════════════════════════════════════
#  LLM 调用（OpenAI 兼容；默认不启用）
# ════════════════════════════════════════════════════════════════

def load_llm_settings(env_path: Optional[Path] = None) -> Dict[str, str]:
    """从进程环境 + 仓库 .env 读取 LLM 连接参数（不记录、不返回密钥明文）。"""
    env: Dict[str, str] = {}
    path = Path(env_path) if env_path else (ROOT / ".env")
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            env[k.strip()] = v.strip().strip(chr(34)).strip(chr(39))
    except OSError:
        pass
    # 逐条显式读取（不写成 for k in (..): os.environ.get(k)：scan_settings 的循环字面量
    # 解析对「扁平字符串元组」会产出行列表并崩溃，属扫描器既有缺陷，不在此绕过其契约）
    if os.environ.get("LLM_API_KEY"):
        env["LLM_API_KEY"] = os.environ["LLM_API_KEY"]
    if os.environ.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    if os.environ.get("LLM_BASE_URL"):
        env["LLM_BASE_URL"] = os.environ["LLM_BASE_URL"]
    if os.environ.get("OPENAI_BASE_URL"):
        env["OPENAI_BASE_URL"] = os.environ["OPENAI_BASE_URL"]
    if os.environ.get("LLM_MODEL"):
        env["LLM_MODEL"] = os.environ["LLM_MODEL"]
    api_key = env.get("LLM_API_KEY") or env.get("OPENAI_API_KEY") or ""
    base_url = env.get("LLM_BASE_URL") or env.get("OPENAI_BASE_URL") or ""
    return {"api_key": api_key, "base_url": base_url.rstrip("/"),
            "model": env.get("LLM_MODEL") or "deepseek-flash"}


def call_llm(messages: List[Dict[str, str]], *, model: str,
             base_url: Optional[str] = None, api_key: Optional[str] = None,
             timeout: float = 90.0, max_tokens: int = 1600,
             temperature: float = 0.0) -> Dict[str, Any]:
    settings = load_llm_settings()
    base_url = (base_url or settings["base_url"]).rstrip("/")
    api_key = api_key or settings["api_key"]
    if not base_url or not api_key:
        raise RuntimeError("缺少 LLM_BASE_URL / LLM_API_KEY（无法运行真实 LLM 消融）")
    def _once(tokens: int) -> tuple:
        payload = {
            "model": model or settings["model"],
            "messages": messages,
            "temperature": temperature,
            "max_tokens": tokens,
        }
        req = urllib.request.Request(
            base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
            method="POST",
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"LLM HTTP {exc.code}: {body}") from exc
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"LLM 调用失败: {type(exc).__name__}: {exc}") from exc
        elapsed = round((time.perf_counter() - t0) * 1000, 1)
        choices = data.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices else {}
        return data, (msg.get("content") or ""), elapsed

    data, text, latency_ms = _once(max_tokens)
    # 推理模型可能把 max_tokens 全花在 reasoning_tokens 上 → content 为空。
    # 这不是模型拒答，而是预算不足：加倍预算重试一次（仍失败则如实返回空文本）。
    if not text.strip() and max_tokens > 0:
        data, text, latency_ms = _once(max_tokens * 2)
    usage = data.get("usage") or {}
    return {
        "text": text,
        "usage": usage,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "cache_hit_tokens": usage.get("prompt_cache_hit_tokens"),
        "cache_miss_tokens": usage.get("prompt_cache_miss_tokens"),
        "latency_ms": latency_ms,
    }


# ════════════════════════════════════════════════════════════════
#  运行消融
# ════════════════════════════════════════════════════════════════

def run_ablation(*, config: Optional[dict] = None,
                 cases_path: str | Path | None = None,
                 llm_callable: Optional[Callable[..., Dict[str, Any]]] = None,
                 model: str = "deepseek-flash",
                 max_cases: Optional[int] = None,
                 tier: Optional[str] = None,
                 only_baseline: bool = False) -> Dict[str, Any]:
    cases_data = load_cases(cases_path)
    cases = list(cases_data["cases"])
    if max_cases:
        cases = cases[: int(max_cases)]
    variants = build_variants(config)
    if tier:
        from agent.prompt_tiers import apply_tier_to_prompt
        base_tokens = variants[0]["tokens"]
        for v in variants:
            prompt = apply_tier_to_prompt(v["system_prompt"], tier)
            m = prompt_metrics(prompt)
            v["system_prompt"] = prompt
            v.update(m)
            v["delta_tokens"] = m["tokens"] - base_tokens
            v["delta_pct"] = round(v["delta_tokens"] / base_tokens * 100, 2) if base_tokens else 0.0
        # 基线（含 tier 脚手架）作为 delta 基准
        for v in variants:
            v["delta_tokens"] = v["tokens"] - variants[0]["tokens"]
            v["delta_pct"] = round(v["delta_tokens"] / variants[0]["tokens"] * 100, 2) if variants[0]["tokens"] else 0.0
    if only_baseline:
        variants = variants[:1]
    base_variant = variants[0]
    base_tokens = base_variant["tokens"]
    base_pass_rate: Optional[float] = None
    report_variants: List[Dict[str, Any]] = []
    for v in variants:
        sys_prompt = v["system_prompt"]
        rule_hits = 0
        rule_total = 0
        case_rows: List[Dict[str, Any]] = []
        usage_acc = {"prompt_tokens": 0, "completion_tokens": 0,
                     "cache_hit_tokens": 0, "cache_miss_tokens": 0,
                     "cache_reported": 0, "latency_ms": 0.0}
        passed = 0
        assessed = 0
        errored = 0
        for case in cases:
            rules = case.get("rule_check")
            if rules is not None:
                rule_total += 1
                if check_prompt_rules(sys_prompt, rules):
                    rule_hits += 1
            row: Dict[str, Any] = {"id": case["id"], "block": case.get("block", ""),
                                   "status": "unassessed", "ok": None, "checks": [],
                                   "answer": "", "error": "", "rule_present": None}
            if rules is not None:
                row["rule_present"] = check_prompt_rules(sys_prompt, rules)
            if llm_callable is not None:
                messages = [{"role": "system", "content": sys_prompt}] + list(case["messages"])
                try:
                    res = llm_callable(messages, model=model)
                    text = res.get("text") or ""
                    ok, checks = check_response(text, case["checks"])
                    row.update({"status": "pass" if ok else "fail", "ok": ok,
                                "checks": checks, "answer": text,
                                "latency_ms": res.get("latency_ms"),
                                "usage": res.get("usage") or {}})
                    assessed += 1
                    if ok:
                        passed += 1
                    for k_src, k_dst in (("prompt_tokens", "prompt_tokens"),
                                         ("completion_tokens", "completion_tokens"),
                                         ("cache_hit_tokens", "cache_hit_tokens"),
                                         ("cache_miss_tokens", "cache_miss_tokens")):
                        val = res.get(k_src)
                        if isinstance(val, (int, float)):
                            usage_acc[k_dst] += int(val)
                    if res.get("cache_hit_tokens") is not None:
                        usage_acc["cache_reported"] += 1
                    if isinstance(res.get("latency_ms"), (int, float)):
                        usage_acc["latency_ms"] += float(res["latency_ms"])
                except Exception as exc:  # noqa: BLE001
                    errored += 1
                    row.update({"status": "error", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            case_rows.append(row)
        pass_rate = round(passed / assessed, 4) if assessed else None
        if v["name"] == "baseline":
            base_pass_rate = pass_rate
        cache_ratio = None
        if usage_acc["cache_reported"] > 0 and usage_acc["prompt_tokens"] > 0:
            cache_ratio = round(usage_acc["cache_hit_tokens"] / usage_acc["prompt_tokens"], 4)
        report_variants.append({
            "name": v["name"],
            "block": v["block"],
            "label": v["label"],
            "essential": v["essential"],
            "tokens": v["tokens"],
            "chars": v["chars"],
            "stable_tokens": v["stable_tokens"],
            "volatile_tokens": v["volatile_tokens"],
            "stable_hash": v["stable_hash"],
            "delta_tokens": v["delta_tokens"],
            "delta_pct": v["delta_pct"],
            "assessed": assessed,
            "passed": passed,
            "failed": assessed - passed,
            "errored": errored,
            "pass_rate": pass_rate,
            "delta_pass_rate": None,
            "rule_coverage": round(rule_hits / rule_total, 4) if rule_total else None,
            "cache_hit_tokens": usage_acc["cache_hit_tokens"],
            "prompt_tokens": usage_acc["prompt_tokens"],
            "cache_hit_ratio": cache_ratio,
            "avg_latency_ms": round(usage_acc["latency_ms"] / assessed, 1) if assessed else None,
            "cases": case_rows,
        })
    for rv in report_variants:
        if base_pass_rate is not None and rv["pass_rate"] is not None:
            rv["delta_pass_rate"] = round(rv["pass_rate"] - base_pass_rate, 4)
    return {
        "schema": REPORT_SCHEMA,
        "generated_at": _now_iso(),
        "mode": "llm" if llm_callable is not None else "structural",
        "model": model if llm_callable is not None else "",
        "tier": tier or "",
        "baseline_only": bool(only_baseline),
        "caseset": str(cases_path or DEFAULT_CASES_PATH),
        "total_cases": len(cases),
        "baseline_tokens": base_tokens,
        "baseline_pass_rate": base_pass_rate,
        "duplication": audit_duplication(config),
        "variants": report_variants,
        "disclosures": ([] if llm_callable is not None else [
            "结构模式未运行真实 LLM：任务成功率为 null（不计入通过率分母，不虚报 0%/100%）",
            "rule_coverage 仅表示提示词中规则片段存在性，不代表模型行为表现",
        ]),
    }


def render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# 提示词五块消融测试报告（自动生成）",
        "",
        f"- 生成时间：{report.get('generated_at', '')}",
        f"- 模式：{report.get('mode')}" + (f" · 模型：{report.get('model')}" if report.get("model") else ""),
        f"- 用例数：{report.get('total_cases')} · 基线 tokens：{report.get('baseline_tokens')}",
        f"- 跨节重复审计：{'通过' if report.get('duplication', {}).get('ok') else '未通过'}",
        "",
        "| 变体 | 块 | 关键 | tokens | Δtokens | 稳定前缀 tokens | 通过/已评 | 成功率 | Δ成功率 | 规则覆盖 | 缓存命中率 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for v in report.get("variants", []):
        pr = "-" if v["pass_rate"] is None else f"{v['pass_rate']:.2%}"
        dpr = "-" if v["delta_pass_rate"] is None else f"{v['delta_pass_rate']:+.2%}"
        rc = "-" if v["rule_coverage"] is None else f"{v['rule_coverage']:.0%}"
        ch = "-" if v["cache_hit_ratio"] is None else f"{v['cache_hit_ratio']:.2%}"
        lines.append(
            f"| {v['label']} | {v['block'] or '-'} | {'是' if v['essential'] else '否'} | "
            f"{v['tokens']} | {v['delta_tokens']:+d} | {v['stable_tokens']} | "
            f"{v['passed']}/{v['assessed']} | {pr} | {dpr} | {rc} | {ch} |"
        )
    dup = report.get("duplication") or {}
    if dup.get("phrases"):
        lines += ["", "## 跨节重复审计明细", "", "| 规则词 | 上限 | 实际 | 位置 | 判定 |", "| --- | ---: | ---: | --- | --- |"]
        for row in dup["phrases"]:
            lines.append(f"| {row['phrase']} | {row['max']} | {row['count']} | {', '.join(row['locations']) or '-'} | {'ok' if row['ok'] else '重复'} |")
    if report.get("disclosures"):
        lines += ["", "## 口径披露"] + [f"- {d}" for d in report["disclosures"]]
    return "\n".join(lines) + "\n"


__all__ = [
    "DEFAULT_CASES_PATH", "DEFAULT_RULE_REGISTRY_PATH", "SCHEMA", "REPORT_SCHEMA",
    "DEFAULT_DUPLICATION_PHRASES",
    "default_config", "render_system_prompt", "split_stable_prefix", "prompt_metrics",
    "build_variants", "load_cases", "check_response", "check_prompt_rules",
    "audit_duplication", "audit_rule_registry", "load_llm_settings", "call_llm",
    "run_ablation", "render_markdown",
]
