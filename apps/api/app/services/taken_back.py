"""Small things people deleted, turned off or replaced, taken away again after a restore
(row 141): comments, wishes, a calendar, a password and the like.

Database triggers write them to `taken_back_records` (migration 0073); the list file carries
them (services/deletion_records.py) and services/deletion_replay.py calls `make_plan` and
`apply` here, after its own list of accounts, diaries, entries, photos, people and links.

Two kinds say who may see something (migration 0076): an entry that was hidden and an editor
made view-only. Their `state` is what it became. A restore only ever makes them narrower: what
the night had hidden stays as it was, whatever came later.

A new kind needs a trigger that writes it and an entry in KINDS. The design, with what is left
out and why: docs/superpowers/specs/2026-12-27-restore-gaps-design.md.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import (
    ColumnElement,
    DateTime,
    Text,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.admin import status_store
from app.core.arrays import among
from app.models import (
    AutoCreationRule,
    CommentReaction,
    DeveloperMessage,
    Diary,
    DiaryCalendarFilter,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryPhoto,
    EntryReaction,
    EntryTag,
    FriendLink,
    FriendSend,
    Friendship,
    GuestPhoto,
    Invitation,
    OAuthToken,
    Party,
    PartyQuestion,
    PartyRsvp,
    ScanJob,
    SocialIdentity,
    TakenBackRecord,
    User,
    UserAvatar,
    WishList,
    WishListClaim,
    WishListItem,
)
from app.services.calendar_choice import MAIN_CALENDAR, forget_turned_off
from app.services.deletion_records import (
    REPLAYING,
    TAKEN_BACK_FIELDS,
    Snapshot,
    Subject,
    TakenBack,
    last_states,
    missing_records,
)
from app.services.entry_access import JUST_US, PUBLISHED

log = structlog.get_logger()

STATUS_KEY = "taken_back"  # admin_status, {"since", "pruned"}; "since" by migration 0073
GONE, BACK = "gone", "back"
DRAFT, VIEWER, EDITOR = "draft", "viewer", "editor"
# Longer than any nightly backup lives (PD_KEEP_MONTHS=3 in scripts/nuc/lib/backup.sh). An
# older night, from the external drive, is put right with the NAS's older list files.
KEEP = timedelta(days=130)

Ids = set[uuid.UUID]
Undo = Callable[[AsyncSession, Ids, datetime], Awaitable[None]]


@dataclass(frozen=True)
class Kind:
    label: str  # in the plan
    # Which of these the database has as they were before somebody took them back.
    there: Callable[[AsyncSession, Ids], Awaitable[Ids]]
    # Take them back again. By state, for a kind that says who may see something.
    undo: Undo | dict[str, Undo]
    # The state of something that stays: its newest record is never pruned.
    setting: bool = False
    # Its rows are deleted for good, so one that is still there is a mistake.
    erased: bool = False

    @property
    def hides(self) -> bool:
        """It says who may see something, so one that is still open is a mistake."""
        return isinstance(self.undo, dict)

    @property
    def undos(self) -> dict[str, Undo]:
        return self.undo if isinstance(self.undo, dict) else {GONE: self.undo}


async def _ids(db: AsyncSession, column: Any, ids: Ids, *where: ColumnElement[bool]) -> Ids:
    return set(await db.scalars(select(column).where(among(column, ids), *where)))


def _rows(label: str, model: Any, *, setting: bool = False) -> Kind:
    """Rows with an id, deleted."""

    async def undo(db: AsyncSession, ids: Ids, now: datetime) -> None:
        await db.execute(
            delete(model).where(among(model.id, ids)).execution_options(synchronize_session=False)
        )

    return Kind(label, lambda db, ids: _ids(db, model.id, ids), undo, setting, erased=True)


def pair_id(one: Any, other: Any) -> ColumnElement[uuid.UUID]:
    """What stands for a row that has no id of its own, as taken_back_pair() makes it."""
    return cast(func.md5(cast(one, Text).concat(cast(other, Text))), UUID(as_uuid=True))


def _pairs(
    label: str, model: Any, other: Any, *, one: Any = None, setting: bool = False
) -> Kind:
    """*one*: the first of the two, when it isn't the entry."""
    this = pair_id(model.entry_id if one is None else one, other)

    async def undo(db: AsyncSession, ids: Ids, now: datetime) -> None:
        await db.execute(
            delete(model).where(among(this, ids)).execution_options(synchronize_session=False)
        )

    return Kind(label, lambda db, ids: _ids(db, this, ids), undo, setting, erased=True)


