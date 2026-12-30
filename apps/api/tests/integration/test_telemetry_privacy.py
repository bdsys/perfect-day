"""Row 81: nothing private leaves in a span, and a dead collector never slows a request.

The real app, the test database and the real scrubbing exporter: only the last hop (the
OTLP exporter) is swapped for an in-memory one.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch

import asyncpg.exceptions as pg
import httpcore
import httpx
import kombu
import pytest
import pytest_asyncio
import sqlalchemy.exc
from httpx import ASGITransport, AsyncClient
from opentelemetry import trace
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.telemetry import setup_telemetry
from app.core.telemetry_scrub import (
    ALLOWED_AI_METRIC_ATTRIBUTES,
    ALLOWED_CELERY_METRIC_ATTRIBUTES,
    ALLOWED_HOST_METRIC_ATTRIBUTES,
    ALLOWED_METRIC_ATTRIBUTES,
    ALLOWED_SERVER_METRIC_ATTRIBUTES,
    ALLOWED_UPLOAD_METRIC_ATTRIBUTES,
)
from tests.integration.party_helpers import _new_party, _owner, _publish, _token_of
from tests.integration.sharing_helpers import register
from tests.telemetry_helpers import turn_telemetry_off

TITLE = "Zoo trip with Grandma Pearl"
PLACE = "12 Elm Street"
EMAIL = "pearl@example.com"
LAT, LON = 47.6062, -122.3321
EVENT_ID = "evtSECRET123"
GOOGLE_TOKEN = "ya29.SECRETACCESS"  # noqa: S105  # made up

FORBIDDEN = [
    "S3CRETTOKEN",
    "Zoo trip",
    "Grandma Pearl",
    PLACE,
    EMAIL,
    "47.6062",
    "47.61",  # what Open-Meteo is actually sent (row 114 rounds to 2 places)
    "-122.33",
    EVENT_ID,
    GOOGLE_TOKEN,
    "testclient",
    "127.0.0.1",
    "SEARCHEDWORD",
]
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# Normalized SQL uses `?` for its placeholders: the one place a `?` is not a query string.
_STATEMENT_KEYS = {"db.statement", "db.query.text"}
# What would tell a third party about our traces (controller ruling, row 81 fix round 1).
TRACE_HEADERS = ("traceparent", "tracestate", "baggage", "x-amzn-trace-id")


@pytest.fixture
def exported(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    spans = InMemorySpanExporter()
    metrics = InMemoryMetricReader()
    assert setup_telemetry("api", exporter=spans, metric_reader=metrics)
    yield spans, metrics
    turn_telemetry_off()


@pytest_asyncio.fixture
async def traced(exported, client):
    """The test client, with the database engine the app makes itself, as in production.

    `client` hands the app an engine it made before telemetry was on; this one comes from
    `get_engine()`, after."""
    import app.core.database as db

    saved = db._engine, db._session_factory
    db._engine = db._session_factory = None
    yield client
    if db._engine is not None:
        await db._engine.dispose()
    db._engine, db._session_factory = saved


def _finished(exporter: InMemorySpanExporter) -> list[ReadableSpan]:
    provider = trace.get_tracer_provider()
    assert provider.force_flush()  # type: ignore[attr-defined]
    return list(exporter.get_finished_spans())


def _text(span: ReadableSpan, *, statements: bool = True) -> str:
    attrs = {
        k: v for k, v in (span.attributes or {}).items() if statements or k not in _STATEMENT_KEYS
    }
    return " ".join(
        [
            span.name,
            repr(attrs),
            repr([(e.name, dict(e.attributes or {})) for e in span.events]),
            repr([dict(link.attributes or {}) for link in span.links]),
            repr(dict(span.resource.attributes)),
            repr(span.status.description),
        ]
    )


def _failing_commit():
    """Row 78's pattern: the save fails with the saved values in the error's text."""

    async def commit(self):
        await self.flush()  # the real INSERT runs, with the values as parameters
        orig = pg.CheckViolationError.new(
            {
                "M": 'new row for relation "parties" violates check constraint "ck_x"',
                "D": f"Failing row contains ({TITLE}, {PLACE}, {EMAIL})",
                "C": "23514",
                "S": "ERROR",
            }
        )
        raise sqlalchemy.exc.IntegrityError(
            "INSERT INTO parties (title, place, note) VALUES ($1, $2, $3)",
            (TITLE, PLACE, EMAIL),
            orig,
        )

    return patch.object(AsyncSession, "commit", commit)


def _google_and_weather() -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.open-meteo.com":
            return httpx.Response(200, json={"daily": {"time": []}})
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "items": [{"id": EVENT_ID, "summary": TITLE, "location": PLACE}],
                    "nextPageToken": EVENT_ID,
                },
            )
        return httpx.Response(200, json={"items": [], "nextSyncToken": "sync1"})

    return httpx.MockTransport(handle)


def _network(mock: httpx.MockTransport, sent: list[dict[str, str]]):
    """Answer outbound calls below httpx's real transport, so its instrumentation runs.

    *sent* collects the headers each request really carried."""

    async def handle(self, req: httpcore.Request) -> httpcore.Response:
        sent.append({k.decode().lower(): v.decode() for k, v in req.headers})
        request = httpx.Request(
            req.method.decode(), bytes(req.url).decode(), headers=list(req.headers)
        )
        response = await mock.handle_async_request(request)
        content = await response.aread()
        return httpcore.Response(
            response.status_code, headers=response.headers.raw, content=content
        )

    return patch.object(httpcore.AsyncConnectionPool, "handle_async_request", handle)


async def test_nothing_private_leaves_in_a_span(traced: AsyncClient, exported):
    from app.workers import calendar_sync, open_meteo, tasks

    spans_out, metrics_out = exported

    # A public link, with a real secret.
    headers, did = await _owner(traced, EMAIL, tier="family", name="Grandma Pearl")
    soon = (date.today() + timedelta(days=7)).isoformat()  # links close after the party
    party = await _new_party(traced, headers, did, title=TITLE, place=PLACE, party_date=soon)
    await _publish(traced, headers, party["id"])
    token = await _token_of(traced, headers, party["id"])
    assert (await traced.get(f"/v1/public/{token}")).status_code == 200

    # A 404 on a made-up secret, with a query string.
    assert (await traced.get("/v1/public/S3CRETTOKEN/nope?x=1")).status_code == 404

    # A save that fails with the values in the error.
    app = traced._transport.app  # type: ignore[attr-defined]
    raw = AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    )
    with _failing_commit():
        r = await raw.post(
            f"/v1/diaries/{did}/parties",
            json={
                "title": TITLE,
                "party_date": "2026-12-14",
                "start_time": "14:00:00",
                "place": PLACE,
                "note": EMAIL,
            },
            headers=headers,
        )
    await raw.aclose()
    assert r.status_code == 500, r.text

    # A search: the words travel in the body and reach the database as parameters.
    r = await traced.post(
        f"/v1/diaries/{did}/entries/search", json={"q": f"SEARCHEDWORD {TITLE}"}, headers=headers
    )
    assert r.status_code == 200, r.text

    # A Celery task given the same values, failing with them; and the same task queued
    # (the publish is stopped at the broker's door).
    inner = AsyncMock(side_effect=RuntimeError(f"{TITLE} at {PLACE}, {EMAIL}"))
    with patch.object(tasks, "_cancel_calendar_event", inner):
        await asyncio.to_thread(
            tasks.cancel_calendar_event.apply, args=[EVENT_ID, TITLE], throw=False
        )
    assert inner.await_count >= 1
    with patch.object(kombu.Producer, "publish") as publish:
        tasks.cancel_calendar_event.delay(EVENT_ID, TITLE)
    publish.assert_called_once()

    # Redis through the app's own client: a key with an id in it, an email as the value.
    from app.core.dependencies import get_redis, get_s3

    await get_redis().set(f"reauth:{uuid.uuid4()}:x", EMAIL, ex=60)

    # Photo storage, watching the headers each request carries.
    stored: list[dict[str, str]] = []
    s3 = get_s3()
    s3.meta.events.register(
        "before-send.s3", lambda request, **_: stored.append(dict(request.headers))
    )
    s3.head_bucket(Bucket="photos-test")
    assert stored

    # Open-Meteo and Google Calendar, answered below httpx's real transport.
    sent: list[dict[str, str]] = []
    with _network(_google_and_weather(), sent):
        await open_meteo.fetch_daily(LAT, LON, date.today())  # the forecast host
        now = datetime.now(UTC)
        events, _ = await calendar_sync._fetch_events(
            EMAIL,
            None,
            {"Authorization": f"Bearer {GOOGLE_TOKEN}"},
            time_min=now - timedelta(days=1),
            time_max=now,
        )
    assert events[0]["id"] == EVENT_ID

    # No trace headers leave the house: not to Google, Open-Meteo or the photo store.
    assert len(sent) == 3
    for request_headers in [*sent, *({k.lower(): v for k, v in h.items()} for h in stored)]:
        for name in TRACE_HEADERS:
            assert name not in request_headers, (name, request_headers)

    spans = _finished(spans_out)
    forbidden = [*FORBIDDEN, token]
    for span in spans:
        text = _text(span)
        for value in forbidden:
            assert value not in text, (value, span.name)
        assert not UUID.search(text), span.name
        assert "?" not in _text(span, statements=False), span.name

    # Every path above made its spans: the checks above were not vacuous.
    names = [s.name for s in spans]
    assert any(n.startswith("apply_async/") for n in names), names
    assert any(
        s.kind == SpanKind.SERVER and (s.attributes or {}).get("http.response.status_code") == 404
        for s in spans
    ), names
    assert "POST /v1/diaries/{diary_id}/entries/search" in names
    redis = [s for s in spans if (s.attributes or {}).get("db.system") == "redis"]
    assert redis, names
    assert any((s.attributes or {}).get("rpc.service") == "S3" for s in spans), names
    task_runs = [s for s in spans if s.name.startswith("run/")]
    assert any(
        e.attributes and e.attributes.get("exception.type") for s in task_runs for e in s.events
    ), [s.events for s in task_runs]

    # Errors keep their type.
    saves = [s for s in spans if s.name == "POST /v1/diaries/{diary_id}/parties"]
    assert any(
        e.attributes and e.attributes.get("exception.type") for s in saves for e in s.events
    ), [s.events for s in saves]

    # Outbound calls keep their host; the API's own requests don't say which address they
    # were made to (on the home network, the NUC's LAN address).
    hosts = {s.attributes.get("server.address") for s in spans if s.attributes}
    assert {"api.open-meteo.com", "www.googleapis.com"} <= hosts
    for s in spans:
        if s.kind == SpanKind.SERVER:
            assert not {"server.address", "server.port"} & set(s.attributes or {}), s.name

    # An API request's SQL spans are its children.
    by_id = {s.context.span_id: s for s in spans}
    (page,) = [s for s in spans if s.name == "GET /v1/public/{token}"]

    def under_page(s: ReadableSpan) -> bool:
        while s.parent is not None:
            if s.parent.span_id == page.context.span_id:
                return True
            parent = by_id.get(s.parent.span_id)
            if parent is None:
                return False
            s = parent
        return False

    sql = [s for s in spans if s.attributes and "db.system" in s.attributes and under_page(s)]
    assert sql, "no SQL spans under the public page's request"
    assert all(s.context.trace_id == page.context.trace_id for s in sql)

    # Metrics: every instrument has its View, and keeps only allowed attributes.
    data = metrics_out.get_metrics_data()
    assert data is not None
    pools: set[object] = set()
    servers: set[str] = set()
    for resource_metrics in data.resource_metrics:
        assert set(resource_metrics.resource.attributes) <= {
            "service.name",
            "service.version",
            "service.instance.id",
            "deployment.environment",
        }
        for scope_metrics in resource_metrics.scope_metrics:
            scope = scope_metrics.scope.name
            if scope.endswith("system_metrics"):
                allowed = ALLOWED_HOST_METRIC_ATTRIBUTES
            elif scope.endswith("celery"):
                allowed = ALLOWED_CELERY_METRIC_ATTRIBUTES
            elif scope == "perfectday.ai":  # row 135: our AI call numbers
                allowed = ALLOWED_AI_METRIC_ATTRIBUTES
            elif scope == "perfectday.uploads":  # photo upload tries
                allowed = ALLOWED_UPLOAD_METRIC_ATTRIBUTES
            elif scope.endswith((".fastapi", ".asgi")):
                allowed = ALLOWED_SERVER_METRIC_ATTRIBUTES
                servers.add(scope)
            else:
                allowed = ALLOWED_METRIC_ATTRIBUTES
            for metric in scope_metrics.metrics:
                for point in metric.data.data_points:
                    keys = set(point.attributes or {})
                    assert keys <= allowed, (scope, metric.name, keys - allowed)
                    text = repr(dict(point.attributes or {}))
                    for value in forbidden:
                        assert value not in text, (value, metric.name)
                    pools.add((point.attributes or {}).get("db.client.connection.pool.name"))
                    # Exemplars would carry the attributes the View dropped.
                    assert not getattr(point, "exemplars", None), (metric.name, point.exemplars)
    # The app's pool is named, not labelled with the database's address.
    assert "app" in pools
    # The request metrics were there to check.
    assert servers, "no http.server metrics"


async def test_no_special_day_leaves(traced: AsyncClient, exported):
    """Row 140: which days someone keeps can hint at a family's religion."""
    from app.services.special_days import special_days_now

    spans_out, metrics_out = exported
    app = traced._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[special_days_now] = lambda: datetime(2027, 3, 23, 18, tzinfo=UTC)
    headers, did = await _owner(traced, EMAIL, tier="family", name="Sam")
    skipped = {"day": "purim", "date": "2027-03-23", "skipped": True}
    for method, path, body in (
        ("PUT", "/v1/special-days/choice", {"day": "purim", "on": True}),
        ("PUT", "/v1/special-days/skip", skipped),
        ("PUT", "/v1/special-days/skip", {**skipped, "skipped": False}),
        ("GET", f"/v1/diaries/{did}/special-days", None),
        ("GET", "/v1/bell", None),
        ("GET", "/v1/special-days", None),
        ("POST", f"/v1/diaries/{did}/special-days/entry", {"day": "purim"}),
    ):
        r = await traced.request(method, path, json=body, headers=headers)
        assert r.status_code in (200, 204), (path, r.text)
        if path == "/v1/bell":
            assert "Purim" in r.text  # so the choice did reach every place that handles one

    spans = _finished(spans_out)
    assert "POST /v1/diaries/{diary_id}/special-days/entry" in [s.name for s in spans]
    for text in [*map(_text, spans), repr(metrics_out.get_metrics_data())]:
        assert "purim" not in text.lower() and "2027-03-23" not in text


