"""Needs attention on the admin home page (tracker row 115).

What is red or amber right now, and since when. Nothing recorded when a state began, and
the home page runs only when someone opens it, so a small loop inside the admin app
runs the home page's own probes every 60 seconds and stores, per item, its state and
when that state began, in the Redis hash `admin:health`. It doesn't use Celery, so it
keeps working while the worker is down. If the admin app ever runs more than one
process, a Redis lock lets only one of them write.

The home page reads the "since" times from there, and adds the logs database's view:
errors over the last 24 hours (row 120: red while the newest is under an hour old, amber
after), and a collector that has gone quiet.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from app.admin.cards import Card, State

log = structlog.get_logger()

HASH_KEY = "admin:health"
LOCK_KEY = "admin:health_watch:lock"
LOCK_SECONDS = 90
INTERVAL_SECONDS = 60
LOG_SILENT = timedelta(minutes=15)  # beat's heartbeat logs every 5 minutes
ERROR_WINDOW = timedelta(hours=24)  # row 120: errors counted over a day
ERROR_FRESH = timedelta(hours=1)  # red while the newest is younger than this
ERRORS_LINK = "/logs?since=24h&severity=critical&severity=error&hide_known=1"  # like the count


@dataclass(frozen=True)
class Attention:
    text: str
    since: datetime | None = None
    link: str | None = None
    state: State = "problem"


def _key(title: str) -> str:
    return title.lower().split(" (")[0].replace(" ", "-")


def items_from_cards(cards: list[Card]) -> dict[str, tuple[State, str]]:
    """One item per finding (row 117), keyed "<card>:<code>" ("site:worker",
    "backups:drill-never"), so each reason has its own "since". A card that is not ok but
    has no finding (none should) is one item under its own key. Value: state and text."""
    items: dict[str, tuple[State, str]] = {}
    for card in cards:
        key = _key(card.title)
        for f in card.findings:
            items[f"{key}:{f.code}"] = (f.state, f.text)
        if card.state != "ok" and not card.findings:
            items[key] = (card.state, card.note or "")
    return items


def _read_hash(r: Any) -> dict[bytes, bytes]:
    return r.hgetall(HASH_KEY)


def _decode(raw: dict[bytes, bytes]) -> dict[str, dict[str, str]]:
    out = {}
    for k, v in raw.items():
        key = k.decode() if isinstance(k, bytes) else str(k)
        try:
            out[key] = json.loads(v)
        except (ValueError, TypeError):
            continue
    return out


def record(r: Any, items: dict[str, tuple[State, str]], now: datetime) -> dict[str, datetime]:
    """Store each item's state; its "since" changes only when its state changes."""
    old = _decode(_read_hash(r))
    since: dict[str, datetime] = {}
    mapping: dict[str, str] = {}
    # An item stored as not ok that is no longer listed has cleared: record it ok, so the
    # next time it fires it starts a new "since".
    current: dict[str, State] = {k: v[0] for k, v in items.items()}
    for key, stored in old.items():
        if key not in current and stored.get("state") != "ok":
            current[key] = "ok"
    for key, state in current.items():
        prev = old.get(key)
        if prev and prev.get("state") == state and prev.get("since"):
            since[key] = datetime.fromisoformat(prev["since"])
        else:
            since[key] = now
        mapping[key] = json.dumps({"state": state, "since": since[key].isoformat()})
    if mapping:
        r.hset(HASH_KEY, mapping=mapping)
    return since


def read_since(r: Any) -> dict[str, tuple[str, datetime]]:
    """Each item's recorded state and when it began. Empty if Redis can't be read: the
    page still shows what is wrong, without times."""
    try:
        stored = _decode(_read_hash(r))
    except Exception:
        log.warning("admin_health_since_unreadable")
        return {}
    out = {}
    for key, value in stored.items():
        try:
            out[key] = (str(value["state"]), datetime.fromisoformat(value["since"]))
        except (KeyError, ValueError, TypeError):
            continue
    return out


