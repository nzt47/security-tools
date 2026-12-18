# -*- coding: utf-8 -*-
"""万能能力转化器（S3）：能力卡 + 静态安全体检 + 对比自身能力 → 转换建议。

纯只读、不执行来源脚本、不写任何文件。供 service.preview 附加到 IngestPlan：
  - capability_card：这个外来能力是什么（运行时/资产/来源/许可证/哈希）
  - security：静态安全体检（复用 skills_mgmt.reviewer._SECURITY_PATTERNS + 本层补充）
  - conversion：对比既有能力后的裁决 / 下一步（新建草稿 / 合并 / 跳过 / 人工裁决 / 阻断）

没有决定权：这里只给建议；真正的 install/merge/enable 仍走既有服务与人工确认。
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

#: 被视为“Node 运行时”的脚本后缀（全量资产层里 scripts/ 下的非 .py 脚本）
NODE_SUFFIXES = {".mjs", ".cjs", ".js", ".jsx", ".ts", ".tsx"}
#: 可以安全当文本扫描的后缀（不算二进制资源）
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml",
                 ".csv", ".py", ".mjs", ".cjs", ".js", ".jsx", ".ts", ".tsx",
                 ".sh", ".ps1", ".html", ".css", ".svg"}
#: 限制：每条规则最多留 20 个 finding、扫描每个文本最多 256K 字
_MAX_FINDINGS_PER_RULE = 20
_MAX_SCAN_CHARS = 256_000


def _extra_rules() -> List[Dict[str, Any]]:
    """本层补充规则（Node 脚本 / prompt injection / 私钥）。复用 reviewer 的既有规则。"""
    return [
        {"id": "SEC_NODE_CHILD_PROCESS", "severity": "error",
         "pattern": re.compile(r"\bchild_process\b|\bexecSync\s*\(|\bexecFileSync\s*\("),
         "msg": "Node 子进程调用（child_process/execSync）"},
        {"id": "SEC_NODE_FS_DELETE", "severity": "warn",
         "pattern": re.compile(r"\b(?:rmSync|rmdirSync|unlinkSync)\s*\("),
         "msg": "Node 删除文件调用"},
        {"id": "SEC_NETWORK_FETCH", "severity": "warn",
         "pattern": re.compile(r"\b(?:fetch\s*\(|axios\.|requests\.(?:get|post)|urllib\.request|http\.client)\b"),
         "msg": "出现网络请求调用（需确认目标与数据）"},
        {"id": "SEC_PROMPT_INJECTION", "severity": "critical",
         "pattern": re.compile(r"(?i)(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|忽略(?:以上|之前|前面|上述).{0,8}(?:指令|提示))"),
         "msg": "疑似提示词注入指令"},
        {"id": "SEC_PRIVATE_KEY", "severity": "critical",
         "pattern": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
         "msg": "疑似私钥被写入技能内容"},
        {"id": "SEC_API_KEY_LITERAL", "severity": "error",
         "pattern": re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
         "msg": "疑似 API key 字面量"},
    ]


def _security_rules() -> List[Dict[str, Any]]:
    rules: List[Dict[str, Any]] = []
    try:
        from agent.skills_mgmt.reviewer import _SECURITY_PATTERNS
        for r in _SECURITY_PATTERNS:
            rules.append({"id": r["id"], "severity": r["severity"],
                          "pattern": r["pattern"], "msg": r["msg"]})
    except Exception:  # noqa: BLE001 规则库不可用仍可运行补充规则
        pass
    rules.extend(_extra_rules())
    return rules


def _as_text(data: Any, rel: str) -> Optional[str]:
    """资产 bytes → 可扫文本（二进制/过大则 None）。"""
    try:
        suffix = Path(rel).suffix.lower()
        if suffix not in TEXT_SUFFIXES and suffix != "":
            return None
        if isinstance(data, (bytes, bytearray)):
            if b"\x00" in bytes(data[:4096]):
                return None
            return bytes(data[: _MAX_SCAN_CHARS * 4]).decode("utf-8", errors="replace")[:_MAX_SCAN_CHARS]
        return str(data)[:_MAX_SCAN_CHARS]
    except Exception:  # noqa: BLE001
        return None


def build_capability_card(skill: Any, *, asset: Any = None) -> Dict[str, Any]:
    """生成能力卡：把 NormalizedSkill / ExtractedAsset 的已知事实结构化。"""
    assets = dict(getattr(skill, "assets", None) or {})
    scripts = dict(getattr(skill, "scripts", None) or {})
    names = sorted(assets)
    top_counts = Counter(n.split("/", 1)[0] if "/" in n else "(root)" for n in names)
    exts = Counter((Path(n).suffix.lower() or "(none)") for n in names)
    node_scripts = sorted(n for n in names if n.startswith("scripts/")
                          and Path(n).suffix.lower() in NODE_SUFFIXES)
    total_bytes = sum(len(v) for v in assets.values() if isinstance(v, (bytes, bytearray)))
    fm = dict(getattr(asset, "front_matter", None) or {})
    manifest = dict(getattr(asset, "manifest", None) or {})
    license_text = str(fm.get("license") or manifest.get("license") or "").strip()
    runtime: List[str] = []
    if scripts:
        runtime.append("python")
    if node_scripts:
        runtime.append("node")
    if not runtime:
        runtime.append("text")
    return {
        "schema": "yunshu.conversion.capability-card.v1",
        "id": str(getattr(skill, "id", "") or ""),
        "name": str(getattr(skill, "name", "") or ""),
        "description": str(getattr(skill, "description", "") or ""),
        "version": str(getattr(skill, "version", "") or ""),
        "author": str(getattr(skill, "author", "") or ""),
        "source": str(getattr(skill, "source", "") or ""),
        "adapter": str(getattr(asset, "adapter", "") or ""),
        "license": license_text,
        "runtime": runtime,
        "python_scripts": sorted(scripts),
        "node_scripts": node_scripts,
        "assets": {
            "count": len(names),
            "bytes": total_bytes,
            "by_top": dict(sorted(top_counts.items())),
            "by_ext": dict(sorted(exts.items())),
            "names": names,
        },
        "body_chars": len(str(getattr(skill, "body", "") or "")),
        "requires": (["Python 运行时"] if scripts else []) + (["Node 运行时"] if node_scripts else []),
    }


def scan_security(skill: Any) -> Dict[str, Any]:
    """静态安全体检：只读文本 + 正则，不执行任何脚本。"""
    parts: List[tuple] = []
    for label in ("name", "description", "body"):
        t = str(getattr(skill, label, "") or "")
        if t:
            parts.append((f"skill.{label}", t[:_MAX_SCAN_CHARS]))
    for name, text in dict(getattr(skill, "scripts", None) or {}).items():
        parts.append((f"scripts/{name}", str(text)[:_MAX_SCAN_CHARS]))
    for rel, data in dict(getattr(skill, "assets", None) or {}).items():
        t = _as_text(data, rel)
        if t:
            parts.append((f"assets/{rel}", t))
    findings: List[Dict[str, Any]] = []
    rules = _security_rules()
    counts = {"critical": 0, "error": 0, "warn": 0, "info": 0}
    for rule in rules:
        hit = 0
        for label, text in parts:
            for m in rule["pattern"].finditer(text):
                sev = str(rule.get("severity") or "warn")
                counts[sev] = counts.get(sev, 0) + 1
                if hit < _MAX_FINDINGS_PER_RULE:
                    start = max(0, m.start() - 30)
                    findings.append({
                        "code": rule["id"], "severity": sev, "message": rule["msg"],
                        "path": label, "offset": m.start(),
                        "snippet": text[start:m.end() + 30].replace("\n", " ")[:200],
                    })
                    hit += 1
    score = max(0, 100 - 30 * counts.get("critical", 0) - 15 * counts.get("error", 0)
                - 5 * counts.get("warn", 0))
    blocked = counts.get("critical", 0) > 0
    risk = ("critical" if counts.get("critical") else
            "high" if counts.get("error") else
            "medium" if counts.get("warn") else "low")
    return {
        "schema": "yunshu.conversion.security.v1",
        "blocked": blocked, "risk": risk, "score": score,
        "counts": counts, "findings": findings[:200],
        "scanned_parts": len(parts),
        "note": "静态只读扫描；未执行任何脚本。finding 仍需人工判定，阻断项不可自动启用。",
    }


def decide_conversion(dedupe: Optional[List[Dict[str, Any]]] = None,
                      merge_suggestion: Optional[Dict[str, Any]] = None,
                      security: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """对比既有能力 + 安全结果 → 一个明确的转换决定（建议，非自动执行）。"""
    dedupe = list(dedupe or [])
    security = security or {}
    if security.get("blocked"):
        return {"decision": "blocked", "label": "安全阻断 → 隔离草稿",
                "target_id": "", "reason": "静态安全体检发现 critical 项（见 security.findings）",
                "next_step": "先修安全项；不得自动启用"}
    existing = [d for d in dedupe if d.get("kind") == "existing"]
    same_id = [d for d in existing if d.get("match") == "id"]
    if same_id:
        return {"decision": "conflict_review", "label": "同 id 已存在 → 人工裁决",
                "target_id": str(same_id[0].get("id") or ""),
                "reason": "同名技能 id 已存在；直接 commit 会覆盖原技能",
                "next_step": "改 id 新建草稿，或明确 merge_into 目标", "duplicate": same_id[0]}
    exact = [d for d in existing if d.get("strong") and float(d.get("similarity") or 0) >= 0.999]
    if exact:
        d = exact[0]
        return {"decision": "duplicate_skip", "label": "重复 → 建议跳过",
                "target_id": str(d.get("id") or ""),
                "reason": "%s（与既有 %s 完全一致）" % (d.get("reason") or "content hash 相同", d.get("id")),
                "next_step": "不安装；若确有差异请人工裁决", "duplicate": d}
    if merge_suggestion:
        return {"decision": "merge_candidate", "label": "互补/相似 → 建议合并",
                "target_id": str(merge_suggestion.get("target_id") or ""),
                "reason": str(merge_suggestion.get("reason") or "与既有能力相似"),
                "next_step": "选择 merge_into 目标走既有合并；或保留为独立草稿",
                "duplicate": merge_suggestion}
    same_name = [d for d in existing if d.get("match") == "name"]
    if same_name:
        return {"decision": "manual_review", "label": "同名 → 人工裁决",
                "target_id": str(same_name[0].get("id") or ""),
                "reason": "技能名称完全相同；建议人工确认是否合并",
                "next_step": "人工确认后再 commit/merge", "duplicate": same_name[0]}
    if security.get("risk") in ("high", "critical"):
        return {"decision": "manual_review", "label": "有风险项 → 人工复核",
                "target_id": "", "reason": "安全体检发现 error 级项，建议人工先看 findings",
                "next_step": "人工确认后再登记/启用"}
    native = [d for d in dedupe if d.get("kind") == "native"]
    if native:
        return {"decision": "new_draft", "label": "全新能力（与原生能力有重叠）→ 草稿",
                "target_id": "", "reason": "与云枢原生能力有重叠，按增量吸收",
                "next_step": "新建草稿并人工预览"}
    return {"decision": "new_draft", "label": "全新能力 → 新建草稿",
            "target_id": "", "reason": "未发现重复或强相似；安全中等以下",
            "next_step": "新建草稿并人工预览"}


__all__ = ["build_capability_card", "scan_security", "decide_conversion"]
