"""A scratch logs database for the admin panel's logs tests (tracker row 115): the table
Fluent Bit writes (deploy/logs/setup.sql), on the test Postgres server."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import create_engine, text


def create_logs_db(db_url_sync: str, name: str) -> str:
    admin = create_engine(db_url_sync, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    url = db_url_sync.rsplit("/", 1)[0] + "/" + name
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(
            text("CREATE TABLE log_lines (tag TEXT, time TIMESTAMP WITHOUT TIME ZONE, data JSONB)")
        )
    engine.dispose()
    return url


def drop_logs_db(db_url_sync: str, name: str) -> None:
    admin = create_engine(db_url_sync, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
    admin.dispose()


def add_line(url: str, at: datetime, service: str, severity: str, message: str) -> None:
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO log_lines VALUES (:tag, :t, CAST(:d AS JSONB))"),
            {
                "tag": f"perfect-day/{service}",
                "t": at.astimezone(UTC).replace(tzinfo=None),
                "d": json.dumps({"service": service, "severity": severity, "message": message}),
            },
        )
    engine.dispose()
