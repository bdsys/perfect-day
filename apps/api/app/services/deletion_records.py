"""The list of deletions, as a file, and what a restore has to repeat from it (row 67).

Database triggers write the list (migration 0069), and a second one of small things people
took back, such as a comment or a password (migration 0073, row 141). This module copies the
whole of both to a sealed file and reads such files back; services/deletion_replay.py applies
them to a restored database.

The file: a header line, one JSON line per record, and a last line with their number and a
seal over everything before it. The small things are in the header, under `taken_back`: a
release from before them doesn't look there, and can still use the file.

The NAS share has no password, so a file could be cut off or forged, and a forged list could
order a deletion. The seal is an HMAC keyed from MASTER_SECRET: a file that doesn't match it
is refused. Several files may follow one another on stdin, each after a line `#file <name>`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import datetime
from typing import Any, BinaryIO

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import text

# Run first in a transaction whose deletes are not something a person took away by itself:
# they go with a diary or an account, which has its own record, live on as another row, or
# went because their file was lost. Nothing deleted in it is written down but an account and a
# diary; a setting that changes in it still is, but not who may see an entry or edit (0076).
GOES_WITH_IT = text("SET LOCAL perfectday.cascading = 'on'")
# Run first in the transaction that puts old states back: it is not a new deletion.
REPLAYING = text("SET LOCAL perfectday.replaying = 'on'")

SINCE_KEY = "deletions_recording_since"  # admin_status, {"since"}: written by migration 0069

KIND = "deletion-records"
VERSION = 1
FILE_MARK = b"#file "

Subject = tuple[str, uuid.UUID]


@dataclass(frozen=True)
class Record:
    """One row of `deletion_records`."""

    id: uuid.UUID
    seq: int
    at: datetime
    subject: str
    subject_id: uuid.UUID
    gone: bool
    deleted_at: datetime | None = None
    hard_delete_after: datetime | None = None
    owner_user_id: uuid.UUID | None = None
    handover_to_user_id: uuid.UUID | None = None
    by_admin: bool | None = None  # None too in a list from before migration 0075

    @property
    def key(self) -> Subject:
        return self.subject, self.subject_id


@dataclass(frozen=True)
class TakenBack:
    """One row of `taken_back_records`: a small thing somebody deleted, turned off or replaced."""

    id: uuid.UUID
    seq: int
    at: datetime
    subject: str
    subject_id: uuid.UUID
    state: str

    @property
    def key(self) -> Subject:
        return self.subject, self.subject_id


RECORD_FIELDS = tuple(f.name for f in fields(Record))
TAKEN_BACK_FIELDS = tuple(f.name for f in fields(TakenBack))
_UUIDS = {"id", "subject_id", "owner_user_id", "handover_to_user_id"}
_TIMES = {"at", "deleted_at", "hard_delete_after"}


@dataclass(frozen=True)
class Snapshot:
    """One file: the whole list as it was at `made_at`."""

    made_at: datetime
    recording_since: datetime
    records: list[Record]
    # None: a file from before small things were recorded.
    taken_back_since: datetime | None = None
    taken_back: list[TakenBack] = field(default_factory=list)


class BadSnapshot(ValueError):
    """A file that can't be trusted. Says why, never what is in it."""


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------


def _seal() -> hmac.HMAC:
    from app.core.config import get_settings

    key = HKDF(algorithm=SHA256(), length=32, salt=None, info=b"deletion-records/v1").derive(
        bytes.fromhex(get_settings().master_secret)
    )
    return hmac.new(key, digestmod=hashlib.sha256)


def _line(value: dict) -> bytes:
    return json.dumps(value, separators=(",", ":"), default=str).encode() + b"\n"


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def write_snapshot(
    records: Iterable[Record],
    *,
    recording_since: datetime,
    made_at: datetime,
    out: BinaryIO,
    taken_back: Iterable[TakenBack] = (),
    taken_back_since: datetime | None = None,
) -> int:
    """Write one sealed file to *out*. Returns the number of records, small things included."""
    seal = _seal()

    def put(value: dict) -> None:
        line = _line(value)
        seal.update(line)
        out.write(line)

    small = [
        [str(t.id), t.seq, _iso(t.at), t.subject, str(t.subject_id), t.state] for t in taken_back
    ]
    put(
        {
            "kind": KIND,
            "v": VERSION,
            "made_at": _iso(made_at),
            "recording_since": _iso(recording_since),
            "taken_back": {
                "since": _iso(taken_back_since) if taken_back_since else None,
                "records": small,
            },
        }
    )
    count = 0
    for record in records:
        row = {name: getattr(record, name) for name in RECORD_FIELDS}
        put(
            {
                name: _iso(value) if isinstance(value, datetime) else value
                for name, value in row.items()
                if value is not None
            }
        )
        count += 1
    out.write(_line({"end": True, "records": count, "hmac": seal.hexdigest()}))
    return count + len(small)


