"""Safe HTTP / URL utilities shared by API routes, workers and provider adapters.

Provides:
- Strict URL / IP validation with cloud-metadata blocking and optional public-only enforcement.
- Origin matching so API keys and custom channel headers are never leaked to third-party CDNs
  or presigned object-storage URLs.
- Streaming downloads with hard byte limits and per-hop redirect validation.
- ``data:`` URI decoding for inline media payloads.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx

from ..errors import Conflict, ProviderError

_DATA_URL_RE = re.compile(r"^data:([^;,]+)?(?:;[^,]*)?;base64,(.*)$", re.IGNORECASE | re.DOTALL)
_ALIBABA_METADATA_NET = ipaddress.ip_network("100.100.100.200/32")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
# RFC 2544 benchmarking block, widely used as the Fake-IP DNS pool by local TUN proxies
# (Clash / Mihomo / sing-box / Surge).
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


def decode_data_url(raw: str) -> tuple[bytes, str] | None:
    """Decode a ``data:<mime>;base64,...`` URI, returning ``(bytes, mime)`` or ``None``."""
    value = (raw or "").strip()
    if not value.lower().startswith("data:"):
        return None
    match = _DATA_URL_RE.match(value)
    if not match:
        raise ProviderError("上游返回的 data URI 不是有效的 base64 编码", kind="upstream", retryable=False)
    mime = (match.group(1) or "image/png").strip().lower()
    encoded = re.sub(r"\s+", "", match.group(2) or "")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ProviderError("上游返回的 data URI 包含非法 base64 数据", kind="upstream", retryable=False) from exc
    if not data:
        raise ProviderError("上游返回了空的 data URI 内容", kind="upstream", retryable=False)
    return data, mime


def _effective_port(parts) -> int:
    try:
        if parts.port is not None:
            return parts.port
    except ValueError:
        return -1
    return 443 if parts.scheme.lower() == "https" else 80


def same_origin(url_a: str | None, url_b: str | None) -> bool:
    """Return True when two URLs share scheme, hostname and effective port."""
    if not url_a or not url_b:
        return False
    a = urlsplit(url_a.strip())
    b = urlsplit(url_b.strip())
    if not a.hostname or not b.hostname:
        return False
    return (
        a.scheme.lower() == b.scheme.lower()
        and a.hostname.lower() == b.hostname.lower()
        and _effective_port(a) == _effective_port(b)
    )


def _unwrap_ip(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_metadata_or_unusable(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Block cloud metadata, link-local, multicast and unspecified addresses unconditionally."""
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _ALIBABA_METADATA_NET:
        return True
    return False


