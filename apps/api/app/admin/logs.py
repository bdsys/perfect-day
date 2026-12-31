"""The admin panel's Logs page (tracker row 115): lines Fluent Bit filed in the logs
database, newest first, problems only by default.

Row 117: the page refreshes itself (static/logs.js asks /logs/rows for lines newer than
the newest shown), colours rows by severity, fading with age, tags lines a "Don't
count" log rule matches as known, and carries each line's whole record for the side
panel.

Read through LOGS_DATABASE_URL as pd_log_reader, which can only select from
`log_lines`; set on the NUC only (docker-compose.nuc.yml). Times are stored without a
zone and are UTC, like the rest of the panel. Filters live in the address, so a view
can be bookmarked or shared with yourself.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.admin.config import get_admin_settings
from app.admin.db import get_sync_session
from app.admin.guards import Admin, page, require_admin
from app.services.log_rules import SERVICES, SEVERITIES, Rule, match_sql

router = APIRouter()

DEFAULT_SEVERITIES = ("critical", "error")
# Row 117: a row's colour is full strength for its first 5 minutes and faint by 24 h.
AGE_STEPS = (
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
    timedelta(hours=24),
)
LIVE_LIMIT = 200  # most rows one refresh adds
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
MESSAGE_SHOWN = 500  # characters shown folded; the whole line opens on click
_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9:._-]{0,63}$")


@dataclass(frozen=True)
class LogFilter:
    severities: tuple[str, ...]
    services: tuple[str, ...]
    since: timedelta | None
    before: datetime | None
    period: str = DEFAULT_PERIOD
    hide_known: bool = False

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
            hide_known=params.get("hide_known") == "1",
        )

    def query(self, **extra: str) -> str:
        """This filter as an address query, plus `extra`."""
        pairs: list[tuple[str, str]] = [("severity", s) for s in self.severities]
        pairs += [("service", s) for s in self.services]
        pairs.append(("since", self.period))
        if self.hide_known:
            pairs.append(("hide_known", "1"))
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
    tag: str = ""
    data: dict[str, Any] | None = None
    known: bool = False

    @property
    def key(self) -> str:
        """Names the line on the page, so a refresh never adds it twice."""
        digest = hashlib.sha1(self.message.encode(), usedforsecurity=False).hexdigest()[:12]
        return f"{self.time.isoformat()}|{self.service}|{digest}"

    @property
    def plain(self) -> str | None:
        """Row 161: a visitor's request, or a web firewall match, in words. None: show the line."""
        if self.service not in ("edge", "crowdsec") or not self.message.startswith("{"):
            return None
        if self.service == "crowdsec":
            from app.admin.firewall import parse_match

            m = parse_match(self.time, self.message)
            if m is None:
                return None
            did = "Blocked" if m.blocked else "Would have blocked"
            return f"{did} · {m.method} {m.path} · {'; '.join(m.why)}"
        try:
            line = json.loads(self.message)
            if line["msg"] != "handled request":
                return None
            r = line["request"]
            where = f"{r['host']}{str(r['uri']).split('?')[0]}"
            took = round(float(line["duration"]) * 1000)
            return f"{line['status']} · {r['method']} {where} · {took} ms"
        except ValueError, KeyError, TypeError:
            return None

    def record(self) -> dict[str, Any]:
        """The whole stored row, for the side panel's raw view."""
        return {"tag": self.tag, "time": self.time.isoformat(), "data": self.data or {}}


def age_class(t: datetime, now: datetime) -> str:
    """age-0 (under 5 minutes) to age-5 (a day or more)."""
    age = now - t
    for i, step in enumerate(AGE_STEPS):
        if age < step:
            return f"age-{i}"
    return f"age-{len(AGE_STEPS)}"