def _friends() -> Kind:
    pairs = _pairs(
        "friends removed", Friendship, Friendship.user_b_id, one=Friendship.user_a_id, setting=True
    )
    end_pairs, sent = pairs.undo, FriendSend
    assert not isinstance(end_pairs, dict)  # noqa: S101 - _pairs has one way
    pair = pair_id(
        func.least(sent.from_user_id, sent.to_user_id),
        func.greatest(sent.from_user_id, sent.to_user_id),
    )

    async def undo(db: AsyncSession, ids: Ids, now: datetime) -> None:
        await end_pairs(db, ids, now)
        # What they told each other about, as `friends.unfriend` does.
        await db.execute(
            delete(sent).where(among(pair, ids)).execution_options(synchronize_session=False)
        )

    return replace(pairs, undo=undo)


def _values(
    label: str, model: Any, there: ColumnElement[bool], *, setting: bool = True, **off: Any
) -> Kind:
    """Columns that go to a fixed value; `there` says a row still has its own."""

    async def undo(db: AsyncSession, ids: Ids, now: datetime) -> None:
        values = {k: now if v is _NOW else v for k, v in off.items()}
        await db.execute(
            update(model)
            .where(among(model.id, ids), there)
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    return Kind(label, lambda db, ids: _ids(db, model.id, ids, there), undo, setting)


_NOW = object()


async def _new_passwords(db: AsyncSession, ids: Ids, now: datetime) -> None:
    """The night's password may be the one somebody else knew. Nobody knows this one, and
    it is a real hash, not NULL: "Forgot password" works, and so does a Google sign-in
    taking over an account whose address was not confirmed yet."""
    from app.core.security import hash_password

    await db.execute(
        update(User)
        .where(among(User.id, ids), User.password_hash.is_not(None))
        .values(password_hash=hash_password(secrets.token_urlsafe(32)))
        .execution_options(synchronize_session=False)
    )


async def _dead_links(db: AsyncSession, ids: Ids, now: datetime) -> None:
    """The night has the link that was replaced. It shows as expired, so the owner sees that
    a new one is needed."""
    from app.services.sharing import new_invite_token

    ends = func.least(Invitation.expires_at, literal(now, DateTime(timezone=True)))
    for i in ids:
        await db.execute(
            update(Invitation)
            .where(Invitation.id == i, Invitation.accepted_at.is_(None))
            .values(token=new_invite_token()[1], expires_at=ends)
            .execution_options(synchronize_session=False)
        )


async def _calendars_off(db: AsyncSession, ids: Ids, now: datetime) -> None:
    diaries = await db.scalars(
        update(DiaryCalendarFilter)
        .where(among(DiaryCalendarFilter.id, ids), DiaryCalendarFilter.enabled.is_(True))
        .values(enabled=False, problem=None, sync_token=None)
        .returning(DiaryCalendarFilter.diary_id)
        .execution_options(synchronize_session=False)
    )
    for diary_id in set(diaries):
        await forget_turned_off(db, diary_id)


_MAIN_ROW = exists().where(
    DiaryCalendarFilter.diary_id == Diary.id,
    DiaryCalendarFilter.google_calendar_id == MAIN_CALENDAR,
)
_ANY_ROW = exists().where(DiaryCalendarFilter.diary_id == Diary.id)
# A diary without rows reads the main calendar (services/calendar_choice.py).
_READS_MAIN = _MAIN_ROW.where(DiaryCalendarFilter.enabled.is_(True)) | ~_ANY_ROW


async def _main_calendars_off(db: AsyncSession, ids: Ids, now: datetime) -> None:
    for diary_id in await _ids(db, Diary.id, ids, _READS_MAIN):
        changed = await db.execute(
            update(DiaryCalendarFilter)
            .where(
                DiaryCalendarFilter.diary_id == diary_id,
                DiaryCalendarFilter.google_calendar_id == MAIN_CALENDAR,
            )
            .values(enabled=False, problem=None, sync_token=None)
            .execution_options(synchronize_session=False)
        )
        if not changed.rowcount:  # type: ignore[attr-defined]
            db.add(
                DiaryCalendarFilter(
                    diary_id=diary_id, google_calendar_id=MAIN_CALENDAR, enabled=False
                )
            )
            await db.flush()
        await db.execute(
            update(ScanJob).where(ScanJob.diary_id == diary_id).values(last_calendar_cursor=None)
        )
        await forget_turned_off(db, diary_id)


async def _hide_guest_photos(db: AsyncSession, ids: Ids, now: datetime) -> None:
    """Out of the parent's queue; `erase` deletes the files and the row."""
    from app.services.guest_photos import PENDING_STATUSES

    await db.execute(
        update(GuestPhoto)
        .where(among(GuestPhoto.id, ids), GuestPhoto.status.in_(PENDING_STATUSES))
        .values(status="failed")
        .execution_options(synchronize_session=False)
    )


async def _take_down_pictures(db: AsyncSession, ids: Ids, now: datetime) -> None:
    """Their owner's initial shows instead. The pictures stay among the ones they keep."""
    keys = select(UserAvatar.s3_key).where(among(UserAvatar.id, ids))
    await db.execute(
        update(User)
        .where(User.avatar_s3_key.in_(keys))
        .values(avatar_s3_key=None, avatar_dek_ciphertext=None)
        .execution_options(synchronize_session=False)
    )


async def _hide_pictures(db: AsyncSession, ids: Ids, now: datetime) -> None:
    """No longer in use or listed; `erase` deletes the files and the rows."""
    await _take_down_pictures(db, ids, now)
    await db.execute(
        update(UserAvatar)
        .where(among(UserAvatar.id, ids))
        .values(missing_since=now)
        .execution_options(synchronize_session=False)
    )


async def _open_entries(db: AsyncSession, ids: Ids) -> Ids:
    return await _ids(db, Entry.id, ids, Entry.status == PUBLISHED)


def _hide_entries(**to: Any) -> Undo:
    """Only what everyone could see that night. A draft stays a draft and "Just for us" stays
    that, whichever came last: the same people see both."""

    async def undo(db: AsyncSession, ids: Ids, now: datetime) -> None:
        await db.execute(
            update(Entry)
            .where(among(Entry.id, ids), Entry.status == PUBLISHED)
            .values(**to)
            .execution_options(synchronize_session=False)
        )

    return undo


# A member, or the invitation they came in with: they may not have accepted it by that night.
_EDITORS: list[tuple[Any, tuple[ColumnElement[bool], ...]]] = [
    (DiaryPermission, (DiaryPermission.role == EDITOR,)),
    (Invitation, (Invitation.role == EDITOR, Invitation.accepted_at.is_(None))),
]


async def _editors(db: AsyncSession, ids: Ids) -> Ids:
    found: Ids = set()
    for model, where in _EDITORS:
        found |= await _ids(db, model.id, ids, *where)
    return found


async def _only_look(db: AsyncSession, ids: Ids, now: datetime) -> None:
    for model, where in _EDITORS:
        await db.execute(
            update(model)
            .where(among(model.id, ids), *where)
            .values(role=VIEWER)
            .execution_options(synchronize_session=False)
        )


KINDS: dict[str, Kind] = {
    # Who may see something.
    "entry_hidden": Kind(
        "entries hidden again",
        _open_entries,
        {
            JUST_US: _hide_entries(status=JUST_US),
            DRAFT: _hide_entries(status=DRAFT, published_at=None),  # as unpublishing does
        },
        setting=True,
    ),
    "member_viewer": Kind("made view-only again", _editors, {VIEWER: _only_look}, setting=True),
    # What lets someone in, or gives the app something to read.
    "password": Kind(
        "passwords ended",
        lambda db, ids: _ids(db, User.id, ids, User.password_hash.is_not(None)),
        _new_passwords,
        setting=True,
    ),
    "sign_in": _rows("Google sign-ins ended", SocialIdentity, setting=True),
    "google_connection": _rows("Google connections ended", OAuthToken, setting=True),
    "invitation_link": Kind(
        "invitation links ended",
        lambda db, ids: _ids(db, Invitation.id, ids, Invitation.accepted_at.is_(None)),
        _dead_links,
    ),
    "calendar": Kind(
        "calendars turned off",
        lambda db, ids: _ids(
            db, DiaryCalendarFilter.id, ids, DiaryCalendarFilter.enabled.is_(True)
        ),
        _calendars_off,
        setting=True,
    ),
    "main_calendar": Kind(
        "main calendars off",
        lambda db, ids: _ids(db, Diary.id, ids, _READS_MAIN),
        _main_calendars_off,
        setting=True,
    ),
    "scanning": _values(
        "scanning turned off", Diary, Diary.scan_enabled.is_(True), scan_enabled=False
    ),
    "roundup": _values(
        "weekly emails off", User, User.notify_roundup.is_(True), notify_roundup=False
    ),
    "self_share_email": _values(
        "emails before an entry shares itself off",
        User,
        User.notify_self_share.is_(True),
        notify_self_share=False,
    ),
    "birth_date": _values(
        "birth dates removed", Diary, Diary.birth_date.is_not(None), birth_date=None
    ),
    "home_place": _values(
        "home places removed", Diary, Diary.lat.is_not(None), lat=None, lon=None, location_name=None
    ),
    "friend_link": _values(
        "friend links ended",
        FriendLink,
        FriendLink.revoked_at.is_(None) & FriendLink.accepted_at.is_(None),
        setting=False,
        revoked_at=_NOW,
    ),
    # Its newest record is kept: a removed friend is never added again by itself
    # (services/friends.py).
    "friend": _friends(),
    # What people said, wished and sent.
    "comment": _rows("comments deleted", EntryComment),
    "reaction": _pairs("reactions removed", EntryReaction, EntryReaction.user_id),
    "comment_reaction": _pairs(
        "reactions on comments removed",
        CommentReaction,
        CommentReaction.user_id,
        one=CommentReaction.comment_id,
    ),
    "entry_photo": _pairs("photos off an entry", EntryPhoto, EntryPhoto.photo_id),
    "entry_tag": _pairs("tags taken off", EntryTag, EntryTag.user_id),
    "wish_list": _rows("wish lists deleted", WishList),
    "wish": _rows("wishes deleted", WishListItem),
    "wish_claim": _rows("wish claims undone", WishListClaim),
    "party": _rows("parties deleted", Party),
    "party_on": _values(
        "parties cancelled", Party, Party.cancelled_at.is_(None), setting=False, cancelled_at=_NOW
    ),
    "party_question": _rows("questions deleted", PartyQuestion),
    "party_answer": _rows("guests' answers gone", PartyRsvp),
    "guest_photo": Kind(
        "guests' photos erased",
        lambda db, ids: _ids(db, GuestPhoto.id, ids),
        _hide_guest_photos,
        erased=True,
    ),
    "profile_picture": Kind(
        "profile pictures gone",
        lambda db, ids: _ids(db, UserAvatar.id, ids),
        _hide_pictures,
        erased=True,
    ),
    "picture_in_use": Kind(
        "profile pictures down",
        lambda db, ids: _ids(
            db, UserAvatar.id, ids, exists().where(User.avatar_s3_key == UserAvatar.s3_key)
        ),
        _take_down_pictures,
    ),
    "rule": _rows("rules deleted", AutoCreationRule),
    "message": _rows("messages to us deleted", DeveloperMessage),
}
# These rows name files, so the plan only hides them and `erase` does the rest.
_WITH_FILES: dict[str, Any] = {"guest_photo": GuestPhoto, "profile_picture": UserAvatar}


# ---------------------------------------------------------------------------
# Plan and apply
# ---------------------------------------------------------------------------


@dataclass
class SmallPlan:
    """What `apply` will do. `states` holds what to repeat, without kinds and states this
    release doesn't know; their records are kept all the same."""

    missing: list[TakenBack] = field(default_factory=list)
    states: dict[Subject, TakenBack] = field(default_factory=dict)
    kept: set[Subject] = field(default_factory=set)
    changed_since: set[Subject] = field(default_factory=set)
    # The table began at this very restore: the night is from before there was one.
    night_is_older: bool = False
    since: datetime | None = None

    def ids(self, kind: str, *states: str) -> Ids:
        return {i for (k, i), r in self.states.items() if k == kind and r.state in states}


async def read_table(db: AsyncSession) -> list[TakenBack]:
    columns = [getattr(TakenBackRecord, name) for name in TAKEN_BACK_FIELDS]
    rows = await db.execute(select(*columns).order_by(TakenBackRecord.seq))
    return [TakenBack(**row._mapping) for row in rows]


async def _moment(db: AsyncSession, name: str) -> datetime | None:
    value = (await status_store.get_status_async(db, STATUS_KEY)) or {}
    return datetime.fromisoformat(value[name]) if value.get(name) else None


async def recording_since(db: AsyncSession) -> datetime | None:
    return await _moment(db, "since")


def _known(record: TakenBack) -> bool:
    kind = KINDS.get(record.subject)
    return kind is not None and (record.state == BACK or record.state in kind.undos)


async def make_plan(
    db: AsyncSession,
    files: Sequence[Snapshot],
    *,
    keep: Iterable[str] = (),
    after_restore: bool,
    last_restore: dict,
) -> SmallPlan:
    """Compare the files with the table. Reads only. *keep*: kinds to leave as the night has
    them. *last_restore*: what the restore before this one wrote down."""
    began_at = [f.taken_back_since for f in files if f.taken_back_since is not None]
    plan = SmallPlan(since=min(began_at, default=None))
    table = await read_table(db)
    began = await recording_since(db)
    plan.night_is_older = (
        after_restore and began is not None and began > max(f.made_at for f in files)
    )
    if plan.night_is_older:
        table = []

    missing = missing_records((r for f in files for r in f.taken_back), {r.id for r in table})
    # What the clean-up deleted here is not missing, and may have been made again since.
    pruned = await _moment(db, "pruned")
    if pruned is not None:
        missing = [r for r in missing if r.at > pruned]
    if after_restore and last_restore.get("ignore_before"):
        at = datetime.fromisoformat(last_restore["ignore_before"])
        missing = [r for r in missing if r.at >= at]
    plan.missing = missing
    plan.states = {s: r for s, r in last_states(missing).items() if _known(r)}
    plan.states |= await _still_open(db, table, but=set(plan.states))
    if not after_restore and last_restore:
        # An older release's restore wrote no counter for these.
        seq = last_restore.get("taken_back_seq")
        at = datetime.fromisoformat(last_restore["at"])
        since = {r.key for r in table if (r.seq > seq if seq is not None else r.at > at)}
        plan.changed_since = since & set(plan.states)
    kinds = set(keep)
    plan.kept = {s for s in plan.states if s[0] in kinds}
    for subject in plan.kept | plan.changed_since:
        del plan.states[subject]
    return plan


async def _still_open(
    db: AsyncSession, table: Sequence[TakenBack], *, but: set[Subject]
) -> dict[Subject, TakenBack]:
    """What the table itself says is hidden and everyone can see: a release from before
    migration 0076 did the restore, which keeps these records and does nothing with them."""
    newest = last_states(table)
    found: dict[Subject, TakenBack] = {}
    for name, kind in KINDS.items():
        if kind.hides:
            ids = {i for (k, i), r in newest.items() if k == name and r.state in kind.undos}
            found |= {(name, i): newest[name, i] for i in await kind.there(db, ids)}
    return {s: r for s, r in found.items() if s not in but}


async def apply(db: AsyncSession, plan: SmallPlan, *, after_restore: bool, now: datetime) -> None:
    """Carry the plan out in the caller's transaction, which has set REPLAYING. Doing it
    twice changes nothing the second time."""
    for name, kind in KINDS.items():
        for state, undo in kind.undos.items():
            if ids := plan.ids(name, state):
                await undo(db, ids, now)
    await _add_records(db, plan, after_restore=after_restore, now=now)


async def _add_records(
    db: AsyncSession, plan: SmallPlan, *, after_restore: bool, now: datetime
) -> None:
    if plan.night_is_older:
        await db.execute(delete(TakenBackRecord))
        if plan.since is not None:
            await _set_status(db, now, since=plan.since)
    rows = [{name: getattr(r, name) for name in TAKEN_BACK_FIELDS} for r in plan.missing]
    for start in range(0, len(rows), 1000):
        await db.execute(insert(TakenBackRecord), rows[start : start + 1000])
    await db.execute(
        text(
            "SELECT setval(pg_get_serial_sequence('taken_back_records', 'seq'), "
            "GREATEST((SELECT max(seq) FROM taken_back_records), "
            "(SELECT last_value FROM taken_back_records_seq_seq)))"
        )
    )
    # Left as they are here: the next restore must not take the older record's word for it.
    # And applied late: what has been recorded since the restore must not outrank these.
    again = {s: BACK for s in plan.kept}
    again |= await _states_here(db, plan.changed_since)
    if not after_restore:
        again |= {s: r.state for s, r in plan.states.items()}
    if again:
        await db.execute(
            insert(TakenBackRecord),
            [
                {"subject": kind, "subject_id": i, "state": state}
                for (kind, i), state in sorted(again.items(), key=str)
            ],
        )


async def _states_here(db: AsyncSession, subjects: set[Subject]) -> dict[Subject, str]:
    """Of things that changed since the restore: taken back, or not, as the database has it."""
    found: dict[Subject, str] = {}
    for name in {kind for kind, _ in subjects}:
        ids = {i for kind, i in subjects if kind == name}
        kind = KINDS[name]
        there = await kind.there(db, ids)
        found |= {(name, i): BACK if i in there else next(iter(kind.undos)) for i in ids}
        if name == "entry_hidden":
            drafts = await _ids(db, Entry.id, ids, Entry.status == DRAFT)
            found |= {(name, i): DRAFT for i in drafts}
    return found


async def last_seq(db: AsyncSession) -> int:
    return await db.scalar(select(func.coalesce(func.max(TakenBackRecord.seq), 0))) or 0


async def _set_status(db: AsyncSession, now: datetime, **moments: datetime) -> None:
    value = (await status_store.get_status_async(db, STATUS_KEY)) or {}
    value |= {name: moment.isoformat() for name, moment in moments.items()}
    await status_store.set_status_async(db, STATUS_KEY, value, now)


# ---------------------------------------------------------------------------
# After it: the files, and a look
# ---------------------------------------------------------------------------


async def _against_the_list(db: AsyncSession, kinds: dict[str, Kind]) -> dict[str, Ids]:
    """Of these kinds, what the list says was taken back and is as it was all the same."""
    newest = (
        select(TakenBackRecord.subject, TakenBackRecord.subject_id, TakenBackRecord.state)
        .distinct(TakenBackRecord.subject, TakenBackRecord.subject_id)
        .order_by(TakenBackRecord.subject, TakenBackRecord.subject_id, TakenBackRecord.seq.desc())
        .subquery()
    )
    listed: dict[str, Ids] = {}
    for subject, i, state in await db.execute(select(newest).where(newest.c.state != BACK)):
        if subject in kinds and state in kinds[subject].undos:
            listed.setdefault(subject, set()).add(i)
    return {
        name: await kind.there(db, listed[name]) if name in listed else set()
        for name, kind in kinds.items()
    }


async def back_again(db: AsyncSession) -> dict[str, Ids]:
    """What the list says was deleted and is here all the same, by kind."""
    return await _against_the_list(db, {n: k for n, k in KINDS.items() if k.erased})


async def still_showing(db: AsyncSession) -> dict[str, Ids]:
    """Of `back_again`, what someone could still see, and what should be hidden and isn't:
    the drill's check, before `erase`."""
    back = await _against_the_list(db, {n: k for n, k in KINDS.items() if k.erased or k.hides})
    back["guest_photo"] = await _ids(
        db, GuestPhoto.id, back["guest_photo"], GuestPhoto.status.in_(("processing", "ready"))
    )
    back["profile_picture"] = await _ids(
        db, UserAvatar.id, back["profile_picture"], UserAvatar.missing_since.is_(None)
    )
    return back


async def erase(db: AsyncSession) -> None:
    """Delete the files, then the rows, of guests' photos and profile pictures that the list
    says are gone. One whose file can't be deleted stays, hidden, for another try. Commits."""
    from app.services.guest_photos import delete_guest_objects
    from app.services.photos import delete_object

    back = await back_again(db)
    loop = asyncio.get_running_loop()
    for name, model in _WITH_FILES.items():
        for i in back[name]:
            row: GuestPhoto | UserAvatar | None = await db.get(model, i)
            if row is None:
                continue
            try:
                if isinstance(row, GuestPhoto):
                    await loop.run_in_executor(None, delete_guest_objects, row)
                else:
                    await loop.run_in_executor(None, delete_object, row.s3_key)
            except Exception as e:  # noqa: BLE001 - any storage failure: `finish` names what is left
                log.warning("taken_back_erase_failed", kind=name, error=type(e).__name__)
                continue
            await db.execute(REPLAYING)
            await db.execute(delete(model).where(model.id == i))
            await db.commit()


async def preview(db: AsyncSession, plan: SmallPlan) -> tuple[dict[str, int], list[str]]:
    """How many of each kind `apply` would take back here, and the lines for the screen: they
    name the people whose password ends, so that whoever restores can tell them."""
    counts: dict[str, int] = {}
    lines: list[str] = []
    for name, kind in KINDS.items():
        there = await kind.there(db, ids) if (ids := plan.ids(name, *kind.undos)) else set()
        if not there:
            continue
        counts[kind.label] = len(there)
        lines.append(f"  {kind.label:<22} {len(there)}  (--keep {name})")
        if name == "password":
            who = await db.execute(
                select(User.display_name, User.email)
                .where(among(User.id, there))
                .order_by(User.email)
            )
            lines += [f"    must choose a new one: {n or 'no name'}, {e}" for n, e in who]
    if plan.kept:
        lines.append(f"  small things left as that night had them, as you asked: {len(plan.kept)}")
    if plan.changed_since:
        lines.append(f"  small things left alone, changed since: {len(plan.changed_since)}")
    if plan.night_is_older and plan.since is not None:
        lines.append(
            "  That night is from before comments, passwords and the like were recorded. What "
            f"people took back between it and {plan.since:%Y-%m-%d} can't be known."
        )
    return counts, lines


# ---------------------------------------------------------------------------
# Keeping it short
# ---------------------------------------------------------------------------


async def prune(db: AsyncSession, now: datetime) -> int:
    """Delete records no nightly backup is old enough to need. The newest one of a setting
    stays, and so does a kind this release doesn't know. Returns how many went. Does not
    commit.

    Who may see an entry and what a member may do are settings: unlike a deleted comment, the
    entry is still here and can be shared again years later. The trigger only writes that
    where it finds the older record, and without it an old list would hide the entry again."""
    newer = aliased(TakenBackRecord)
    small = [name for name, kind in KINDS.items() if not kind.setting]
    replaced = exists().where(
        newer.subject == TakenBackRecord.subject,
        newer.subject_id == TakenBackRecord.subject_id,
        newer.seq > TakenBackRecord.seq,
    )
    went = list(
        await db.scalars(
            delete(TakenBackRecord)
            .where(TakenBackRecord.at < now - KEEP, TakenBackRecord.subject.in_(small) | replaced)
            .returning(TakenBackRecord.at)
            .execution_options(synchronize_session=False)
        )
    )
    if went:
        # For make_plan: from the records themselves, not the clock, which may be wrong.
        before = await _moment(db, "pruned")
        await _set_status(db, now, pruned=max([*went, *([before] if before else [])]))
    return len(went)
