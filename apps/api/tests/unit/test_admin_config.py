"""The public app carries none of the admin panel (tracker row 62)."""

from __future__ import annotations


def test_public_app_has_no_admin_routes() -> None:
    from app.admin.main import create_admin_app
    from app.main import create_app

    public = {getattr(r, "path", "") for r in create_app().routes}
    assert not any(p.startswith("/admin") for p in public)
    # "/" and "/healthz" are generic paths both apps answer; nothing else may be shared.
    admin = {getattr(r, "path", "") for r in create_admin_app().routes} - {"", "/", "/healthz"}
    assert admin.isdisjoint(public)


def test_admin_app_has_no_api_docs() -> None:
    from app.admin.main import create_admin_app

    paths = {getattr(r, "path", "") for r in create_admin_app().routes}
    assert not paths & {"/docs", "/redoc", "/openapi.json"}
