# -*- coding: utf-8 -*-
"""商店发现（2026-12-20 万能能力转化器二期）：ClawHub / GitHub 搜索 → 结果只读。

返回每条结果都带 **download_url**（https 白名单内），前端把它填进既有「URL 来源」→
preview → commit 的路径；这里只做搜索与取值，不安装、不注册、不执行。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List
from urllib.parse import quote, urlencode

logger = logging.getLogger(__name__)

CLAWHUB_SEARCH = "https://clawhub.ai/api/v1/search"
GITHUB_SEARCH = "https://api.github.com/search/repositories"
STORE_LIMIT_MAX = 20


class StoreSearchError(RuntimeError):
    """商店搜索的显式失败（网络 / 429 / 非 JSON）。"""


def _get_json(url: str, *, timeout: float = 20.0) -> Any:
    """经既有 HttpClient（SSRF/出域守卫）GET JSON；失败抛 StoreSearchError。"""
    from .remote import validate_url
    from agent.web.http_client import HttpClient

    validate_url(url)
    client = HttpClient()
    try:
        res = client.get(url, timeout=timeout)
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass
    if not res.get("ok"):
        raise StoreSearchError(str(res.get("error") or "商店搜索请求失败")[:240])
    text = res.get("text") or ""
    try:
        return json.loads(text)
    except (TypeError, ValueError) as exc:
        raise StoreSearchError("商店返回了非 JSON 响应") from exc


def _clawhub_item(r: Dict[str, Any]) -> Dict[str, Any]:
    slug = str(r.get("slug") or "").strip()
    owner = str(r.get("ownerHandle") or "").strip()
    v = r.get("version")
    version = str((v or {}).get("version") if isinstance(v, dict) else (v or ""))
    q = {"slug": slug}
    # 【2026-12-20 真机实测】同名 slug 多个发布者时 ClawHub 下载接口回 409
    # （Ambiguous skill slug … Retry with ownerHandle）⇒ 必须带 ownerHandle。
    if owner:
        q["ownerHandle"] = owner
    if version:
        q["version"] = version
    canonical = "https://clawhub.ai/" + quote(owner) + "/skills/" + quote(slug) if owner else str(r.get("canonicalUrl") or "")
    trust = r.get("trust") if isinstance(r.get("trust"), dict) else {}
    return {
        # id 要带发布者：同名 slug 多家发布时仅 slug 会重复（前端多选会一选全选）
        "store": "clawhub", "id": "clawhub:" + ((owner + "/" + slug) if owner else slug),
        "name": str(r.get("displayName") or slug), "slug": slug, "author": owner,
        "description": str(r.get("summary") or "")[:500],
        "url": canonical, "download_url": "https://clawhub.ai/api/v1/download?" + urlencode(q),
        "downloads": int(r.get("downloads") or 0), "official": bool(r.get("official")),
        "version": version, "trust": str(trust.get("clawHubVerdict") or "")[:80],
        "installability": str(trust.get("installability") or "")[:80],
    }


def search_clawhub(query: str, limit: int = 8) -> List[Dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        raise StoreSearchError("搜索词不能为空")
    url = CLAWHUB_SEARCH + "?" + urlencode({"q": q})
    data = _get_json(url)
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise StoreSearchError("ClawHub 返回格式不可识别")
    return [_clawhub_item(r) for r in rows if isinstance(r, dict)][:limit]


def _github_item(r: Dict[str, Any]) -> Dict[str, Any]:
    full = str(r.get("full_name") or "").strip()
    branch = str(r.get("default_branch") or "main").strip() or "main"
    return {
        "store": "github", "id": "github:" + full,
        "name": str(r.get("name") or full), "slug": full, "author": str((r.get("owner") or {}).get("login") or ""),
        "description": str(r.get("description") or "")[:500],
        "url": str(r.get("html_url") or ""),
        "download_url": "https://codeload.github.com/" + quote(full) + "/zip/refs/heads/" + quote(branch),
        "downloads": int(r.get("stargazers_count") or 0), "official": False,
        "version": "", "trust": "", "installability": "",
        "stars": int(r.get("stargazers_count") or 0), "updated_at": str(r.get("updated_at") or ""),
        "topics": list(r.get("topics") or [])[:10],
    }


def search_github(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        raise StoreSearchError("搜索词不能为空")
    url = GITHUB_SEARCH + "?" + urlencode({"q": q, "per_page": int(limit)})
    data = _get_json(url)
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise StoreSearchError("GitHub 返回格式不可识别")
    return [_github_item(r) for r in rows if isinstance(r, dict)][:limit]


def search_store(query: str, *, source: str = "all", limit: int = 8) -> Dict[str, Any]:
    """搜索商店：source = clawhub | github | all。某源失败只进 errors，不拖垮另一源。"""
    q = str(query or "").strip()
    if not q:
        raise StoreSearchError("搜索词不能为空")
    n = max(1, min(int(limit or 8), STORE_LIMIT_MAX))
    src = str(source or "all").strip().lower()
    if src not in ("all", "clawhub", "github"):
        raise StoreSearchError("source 只能是 all / clawhub / github")
    out: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    if src in ("all", "clawhub"):
        try:
            out.extend(search_clawhub(q, n))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "clawhub", "error": str(exc)[:240]})
    if src in ("all", "github"):
        try:
            out.extend(search_github(q, min(n, 5)))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "github", "error": str(exc)[:240]})
    return {"query": q, "source": src, "count": len(out), "results": out, "errors": errors}


__all__ = ["StoreSearchError", "search_clawhub", "search_github", "search_store",
           "CLAWHUB_SEARCH", "GITHUB_SEARCH", "STORE_LIMIT_MAX"]