async def test_health_routes_make_no_spans(traced: AsyncClient, exported):
    """Polling (the admin panel, deploys) must not drown real traffic."""
    spans_out, _ = exported
    before = len(_finished(spans_out))

    assert (await traced.get("/healthz")).status_code == 200
    assert (await traced.get("/readyz")).status_code == 200

    assert [s.name for s in _finished(spans_out)[before:]] == []


async def test_readyz_first_after_a_restart_leaves_queries_traced(traced: AsyncClient, exported):
    """A deploy's smoke test is often the first thing to touch the database: the engine it
    makes must still trace queries (12-23: API traces had no query spans after restarts)."""
    import sqlalchemy

    from app.core.database import get_engine

    spans_out, _ = exported
    assert (await traced.get("/readyz")).status_code == 200
    before = len(_finished(spans_out))

    async with get_engine().connect() as conn:
        await conn.execute(sqlalchemy.text("SELECT 1"))

    assert "SELECT" in [s.name for s in _finished(spans_out)[before:]]


async def test_a_queued_task_joins_its_callers_trace(monkeypatch):
    """In the worker, a task's span continues the trace that queued it: the trace context
    travels in the Celery message, and only there."""
    from celery.app.trace import build_tracer

    from app.workers import tasks
    from app.workers.celery_app import celery_app

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    spans_out = InMemorySpanExporter()
    assert setup_telemetry("worker", exporter=spans_out)
    try:
        with trace.get_tracer("test").start_as_current_span("caller") as caller:
            with patch.object(kombu.Producer, "publish") as publish:
                tasks.cancel_calendar_event.delay(EVENT_ID, "x")
        message_headers = publish.call_args.kwargs["headers"]
        assert "traceparent" in message_headers

        # Run it as the worker would: the message's headers become the task's request.
        task = celery_app.tasks[tasks.cancel_calendar_event.name]
        request = {**message_headers, "is_eager": False, "delivery_info": {}}
        with patch.object(tasks, "_cancel_calendar_event", AsyncMock()):
            await asyncio.to_thread(
                build_tracer(task.name, task, app=celery_app, eager=True, propagate=False),
                message_headers["id"],
                [EVENT_ID, "x"],
                {},
                request,
            )

        (run,) = [s for s in _finished(spans_out) if s.name.startswith("run/")]
        assert run.context.trace_id == caller.get_span_context().trace_id
    finally:
        turn_telemetry_off()