def _is_public_global(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Require globally routable public IPs (blocks RFC1918, loopback, link-local, CGNAT, etc.)."""
    if _is_metadata_or_unusable(ip):
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False
    return bool(ip.is_global)


def _is_proxy_fake_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for RFC 2544 IPs (198.18.0.0/15) returned by local TUN Fake-IP DNS."""
    return isinstance(ip, ipaddress.IPv4Address) and ip in _FAKE_IP_NET


def _is_local_hostname(host: str) -> bool:
    lower = host.lower().rstrip(".")
    return lower == "localhost" or lower.endswith(".localhost") or lower.endswith(".local")


def is_local_or_private_url(raw: str | None) -> bool:
    """Return True if the configured channel base_url itself targets localhost or a private IP."""
    if not raw:
        return False
    parts = urlsplit(raw.strip())
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if _is_local_hostname(host) or host in ("127.0.0.1", "::1"):
        return True
    try:
        ip = _unwrap_ip(host)
    except ValueError:
        return False
    return not _is_public_global(ip)


def validate_url(
    raw: str,
    *,
    allow_private: bool = False,
    skip_dns: bool = False,
    error_cls: type[Exception] = Conflict,
    label: str = "地址",
) -> str:
    """Validate URL syntax, scheme, and resolved IP addresses against SSRF rules."""
    value = (raw or "").strip()
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https"):
        raise error_cls(f"只支持 http 或 https {label}")
    if not parts.hostname or parts.username or parts.password:
        raise error_cls(f"{label}不合法")
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise error_cls(f"{label}端口不合法") from exc

    # Always check literal IP hosts even when skip_dns=True (e.g. MockTransport tests).
    literal_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        literal_ip = _unwrap_ip(parts.hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        ips = [literal_ip]
    elif skip_dns:
        if not allow_private and _is_local_hostname(parts.hostname):
            raise error_cls("不允许访问内网或本机地址")
        return value
    else:
        if not allow_private and _is_local_hostname(parts.hostname):
            raise error_cls("不允许访问内网或本机地址")
        try:
            infos = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise error_cls(f"{label}无法解析") from exc
        ips = []
        for info in infos:
            try:
                ips.append(_unwrap_ip(str(info[4][0])))
            except ValueError as exc:
                raise error_cls(f"{label}解析结果不合法") from exc

    for ip in ips:
        if _is_metadata_or_unusable(ip):
            raise error_cls("不允许访问元数据或保留网络地址")
        if not allow_private and not _is_public_global(ip):
            # Allow RFC 2544 Fake-IP addresses (198.18.0.0/15) only when resolved via DNS
            # for a non-local hostname (used by local TUN proxies like Clash/Mihomo/sing-box).
            if literal_ip is None and _is_proxy_fake_ip(ip):
                continue
            raise error_cls("不允许访问内网或本机地址")
    return value


async def validate_url_async(
    raw: str,
    *,
    allow_private: bool = False,
    skip_dns: bool = False,
    error_cls: type[Exception] = Conflict,
    label: str = "地址",
) -> str:
    return await asyncio.to_thread(
        validate_url,
        raw,
        allow_private=allow_private,
        skip_dns=skip_dns,
        error_cls=error_cls,
        label=label,
    )


def _is_mock_client(client: httpx.AsyncClient) -> bool:
    return isinstance(getattr(client, "_transport", None), httpx.MockTransport)


async def stream_download(
    client: httpx.AsyncClient,
    raw_url: str,
    *,
    max_bytes: int,
    timeout: float = 120.0,
    headers: dict[str, str] | None = None,
    auth_origin: str | None = None,
    auth_headers: dict[str, str] | None = None,
    allow_private: bool = False,
    max_redirects: int = 5,
    error_cls: type[Exception] = ProviderError,
    label: str = "远程文件",
) -> tuple[bytes, str, str]:
    """Download a remote resource safely with per-hop SSRF validation and hard byte caps.

    Returns ``(data, content_type, final_url)``.
    """
    decoded = decode_data_url(raw_url)
    if decoded is not None:
        data, mime = decoded
        if len(data) > max_bytes:
            raise error_cls(f"{label}超过 {max_bytes // 1024 // 1024}MB 限制")
        return data, mime, raw_url

    skip_dns = _is_mock_client(client)
    current = await validate_url_async(
        raw_url,
        allow_private=allow_private,
        skip_dns=skip_dns,
        error_cls=error_cls,
        label=label,
    )

    for _ in range(max_redirects + 1):
        req_headers = dict(headers or {})
        if auth_headers and auth_origin and same_origin(current, auth_origin):
            req_headers.update(auth_headers)
        try:
            async with client.stream(
                "GET",
                current,
                headers=req_headers,
                timeout=timeout,
                follow_redirects=False,
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise error_cls(f"{label}重定向缺少目标")
                    current = await validate_url_async(
                        urljoin(current, location),
                        allow_private=allow_private,
                        skip_dns=skip_dns,
                        error_cls=error_cls,
                        label=label,
                    )
                    continue
                if response.status_code >= 400:
                    if issubclass(error_cls, ProviderError):
                        raise ProviderError(
                            f"下载{label}失败（HTTP {response.status_code}）",
                            kind="upstream",
                            status=response.status_code,
                        )
                    raise error_cls(f"{label}下载失败（HTTP {response.status_code}）")

                content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
                length = response.headers.get("content-length")
                if length and length.isdigit() and int(length) > max_bytes:
                    raise error_cls(f"{label}超过 {max_bytes // 1024 // 1024}MB 限制")

                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise error_cls(f"{label}超过 {max_bytes // 1024 // 1024}MB 限制")
                    chunks.append(chunk)
                data = b"".join(chunks)
                if not data:
                    if issubclass(error_cls, ProviderError):
                        raise ProviderError(f"上游返回了空的{label}", kind="upstream")
                    raise error_cls(f"{label}内容为空")
                return data, content_type, current
        except httpx.HTTPError as exc:
            if issubclass(error_cls, ProviderError):
                raise ProviderError(
                    f"下载{label}失败：{type(exc).__name__}",
                    kind="network",
                    retryable=True,
                ) from exc
            raise error_cls(f"{label}下载失败：{type(exc).__name__}") from exc

    raise error_cls(f"{label}重定向次数过多")