def _record(row: dict) -> Record:
    values: dict[str, Any] = {name: row.get(name) for name in RECORD_FIELDS}
    for name in _UUIDS:
        if values[name] is not None:
            values[name] = uuid.UUID(values[name])
    for name in _TIMES:
        if values[name] is not None:
            values[name] = datetime.fromisoformat(values[name])
    return Record(**values)


def _taken_back(row: list) -> TakenBack:
    # Anything a later release adds comes after these.
    id_, seq, at, subject, subject_id, state = row[: len(TAKEN_BACK_FIELDS)]
    return TakenBack(
        uuid.UUID(id_), seq, datetime.fromisoformat(at), subject, uuid.UUID(subject_id), state
    )


def _read_one(lines: list[bytes]) -> Snapshot:
    if len(lines) < 2:
        raise BadSnapshot("empty or cut off")
    try:
        end = json.loads(lines[-1])
    except ValueError:
        raise BadSnapshot("cut off") from None
    if not isinstance(end, dict) or end.get("end") is not True:
        raise BadSnapshot("cut off")
    seal = _seal()
    for line in lines[:-1]:
        seal.update(line)
    if not hmac.compare_digest(str(end.get("hmac")).encode(), seal.hexdigest().encode()):
        raise BadSnapshot("its seal does not match")
    # From here on this file is ours: only the app writes one with this seal.
    header = json.loads(lines[0])
    if header.get("kind") != KIND or header.get("v") != VERSION:
        raise BadSnapshot("written by another version of the app")
    records = [_record(json.loads(line)) for line in lines[1:-1]]
    if end.get("records") != len(records):
        raise BadSnapshot("the number of records is wrong")
    small = header.get("taken_back") or {}
    since = small.get("since")
    return Snapshot(
        made_at=datetime.fromisoformat(header["made_at"]),
        recording_since=datetime.fromisoformat(header["recording_since"]),
        records=records,
        taken_back_since=datetime.fromisoformat(since) if since else None,
        taken_back=[_taken_back(row) for row in small.get("records", [])],
    )


def read_snapshots(inp: BinaryIO) -> tuple[list[Snapshot], dict[str, str]]:
    """The good files on *inp*, and why each bad one was refused, by name."""
    good: list[Snapshot] = []
    bad: dict[str, str] = {}
    name = "stdin"
    lines: list[bytes] = []

    def finish() -> None:
        if not lines and name == "stdin":
            return  # nothing before the first `#file`
        try:
            good.append(_read_one(lines))
        except BadSnapshot as e:
            bad[name] = str(e)

    for line in inp:
        if line.startswith(FILE_MARK):
            finish()
            name = line[len(FILE_MARK) :].decode(errors="replace").strip()
            lines = []
        elif line.strip():
            lines.append(line)
    finish()
    return good, bad


# ---------------------------------------------------------------------------
# What to repeat
# ---------------------------------------------------------------------------


def missing_records[AnyRecord: (Record, TakenBack)](
    records: Iterable[AnyRecord], table_ids: set[uuid.UUID]
) -> list[AnyRecord]:
    """Each record the restored table doesn't have, once, oldest first. By id: a night and
    the files overlap almost wholly, and no clock is trusted for this."""
    found = {r.id: r for r in records if r.id not in table_ids}
    return sorted(found.values(), key=lambda r: r.seq)


def last_states[AnyRecord: (Record, TakenBack)](
    missing: Iterable[AnyRecord],
) -> dict[Subject, AnyRecord]:
    """The newest record of each subject. `seq` is taken while the subject's row is locked,
    so it is the order things happened in, whatever the clock said."""
    newest: dict[Subject, AnyRecord] = {}
    for record in missing:
        have = newest.get(record.key)
        if have is None or record.seq > have.seq:
            newest[record.key] = record
    return newest
