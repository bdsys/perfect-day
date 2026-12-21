"""Row 81: the telemetry allowlist. Nothing identifying a family may leave the server."""

from __future__ import annotations

import pytest
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import SpanContext, SpanKind, TraceFlags
from opentelemetry.trace.status import Status, StatusCode

from app.core.telemetry_scrub import (
    ALLOWED_HOST_METRIC_ATTRIBUTES,
    ALLOWED_METRIC_ATTRIBUTES,
    ScrubbingSpanExporter,
    normalize_sql,
    scrub_attributes,
    scrub_span_name,
)


def test_drops_everything_not_allowed():
    attrs = {
        "http.route": "/v1/entries/{id}",
        "url.full": "https://x/v1/public/secret?a=1",
        "http.target": "/v1/public/secret",
        "url.query": "a=1",
        "client.address": "203.0.113.9",
        "user_agent.original": "Mozilla",
        "http.request.header.cookie": "s=1",
        "enduser.id": "u1",
        "celery.args": "('x',)",
        "aws.s3.key": "photos/abc",
    }
    out = scrub_attributes(attrs)
    assert out == {"http.route": "/v1/entries/{id}"}


def test_sql_literals_become_placeholders():
    sql = "SELECT * FROM events WHERE title = 'Zoo trip' AND n = 42 AND id IN ('a','b')"
    assert normalize_sql(sql) == "SELECT * FROM events WHERE title = ? AND n = ? AND id IN (?)"


def test_sql_escaped_quotes_and_cap():
    assert normalize_sql("UPDATE t SET a = 'it''s'") == "UPDATE t SET a = ?"
    assert len(normalize_sql("SELECT " + "x, " * 5000)) == 2000


def test_redis_statement_is_command_only():
    out = scrub_attributes({"db.system": "redis", "db.statement": "INCR LIMITER/203.0.113.9/login"})
    assert out["db.statement"] == "INCR"


def test_sql_statement_attribute_is_normalized():
    out = scrub_attributes({"db.system": "postgresql", "db.statement": "SELECT 1 WHERE a = 'x'"})
    assert out["db.statement"] == "SELECT ? WHERE a = ?"


def test_span_name_has_no_ids_or_secrets():
    assert scrub_span_name("GET /v1/public/abc123/nope?x=1") == "GET /v1/public/{token}/nope"
    uid = "3f2b8c1e-9a4d-4c5b-8e7f-0123456789ab"
    assert scrub_span_name(f"GET /v1/entries/{uid}") == "GET /v1/entries/{id}"
    assert scrub_span_name("GET /p/tok123") == "GET /p/{token}"
    assert scrub_span_name("POST /confirm/tok/x") == "POST /confirm/{token}/x"


def test_metric_attributes_carry_no_statements():
    for allowed in (ALLOWED_METRIC_ATTRIBUTES, ALLOWED_HOST_METRIC_ATTRIBUTES):
        assert "db.statement" not in allowed
        assert "db.query.text" not in allowed
    assert "server.address" in ALLOWED_METRIC_ATTRIBUTES
    assert {"http.route", "db.system", "db.system.name", "state", "pool.name"} <= (
        ALLOWED_METRIC_ATTRIBUTES
    )
    assert ALLOWED_HOST_METRIC_ATTRIBUTES == {"state", "device", "cpu", "direction", "type"}


def test_redis_command_only_under_stable_names():
    out = scrub_attributes(
        {"db.system.name": "redis", "db.query.text": "INCR LIMITER/203.0.113.9/login"}
    )
    assert out == {"db.system.name": "redis", "db.query.text": "INCR"}


def test_unknown_system_statement_is_dropped():
    out = scrub_attributes({"db.system": "mongodb", "db.statement": "find secret"})
    assert out == {"db.system": "mongodb"}


def test_statement_without_system_is_dropped():
    assert scrub_attributes({"db.statement": "SELECT 'x'", "db.query.text": "y"}) == {}


def test_non_string_statement_is_dropped():
    assert scrub_attributes({"db.system": "postgresql", "db.statement": ["SELECT 'x'"]}) == {
        "db.system": "postgresql"
    }


@pytest.mark.parametrize(
    ("sql", "secret"),
    [
        ("SELECT E'it\\'s secret'", "secret"),
        ("SELECT $$Zoo trip$$", "Zoo"),
        ("SELECT $tag$Zoo trip$tag$", "Zoo"),
        ("SELECT 1 -- Zoo trip", "Zoo"),
        ("SELECT /* Zoo 'trip */ 1", "Zoo"),
        ("SELECT 'Zoo trip", "Zoo"),
        ("SELECT U&'Zoo trip'", "Zoo"),
        ("SELECT 1.5e10, .5, 0x1F, 1e5, '203.0.113.9'", "e10"),
        ("SELECT x FROM t WHERE ip = 203.0.113.9", "203"),
        ("SELECT .5, 0x1F, 1e5", "5"),
    ],
)
def test_sql_unrecognised_literals_never_survive(sql, secret):
    assert secret not in normalize_sql(sql)


def test_unrecognised_literal_falls_back_to_leading_keyword():
    assert normalize_sql("select 1 -- Zoo trip") == "select"
    assert normalize_sql("SELECT 'Zoo trip") == "SELECT"


class _Memory(SpanExporter):
    def __init__(self):
        self.spans = []

    def export(self, spans):
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS


def test_exporter_strips_exception_message():
    ctx = SpanContext(1, 2, False, TraceFlags(1))
    span = ReadableSpan(
        name="GET /v1/public/tok/x?y=1",
        context=ctx,
        resource=Resource({"service.name": "api", "host.name": "nuc", "process.pid": 3}),
        attributes={"http.route": "/r", "url.full": "https://secret"},
        events=[
            Event(
                "exception",
                {
                    "exception.type": "ValueError",
                    "exception.message": "Zoo trip",
                    "exception.stacktrace": "tb",
                },
            ),
            Event("log", {"message": "Zoo trip"}),
        ],
        kind=SpanKind.SERVER,
        status=Status(StatusCode.ERROR, "boom: Zoo trip"),
        start_time=1,
        end_time=2,
    )
    inner = _Memory()
    assert ScrubbingSpanExporter(inner).export([span]) == SpanExportResult.SUCCESS
    (out,) = inner.spans
    assert out.name == "GET /v1/public/{token}/x"
    assert dict(out.attributes) == {"http.route": "/r"}
    assert [e.name for e in out.events] == ["exception"]
    assert dict(out.events[0].attributes) == {"exception.type": "ValueError"}
    assert out.status.status_code == StatusCode.ERROR
    assert not out.status.description
    assert dict(out.resource.attributes) == {"service.name": "api"}
