from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

logger = logging.getLogger("url_guard")
_ALLOWED_SCHEMES = ("http", "https")
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECT_HOPS = 3
REASON_SCHEME = "仅允许 http/https URL"
REASON_NO_HOST = "URL 缺少主机名"
REASON_UNRESOLVED = "主机名无法解析"
REASON_BAD_ADDR = "地址解析异常"
REASON_INTERNAL = "禁止访问内网/保留地址"
class UrlBlockedError(RuntimeError):
    pass
def _ip_is_blocked(ip: ipaddress._BaseAddress) -> bool:  # type: ignore[name-defined]
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_reserved or ip.is_multicast or ip.is_unspecified
    )
def assert_public_http_url(url: str) -> str | None:
    try:
        parsed = urlparse(url)
    except ValueError:
        return REASON_UNRESOLVED
    if parsed.scheme not in _ALLOWED_SCHEMES:
        return REASON_SCHEME
    host = parsed.hostname or ""
    if not host:
        return REASON_NO_HOST
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port)
    except socket.gaierror:
        return REASON_UNRESOLVED
    except OSError:
        return REASON_UNRESOLVED
    if not infos:
        return REASON_UNRESOLVED
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return REASON_BAD_ADDR
        if _ip_is_blocked(ip):
            return REASON_INTERNAL
    return None
def fetch_guarded(
    session: Any,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    max_hops: int = _MAX_REDIRECT_HOPS,
) -> Any:
    reason = assert_public_http_url(url)
    if reason:
        raise UrlBlockedError(reason)
    current = url
    for _ in range(max_hops + 1):
        resp = session.get(
            current,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
        )
        if resp.status_code in _REDIRECT_CODES:
            location = resp.headers.get("location", "")
            if not location:
                raise UrlBlockedError("重定向缺少 location")
            current = urljoin(current, location)
            reason = assert_public_http_url(current)
            if reason:
                raise UrlBlockedError(f"重定向被拒（{reason}）")
            continue
        return resp
    raise UrlBlockedError("重定向次数超限")
