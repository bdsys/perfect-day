"""The Web firewall page: requests CrowdSec's rules matched (tracker row 161).

CrowdSec writes one line per match (deploy/crowdsec/firewall-log.yaml): who, which page,
which rules, and whether it only watched or blocked. Never the words that matched, the
query or a private link. Those lines are filed with the rest of the logs; this reads them
back. `scripts/admin.sh firewall` prints the same rows from the same function, so Claude and
Andrew always see the same thing.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.admin.config import get_admin_settings
from app.admin.guards import Admin, page, require_admin
from app.admin.logs import logs_engine

router = APIRouter()

LIMIT = 500  # most rows shown
PERIODS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
DEFAULT_PERIOD = "24h"

_FIND = text(
    "SELECT time, data->>'message' FROM log_lines "
    "WHERE data->>'service' = 'crowdsec' AND time >= :after "
    "AND strpos(data->>'message', '\"pd\":\"firewall\"') > 0 "
    "ORDER BY time DESC LIMIT :limit"
)


@dataclass(frozen=True)
class Match:
    time: datetime
    blocked: bool  # False: CrowdSec was only watching
    ip: str
    method: str
    path: str
    rules: tuple[str, ...]
    why: tuple[str, ...]


def _list(value: Any) -> tuple[str, ...]:
    """CrowdSec's lists arrive as JSON inside a string: '["a","b"]'."""
    items = json.loads(value) if isinstance(value, str) else []
    return tuple(str(i).removeprefix("native_rule:").removeprefix("crowdsecurity/") for i in items)


def parse_match(time: datetime, message: str) -> Match | None:
    """One of firewall-log.yaml's lines; None for any other line."""
    try:
        d = json.loads(message)
        if d["pd"] != "firewall":
            return None
        return Match(
            time=time.replace(tzinfo=UTC),
            blocked=d.get("mode") == "blocking",
            ip=str(d.get("ip") or ""),
            method=" ".join(_list(d.get("method"))),
            path=" ".join(_list(d.get("path"))),
            rules=_list(d.get("rules")),
            why=_list(d.get("why")),
        )
    except ValueError, KeyError, TypeError:
        return None


def matches(engine: Engine, since: timedelta) -> tuple[list[Match], bool]:
    """Newest first, and whether there were more than LIMIT. Stored times are UTC, no zone."""
    after = (datetime.now(UTC) - since).replace(tzinfo=None)
    with engine.connect() as conn:
        rows = conn.execute(_FIND, {"after": after, "limit": LIMIT + 1}).all()
    found = [m for t, message in rows[:LIMIT] if (m := parse_match(t, message)) is not None]
    return found, len(rows) > LIMIT


@router.get("/firewall")
def firewall_page(request: Request, admin: Admin = Depends(require_admin)) -> Response:
    asked = request.query_params.get("since", "")
    period = asked if asked in PERIODS else DEFAULT_PERIOD
    ctx: dict[str, Any] = {"period": period, "periods": list(PERIODS), "limit": LIMIT}
    ctx |= {"found": None, "more": False, "error": None}
    engine = logs_engine()
    if engine is None:
        ctx["error"] = "not_collected"
    else:
        try:
            ctx["found"], ctx["more"] = matches(engine, PERIODS[period])
        except SQLAlchemyError:
            ctx["error"] = "unreadable"
    return page(request, "firewall.html", ctx, admin)


def main(argv: Sequence[str] | None = None, url: str | None = None) -> int:
    """`scripts/admin.sh firewall [--since 24h|7d|30d] [--json]`, in the admin container."""
    parser = argparse.ArgumentParser(prog="admin.sh firewall")
    parser.add_argument("--since", choices=list(PERIODS), default=DEFAULT_PERIOD)
    parser.add_argument("--json", action="store_true", help="one JSON object a line")
    args = parser.parse_args(argv)
    url = get_admin_settings().logs_database_url if url is None else url
    if not url:
        print("Logs aren't collected here. On the NUC they are (LOGS_DATABASE_URL).")
        return 1
    engine = create_engine(url, connect_args={"connect_timeout": 3})
    try:
        found, more = matches(engine, PERIODS[args.since])
    finally:
        engine.dispose()
    for m in found:
        if args.json:
            print(json.dumps(asdict(m) | {"time": m.time.isoformat()}))
        else:
            did = "BLOCKED" if m.blocked else "would have blocked"
            print(f"{m.time:%Y-%m-%d %H:%M:%S}  {did}  {m.ip}  {m.method} {m.path}")
            print(f"    {'; '.join(m.why)} (rules {', '.join(m.rules)})")
    if not args.json:
        print(f"{len(found)} in the last {args.since}{' (only the newest shown)' if more else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
