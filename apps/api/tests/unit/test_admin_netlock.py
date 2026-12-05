"""The admin panel's home-network lock (tracker row 62)."""

from __future__ import annotations

import pytest

SUBNET = "192.168.50.0/24"
FGT = "192.168.50.1"


def _allowed(host):
    from app.admin.netlock import client_allowed, parse_networks

    return client_allowed(host, parse_networks(SUBNET), FGT)


def test_allowed_inside_subnet() -> None:
    assert _allowed("192.168.50.7")


def test_refused_outside_subnet() -> None:
    assert not _allowed("10.0.0.5")


def test_refused_fortigate_inside_subnet() -> None:
    assert not _allowed(FGT)


def test_ipv4_mapped_is_unwrapped() -> None:
    assert _allowed("::ffff:192.168.50.7")
    assert not _allowed(f"::ffff:{FGT}")


def test_empty_setting_refuses_everyone() -> None:
    from app.admin.netlock import client_allowed, parse_networks

    assert parse_networks("") == []
    assert not client_allowed("192.168.50.7", [], "")


def test_none_host_refused() -> None:
    assert not _allowed(None)
    assert not _allowed("not-an-ip")


def test_parse_networks_rejects_garbage() -> None:
    from app.admin.netlock import parse_networks

    with pytest.raises(ValueError):
        parse_networks("192.168.50.0/24,banana")


def test_parse_networks_takes_several() -> None:
    from app.admin.netlock import parse_networks

    assert len(parse_networks("127.0.0.0/8, 172.16.0.0/12")) == 2


async def _call(app, client_ip: str, path: str = "/healthz", headers=()):
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(
        transport=ASGITransport(app=app, client=(client_ip, 5000)), base_url="http://admin"
    ) as c:
        return await c.get(path, headers=dict(headers))


@pytest.fixture
def admin_app(monkeypatch):
    monkeypatch.setenv("ADMIN_ALLOWED_NETWORKS", SUBNET)
    monkeypatch.setenv("FORTIGATE_LAN_IP", FGT)
    from app.admin.config import get_admin_settings
    from app.admin.main import create_admin_app

    get_admin_settings.cache_clear()
    yield create_admin_app()
    get_admin_settings.cache_clear()


async def test_middleware_ignores_forwarded_headers(admin_app) -> None:
    r = await _call(
        admin_app,
        "10.0.0.5",
        headers={"x-forwarded-for": "192.168.50.7", "cf-connecting-ip": "192.168.50.7"}.items(),
    )
    assert r.status_code == 403
    assert r.text == "Forbidden"


async def test_middleware_refuses_fortigate(admin_app) -> None:
    r = await _call(admin_app, FGT)
    assert r.status_code == 403


async def test_middleware_sets_no_store_and_csp(admin_app) -> None:
    r = await _call(admin_app, "192.168.50.7")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_bad_setting_stops_the_app(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_ALLOWED_NETWORKS", "nonsense")
    from app.admin.config import get_admin_settings
    from app.admin.main import create_admin_app

    get_admin_settings.cache_clear()
    try:
        with pytest.raises(ValueError):
            create_admin_app()
    finally:
        get_admin_settings.cache_clear()