def quiet_rules(db: Session) -> list[Rule]:
    """The "Don't count" rules; none if the database can't be read."""
    from app.models import LogRule

    try:
        rows = db.scalars(select(LogRule).where(LogRule.action == "quiet")).all()
    except SQLAlchemyError:
        db.rollback()
        return []
    return [r.as_rule() for r in rows]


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
    engine: Engine,
    f: LogFilter,
    limit: int = PAGE_SIZE,
    now: datetime | None = None,
    *,
    quiet: Sequence[Rule] = (),
    after: datetime | None = None,
) -> list[LogLine]:
    """Newest first. `limit` lines at most. `after`: only lines at or after that time
    (the page drops the ones it already shows)."""
    now = now or datetime.now(UTC)
    known, kparams = match_sql(quiet, prefix="q")
    where = ["data->>'severity' = ANY(:sev)"]
    params: dict[str, Any] = {"sev": list(f.severities), "limit": limit, **kparams}
    if f.hide_known:
        where.append(f"NOT {known}")
    if after is not None:
        where.append("time >= :since_shown")
        params["since_shown"] = _naive(after)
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
        f"SELECT time, tag, data, {known} AS known "  # noqa: S608
        f"FROM log_lines WHERE {' AND '.join(where)} ORDER BY time DESC LIMIT :limit"
    )
    with engine.connect() as conn:
        rows = conn.execute(sql, params).all()
    out = []
    for t, tag, data, is_known in rows:
        d = data if isinstance(data, dict) else {}
        out.append(
            LogLine(
                time=_utc(t),
                service=str(d.get("service") or "?"),
                severity=str(d.get("severity") or "info"),
                message=str(d.get("message") or ""),
                tag=tag or "",
                data=d,
                known=bool(is_known),
            )
        )
    return out


def error_summary(
    engine: Engine, since: timedelta, now: datetime | None = None, *, quiet: Sequence[Rule] = ()
) -> tuple[int, datetime | None]:
    """Critical and error lines in the last `since`, and when the newest of them was, without
    those a "Don't count" rule matches (rows 117, 120)."""
    now = now or datetime.now(UTC)
    known, params = match_sql(quiet, prefix="q")
    with engine.connect() as conn:
        count, newest = conn.execute(
            text(
                "SELECT count(*), max(time) FROM log_lines WHERE time >= :after "  # noqa: S608
                f"AND data->>'severity' IN ('critical', 'error') AND NOT {known}"
            ),
            {**params, "after": _naive(now - since)},
        ).one()
    return int(count), (_utc(newest) if newest is not None else None)


def newest_line_time(engine: Engine) -> datetime | None:
    with engine.connect() as conn:
        t = conn.execute(text("SELECT max(time) FROM log_lines")).scalar_one()
    return _utc(t) if t is not None else None


def _rows_ctx(lines: list[LogLine], now: datetime) -> dict[str, Any]:
    return {"lines": lines, "now": now, "age_class": age_class, "message_shown": MESSAGE_SHOWN}


@router.get("/logs/rows")
def logs_rows(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    """Row 117: the rows at or after `after`, for the page's refresh. Same filters."""
    f = LogFilter.from_query(request.query_params)
    try:
        after = datetime.fromisoformat(request.query_params.get("after", ""))
    except ValueError:
        return Response(status_code=400)
    if after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    engine = logs_engine()
    if engine is None:
        return Response(status_code=204)
    try:
        lines = query_lines(engine, f, limit=LIVE_LIMIT, quiet=quiet_rules(db), after=after)
    except SQLAlchemyError:
        return Response(status_code=503)
    return page(request, "log_rows.html", _rows_ctx(lines, datetime.now(UTC)), admin)


@router.get("/logs")
def logs_page(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    f = LogFilter.from_query(request.query_params)
    engine = logs_engine()
    lines: list[LogLine] = []
    unreadable = False
    if engine is not None:
        try:
            lines = query_lines(engine, f, limit=PAGE_SIZE + 1, quiet=quiet_rules(db))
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
            "older": older,
            "newest": "/logs?" + f.query() if f.before else None,
            "severities": SEVERITIES,
            "services": SERVICES,
            "periods": list(PERIODS),
            **_rows_ctx(lines, datetime.now(UTC)),
            "live": f.before is None,
        },
        admin,
    )