async def test_beats_heartbeat_makes_no_spans(monkeypatch):
    """The admin panel's heartbeat is polling: beat's publish and the worker's run of it
    make no span, nor does the Redis write inside it. Another task still does."""
    from celery.app.trace import build_tracer

    from app.workers import beat_tasks
    from app.workers.celery_app import celery_app

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    spans_out = InMemorySpanExporter()
    assert setup_telemetry("beat", exporter=spans_out)
    try:
        with patch.object(kombu.Producer, "publish") as publish:
            beat_tasks.heartbeat.delay()
            beat_tasks.dispatch_due_scans.delay()
        heartbeat_headers = publish.call_args_list[0].kwargs["headers"]

        task = celery_app.tasks[beat_tasks.heartbeat.name]
        request = {**heartbeat_headers, "is_eager": False, "delivery_info": {}}
        await asyncio.to_thread(
            build_tracer(task.name, task, app=celery_app, eager=True, propagate=False),
            heartbeat_headers["id"],
            [],
            {},
            request,
        )

        names = [s.name for s in _finished(spans_out)]
        assert not [n for n in names if "heartbeat" in n], names
        assert not [n for n in names if n.split()[0] in {"SET", "set"}], names
        assert "apply_async/app.workers.beat_tasks.dispatch_due_scans" in names, names
    finally:
        turn_telemetry_off()


