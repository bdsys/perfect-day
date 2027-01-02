"""One of every small thing the list knows (row 141), and somebody taking it back."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import delete, func, update
from sqlalchemy.ext.asyncio import AsyncSession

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
    Friendship,
    GuestPhoto,
    GuestPhotoSender,
    Invitation,
    OAuthToken,
    Party,
    PartyQuestion,
    PartyRsvp,
    SocialIdentity,
    User,
    UserAvatar,
    WishList,
    WishListClaim,
    WishListItem,
)
from tests.fixtures.factories import make_diary, make_entry, make_photo, make_user

# Kinds whose row somebody deletes.
ROWS = {
    "sign_in": SocialIdentity,
    "google_connection": OAuthToken,
    "comment": EntryComment,
    "wish_list": WishList,
    "wish": WishListItem,
    "wish_claim": WishListClaim,
    "party": Party,
    "party_question": PartyQuestion,
    "party_answer": PartyRsvp,
    "guest_photo": GuestPhoto,
    "profile_picture": UserAvatar,
    "rule": AutoCreationRule,
    "message": DeveloperMessage,
}


def pair(one, other) -> uuid.UUID:
    return uuid.UUID(hashlib.md5(f"{one}{other}".encode()).hexdigest())  # noqa: S324


async def one_of_everything(db: AsyncSession) -> dict[str, uuid.UUID]:
    """The kind of each thing and the id the list has for it. Deleting one of these never
    takes another along."""
    ana, ben = await make_user(db), await make_user(db)
    diary = await make_diary(db, ana)
    diary.birth_date, diary.subject_relation = date(2024, 5, 1), "child"
    diary.lat, diary.lon, diary.location_name = 1, 2, "Home"
    entry = await make_entry(db, diary, status="published")
    photo = await make_photo(db, user=ana)
    now = datetime.now(UTC)

    def wish_list(title: str) -> WishList:
        return WishList(diary_id=diary.id, title=title, list_date=date.today())

    def wish() -> WishListItem:
        return WishListItem(wish_list_id=lists[1].id, position=1, name="Kite")

    def party(title: str) -> Party:
        return Party(
            diary_id=diary.id, title=title, party_date=date.today(), start_time=time(14, 0)
        )

    def picture(name: str) -> UserAvatar:
        return UserAvatar(user_id=ana.id, s3_key=f"{ana.id}/{name}.enc", dek_ciphertext=b"d")

    async def add(*rows):
        db.add_all(rows)
        await db.flush()
        return rows

    lists = await add(wish_list("Goes"), wish_list("Stays"))
    wishes = await add(wish(), wish())
    parties = await add(party("Goes"), party("Stays"))
    pictures = await add(picture("goes"), picture("worn"))
    ana.avatar_s3_key, ana.avatar_dek_ciphertext = pictures[1].s3_key, b"d"
    (sender,) = await add(
        GuestPhotoSender(diary_id=diary.id, source_kind="party", name="G", secret_hash="s")  # noqa: S106
    )
    main, family = await add(
        DiaryCalendarFilter(diary_id=diary.id, google_calendar_id="primary"),
        DiaryCalendarFilter(diary_id=diary.id, google_calendar_id="family"),
    )
    (
        comment,
        _,
        _,
        claim,
        question,
        answer,
        guest_photo,
        rule,
        message,
        sign_in,
        google,
        invitation,
        member,
        friend,
        friend_link,
        _,
    ) = await add(
        EntryComment(entry_id=entry.id, user_id=ben.id, body="Lovely"),
        EntryReaction(entry_id=entry.id, user_id=ben.id, kind="love"),
        EntryPhoto(entry_id=entry.id, photo_id=photo.id),
        WishListClaim(item_id=wishes[1].id, name="Gran"),
        PartyQuestion(party_id=parties[1].id, position=1, prompt="Cake?", kind="text"),
        PartyRsvp(party_id=parties[1].id, name="Gran", answer="yes", food_note="No nuts"),
        GuestPhoto(
            diary_id=diary.id,
            sender_id=sender.id,
            status="ready",
            s3_key=f"guest/{diary.id}/one.enc",
            dek_ciphertext=b"d",
        ),
        AutoCreationRule(diary_id=diary.id, name="Swimming", condition={}, options={}),
        DeveloperMessage(user_id=ana.id, callback_email="a@example.com", body="Hello"),
        SocialIdentity(user_id=ana.id, provider="google", provider_user_id="g"),
        OAuthToken(
            user_id=ana.id, provider="google", access_token_ciphertext=b"x", scopes_granted=[]
        ),
        Invitation(
            diary_id=diary.id,
            invited_email="c@example.com",
            role="viewer",
            token="old",  # noqa: S106
            expires_at=now + timedelta(days=5),
        ),
        DiaryPermission(diary_id=diary.id, user_id=ben.id, role="editor"),
        Friendship(user_a_id=min(ana.id, ben.id), user_b_id=max(ana.id, ben.id)),
        FriendLink(
            user_id=ana.id,
            token_hash="h",  # noqa: S106
            token_encrypted=b"t",
            expires_at=now + timedelta(days=5),
        ),
        EntryTag(entry_id=entry.id, user_id=ben.id, tagged_by_user_id=ana.id),
    )
    (stays,) = await add(EntryComment(entry_id=entry.id, user_id=ana.id, body="Stays"))
    await add(CommentReaction(comment_id=stays.id, user_id=ben.id, kind="love"))
    await db.commit()
    return {
        "password": ana.id,
        "sign_in": sign_in.id,
        "google_connection": google.id,
        "invitation_link": invitation.id,
        "calendar": family.id,
        "main_calendar": diary.id,
        "scanning": diary.id,
        "roundup": ana.id,
        "self_share_email": ana.id,
        "birth_date": diary.id,
        "home_place": diary.id,
        "comment": comment.id,
        "reaction": pair(entry.id, ben.id),
        "comment_reaction": pair(stays.id, ben.id),
        "entry_photo": pair(entry.id, photo.id),
        "wish_list": lists[0].id,
        "wish": wishes[0].id,
        "wish_claim": claim.id,
        "party": parties[0].id,
        "party_on": parties[1].id,
        "party_question": question.id,
        "party_answer": answer.id,
        "guest_photo": guest_photo.id,
        "profile_picture": pictures[0].id,
        "picture_in_use": pictures[1].id,
        "rule": rule.id,
        "message": message.id,
        "entry_hidden": entry.id,
        "member_viewer": member.id,
        "entry_tag": pair(entry.id, ben.id),
        "friend": pair(friend.user_a_id, friend.user_b_id),
        "friend_link": friend_link.id,
    }


async def take_back(db: AsyncSession, things: dict[str, uuid.UUID]) -> None:
    """What the app does for each of them, in one go. Commits."""
    ana, diary = things["password"], things["scanning"]
    for kind, model in ROWS.items():
        await db.execute(delete(model).where(model.id == things[kind]))
    await db.execute(delete(EntryReaction))
    await db.execute(delete(CommentReaction))
    await db.execute(delete(EntryPhoto))
    await db.execute(delete(EntryTag))
    await db.execute(delete(Friendship))
    await db.execute(
        update(User)
        .where(User.id == ana)
        .values(
            password_hash="another",  # noqa: S106
            notify_roundup=False,
            notify_self_share=False,
            avatar_s3_key=None,
            avatar_dek_ciphertext=None,
            avatar_icon="cat",
        )
    )
    await db.execute(
        update(Diary)
        .where(Diary.id == diary)
        .values(scan_enabled=False, birth_date=None, lat=None, lon=None, location_name=None)
    )
    await db.execute(update(DiaryCalendarFilter).values(enabled=False))
    await db.execute(update(Invitation).values(token="new"))  # noqa: S106
    await db.execute(update(Party).values(cancelled_at=func.now()))
    await db.execute(update(FriendLink).values(revoked_at=func.now()))
    await db.execute(update(Entry).values(status="just_us"))
    await db.execute(update(DiaryPermission).values(role="viewer"))
    await db.commit()
