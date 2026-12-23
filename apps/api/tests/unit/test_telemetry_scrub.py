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
    ALLOWED_SERVER_METRIC_ATTRIBUTES,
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


# --- Final-review fix wave: the Python name scrubber matches telemetryScrub.ts ----------


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("GET /P/S3CRET", "GET /P/{token}"),
        ("GET /Invite/xyz", "GET /Invite/{token}"),
        ("GET /V1/Public/abc/x", "GET /V1/Public/{token}/x"),
    ],
)
def test_secret_prefixes_match_in_any_case(name, want):
    assert scrub_span_name(name) == want


def test_digit_only_and_32_hex_segments_become_ids():
    assert scrub_span_name("GET /d/12345/e") == "GET /d/{id}/e"
    assert scrub_span_name("GET /d/0123456789abcdef0123456789ABCDEF") == "GET /d/{id}"
    assert scrub_span_name("GET /d/12345/67890") == "GET /d/{id}/{id}"


def test_segments_with_an_address_become_tokens():
    assert scrub_span_name("GET /u/ada@example.com/x") == "GET /u/{token}/x"
    assert scrub_span_name("GET /u/ada%40example.com") == "GET /u/{token}"
    assert scrub_span_name("GET /u/ADA%40EXAMPLE.COM") == "GET /u/{token}"


def test_ordinary_names_and_route_templates_are_kept():
    for name in (
        "GET /v1/diaries/{diary_id}",
        "GET /v1/public/{token}",
        "SELECT perfectday",
        "run/app.workers.tasks.scan_diary",
        "S3.HeadBucket",
        "GET /v1/s3x/v2",
    ):
        assert scrub_span_name(name) == name


def test_http_route_values_are_scrubbed_like_names():
    out = scrub_attributes({"http.route": "/v1/public/S3CRET/12345?x=1"})
    assert out == {"http.route": "/v1/public/{token}/{id}"}
    assert scrub_attributes({"http.route": "/u/ada@example.com"}) == {"http.route": "/u/{token}"}
    assert scrub_attributes({"http.route": "/v1/diaries/{diary_id}"}) == {
        "http.route": "/v1/diaries/{diary_id}"
    }


# --- Final-review fix wave: the server's own address stays home -------------------------


def _span(kind: SpanKind, attributes: dict, resource: dict | None = None) -> ReadableSpan:
    return ReadableSpan(
        name="GET /v1/x",
        context=SpanContext(1, 2, False, TraceFlags(1)),
        resource=Resource(resource or {"service.name": "api"}),
        attributes=attributes,
        kind=kind,
        start_time=1,
        end_time=2,
    )


def test_server_spans_drop_the_address_they_were_asked_on():
    """A LAN request by IP would name the NUC's LAN address in server.address."""
    inner = _Memory()
    ScrubbingSpanExporter(inner).export(
        [
            _span(
                SpanKind.SERVER,
                {"server.address": "192.168.1.20", "server.port": 8000, "http.route": "/v1/x"},
            ),
            _span(
                SpanKind.CLIENT,
                {"server.address": "www.googleapis.com", "server.port": 443},
            ),
        ]
    )
    server, client = inner.spans
    assert dict(server.attributes) == {"http.route": "/v1/x"}
    assert dict(client.attributes) == {"server.address": "www.googleapis.com", "server.port": 443}


def test_server_metric_attributes_carry_no_address():
    assert "server.address" not in ALLOWED_SERVER_METRIC_ATTRIBUTES
    assert "server.port" not in ALLOWED_SERVER_METRIC_ATTRIBUTES
    assert {"http.route", "http.request.method", "http.response.status_code"} <= (
        ALLOWED_SERVER_METRIC_ATTRIBUTES
    )
    # Outbound calls keep their host.
    assert "server.address" in ALLOWED_METRIC_ATTRIBUTES


def test_resource_keeps_the_instance_id():
    inner = _Memory()
    ScrubbingSpanExporter(inner).export(
        [
            _span(
                SpanKind.INTERNAL,
                {},
                {"service.name": "worker", "service.instance.id": "ab" * 16, "host.name": "nuc"},
            )
        ]
    )
    assert dict(inner.spans[0].resource.attributes) == {
        "service.name": "worker",
        "service.instance.id": "ab" * 16,
    }


