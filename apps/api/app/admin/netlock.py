"""The home-network lock in front of every admin page (tracker row 62).

It reads only the connection's own address (ASGI scope["client"]), never a header. In
production uvicorn sets that from Caddy's X-Forwarded-For, which Caddy's :8081 listener
fills with the TCP peer it saw; uvicorn believes that header only from Docker's
networks (FORWARDED_ALLOW_IPS).
"""

from __future__ import annotations

import ipaddress
from typing import Any

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

SECURITY_HEADERS = [
    (b"cache-control", b"no-store"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (
        b"content-security-policy",
        b"default-src 'self'; form-action 'self'; frame-ancestors 'none'",
    ),
]


def parse_networks(value: str) -> list[Network]:
    """Comma-separated CIDRs. Raises ValueError on anything that isn't one."""
    parts = [part.strip() for part in value.split(",")]
    return [ipaddress.ip_network(part, strict=False) for part in parts if part]


def _address(host: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not host:
        return None
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def client_allowed(host: str | None, allowed: list[Network], refused_ip: str) -> bool:
    addr = _address(host)
    if addr is None:
        return False
    refused = _address(refused_ip)
    if refused is not None and addr == refused:
        return False
    return any(addr in net for net in allowed)


class NetworkLockMiddleware:
    """Pure ASGI: 403 for any peer outside the allowed networks; security headers on all."""

    def __init__(self, app: Any, allowed: list[Network], refused_ip: str) -> None:
        self.app = app
        self.allowed = allowed
        self.refused_ip = refused_ip

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + SECURITY_HEADERS
            await send(message)

        client = scope.get("client")
        if not client_allowed(client[0] if client else None, self.allowed, self.refused_ip):
            await send_with_headers(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")],
                }
            )
            await send({"type": "http.response.body", "body": b"Forbidden"})
            return
        await self.app(scope, receive, send_with_headers)