def attention(
    cards: list[Card],
    since: dict[str, tuple[str, datetime]],
    errors: int | None,
    newest_log: datetime | None,
    now: datetime,
    *,
    newest_error: datetime | None = None,
    logs_collected: bool = True,
) -> list[Attention]:
    """Everything red or amber, worst first; an empty list means all good. `errors` is the
    count over ERROR_WINDOW (None: the logs database didn't answer); `newest_error` when
    the newest of them was."""
    out: list[Attention] = []
    items = items_from_cards(cards)

    def began(key: str) -> datetime | None:
        # Only when the watcher saw the same state the page sees now; otherwise the
        # time belongs to the previous state (up to 60 s, or longer if the watcher
        # stalls) and would mislead.
        stored = since.get(key)
        if stored is None or key not in items or stored[0] != items[key][0]:
            return None
        return stored[1]

    for card in cards:
        if card.state == "ok":
            continue
        key = _key(card.title)
        for f in card.findings:
            k = f"{key}:{f.code}"
            out.append(Attention(f"{card.title}: {f.text}", began(k), f.link, f.state))
        if not card.findings:
            reason = card.note or f"needs a look ({card.state})"
            out.append(Attention(f"{card.title}: {reason}", began(key), state=card.state))

    if logs_collected:
        if errors is None:
            out.append(Attention("Can't read the logs", link="/logs", state="problem"))
        else:
            if errors > 0:
                noun = "error" if errors == 1 else "errors"
                newest = newest_error or now
                fresh = now - newest < ERROR_FRESH
                ago = ago_text(now - newest)
                out.append(
                    Attention(
                        f"{errors} {noun} in the last 24 hours (newest {ago} ago)",
                        link=ERRORS_LINK,
                        state="problem" if fresh else "warning",
                    )
                )
            if newest_log is None:
                out.append(Attention("No log lines yet", link="/logs", state="warning"))
            elif now - newest_log > LOG_SILENT:
                minutes = int((now - newest_log).total_seconds() // 60)
                out.append(
                    Attention(
                        f"No new log lines for {minutes} min",
                        since=newest_log,
                        link="/logs?since=all&severity=critical&severity=error"
                        "&severity=warning&severity=info",
                        state="warning",
                    )
                )
    out.sort(key=lambda a: 0 if a.state == "problem" else 1)
    return out


def ago_text(gap: timedelta) -> str:
    """ "12 min", "4 h", "3 days"; a gap below zero (a clock a little ahead) is "0 min"."""
    minutes = int(max(gap, timedelta(0)).total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 48 * 60:
        return f"{minutes // 60} h"
    return f"{minutes // (24 * 60)} days"


def since_text(since: datetime, now: datetime) -> str:
    """ "since 21:08 UTC (3 min)"; a date when it began before today."""
    ago = ago_text(now - since)
    fmt = "%H:%M" if since.date() == now.date() else "%Y-%m-%d %H:%M"
    return f"since {since.astimezone(UTC).strftime(fmt)} UTC ({ago})"


def watch_once(r: Any, token: str, probe: Callable[[], list[Card]], now: datetime) -> bool:
    """Probe and record, if this process holds the lock (taking it if it's free)."""
    if not r.set(LOCK_KEY, token, nx=True, ex=LOCK_SECONDS):
        holder = r.get(LOCK_KEY)
        if (holder.decode() if isinstance(holder, bytes) else holder) != token:
            return False
        r.expire(LOCK_KEY, LOCK_SECONDS)
    record(r, items_from_cards(probe()), now)
    return True


def _probe() -> list[Card]:
    from sqlalchemy.orm import Session

    from app.admin import sessions
    from app.admin.config import get_admin_settings
    from app.admin.db import get_sync_engine
    from app.admin.sources import build_cards

    with Session(get_sync_engine()) as db:
        return build_cards(db, sessions.get_redis_sync(), get_admin_settings(), datetime.now(UTC))


def rewrite_rules_file() -> None:
    """Row 117: rewrite the collector's log rules file from the database, so a lost or
    stale file heals within a minute."""
    from sqlalchemy.orm import Session

    from app.admin.db import get_sync_engine
    from app.admin.log_rules_page import sync_rules_file

    with Session(get_sync_engine()) as db:
        sync_rules_file(db)


def run_forever(stop: threading.Event) -> None:
    """The 60-second loop. Never dies: a failed round is logged and the next one runs."""
    from app.admin import sessions

    token = uuid.uuid4().hex
    while not stop.is_set():
        try:
            watch_once(sessions.get_redis_sync(), token, _probe, datetime.now(UTC))
        except Exception:
            log.exception("admin_health_watch_failed")
        try:
            rewrite_rules_file()
        except Exception:
            log.exception("log_rules_file_rewrite_failed")
        stop.wait(INTERVAL_SECONDS)