# --- Hardening (row 81 deferred list): fallbacks and scopes are allowlists too -----------


def test_restore_links_are_private():
    assert scrub_span_name("GET /restore/S3CRET") == "GET /restore/{token}"
    assert scrub_span_name("GET /Restore/S3CRET/x") == "GET /Restore/{token}/x"


def test_sql_fallback_keeps_only_a_known_command():
    # A statement that fails closed keeps its leading word only if it is a SQL command.
    assert normalize_sql("Ivy's party") == ""
    assert normalize_sql("Ivy 1 -- note") == ""
    assert normalize_sql("begin; select 'x") == "begin"
    assert normalize_sql("  WITH x AS (SELECT 'Ivy") == "WITH"


@pytest.mark.parametrize(
    "command", ["DEL", "LLEN", "PING", "SADD", "SET", "EXISTS", "SETEX", "LPUSH"]
)
def test_redis_known_commands_are_kept(command):
    # The commands production sent on 2026-12-22.
    out = scrub_attributes({"db.system": "redis", "db.statement": f"{command} ? ?"})
    assert out["db.statement"] == command


def test_redis_unknown_first_word_is_dropped():
    out = scrub_attributes({"db.system": "redis", "db.statement": "IVY 203.0.113.9"})
    assert out == {"db.system": "redis"}
    out = scrub_attributes({"db.system.name": "redis", "db.query.text": "ratelimit:203.0.113.9"})
    assert out == {"db.system.name": "redis"}


def _scoped(scope):
    return ReadableSpan(
        name="GET /r",
        context=SpanContext(1, 2, False, TraceFlags(1)),
        resource=Resource({"service.name": "api"}),
        kind=SpanKind.CLIENT,
        start_time=1,
        end_time=2,
        instrumentation_scope=scope,
    )


def test_known_instrumentation_scope_is_kept_without_attributes():
    from opentelemetry.sdk.util.instrumentation import InstrumentationScope

    inner = _Memory()
    scope = InstrumentationScope(
        "opentelemetry.instrumentation.httpx",
        "0.59b0",
        "https://opentelemetry.io/schemas/1.11.0",
        {"who": "someone@example.com"},
    )
    ScrubbingSpanExporter(inner).export([_scoped(scope)])
    out = inner.spans[0].instrumentation_scope
    assert (out.name, out.version, out.schema_url) == (
        "opentelemetry.instrumentation.httpx",
        "0.59b0",
        "https://opentelemetry.io/schemas/1.11.0",
    )
    assert not out.attributes


def test_unknown_instrumentation_scope_is_renamed():
    from opentelemetry.sdk.util.instrumentation import InstrumentationScope

    inner = _Memory()
    scope = InstrumentationScope("https://x/p/S3CRET", "Ivy 1", "https://evil/S3CRET")
    ScrubbingSpanExporter(inner).export([_scoped(scope)])
    out = inner.spans[0].instrumentation_scope
    assert (out.name, out.version, out.schema_url) == ("other", "", "")


def test_missing_instrumentation_scope_stays_missing():
    inner = _Memory()
    ScrubbingSpanExporter(inner).export([_scoped(None)])
    assert inner.spans[0].instrumentation_scope is None


def test_collector_config_mirrors_the_python_lists():
    """deploy/telemetry/config.alloy repeats these rules in OTTL; they must not drift."""
    import re
    from pathlib import Path

    from app.core import telemetry_scrub

    config = (Path(__file__).resolve().parents[4] / "deploy/telemetry/config.alloy").read_text()
    groups = {frozenset(g.split("|")) for g in re.findall(r"\(\?i:([A-Z|]+)\)", config)}
    assert groups == {telemetry_scrub.SQL_COMMANDS, telemetry_scrub.REDIS_COMMANDS}
    prefixes = set(re.findall(r"\(/\(\?:([a-z0-9|/]+)\)/\)", config))
    assert prefixes == {"p|s|invite|confirm|reset|restore|v1/public"}
    assert "reset|restore|v1/public)/)" in telemetry_scrub._TOKEN_PATH.pattern
