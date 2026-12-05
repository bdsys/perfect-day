"""The home-network lock in front of every admin page (tracker row 62).

It judges the connection's own address (ASGI scope["client"]). One exception: when that
address is the edge container's (Caddy, found by name on Docker's network), it judges
the X-Forwarded-For Caddy's :8081 listener set, which is the TCP peer Caddy saw. Any
other container, and the Docker gateway (any process on the host), is judged by its own
address, which the allowed networks never include, whatever header it sends. uvicorn
believes no forwarded header itself (no FORWARDED_ALLOW_IPS).
"""

from __future__ import annotations

import ipaddress
import socket
import time
from collections.abc import Callable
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


def edge_addresses(host: str) -> set[str]:
    """The addresses Docker's DNS gives for <host>; empty if it doesn't resolve."""
    if not host:
        return set()
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return set()
    return {str(_address(str(info[4][0]))) for info in infos if _address(str(info[4][0]))}


def effective_client(peer: str | None, forwarded: str | None, edge_ips: set[str]) -> str | None:
    """The address to judge: the peer's own, or, from the edge, the one it forwarded.

    From the edge, X-Forwarded-For must hold exactly one valid address (Caddy replaces
    the header with the TCP peer); anything else is refused (None).
    """
    peer_addr = _address(peer)
    if peer_addr is None or str(peer_addr) not in edge_ips:
        return peer
    parts = [p.strip() for p in (forwarded or "").split(",")]
    if len(parts) != 1 or _address(parts[0]) is None:
        return None
    return parts[0]


class _EdgeCache:
    """Looks the edge up again at most every 30 s: a deploy recreates it, maybe with a
    new address."""

    TTL = 30.0

    def __init__(self, host: str, resolve: Callable[[str], set[str]]) -> None:
        self.host, self.resolve = host, resolve
        self.ips: set[str] = set()
        self.at = float("-inf")

    def get(self) -> set[str]:
        if not self.host:
            return set()
        now = time.monotonic()
        if now - self.at > self.TTL:
            self.ips, self.at = self.resolve(self.host), now
        return self.ips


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

    def __init__(
        self,
        app: Any,
        allowed: list[Network],
        refused_ip: str,
        edge_host: str = "",
        resolve: Callable[[str], set[str]] = edge_addresses,
    ) -> None:
        self.app = app
        self.allowed = allowed
        self.refused_ip = refused_ip
        self.edge = _EdgeCache(edge_host, resolve)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + SECURITY_HEADERS
            await send(message)

        peer = scope.get("client")
        forwarded = None
        for name, value in scope.get("headers") or []:
            if name == b"x-forwarded-for":
                # A repeated header counts as several addresses: refused from the edge.
                text = value.decode("latin-1")
                forwarded = text if forwarded is None else f"{forwarded},{text}"
        host = effective_client(peer[0] if peer else None, forwarded, self.edge.get())
        if host is None or not client_allowed(host, self.allowed, self.refused_ip):
            await send_with_headers(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")],
                }
            )
            await send({"type": "http.response.body", "body": b"Forbidden"})
            return
        # Downstream (the sign-in lockout, audit) sees the visitor, not Caddy.
        scope = {**scope, "client": (host, peer[1] if peer and host == peer[0] else 0)}
        await self.app(scope, receive, send_with_headers)
