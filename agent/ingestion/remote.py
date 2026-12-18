# -*- coding: utf-8 -*-
"""URL 来源下载（S3 万能能力转化器）——受限于域名白名单 + SSRF 守卫 + 大小上限。

只下载到 data/ingestion/downloads/<url-hash>/；不执行任何内容；下载后走既有
path → 适配器 → preview → … 链路。环境变量 CP_INGEST_URL_ALLOWLIST 控制域名白名单
（逗号分隔；默认 GitHub / ClawHub / skills.sh / claudeskills.info 等技能商店 /
api.github.com / objects.githubusercontent.com / clawhub.ai / clawhub.com）。
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse

DEFAULT_URL_HOSTS: Tuple[str, ...] = (
    # GitHub（源码仓库/直链）
    "github.com", "raw.githubusercontent.com", "codeload.github.com",
    "api.github.com", "objects.githubusercontent.com",
    # ClawHub / OpenClaw 技能商店
    "clawhub.ai", "clawhub.com",
    # 常见 Agent Skills 商店/目录（2026-12-19 Owner：白名单要扩）
    "skills.sh",
    "claudeskills.info",
    "claudemarketplaces.com",
    "claudemarket.ai",
    "skillsmp.com",
    "smithery.ai",
    "glama.ai",
    "mcp.so",
)
MAX_URL_DOWNLOAD_BYTES = 25 * 1024 * 1024
DEFAULT_DOWNLOAD_DIR = Path(__file__).resolve().parents[2] / "data" / "ingestion" / "downloads"


def allowed_hosts() -> List[str]:
    """白名单：环境变量优先（逗号分隔），否则默认列表。"""
    raw = os.environ.get("CP_INGEST_URL_ALLOWLIST", "").strip()
    if raw:
        return [h.strip().lower() for h in raw.split(",") if h.strip()]
    return list(DEFAULT_URL_HOSTS)


def _host_allowed(host: str) -> bool:
    host = (host or "").lower().strip(".")
    for h in allowed_hosts():
        if host == h or host.endswith("." + h):
            return True
    return False


def _safe_name(url: str) -> str:
    name = os.path.basename(urlparse(url).path.rstrip("/")) or "download.bin"
    return "".join(c if (c.isalnum() or c in "._-") else "_" for c in name)[:120] or "download.bin"


def validate_url(url: str) -> str:
    """只允许 https + 白名单主机；其余抛 InvalidSource（由 service 转 HTTP）。"""
    from .models import InvalidSource
    u = str(url or "").strip()
    if not u:
        raise InvalidSource("url 为空")
    parsed = urlparse(u)
    if parsed.scheme.lower() != "https":
        raise InvalidSource("URL 来源只接受 https://")
    if not parsed.hostname:
        raise InvalidSource("URL 缺少主机名")
    if not _host_allowed(parsed.hostname):
        raise InvalidSource("URL 主机不在白名单（CP_INGEST_URL_ALLOWLIST）")
    try:
        from agent.guardrails.ssrf_guard import check_url
        verdict = check_url(u, resolve=True)
    except Exception as exc:  # noqa: BLE001 fail-closed
        raise InvalidSource("URL 安全校验不可用，已拒绝") from exc
    if not getattr(verdict, "allowed", False):
        raise InvalidSource("URL 被 SSRF 守卫拒绝")
    return u


def _download_file(url: str, dest: Path) -> None:
    """实际下载（测试可 monkeypatch 此函数）；经过既有 HttpClient 的双层 SSRF 守卫。"""
    from agent.web.http_client import HttpClient
    client = HttpClient()
    try:
        result = client.download(url, str(dest))
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass
    if not isinstance(result, dict) or not result.get("ok"):
        raise OSError(str((result or {}).get("error") or "下载失败")[:200])


def fetch_url(url: str, *, download_dir: Optional[Path] = None) -> Path:
    """下载到 data/ingestion/downloads/<sha256(url)[:16]>/<filename> 并返回 path。

    同一 URL 已有文件时直接复用（commit 的 plan_id 重新校验依赖文件不变）。
    """
    from .models import SourceTooLarge
    u = validate_url(url)
    base = Path(download_dir) if download_dir else DEFAULT_DOWNLOAD_DIR
    key = hashlib.sha256(u.encode("utf-8")).hexdigest()[:16]
    dest_dir = base / key
    dest = dest_dir / _safe_name(u)
    if dest.is_file() and dest.stat().st_size > 0:
        if dest.stat().st_size <= MAX_URL_DOWNLOAD_BYTES:
            return dest
        raise SourceTooLarge(f"下载文件超过 {MAX_URL_DOWNLOAD_BYTES} 字节")
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        _download_file(u, dest)
    except Exception as exc:  # noqa: BLE001
        try:
            dest.unlink()
        except OSError:
            pass
        raise OSError("URL 下载失败") from exc
    try:
        size = dest.stat().st_size
    except OSError:
        size = 0
    if size <= 0:
        try: dest.unlink()
        except OSError: pass
        raise OSError("URL 下载为空")
    if size > MAX_URL_DOWNLOAD_BYTES:
        try: dest.unlink()
        except OSError: pass
        raise SourceTooLarge(f"下载文件超过 {MAX_URL_DOWNLOAD_BYTES} 字节")
    return dest


__all__ = ["DEFAULT_URL_HOSTS", "MAX_URL_DOWNLOAD_BYTES", "allowed_hosts",
           "validate_url", "fetch_url"]