async def test_trace_context_from_outside_is_ignored(traced: AsyncClient, exported):
    """A caller on the internet can't attach our spans to a trace of its own."""
    spans_out, _ = exported
    headers = await register(traced, "outsider@example.com")
    outside_trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    r = await traced.get(
        "/v1/auth/me",
        headers={**headers, "traceparent": f"00-{outside_trace}-00f067aa0ba902b7-01"},
    )
    assert r.status_code == 200, r.text

    (span,) = [s for s in _finished(spans_out) if s.name == "GET /v1/auth/me"]
    assert span.parent is None
    assert format(span.context.trace_id, "032x") != outside_trace


@pytest.fixture
def closed_collector(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    from app.core.config import get_settings

    get_settings.cache_clear()
    assert setup_telemetry("api")
    yield
    turn_telemetry_off()


async def test_unreachable_collector_does_not_slow_requests(
    closed_collector, client: AsyncClient, caplog
):
    caplog.set_level(logging.WARNING)
    headers = await register(client, "slow@example.com")

    for _ in range(20):
        started = time.perf_counter()
        r = await client.get("/v1/auth/me", headers=headers)
        assert r.status_code == 200, r.text
        assert time.perf_counter() - started < 0.5

    # The batch is sent (and fails) in the background; wait for that attempt here.
    trace.get_tracer_provider().force_flush()  # type: ignore[attr-defined]
    errors = [
        rec
        for rec in caplog.records
        if rec.name.startswith("opentelemetry") and rec.levelno >= logging.ERROR
    ]
    assert errors == [], [rec.getMessage() for rec in errors]
