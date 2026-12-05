"""The public app carries none of the admin panel (tracker row 62)."""

from __future__ import annotations


def test_public_app_has_no_admin_routes() -> None:
    from app.admin.main import create_admin_app
    from app.main import create_app

    # Full paths from each app's schema: FastAPI 0.162 wraps included routers, so
    # app.routes alone lists only the top level (it made this test check nothing).
    public = set(create_app().openapi()["paths"])
    admin_all = set(create_admin_app().openapi()["paths"])
    assert "/users/{user_id}/delete" in admin_all  # the walk sees the panel's routes
    assert len(public) > 20
    assert not any(p.startswith("/admin") for p in public)
    # "/" and "/healthz" are generic paths both apps answer; nothing else may be shared.
    admin = admin_all - {"/", "/healthz"}
    assert admin.isdisjoint(public)


def test_admin_app_has_no_api_docs() -> None:
    from app.admin.main import create_admin_app

    paths = {getattr(r, "path", "") for r in create_admin_app().routes}
    assert not paths & {"/docs", "/redoc", "/openapi.json"}


def test_every_route_commits_before_it_replies() -> None:
    """Review, Important 1 (D-8): a yield dependency of the default scope closes after the
    response is sent, so its commit would run after the browser had its redirect."""
    from fastapi.routing import APIRoute

    from app.admin.db import get_sync_session
    from app.admin.main import create_admin_app

    def walk(dep, path):
        for sub in dep.dependencies:
            if sub.call is get_sync_session:
                yield path, sub.scope
            yield from walk(sub, path)

    def routes(items):
        # FastAPI 0.162 wraps an included router; step into it.
        for r in items:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                yield from routes(inner.routes)
            elif isinstance(r, APIRoute):
                yield r

    found = [
        (path, scope)
        for route in routes(create_admin_app().routes)
        for path, scope in walk(route.dependant, route.path)
    ]
    assert found, "no route uses get_sync_session?"
    assert [f for f in found if f[1] != "function"] == []


def test_compose_admin_trusts_no_forwarded_header() -> None:
    """Review, Important 2: uvicorn must not believe X-Forwarded-For from Docker's
    networks; the network lock believes it from the edge container only."""
    from pathlib import Path

    import yaml

    repo = Path(__file__).resolve().parents[4]
    env = yaml.safe_load((repo / "docker-compose.yml").read_text())["services"]["admin"]
    assert "FORWARDED_ALLOW_IPS" not in (env.get("environment") or {})
    assert "--forwarded-allow-ips" not in str(env.get("command"))


def test_page_styles_are_not_inline() -> None:
    """Review, Minor 1: CSP default-src 'self' blocks an inline <style>."""
    from pathlib import Path

    import app.admin as pkg

    templates = Path(pkg.__file__).parent / "templates"
    for t in templates.glob("*.html"):
        assert "<style" not in t.read_text(), t.name
    assert (Path(pkg.__file__).parent / "static" / "admin.css").is_file()


def test_worker_ping_stops_at_the_first_answer(monkeypatch) -> None:
    """Review, Minor 2: without limit, ping waits the whole timeout on every page."""
    from app.admin import sources
    from app.workers.celery_app import celery_app

    calls = []
    monkeypatch.setattr(
        celery_app.control, "ping", lambda **kw: calls.append(kw) or [{"w": {"ok": "pong"}}]
    )
    assert sources.ping_worker() is True
    assert calls[0].get("limit") == 1


def test_admin_redis_client_has_timeouts():
    """PR #120 deferred minor: a hung Redis must fail a panel request in seconds, not hang
    every one of them (redis-py waits forever by default)."""
    from app.admin.sessions import get_redis_sync

    kw = get_redis_sync().connection_pool.connection_kwargs
    assert kw["socket_timeout"] == 3
    assert kw["socket_connect_timeout"] == 3


def test_admin_redis_client_does_not_retry():
    """redis-py 8 retries 3 times by default, so a 3 s timeout could still be a 12 s wait."""
    from app.admin.sessions import get_redis_sync

    assert get_redis_sync().get_retry()._retries == 0
