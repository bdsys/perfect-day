"""Keeps a copy of the backlog and of the merged pull requests from GitHub (tracker row 171).

The repository is public, so there is no key. A loop inside the admin app reads the
`backlog` branch every 5 minutes and the pull requests every 15 (GitHub allows 60 questions
an hour without a key; the branch download isn't one of them). Only a complete, readable
answer replaces the stored copy: whatever goes wrong, the last good one stays, and the page
says how old it is. Everything that arrives is treated as untrusted: size limits, plain files
with expected names only.
"""

from __future__ import annotations

import gzip
import io
import re
import tarfile
import threading
import zlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from app.admin.backlog_report import MergedPr, rows_named
from app.admin.status_store import BACKLOG, BACKLOG_PRS

__all__ = ["BadDownload", "MergedPr", "fetch_files", "fetch_prs", "rows_named", "run_forever"]

log = structlog.get_logger()

READ_EVERY_SECONDS = 300
PRS_EVERY_ROUNDS = 3
TIMEOUT = 10.0
MAX_PACKED = 5 * 1024 * 1024
MAX_UNPACKED = 10 * 1024 * 1024
MAX_FILE = 200_000
MAX_FILES = 1000

# GitHub's archive puts everything in one folder named after the repository and branch.
_WANTED = re.compile(r"[\w.-]+/(items/[^/]+\.md|order\.md|README\.md)")

Save = Callable[[str, dict[str, Any]], None]


class BadDownload(Exception):
    """GitHub's answer isn't a backlog we can use."""


def unpack(archive: bytes) -> dict[str, str]:
    """The backlog's files from a tar.gz, by path."""
    if len(archive) > MAX_PACKED:
        raise BadDownload("the download is too big")
    files: dict[str, str] = {}
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(archive)) as packed:
            data = packed.read(MAX_UNPACKED + 1)
        if len(data) > MAX_UNPACKED:
            raise BadDownload("too big once unpacked")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for n, member in enumerate(tar):
                if n >= MAX_FILES:
                    raise BadDownload("too many files")
                wanted = _WANTED.fullmatch(member.name)
                if not wanted or not member.isreg() or member.name.startswith(".."):
                    continue
                if member.size > MAX_FILE:
                    raise BadDownload(f"{wanted[1]} is too big")
                content = tar.extractfile(member)
                assert content is not None  # a regular file
                text = content.read().decode("utf-8", errors="replace")
                files[wanted[1]] = text.replace("\0", "\ufffd")  # PostgreSQL's JSON has no NUL
    except (OSError, EOFError, zlib.error, tarfile.TarError) as e:
        raise BadDownload(f"not a readable archive ({type(e).__name__})") from None
    if not any(path.startswith("items/") for path in files):
        raise BadDownload("no items in it")
    return files


def fetch_files(client: httpx.Client, repo: str) -> dict[str, str]:
    url = f"https://codeload.github.com/{repo}/tar.gz/refs/heads/backlog"
    archive = bytearray()
    with client.stream("GET", url) as response:
        response.raise_for_status()
        for piece in response.iter_bytes():
            archive += piece
            if len(archive) > MAX_PACKED:
                raise BadDownload("the download is too big")
    return unpack(bytes(archive))


def fetch_prs(client: httpx.Client, repo: str) -> list[MergedPr]:
    response = client.get(
        f"https://api.github.com/repos/{repo}/pulls",
        params={
            "state": "closed",
            "base": "main",
            "sort": "updated",
            "direction": "desc",
            "per_page": "100",
        },
    )
    response.raise_for_status()
    pulls = response.json()
    if not isinstance(pulls, list):
        raise BadDownload("not a list of pull requests")
    return [
        MergedPr(int(p["number"]), str(p["title"]), datetime.fromisoformat(p["merged_at"]))
        for p in pulls
        if p["merged_at"]
    ]


def _read(what: str, fetch: Callable[[], dict[str, Any]], save: Save, now: datetime) -> bool:
    try:
        value = fetch()
    except Exception as e:
        reason = str(e) if isinstance(e, BadDownload) else None
        log.warning("admin_backlog_unreadable", what=what, error=type(e).__name__, reason=reason)
        return False
    save(what, {"fetched_at": now.isoformat(), **value})
    return True


def read_files(client: httpx.Client, repo: str, save: Save, now: datetime) -> bool:
    return _read(BACKLOG, lambda: {"files": fetch_files(client, repo)}, save, now)


def read_prs(client: httpx.Client, repo: str, save: Save, now: datetime) -> bool:
    def fetch() -> dict[str, Any]:
        return {
            "prs": [
                {"number": p.number, "title": p.title, "merged_at": p.merged_at.isoformat()}
                for p in fetch_prs(client, repo)
            ]
        }

    return _read(BACKLOG_PRS, fetch, save, now)


def _save(key: str, value: dict[str, Any]) -> None:
    from sqlalchemy.orm import Session

    from app.admin.db import get_sync_engine
    from app.admin.status_store import set_status

    with Session(get_sync_engine()) as db:
        set_status(db, key, value, datetime.now(UTC))
        db.commit()


def _round(number: int) -> None:
    from app.admin.config import get_admin_settings

    repo = get_admin_settings().admin_backlog_repo
    with httpx.Client(timeout=TIMEOUT) as client:
        read_files(client, repo, _save, datetime.now(UTC))
        if number % PRS_EVERY_ROUNDS == 0:
            read_prs(client, repo, _save, datetime.now(UTC))


def run_forever(stop: threading.Event) -> None:
    """Never dies: a failed round is logged and the next one runs."""
    number = 0
    while not stop.is_set():
        try:
            _round(number)
        except Exception as e:
            log.warning("admin_backlog_round_failed", error=type(e).__name__)
        number += 1
        stop.wait(READ_EVERY_SECONDS)
