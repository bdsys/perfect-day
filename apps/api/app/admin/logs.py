"""The admin panel's Logs page (tracker row 115): lines Fluent Bit filed in the logs
database, newest first, problems only by default.

Read through LOGS_DATABASE_URL as pd_log_reader, which can only select from
`log_lines`; set on the NUC only (docker-compose.nuc.yml). Times are stored without a
zone and are UTC, like the rest of the panel. Filters live in the address, so a view
can be bookmarked or shared with yourself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.admin.config import get_admin_settings
from app.admin.guards import Admin, page, require_admin

router = APIRouter()

SEVERITIES = ("critical", "error", "warning", "info", "debug")
DEFAULT_SEVERITIES = ("critical", "error")
# What the filter offers: our compose services and the NUC's own sources, as the
# Fluent Bit filter names them (deploy/fluent-bit/perfect-day.lua).
SERVICES = (
    "api", "worker", "beat", "web", "admin", "edge", "postgres", "redis", "garage",
    "cloudflare-ddns", "nuc:kernel", "nuc:docker.service", "nuc:containerd.service",
    "nuc:perfect-day.service", "nuc:perfect-day-backup.service",
    "nuc:perfect-day-llm-gateway-attach.service", "nuc:perfect-day-watchdog-module.service",
)  # fmt: skip
PERIODS: dict[str, timedelta | None] = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
    "all": None,
}
DEFAULT_PERIOD = "24h"
PAGE_SIZE = 100
MESSAGE_SHOWN = 4000  # characters of one line shown; the rest is cut with a note
_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9:._-]{0,63}$")


@dataclass(frozen=True)
class LogFilter:
    severities: tuple[str, ...]
    services: tuple[str, ...]
    since: timedelta | None
    before: datetime | None
    period: str = DEFAULT_PERIOD

    @classmethod
    def from_query(cls, params: Any) -> LogFilter:
        """From the address. Values it doesn't know are ignored, never an error."""
        sev = tuple(s for s in SEVERITIES if s in _getlist(params, "severity"))
        svc = tuple(dict.fromkeys(s for s in _getlist(params, "service") if _SERVICE_RE.match(s)))
        period = params.get("since") if params.get("since") in PERIODS else DEFAULT_PERIOD
        before = None
        raw = params.get("before")
        if raw:
            try:
                before = datetime.fromisoformat(raw)
                if before.tzinfo is None:
                    before = before.replace(tzinfo=UTC)
            except ValueError:
                before = None
        return cls(
            severities=sev or DEFAULT_SEVERITIES,
            services=svc,
            since=PERIODS[period],
            before=before,
            period=period,
        )

    def query(self, **extra: str) -> str:
        """This filter as an address query, plus `extra`."""
        pairs: list[tuple[str, str]] = [("severity", s) for s in self.severities]
        pairs += [("service", s) for s in self.services]
        pairs.append(("since", self.period))
        pairs += list(extra.items())
        return urlencode(pairs)


def _getlist(params: Any, key: str) -> Sequence[str]:
    if hasattr(params, "getlist"):
        return params.getlist(key)
    value = params.get(key) if isinstance(params, Mapping) else None
    if value is None:
        return ()
    return value if isinstance(value, (list, tuple)) else (value,)


@dataclass(frozen=True)
class LogLine:
    time: datetime
    service: str
    severity: str
    message: str


_engines: dict[str, Engine] = {}


def logs_engine() -> Engine | None:
    """The logs database, or None where logs aren't collected (dev, CI)."""
    url = get_admin_settings().logs_database_url
    if not url:
        return None
    if url not in _engines:
        _engines[url] = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=2,
            # A slow or unreachable logs database must not hang the panel.
            connect_args={"connect_timeout": 3, "options": "-c statement_timeout=10000"},
        )
    return _engines[url]


def reset_logs_engines() -> None:
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)


def _naive(t: datetime) -> datetime:
    return t.astimezone(UTC).replace(tzinfo=None)


def query_lines(
    engine: Engine, f: LogFilter, limit: int = PAGE_SIZE, now: datetime | None = None
) -> list[LogLine]:
    """Newest first. `limit` lines at most."""
    now = now or datetime.now(UTC)
    where = ["data->>'severity' = ANY(:sev)"]
    params: dict[str, Any] = {"sev": list(f.severities), "limit": limit}
    if f.services:
        where.append("data->>'service' = ANY(:svc)")
        params["svc"] = list(f.services)
    if f.since is not None:
        where.append("time >= :after")
        params["after"] = _naive(now - f.since)
    if f.before is not None:
        where.append("time < :before")
        params["before"] = _naive(f.before)
    # Only the fixed clauses above are joined; every value is a bound parameter.
    sql = text(
        "SELECT time, data->>'service', data->>'severity', data->>'message' "  # noqa: S608
        f"FROM log_lines WHERE {' AND '.join(where)} ORDER BY time DESC LIMIT :limit"
    )
    with engine.connect() as conn:
        rows = conn.execute(sql, params).all()
    return [
        LogLine(time=_utc(t), service=svc or "?", severity=sev or "info", message=msg or "")
        for t, svc, sev, msg in rows
    ]


def error_count(engine: Engine, since: timedelta, now: datetime | None = None) -> int:
    """Critical and error lines in the last `since`."""
    now = now or datetime.now(UTC)
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    "SELECT count(*) FROM log_lines WHERE time >= :after "
                    "AND data->>'severity' IN ('critical', 'error')"
                ),
                {"after": _naive(now - since)},
            ).scalar_one()
        )


def newest_line_time(engine: Engine) -> datetime | None:
    with engine.connect() as conn:
        t = conn.execute(text("SELECT max(time) FROM log_lines")).scalar_one()
    return _utc(t) if t is not None else None


@router.get("/logs")
def logs_page(request: Request, admin: Admin = Depends(require_admin)) -> Response:
    f = LogFilter.from_query(request.query_params)
    engine = logs_engine()
    lines: list[LogLine] = []
    unreadable = False
    if engine is not None:
        try:
            lines = query_lines(engine, f, limit=PAGE_SIZE + 1)
        except SQLAlchemyError:
            unreadable = True
    older = None
    if len(lines) > PAGE_SIZE:
        lines = lines[:PAGE_SIZE]
        older = "/logs?" + f.query(before=lines[-1].time.isoformat())
    return page(
        request,
        "logs.html",
        {
            "f": f,
            "collected": engine is not None,
            "unreadable": unreadable,
            "lines": lines,
            "older": older,
            "newest": "/logs?" + f.query() if f.before else None,
            "severities": SEVERITIES,
            "services": SERVICES,
            "periods": list(PERIODS),
            "message_shown": MESSAGE_SHOWN,
        },
        admin,
    )
