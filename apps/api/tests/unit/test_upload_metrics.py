"""Photo upload tries, by result, as an OpenTelemetry counter. Only who sent it (an account or
a guest) and how it ended go with it: never a person, a diary, a link or a photo."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app.core.telemetry import setup_telemetry
from app.core.telemetry_scrub import ALLOWED_UPLOAD_METRIC_ATTRIBUTES
from app.middleware import upload_count
from app.middleware.upload_count import UploadCountMiddleware
from app.services import upload_metrics
from tests.telemetry_helpers import turn_telemetry_off

ACCOUNT = "/v1/photos"
GUEST = "/v1/public/PRIVATETOKEN/photos"


def _set_up(service: str) -> InMemoryMetricReader:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    metrics = InMemoryMetricReader()
    assert setup_telemetry(service, exporter=InMemorySpanExporter(), metric_reader=metrics)  # type: ignore[arg-type]
    return metrics


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    yield _set_up("api")
    turn_telemetry_off()


def _points(reader: InMemoryMetricReader) -> list[tuple[dict[str, Any], Any]]:
    data = reader.get_metrics_data()
    return [
        (dict(p.attributes or {}), p.value)  # type: ignore[union-attr]
        for rm in (data.resource_metrics if data else [])
        for sm in rm.scope_metrics
        if sm.scope.name == upload_metrics.UPLOAD_METER
        for metric in sm.metrics
        for p in metric.data.data_points
    ]


def _counted(reader: InMemoryMetricReader) -> dict[tuple[str, str], int]:
    return {(a["sender"], a["outcome"]): v for a, v in _points(reader) if v}


async def _send(
    path: str,
    answer: int | BaseException,
    *,
    method: str = "POST",
    headers: tuple[tuple[bytes, bytes], ...] = ((b"content-length", b"5"),),
) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        if isinstance(answer, BaseException):
            raise answer
        await send({"type": "http.response.start", "status": answer, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"photo", "more_body": False}

    async def send(_: Any) -> None:
        return None

    scope = {"type": "http", "method": method, "path": path, "headers": list(headers)}
    await UploadCountMiddleware(app)(scope, receive, send)


@pytest.mark.parametrize(
    ("path", "answer", "expected"),
    [
        (ACCOUNT, 201, ("account", "stored")),
        (ACCOUNT, 499, ("account", "cut_off")),
        (ACCOUNT, 500, ("account", "error")),
        (ACCOUNT, 503, ("account", "error")),
        (ACCOUNT, 401, ("account", "refused")),
        (ACCOUNT, 403, ("account", "refused")),
        (ACCOUNT, 413, ("account", "refused")),
        (ACCOUNT, 415, ("account", "refused")),
        (ACCOUNT, 429, ("account", "refused")),
        (GUEST, 201, ("guest", "stored")),
        (GUEST, 499, ("guest", "cut_off")),
        (GUEST, 408, ("guest", "cut_off")),
        (GUEST, 500, ("guest", "error")),
        # "busy": every guest slot is taken, and the page sends it again. Not a failure.
        (GUEST, 503, ("guest", "refused")),
    ],
)
def test_each_answer_counts_once(
    reader: InMemoryMetricReader, path: str, answer: int, expected: tuple[str, str]
) -> None:
    asyncio.run(_send(path, answer))
    assert _counted(reader) == {expected: 1}


@pytest.mark.parametrize(
    ("error", "outcome"),
    [(RuntimeError("storage down"), "error"), (asyncio.CancelledError(), "cut_off")],
)
def test_an_upload_that_never_answers_counts_and_still_raises(
    reader: InMemoryMetricReader, error: BaseException, outcome: str
) -> None:
    async def go() -> None:
        with pytest.raises(type(error)):
            await _send(ACCOUNT, error)

    asyncio.run(go())
    assert _counted(reader) == {("account", outcome): 1}


@pytest.mark.parametrize("answer", [415, 201, 401])
@pytest.mark.parametrize("headers", [((b"content-length", b"0"),), ()])
def test_asking_whether_a_photo_arrived_is_not_a_try(
    reader: InMemoryMetricReader, answer: int, headers: tuple[tuple[bytes, bytes], ...]
) -> None:
    """After an interruption the app sends its upload id with no photo (api.ts findUpload)."""
    asyncio.run(_send(ACCOUNT, answer, headers=headers))
    assert _counted(reader) == {}


def test_a_photo_sent_in_chunks_counts(reader: InMemoryMetricReader) -> None:
    asyncio.run(_send(ACCOUNT, 201, headers=((b"transfer-encoding", b"chunked"),)))
    assert _counted(reader) == {("account", "stored"): 1}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ACCOUNT),
        ("OPTIONS", ACCOUNT),
        ("POST", "/v1/photos/delete"),
        ("POST", "/v1/entries/1/photos"),
        ("POST", "/v1/public/PRIVATETOKEN/photo-senders"),
        ("GET", GUEST),
    ],
)
def test_other_requests_are_not_uploads(
    reader: InMemoryMetricReader, method: str, path: str
) -> None:
    asyncio.run(_send(path, 201, method=method))
    assert _counted(reader) == {}


def test_every_series_starts_at_zero_with_only_the_allowed_labels(
    reader: InMemoryMetricReader,
) -> None:
    """`increase()` can't see a series' first value: on 2026-12-30 the API logged 3 cut-off
    uploads and Grafana's request numbers showed 1."""
    points = _points(reader)
    assert {(a["sender"], a["outcome"]) for a, _ in points} == {
        (sender, outcome)
        for sender in ("account", "guest")
        for outcome in ("stored", "cut_off", "error", "refused")
    }
    assert len(points) == 8 and all(v == 0 for _, v in points)
    asyncio.run(_send(GUEST, 201))
    assert "PRIVATETOKEN" not in repr(_points(reader))
    for attrs, _ in _points(reader):
        assert set(attrs) == ALLOWED_UPLOAD_METRIC_ATTRIBUTES


def test_the_worker_has_no_upload_series(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    try:
        assert _points(_set_up("worker")) == []
    finally:
        turn_telemetry_off()


def test_a_broken_meter_never_fails_an_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> Any:
        raise RuntimeError("meter broke")

    monkeypatch.setattr(upload_metrics, "_counter", broken)
    asyncio.run(_send(ACCOUNT, 201))
    upload_metrics.prime_upload_metrics()


def test_nothing_is_counted_with_telemetry_off() -> None:
    upload_metrics.record_upload("account", "stored")
    upload_metrics.prime_upload_metrics()


def test_the_app_counts_its_two_upload_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """In the real app: a renamed route must fail here, not quietly stop the count."""
    from app.main import create_app

    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(upload_count, "record_upload", lambda *a: seen.append(a))
    app = create_app()

    async def go() -> None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            assert (await c.post(ACCOUNT, content=b"photo")).status_code == 401
            assert (await c.post(ACCOUNT, content=b"")).status_code == 401

    asyncio.run(go())
    assert seen == [("account", "refused")]
    schema = app.openapi()["paths"]
    assert "post" in schema["/v1/photos"] and "post" in schema["/v1/public/{token}/photos"]
