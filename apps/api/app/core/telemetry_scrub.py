"""Row 81: what performance telemetry may carry out of the house.

An ALLOWLIST: every span and metric attribute not named below is dropped, so a new
instrumentation attribute can never leak by default. Span names lose ids and link
tokens, SQL loses its literals, and exceptions keep their type only (never message,
stack or status text), because those can hold a diary's words or a person's address.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import Link, SpanKind
from opentelemetry.trace.status import Status

_HTTP = frozenset(
    {
        "http.method",
        "http.request.method",
        "http.status_code",
        "http.response.status_code",
        "http.route",
    }
)
_DATABASE = frozenset(
    {
        "db.system",
        "db.system.name",
        "db.namespace",
        "db.name",
        "db.operation",
        "db.operation.name",
        "db.sql.table",
        "db.collection.name",
        "db.statement",
        "db.query.text",
    }
)
_OTHER = frozenset(
    {
        "server.address",
        "server.port",
        "net.peer.name",
        "rpc.system",
        "rpc.service",
        "rpc.method",
        "aws.region",
        "celery.action",
        "celery.state",
        "celery.task_name",
        "messaging.system",
        "messaging.operation",
        "messaging.destination",
        "messaging.destination.name",
        "error.type",
        "exception.type",
    }
)

ALLOWED_SPAN_ATTRIBUTES: frozenset[str] = _HTTP | _DATABASE | _OTHER
# Metrics never carry statements: their label sets multiply per distinct value.
ALLOWED_METRIC_ATTRIBUTES: frozenset[str] = (
    _HTTP
    | {"server.address"}
    | {
        "db.system",
        "db.system.name",
        "db.operation",
        "db.operation.name",
        "db.collection.name",
        "db.sql.table",
    }
    | {"state", "pool.name"}  # SQLAlchemy connection-pool metrics
    # ...under the names the 0.67b1 SQLAlchemy instrumentation actually uses (Task B2)
    | {"db.client.connection.state", "db.client.connection.pool.name"}
)
# The API's own request metrics (http.server.*): no server.address. It comes from the Host
# header, so a request to the NUC by its LAN address would send that address.
ALLOWED_SERVER_METRIC_ATTRIBUTES: frozenset[str] = ALLOWED_METRIC_ATTRIBUTES - {
    "server.address",
    "server.port",
}
# For the system-metrics instruments only (Task B2 scopes the Views per instrument group).
ALLOWED_HOST_METRIC_ATTRIBUTES: frozenset[str] = frozenset(
    {"state", "device", "cpu", "direction", "type"}
)
# Celery's task-runtime histogram labels each task by name ("task") and by worker host
# name ("worker", a container id). The task name is ours and useful; the host isn't.
ALLOWED_CELERY_METRIC_ATTRIBUTES: frozenset[str] = frozenset({"task"})
# Our own AI call numbers (row 135 item 4, app/services/ai_metrics.py): no prompt, reply,
# diary, entry or person, ever.
ALLOWED_AI_METRIC_ATTRIBUTES: frozenset[str] = frozenset(
    {"provider", "model", "outcome", "kind", "direction"}
)
# Photo upload tries (app/services/upload_metrics.py): no person, diary, link or photo.
ALLOWED_UPLOAD_METRIC_ATTRIBUTES: frozenset[str] = frozenset({"sender", "outcome"})

_STATEMENT_KEYS = frozenset({"db.statement", "db.query.text"})
# service.instance.id: a random id per process (telemetry.py), so the worker's prefork
# children export separate series.
_RESOURCE_KEYS = frozenset(
    {"service.name", "service.version", "service.instance.id", "deployment.environment"}
)
# On a SERVER span these name the address the request was made to (the Host header): on
# the home network, the NUC's LAN address. Outbound (CLIENT) spans keep them: the host.
_SERVER_SPAN_DROPS = frozenset({"server.address", "server.port"})
_RESOURCE_PREFIXES = ("telemetry.sdk.",)

_MAX_SQL = 2000
_SQL_SYSTEMS = frozenset({"postgresql", "sqlite"})
_DOLLAR_QUOTED = re.compile(r"\$([A-Za-z_]\w*)?\$.*?\$\1\$", re.DOTALL)
_ESCAPED_STRING = re.compile(r"\b[eE]'(?:[^'\\]|\\.|'')*'", re.DOTALL)
_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_NUMBER = re.compile(
    r"(?<![\w.$])(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)+|\d+\.?\d*(?:[eE][+-]?\d+)?"
    r"|\.\d+(?:[eE][+-]?\d+)?)(?!\w)"
)
_IN_LIST = re.compile(r"\bIN\s*\(\s*\?(?:\s*,\s*\?)*\s*\)", re.IGNORECASE)
# Anything left after substitution means a literal form we did not recognise.
_LEFTOVER = re.compile(r"'|\$\$|\$[A-Za-z_]\w*\$|--|/\*|\b[eE]'|\bU&'", re.IGNORECASE)
# What a statement that fails closed may keep: its leading word, only if it is one of these.
SQL_COMMANDS: frozenset[str] = frozenset(
    {
        "ABORT", "ALTER", "ANALYZE", "BEGIN", "CALL", "CLOSE", "CLUSTER", "COMMENT", "COMMIT",
        "COPY", "CREATE", "DEALLOCATE", "DECLARE", "DELETE", "DISCARD", "DO", "DROP", "END",
        "EXECUTE", "EXPLAIN", "FETCH", "GRANT", "INSERT", "LISTEN", "LOCK", "MERGE", "NOTIFY",
        "PREPARE", "REFRESH", "REINDEX", "RELEASE", "RESET", "REVOKE", "ROLLBACK", "SAVEPOINT",
        "SELECT", "SET", "SHOW", "START", "TABLE", "TRUNCATE", "UNLISTEN", "UPDATE", "VACUUM",
        "VALUES", "WITH",
    }
)  # fmt: skip
# Redis keeps its command; any other first word (a key, an address) is dropped.
REDIS_COMMANDS: frozenset[str] = frozenset(
    {
        "APPEND", "BLPOP", "BRPOP", "BRPOPLPUSH", "CLIENT", "DBSIZE", "DECR", "DECRBY", "DEL",
        "DISCARD", "EVAL", "EVALSHA", "EXEC", "EXISTS", "EXPIRE", "EXPIREAT", "FLUSHDB", "GET",
        "GETDEL", "GETEX", "GETSET", "HDEL", "HEXISTS", "HGET", "HGETALL", "HINCRBY", "HKEYS",
        "HLEN", "HMGET", "HMSET", "HSET", "HSETNX", "HVALS", "INCR", "INCRBY", "INFO", "KEYS",
        "LINDEX", "LLEN", "LPOP", "LPUSH", "LRANGE", "LREM", "LTRIM", "MGET", "MSET", "MULTI",
        "PERSIST", "PEXPIRE", "PING", "PSETEX", "PSUBSCRIBE", "PTTL", "PUBLISH", "PUNSUBSCRIBE",
        "RPOP", "RPOPLPUSH", "RPUSH", "SADD", "SCAN", "SCARD", "SCRIPT", "SELECT", "SET",
        "SETEX", "SETNX", "SISMEMBER", "SMEMBERS", "SREM", "SUBSCRIBE", "TIME", "TTL", "TYPE",
        "UNLINK", "UNSUBSCRIBE", "UNWATCH", "WATCH", "ZADD", "ZCARD", "ZCOUNT", "ZINCRBY",
        "ZRANGE", "ZRANGEBYSCORE", "ZREM", "ZREMRANGEBYSCORE", "ZREVRANGE", "ZSCORE",
    }
)  # fmt: skip
_LEADING_WORD = re.compile(r"\s*([A-Za-z]+)\b")

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_TOKEN_PATH = re.compile(
    r"(/(?:p|s|invite|confirm|reset|restore|v1/public)/)[^/\s?]+", re.IGNORECASE
)
_ID_SEGMENT = re.compile(r"\d+|[0-9a-fA-F]{32}")
_ADDRESS_SEGMENT = re.compile(r"@|%40", re.IGNORECASE)


def normalize_sql(statement: str) -> str:
    """Literals and IN lists become `?`; the result is capped at 2,000 characters.

    Fails closed: if a quote, comment or dollar-quote survives the substitutions, only the
    leading keyword (`SELECT`) is returned, never the original text, and only if it is a
    SQL command (SQL_COMMANDS); otherwise the empty string.
    """
    out = _DOLLAR_QUOTED.sub("?", statement)
    out = _ESCAPED_STRING.sub("?", out)
    out = _STRING_LITERAL.sub("?", out)
    out = _NUMBER.sub("?", out)
    out = _IN_LIST.sub("IN (?)", out)
    if _LEFTOVER.search(out):
        match = _LEADING_WORD.match(statement)
        return match.group(1) if match and match.group(1).upper() in SQL_COMMANDS else ""
    return out[:_MAX_SQL]


def _scrub_segment(segment: str) -> str:
    if _ID_SEGMENT.fullmatch(segment):
        return "{id}"
    if _ADDRESS_SEGMENT.search(segment):
        return "{token}"
    return segment


def scrub_span_name(name: str) -> str:
    """No query string, no ids, no link tokens, no addresses: the rules of scrubSpanName
    in apps/web/src/lib/telemetryScrub.ts. Digit-only and 32-hex segments become {id}; a
    segment with `@` or `%40` becomes {token}."""
    name = name.split("?", 1)[0]
    name = _UUID.sub("{id}", name)
    name = _TOKEN_PATH.sub(r"\1{token}", name)
    return "/".join(_scrub_segment(segment) for segment in name.split("/"))


def _scrub_statement(system: Any, value: Any) -> str | None:
    """None means drop. Only known systems are trusted: SQL is normalized, others (Redis,
    whose arguments are keys such as rate-limit keys holding IP addresses) keep the command."""
    if not isinstance(value, str) or not isinstance(system, str):
        return None
    if system in _SQL_SYSTEMS:
        return normalize_sql(value)
    if system != "redis":
        return None
    words = value.split(None, 1)
    return words[0] if words and words[0].upper() in REDIS_COMMANDS else None


def scrub_attributes(attrs: Mapping[str, Any]) -> dict[str, Any]:
    system = attrs.get("db.system", attrs.get("db.system.name"))
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if key not in ALLOWED_SPAN_ATTRIBUTES:
            continue
        if key in _STATEMENT_KEYS:
            scrubbed = _scrub_statement(system, value)
            if scrubbed is None:
                continue
            value = scrubbed
        elif key == "http.route" and isinstance(value, str):
            value = scrub_span_name(value)
        out[key] = value
    return out


def _scrub_resource(resource: Resource) -> Resource:
    kept = {
        k: v
        for k, v in resource.attributes.items()
        if k in _RESOURCE_KEYS or k.startswith(_RESOURCE_PREFIXES)
    }
    return Resource(kept, resource.schema_url)


def _scrub_events(events: Sequence[Event]) -> list[Event]:
    return [
        Event(e.name, {"exception.type": e.attributes["exception.type"]}, e.timestamp)
        if e.attributes and "exception.type" in e.attributes
        else Event(e.name, {}, e.timestamp)
        for e in events
        if e.name == "exception"
    ]


def _scrub_links(links: Sequence[Link]) -> list[Link]:
    return [Link(link.context) for link in links]


# Instrumentation scopes: the libraries' own names. Anything else is renamed, and no scope
# keeps its attributes.
_SCOPE_NAME = re.compile(r"opentelemetry\.instrumentation\.[a-z0-9_]+")
_SCOPE_VERSION = re.compile(r"[0-9A-Za-z.+-]{1,32}")
_SCOPE_SCHEMA = re.compile(r"https://opentelemetry\.io/schemas/[0-9.]{1,16}")


def _scrub_scope(scope: InstrumentationScope | None) -> InstrumentationScope | None:
    if scope is None:
        return None
    if not _SCOPE_NAME.fullmatch(scope.name or ""):
        return InstrumentationScope("other", "", "")
    version = scope.version if _SCOPE_VERSION.fullmatch(scope.version or "") else ""
    schema = scope.schema_url if _SCOPE_SCHEMA.fullmatch(scope.schema_url or "") else ""
    return InstrumentationScope(scope.name, version, schema)


def _scrub_span(span: ReadableSpan) -> ReadableSpan:
    status = span.status
    attributes = scrub_attributes(span.attributes or {})
    if span.kind == SpanKind.SERVER:
        attributes = {k: v for k, v in attributes.items() if k not in _SERVER_SPAN_DROPS}
    return ReadableSpan(
        name=scrub_span_name(span.name),
        context=span.context,
        parent=span.parent,
        resource=_scrub_resource(span.resource),
        attributes=attributes,
        events=_scrub_events(span.events),
        links=_scrub_links(span.links),
        kind=span.kind,
        status=Status(status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=_scrub_scope(span.instrumentation_scope),
    )


class ScrubbingSpanExporter(SpanExporter):
    """Wraps the real exporter; it only ever sees scrubbed copies."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([_scrub_span(s) for s in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)
