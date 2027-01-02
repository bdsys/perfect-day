from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# `PartyPollAnswer.text` shadows the `text` import inside its class body.
_sql_text = text


# Row 122, in the order people pick from.
REACTION_KINDS = ("like", "love", "laugh", "cry", "yay")


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# Mixins
# ---------------------------------------------------------------------------


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Users & identity
# ---------------------------------------------------------------------------


AVATAR_ICONS: tuple[str, ...] = (
    "cat",
    "dog",
    "bird",
    "fish",
    "rabbit",
    "squirrel",
    "turtle",
    "panda",
    "snail",
    "flower",
    "sun",
    "moon",
    "rocket",
    "rainbow",
    "cake",
    "paw-print",
)


class User(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(
        String(320), unique=True, nullable=False
    )  # citext via migration
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_hash: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str | None] = mapped_column(Text)
    subscription_tier: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="free",
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(Text)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    hard_delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Row 142: deleted in the admin panel, so its owner can't undo it.
    deleted_by_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    temperature_unit: Mapped[str] = mapped_column(CHAR(1), nullable=False, server_default="F")
    theme: Mapped[str] = mapped_column(String(6), nullable=False, server_default="system")
    avatar_icon: Mapped[str | None] = mapped_column(Text)
    avatar_s3_key: Mapped[str | None] = mapped_column(Text)
    avatar_dek_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Row 112: when the account agreed to the AI, and to which version of the terms.
    ai_agreed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_agreement_version: Mapped[str | None] = mapped_column(Text)
    # Row 133: the newest change it accepted. Read it through app/core/agreement.py: empty
    # doesn't mean "nothing accepted".
    agreed_change: Mapped[int | None] = mapped_column(Integer)
    # Row 122: the two notice settings, and when this person last opened the bell.
    notify_comments: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    notify_reactions: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    bell_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Row 128: "Diary notifications", what the diary itself has to say (new drafts so far).
    notify_diary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # Row 127: the weekly round-up email, and when one was last queued for this person.
    notify_roundup: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # Row 169: an email when an entry's 24 hours start.
    notify_self_share: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    # Row 158: whether GIFs in comments load by themselves. KLIPY then sees their address.
    show_gifs: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    roundup_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Stamped into every access token as "sv". A password reset, a Google claim and
    # "Sign out of all devices" raise it, so access tokens from before stop at once.
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    # relationships
    social_identities: Mapped[list[SocialIdentity]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    oauth_tokens: Mapped[list[OAuthToken]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    diaries: Mapped[list[Diary]] = relationship(
        back_populates="owner", foreign_keys="Diary.owner_user_id", cascade="all, delete-orphan"
    )
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    notification_preferences: Mapped[NotificationPreferences | None] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    photos: Mapped[list[Photo]] = relationship(back_populates="user", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint(
            "subscription_tier IN ('free','plus','family')",
            name="ck_users_subscription_tier",
        ),
        CheckConstraint("temperature_unit IN ('F','C')", name="ck_users_temperature_unit"),
        CheckConstraint("theme IN ('system','light','dark')", name="ck_users_theme"),
        CheckConstraint(
            "avatar_icon IN (" + ",".join(f"'{n}'" for n in AVATAR_ICONS) + ")",
            name="ck_users_avatar_icon",
        ),
        CheckConstraint(
            "NOT (avatar_icon IS NOT NULL AND avatar_s3_key IS NOT NULL)",
            name="ck_users_avatar_exclusive",
        ),
    )


class UserAvatar(Base):
    """A profile picture the user uploaded and keeps (row 94), up to AVATAR_KEEP_LIMIT.

    The one in use is still named by `users.avatar_s3_key` / `avatar_dek_ciphertext`, so
    the release before row 94 keeps working on this schema.
    """

    __tablename__ = "user_avatars"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    s3_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    dek_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Set when storage says the file is gone: hidden while set, deleted after 7 days.
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_user_avatars_user_created", "user_id", "created_at"),)


class AgreementAcceptance(Base):
    """Every time an account accepted the terms, the privacy policy and the AI agreement
    (row 133). `users` says what is accepted now; this keeps the earlier ones too."""

    __tablename__ = "agreement_acceptances"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # The newest of CHANGES (app/core/agreement.py) accepted; 0: only the AI part.
    change_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # AI_TERMS_VERSION at the time: which text of the pages.
    terms_version: Mapped[str | None] = mapped_column(Text)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SocialIdentity(TimestampMixin, Base):
    __tablename__ = "social_identities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_user_id: Mapped[str] = mapped_column(Text, nullable=False)
    relay_email: Mapped[str | None] = mapped_column(String(320))

    user: Mapped[User] = relationship(back_populates="social_identities")

    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="uq_social_identities_provider_sub"),
        CheckConstraint(
            "provider IN ('google','facebook','apple')", name="ck_social_identities_provider"
        ),
    )


class OAuthToken(TimestampMixin, Base):
    __tablename__ = "oauth_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    access_token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    refresh_token_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    scopes_granted: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    google_email: Mapped[str | None] = mapped_column(String(320))
    google_name: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User] = relationship(back_populates="oauth_tokens")

    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_oauth_tokens_user_provider"),
        CheckConstraint("provider IN ('google','spotify')", name="ck_oauth_tokens_provider"),
    )


# ---------------------------------------------------------------------------
# Diaries
# ---------------------------------------------------------------------------


class Diary(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "diaries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    subject_name: Mapped[str | None] = mapped_column(Text)
    subject_relation: Mapped[str] = mapped_column(String(20), nullable=False, server_default="self")
    # The child's, optional. Only the owner is sent it; members get an age (child_age.py).
    birth_date: Mapped[date | None] = mapped_column(Date)
    voice_override: Mapped[str | None] = mapped_column(String(20))
    tone_hint: Mapped[str] = mapped_column(Text, nullable=False, server_default="warm, narrative")
    timezone: Mapped[str] = mapped_column(Text, nullable=False)
    scan_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="60")
    scan_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    cover_photo_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="SET NULL")
    )
    notifications_muted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    photos_backfill_days_max: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="90"
    )
    hard_delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lat: Mapped[float | None] = mapped_column(Numeric(9, 6))
    lon: Mapped[float | None] = mapped_column(Numeric(9, 6))
    location_name: Mapped[str | None] = mapped_column(Text)  # home place, item 24
    owned_since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    handover_to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL", name="fk_diaries_handover_to_user_id_users"),
    )
    # set once the name rule has been made (or the diary already had rules); never made again
    name_rule_made_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What others said up to here is seen. Until row 155 it moved when the owner opened the
    # diary; now "Mark all as seen" moves it, and EntryTalkView has each entry's own time.
    talk_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    owner: Mapped[User] = relationship(back_populates="diaries", foreign_keys=[owner_user_id])
    entries: Mapped[list[Entry]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    permissions: Mapped[list[DiaryPermission]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    invitations: Mapped[list[Invitation]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    scan_job: Mapped[ScanJob | None] = relationship(
        back_populates="diary", cascade="all, delete-orphan", uselist=False
    )
    scan_runs: Mapped[list[ScanRun]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    calendar_filters: Mapped[list[DiaryCalendarFilter]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    backfill_runs: Mapped[list[BackfillRun]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    auto_creation_rules: Mapped[list[AutoCreationRule]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    wish_lists: Mapped[list[WishList]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )
    parties: Mapped[list[Party]] = relationship(
        back_populates="diary", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("owner_user_id", "slug", name="uq_diaries_owner_slug"),
        CheckConstraint(
            "subject_relation IN ('self','child','family','other_person')",
            name="ck_diaries_subject_relation",
        ),
        CheckConstraint(
            "voice_override IS NULL OR voice_override IN ('first_singular','first_plural','second','third')",
            name="ck_diaries_voice_override",
        ),
    )


class DiaryDraftView(Base):
    """Row 100: when a person last opened a diary's Draft list. A draft is new for them if
    the AI finished it, or someone else made it, after this. One row per person and diary."""

    __tablename__ = "diary_draft_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), primary_key=True
    )
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_diary_draft_views_diary_id", "diary_id"),)


class EntryTalkView(Base):
    """Row 155: when a diary's owner last opened one of its entries. What others said on it
    after this is new to them. One row per person and entry."""

    __tablename__ = "entry_talk_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_entry_talk_views_entry_id", "entry_id"),)


class DiaryPermission(TimestampMixin, Base):
    __tablename__ = "diary_permissions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    notifications_muted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # Row 121: when this person last saw the diary's entries (in the Feed or the diary).
    # NULL: never, and the last 7 days count as new.
    entries_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The latest day, in the diary's time zone, this person looked at the diary. NULL: not
    # yet. Only its owner sees it, as a coarse word (services/last_looked.py).
    last_looked_on: Mapped[date | None] = mapped_column(Date)
    # Phone notices: entries published up to here were told, and no other notice from this
    # diary before `notify_after` (the pause after one, or the wait after a failed send).
    entries_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notify_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Row 147: the owner who picked them from their friends. NULL: they accepted an invite.
    added_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    diary: Mapped[Diary] = relationship(back_populates="permissions")
    user: Mapped[User] = relationship(foreign_keys=[user_id])

    __table_args__ = (
        UniqueConstraint("diary_id", "user_id", name="uq_diary_permissions_diary_user"),
        Index("ix_diary_permissions_user_id", "user_id"),
        Index("ix_diary_permissions_added_by", "added_by_user_id"),
        CheckConstraint("role IN ('viewer','editor')", name="ck_diary_permissions_role"),
    )


class Invitation(TimestampMixin, Base):
    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    invited_email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    token: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    diary: Mapped[Diary] = relationship(back_populates="invitations")

    __table_args__ = (CheckConstraint("role IN ('viewer','editor')", name="ck_invitations_role"),)


class Friendship(Base):
    """Two people who agreed to pick each other by name (row 147). One row per pair, the lower
    id first. It opens nothing but a name and a picture. Only services/friends.py uses it."""

    __tablename__ = "friendships"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=_sql_text("gen_random_uuid()"),
    )
    user_a_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    user_b_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_a_id", "user_b_id", name="uq_friendships_pair"),
        CheckConstraint("user_a_id < user_b_id", name="ck_friendships_order"),
        Index("ix_friendships_user_b_id", "user_b_id"),
    )


class FriendSend(Base):
    """A wish list or an invitation a friend was told about by name (row 147, release 2). For
    the bell only: it gives no access. Only services/friend_sends.py reads it, and
    services/friends.py ends it with the friendship."""

    __tablename__ = "friend_sends"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    from_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    to_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    wish_list_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wish_lists.id", ondelete="CASCADE")
    )
    party_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("parties.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(wish_list_id, party_id) = 1", name="ck_friend_sends_one_page"
        ),
        UniqueConstraint("to_user_id", "wish_list_id", name="uq_friend_sends_wish_list"),
        UniqueConstraint("to_user_id", "party_id", name="uq_friend_sends_party"),
        Index("ix_friend_sends_from", "from_user_id", "to_user_id"),
        Index("ix_friend_sends_wish_list", "wish_list_id"),
        Index("ix_friend_sends_party", "party_id"),
    )


class EntryTag(Base):
    """A friend tagged in an entry (row 148). It opens that entry to them, while it is
    published. Only services/tags.py writes it; `entry_access.tagged_in` reads it."""

    __tablename__ = "entry_tags"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    tagged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # When the tagged person last saw it in their Feed.
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(foreign_keys=[user_id], viewonly=True, lazy="joined")

    __table_args__ = (
        Index("ix_entry_tags_user_id", "user_id"),
        Index("ix_entry_tags_tagged_by", "tagged_by_user_id"),
    )


class FriendLink(TimestampMixin, Base):
    """A link that makes its owner and the one person who accepts it friends (row 147).
    Works for 7 days. Not a PublicLink: those belong to a diary."""

    __tablename__ = "friend_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    token_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_friend_links_user_id", "user_id"),
        Index("ix_friend_links_accepted_by", "accepted_by_user_id"),
    )


class PublicLink(TimestampMixin, Base):
    """A link-only public page. Only the token's SHA-256 is used for lookup; the
    token itself is kept encrypted so the owner can copy the link again."""

    __tablename__ = "public_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # Polymorphic target, so no FK: the target's own delete removes its links.
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    token_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "kind IN ('wish_list','party','photo_request','photo_share')",
            name="ck_public_links_kind",
        ),
        # One active link per target; also serves the active-link lookup.
        Index(
            "uq_public_links_active_target",
            "kind",
            "target_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class WishList(TimestampMixin, Base):
    __tablename__ = "wish_lists"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    list_date: Mapped[date] = mapped_column(Date, nullable=False)
    pasted_list_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="draft")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    diary: Mapped[Diary] = relationship(back_populates="wish_lists")
    items: Mapped[list[WishListItem]] = relationship(
        back_populates="wish_list",
        cascade="all, delete-orphan",
        order_by="WishListItem.position",
    )

    __table_args__ = (
        CheckConstraint("status IN ('draft','published')", name="ck_wish_lists_status"),
        Index("ix_wish_lists_diary_id", "diary_id"),
    )


class WishListItem(TimestampMixin, Base):
    __tablename__ = "wish_list_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    wish_list_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wish_lists.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(500))
    many: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    wish_list: Mapped[WishList] = relationship(back_populates="items")
    claims: Mapped[list[WishListClaim]] = relationship(
        back_populates="item", cascade="all, delete-orphan", order_by="WishListClaim.created_at"
    )

    __table_args__ = (Index("ix_wish_list_items_wish_list_id", "wish_list_id"),)


class WishListClaim(Base):
    __tablename__ = "wish_list_claims"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wish_list_items.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE")
    )
    name: Mapped[str | None] = mapped_column(String(60))
    secret_hash: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    item: Mapped[WishListItem] = relationship(back_populates="claims")
    user: Mapped[User | None] = relationship()

    __table_args__ = (
        CheckConstraint("user_id IS NOT NULL OR name IS NOT NULL", name="ck_wish_list_claims_who"),
        Index(
            "uq_wish_list_claims_item_user",
            "item_id",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index("ix_wish_list_claims_item_id", "item_id"),
    )


class Party(TimestampMixin, Base):
    """An invitation to a party (people see "Invitation"; "invitations" in the code
    already means diary sharing)."""

    __tablename__ = "parties"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    party_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time | None] = mapped_column(Time)
    place: Mapped[str | None] = mapped_column(String(300))
    # Row 107: the street address for Get Directions; `place` is the venue's name. Invitations
    # made before keep their one `place` line and no address.
    address: Mapped[str | None] = mapped_column(String(300))
    note: Mapped[str | None] = mapped_column(String(500))
    rsvp_by: Mapped[date | None] = mapped_column(Date)
    wish_list_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wish_lists.id", ondelete="SET NULL")
    )
    no_gifts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="draft")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    diary: Mapped[Diary] = relationship(back_populates="parties")
    wish_list: Mapped[WishList | None] = relationship()
    rsvps: Mapped[list[PartyRsvp]] = relationship(
        back_populates="party", cascade="all, delete-orphan", order_by="PartyRsvp.created_at"
    )
    questions: Mapped[list[PartyQuestion]] = relationship(
        back_populates="party", cascade="all, delete-orphan", order_by="PartyQuestion.position"
    )

    __table_args__ = (
        CheckConstraint("status IN ('draft','published')", name="ck_parties_status"),
        CheckConstraint("NOT (no_gifts AND wish_list_id IS NOT NULL)", name="ck_parties_gifts"),
        CheckConstraint("end_time IS NULL OR end_time > start_time", name="ck_parties_times"),
        Index("ix_parties_diary_id", "diary_id"),
    )


class PartyRsvp(TimestampMixin, Base):
    __tablename__ = "party_rsvps"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    party_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("parties.id", ondelete="CASCADE"), nullable=False
    )
    # CASCADE, not SET NULL: with SET NULL the "who" check blocked account deletion.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE")
    )
    name: Mapped[str | None] = mapped_column(String(60))
    answer: Mapped[str] = mapped_column(String(5), nullable=False)
    adults: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    children: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    food_note: Mapped[str | None] = mapped_column(String(500))
    secret_hash: Mapped[str | None] = mapped_column(Text, unique=True)

    party: Mapped[Party] = relationship(back_populates="rsvps")
    user: Mapped[User | None] = relationship()
    poll_answers: Mapped[list[PartyPollAnswer]] = relationship(
        back_populates="rsvp", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("answer IN ('yes','no','maybe')", name="ck_party_rsvps_answer"),
        CheckConstraint("adults BETWEEN 0 AND 20", name="ck_party_rsvps_adults"),
        CheckConstraint("children BETWEEN 0 AND 20", name="ck_party_rsvps_children"),
        CheckConstraint("user_id IS NOT NULL OR name IS NOT NULL", name="ck_party_rsvps_who"),
        Index(
            "uq_party_rsvps_party_user",
            "party_id",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index("ix_party_rsvps_party_id", "party_id"),
    )


class PartyQuestion(TimestampMixin, Base):
    """A question the parent asks guests: pick one, pick any, or a short answer."""

    __tablename__ = "party_questions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    party_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("parties.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    prompt: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(4), nullable=False)

    party: Mapped[Party] = relationship(back_populates="questions")
    choices: Mapped[list[PartyQuestionChoice]] = relationship(
        back_populates="question",
        cascade="all, delete-orphan",
        order_by="PartyQuestionChoice.position",
    )

    __table_args__ = (
        CheckConstraint("kind IN ('one','many','text')", name="ck_party_questions_kind"),
        Index("ix_party_questions_party_id", "party_id"),
    )


class PartyQuestionChoice(Base):
    __tablename__ = "party_question_choices"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("party_questions.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)

    question: Mapped[PartyQuestion] = relationship(back_populates="choices")

    __table_args__ = (Index("ix_party_question_choices_question_id", "question_id"),)


class PartyPollAnswer(Base):
    """One guest's answer to one question: a chosen choice (one row per choice) or text."""

    __tablename__ = "party_poll_answers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rsvp_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("party_rsvps.id", ondelete="CASCADE"), nullable=False
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("party_questions.id", ondelete="CASCADE"), nullable=False
    )
    choice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("party_question_choices.id", ondelete="CASCADE")
    )
    text: Mapped[str | None] = mapped_column(String(500))

    rsvp: Mapped[PartyRsvp] = relationship(back_populates="poll_answers")

    __table_args__ = (
        CheckConstraint("(choice_id IS NULL) <> (text IS NULL)", name="ck_party_poll_answers_one"),
        Index(
            "uq_party_poll_answers_choice",
            "rsvp_id",
            "choice_id",
            unique=True,
            postgresql_where=_sql_text("choice_id IS NOT NULL"),
        ),
        Index(
            "uq_party_poll_answers_text",
            "rsvp_id",
            "question_id",
            unique=True,
            postgresql_where=_sql_text("text IS NOT NULL"),
        ),
        Index("ix_party_poll_answers_rsvp_id", "rsvp_id"),
        Index("ix_party_poll_answers_question_id", "question_id"),
    )


class PhotoRequest(TimestampMixin, Base):
    """An "Ask for photos" link: strangers send photos for one day, for a week."""

    __tablename__ = "photo_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_photo_requests_diary_id", "diary_id"),)


class PhotoShare(TimestampMixin, Base):
    """Photos sent from an entry to one other parent through a sign-in-first link (row 72).

    The link works for a week and for one claim; the photos are copied to the claimer then.
    Sent to a friend from the sender's library (row 156), it is of no diary and no entry.
    """

    __tablename__ = "photo_shares"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE")
    )
    entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="SET NULL")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_photo_shares_diary_id", "diary_id"),
        Index("ix_photo_shares_entry_id", "entry_id"),
    )


class PhotoShareItem(Base):
    """One photo the sender ticked. Checked again when the link is opened."""

    __tablename__ = "photo_share_items"

    share_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photo_shares.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="SET NULL")
    )

    __table_args__ = (Index("ix_photo_share_items_photo_id", "photo_id"),)


class ReceivedPhoto(Base):
    """A photo in someone's "Shared with you" box: their own copy, made after they claimed it."""

    __tablename__ = "received_photos"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    share_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photo_shares.id", ondelete="SET NULL")
    )
    source_photo_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="SET NULL")
    )
    # The recipient's own copy; NULL while it is being made.
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="CASCADE")
    )
    from_name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('processing','ready','failed')", name="ck_received_photos_status"
        ),
        Index("ix_received_photos_user_id_status", "user_id", "status"),
        Index("ix_received_photos_photo_id", "photo_id"),
        Index("ix_received_photos_source_photo_id", "source_photo_id"),
    )


class GuestPhotoSender(Base):
    """Someone who sent photos through a party or photo-request link. Their private
    link carries a secret; only its hash is kept."""

    __tablename__ = "guest_photo_senders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    party_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("parties.id", ondelete="SET NULL")
    )
    photo_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photo_requests.id", ondelete="SET NULL")
    )
    # Survives the party's delete, so a waiting photo still says where it came from.
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    secret_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "source_kind IN ('party','photo_request')", name="ck_guest_photo_senders_source_kind"
        ),
        CheckConstraint(
            "party_id IS NULL OR photo_request_id IS NULL", name="ck_guest_photo_senders_one_source"
        ),
        # Sender lookups by secret and the per-link photo count filter on these.
        Index("ix_guest_photo_senders_party_id", "party_id"),
        Index("ix_guest_photo_senders_photo_request_id", "photo_request_id"),
    )


class GuestPhoto(TimestampMixin, Base):
    """A photo a guest sent, waiting for the parent to add or delete it."""

    __tablename__ = "guest_photos"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_photo_senders.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    upload_s3_key: Mapped[str | None] = mapped_column(Text)
    s3_key: Mapped[str | None] = mapped_column(Text)
    thumbnail_s3_key: Mapped[str | None] = mapped_column(Text)
    dek_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    bytes: Mapped[int | None] = mapped_column(BigInteger)  # noqa: A003
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="SET NULL")
    )
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Decodes started. A decode that kills its worker (out of memory) never reports, so
    # the sweep gives up on a stuck row after MAX_DECODE_ATTEMPTS instead of retrying.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Row 163: the random id the guest's page made for this pick, so a photo sent again after
    # a cut-off is stored once. NULL for photos from before, or sent without one.
    upload_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('processing','ready','failed','added')", name="ck_guest_photos_status"
        ),
        Index("uq_guest_photos_sender_upload", "sender_id", "upload_id", unique=True),
        Index("ix_guest_photos_diary_id_status", "diary_id", "status"),
        Index("ix_guest_photos_sender_id", "sender_id"),
    )


# ---------------------------------------------------------------------------
# Entries & events
# ---------------------------------------------------------------------------


class Entry(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_end_date: Mapped[date | None] = mapped_column(Date)
    parent_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="SET NULL")
    )
    title: Mapped[str | None] = mapped_column(Text)
    # Row 140: the title the app gave this entry when it gives the child's birth date away
    # ("5 months old"). While the entry still has it, the AI isn't sent it (workers/llm.py).
    title_kept_from_ai: Mapped[str | None] = mapped_column(Text)
    body_markdown: Mapped[str | None] = mapped_column(Text)
    flagged_tokens: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    body_source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="llm")
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="draft")
    created_by: Mapped[str] = mapped_column(String(10), nullable=False)
    # Row 100: the person who made it by hand, so it counts as a new draft for everyone else.
    # NULL for automatic entries, entries made before this was recorded, and once that
    # person's account is gone.
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Row 100: who asked for the AI's latest draft (Regenerate); NULL when the app queued it
    # itself. The finished draft is new for everyone but them.
    ai_requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    creation_source: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="manual"
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Row 121: who published it last, so it isn't new to them in the Feed. NULL for entries
    # published before this was recorded, and once that person's account is gone.
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # The AI's pending version of an entry that already has text (follow-up 25.3).
    # It never overwrites the text; the person accepts or dismisses it.
    suggested_title: Mapped[str | None] = mapped_column(Text)
    suggested_body_markdown: Mapped[str | None] = mapped_column(Text)
    suggested_flagged_tokens: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    suggested_body_source: Mapped[str | None] = mapped_column(String(20))
    suggested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Where the entry happened (item 24). location_source says where the place
    # came from; a 'parent' place is never replaced automatically.
    location_name: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Numeric(9, 6))
    lon: Mapped[float | None] = mapped_column(Numeric(9, 6))
    location_source: Mapped[str | None] = mapped_column(String(10))
    # A photo place whose nearest town is more than 25 km away (row 89).
    location_far: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # IANA time zone for this entry's event times and date; None = the diary's.
    tz_override: Mapped[str | None] = mapped_column(Text)

    diary: Mapped[Diary] = relationship(back_populates="entries")
    events: Mapped[list[Event]] = relationship(
        back_populates="entry",
        cascade="all, delete-orphan",
        foreign_keys="Event.entry_id",
    )
    entry_photos: Mapped[list[EntryPhoto]] = relationship(
        back_populates="entry", cascade="all, delete-orphan"
    )
    # To read who is tagged; services/tags.py writes them.
    tag_rows: Mapped[list[EntryTag]] = relationship(viewonly=True)
    enrichments: Mapped[list[Enrichment]] = relationship(
        back_populates="entry", cascade="all, delete-orphan"
    )
    llm_generations: Mapped[list[LLMGeneration]] = relationship(
        back_populates="entry", cascade="all, delete-orphan"
    )
    edit_diffs: Mapped[list[EntryEditDiff]] = relationship(
        back_populates="entry", cascade="all, delete-orphan"
    )
    rule_matches: Mapped[list[EntryRuleMatch]] = relationship(
        back_populates="entry", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_entries_diary_entry_date", "diary_id", "entry_date"),
        # Row 121: the Feed reads finished entries by publish time.
        Index(
            "ix_entries_feed",
            "diary_id",
            text("published_at DESC"),
            text("id DESC"),
            postgresql_where=text("status IN ('published','just_us') AND deleted_at IS NULL"),
        ),
        # just_us: only the diary's owner and editors see it (services/entry_access.py).
        CheckConstraint("status IN ('draft','published','just_us')", name="ck_entries_status"),
        CheckConstraint("created_by IN ('auto','manual')", name="ck_entries_created_by"),
        CheckConstraint(
            "body_source IN ('llm','fallback','llm_polished','llm_hybrid','user')",
            name="ck_entries_body_source",
        ),
        CheckConstraint(
            "creation_source IN ('manual','calendar_pick','rule')",
            name="ck_entries_creation_source",
        ),
        CheckConstraint(
            "suggested_body_source IS NULL"
            " OR suggested_body_source IN ('llm','llm_polished','llm_hybrid')",
            name="ck_entries_suggested_body_source",
        ),
        CheckConstraint(
            "location_source IS NULL OR location_source IN ('parent','photo','event','home')",
            name="ck_entries_location_source",
        ),
    )


class Event(TimestampMixin, Base):
    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=True
    )
    entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    external_id: Mapped[str | None] = mapped_column(Text)
    # Which of the owner's Google calendars this copy came from; "primary" is Google's own
    # name for the main one. One meeting in two calendars is two rows (row 56).
    calendar_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="primary", server_default="primary"
    )
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the event is over. Rules only create an entry once this has passed.
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set the one time the auto-creation rules have been run for this event.
    rules_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    entry: Mapped[Entry | None] = relationship(back_populates="events", foreign_keys=[entry_id])

    __table_args__ = (
        Index(
            "ix_events_diary_source_calendar_external_id",
            "diary_id",
            "source",
            "calendar_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
        Index(
            "ix_events_unattached_occurred",
            "occurred_at",
            postgresql_where=text("entry_id IS NULL"),
        ),
        Index("ix_events_diary_id", "diary_id"),
        Index("ix_events_entry_id", "entry_id"),
        Index(
            "ix_events_due_for_rules",
            "diary_id",
            "ends_at",
            postgresql_where=text("entry_id IS NULL AND rules_evaluated_at IS NULL"),
        ),
        CheckConstraint(
            "source IN ('google_calendar','google_photos','manual','spotify')",
            name="ck_events_source",
        ),
    )


# ---------------------------------------------------------------------------
# Photos
# ---------------------------------------------------------------------------


class Photo(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "photos"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    s3_key: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(Text)
    bytes: Mapped[int | None] = mapped_column(BigInteger)  # noqa: A003  # shadows builtin intentionally
    # The date everything uses. Changed by its owner (row 156)? Then the photo's own, or that it
    # has none, is in own_taken_at.
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    own_taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    date_changed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    lat: Mapped[float | None] = mapped_column(Numeric(9, 6))
    lon: Mapped[float | None] = mapped_column(Numeric(9, 6))
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    external_id: Mapped[str | None] = mapped_column(Text)
    thumbnail_s3_key: Mapped[str | None] = mapped_column(Text)
    display_s3_key: Mapped[str | None] = mapped_column(Text)
    display_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_description: Mapped[str | None] = mapped_column(Text)
    dek_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)  # type: ignore[valid-type]
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Of a file its owner uploaded themself; made for their account only (photo_crypto.
    # photo_fingerprint). Never leaves the server: no answer, log line or admin page has it.
    fingerprint: Mapped[bytes | None] = mapped_column(LargeBinary)  # type: ignore[valid-type]

    user: Mapped[User] = relationship(back_populates="photos")
    entry_photos: Mapped[list[EntryPhoto]] = relationship(back_populates="photo")

    __table_args__ = (
        Index(
            "ux_photos_user_source_external_id",
            "user_id",
            "source",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index(
            "ux_photos_user_fingerprint",
            "user_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("fingerprint IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index("ix_photos_user_created", "user_id", "created_at"),
        CheckConstraint(
            "source IN ('google_photos','upload','guest','shared')", name="ck_photos_source"
        ),
    )


class AiDraftSpend(Base):
    """One AI draft spent in a calendar month. Outlives its entry so deletes never refund."""

    __tablename__ = "ai_draft_spends"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="SET NULL")
    )
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # Only spends made after migration 0018 may be given back by the lost-draft sweeper.
    sweepable: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_ai_draft_spends_user_month", "user_id", "month"),)


class AiDraftJob(Base):
    """An AI draft queued or running for an entry; drives the "AI is working" indicator."""

    __tablename__ = "ai_draft_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("entries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PhotoImport(TimestampMixin, Base):
    """One Google Photos Picker import into an entry."""

    __tablename__ = "photo_imports"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # None: picked on the Photos page, into the library only (row 110).
    entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=True
    )
    google_session_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="waiting", server_default="waiting"
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    added_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Row 113: picks already on the entry (entry imports only; 0 for the library).
    already_there: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    skipped_videos: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Row 116: picks the plan's photo limit left out (entry imports only).
    over_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Picks left out because the plan's photo storage is full.
    over_storage: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    failed_names: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('waiting','copying','done','failed','cancelled','expired','needs_reconnect')",
            name="ck_photo_imports_status",
        ),
        Index("ix_photo_imports_entry_user", "entry_id", "user_id"),
    )


# DEPRECATED: diary-photo attachments removed 2026-05-29. Drop table in follow-up migration.
class DiaryPhoto(Base):
    __tablename__ = "diary_photos"

    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), primary_key=True
    )
    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="CASCADE"), primary_key=True
    )


class EntryPhoto(Base):
    __tablename__ = "entry_photos"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int | None] = mapped_column(Integer)
    # When it was put on the entry: later than the entry's publishing makes it new to the
    # family. Filled for every new row; NULL for photos added before this was recorded.
    added_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    # Who put it there, so it isn't new to them (the photo itself may belong to the diary's
    # owner). NULL once that person's account is gone.
    added_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    entry: Mapped[Entry] = relationship(back_populates="entry_photos")
    photo: Mapped[Photo] = relationship(back_populates="entry_photos")

    __table_args__ = (Index("ix_entry_photos_photo_id", "photo_id"),)


class EntrySelfShare(Base):
    """Row 169: the clock of a draft that will share itself, and whether somebody stopped it.
    Only services/self_share.py writes it. No row: nothing has happened yet.

    The clock runs while `shares_at` is set, for the draft as `version` says it was (a
    `draft_review.review_version`). `stopped_at` is for good: "Keep as draft", an entry
    unpublished, or a restore from a backup."""

    __tablename__ = "entry_self_shares"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[str | None] = mapped_column(Text)
    shares_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the clock first started; a change starts the 24 hours again, not this.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When its owner and editors got the email that it will be shared. A change that starts
    # the 24 hours again sends no other.
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # How many people it was shared with then.
    shared_with: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        Index(
            "ix_entry_self_shares_running",
            "shares_at",
            postgresql_where=text("shares_at IS NOT NULL"),
        ),
    )


# ---------------------------------------------------------------------------
# Enrichments & LLM
# ---------------------------------------------------------------------------


class Enrichment(TimestampMixin, Base):
    __tablename__ = "enrichments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    source: Mapped[str | None] = mapped_column(Text)
    captured_for_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    entry: Mapped[Entry] = relationship(back_populates="enrichments")

    __table_args__ = (
        UniqueConstraint(
            "entry_id",
            "kind",
            "captured_for_at",
            name="uq_enrichments_entry_kind_captured",
        ),
    )


class LLMGeneration(TimestampMixin, Base):
    __tablename__ = "llm_generations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=False
    )
    model: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    # The AI-draft reservation this generation spent, if any (ai_draft_spends.key).
    reservation_key: Mapped[str | None] = mapped_column(Text)

    entry: Mapped[Entry] = relationship(back_populates="llm_generations")

    __table_args__ = (
        Index("ix_llm_generations_reservation_key", "reservation_key"),
        Index("ix_llm_generations_entry_id", "entry_id"),
        CheckConstraint("status IN ('success','failed')", name="ck_llm_generations_status"),
        CheckConstraint(
            "mode IN ('events','polish','hybrid','none')", name="ck_llm_generations_mode"
        ),
    )


class AiCall(Base):
    """One call to an AI provider and what it cost (tracker row 109). Admin only.

    Every call is a row, retries and unusable replies included, unlike llm_generations
    (one row per draft run). Not tied to an entry, so deleting an entry keeps the cost;
    deleting the diary keeps the row without the diary (SET NULL): no text, no names.
    """

    __tablename__ = "ai_calls"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # What the call was for: "draft" (with its mode) or "rule_suggestions".
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    mode: Mapped[str | None] = mapped_column(String(10))
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    # "answered" (a reply came back, billed), "unusable" (cut off or declined, billed),
    # "error" (the provider said no: nothing billed), "abandoned" (we stopped waiting: a cloud
    # provider may have billed it, so cost_usd is None).
    outcome: Mapped[str] = mapped_column(String(10), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer)
    # None when not known: a model with no price (app/services/ai_costs.py), or abandoned.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # True for rows copied from llm_generations when this table was made: one per draft run,
    # priced without cache tokens, which were not recorded then.
    estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    diary_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="SET NULL")
    )

    __table_args__ = (
        Index("ix_ai_calls_created_at", "created_at"),
        Index("ix_ai_calls_diary_id", "diary_id"),
        CheckConstraint("purpose IN ('draft','rule_suggestions')", name="ck_ai_calls_purpose"),
        CheckConstraint(
            "outcome IN ('answered','unusable','error','abandoned')", name="ck_ai_calls_outcome"
        ),
    )


class EntryEditDiff(Base):
    __tablename__ = "entry_edit_diffs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=False
    )
    llm_generation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("llm_generations.id", ondelete="CASCADE"), nullable=False
    )
    body_before_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    body_after_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    entry: Mapped[Entry] = relationship(back_populates="edit_diffs")


class EntryReaction(Base):
    """One person's reaction to an entry (row 122). `Entry` has no relationship to these or
    to comments on purpose: nothing that loads an entry, the AI worker included, gets them."""

    __tablename__ = "entry_reactions"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(5), nullable=False)
    # When they first reacted: picking another kind keeps it, so it isn't news again.
    reacted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN (" + ",".join(f"'{k}'" for k in REACTION_KINDS) + ")",
            name="ck_entry_reactions_kind",
        ),
        Index("ix_entry_reactions_user_id", "user_id"),
    )


class EntryComment(Base):
    """What someone in the diary wrote under an entry (row 122). Plain text, never edited."""

    __tablename__ = "entry_comments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # The comment this one is a reply to (row 166). That one is never a reply itself.
    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entry_comments.id", ondelete="CASCADE")
    )
    # A GIF's short name at KLIPY (row 149), never its address or a file; the words may then be
    # empty.
    gif_slug: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_entry_comments_entry", "entry_id", "created_at", "id"),
        Index("ix_entry_comments_user", "user_id", "entry_id"),
        Index(
            "ix_entry_comments_reply_to",
            "reply_to_id",
            "created_at",
            postgresql_where=text("reply_to_id IS NOT NULL"),
        ),
    )


class CommentReaction(Base):
    """One person's reaction to a comment or a reply (row 166), as EntryReaction."""

    __tablename__ = "comment_reactions"

    comment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entry_comments.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(5), nullable=False)
    # When they first reacted: picking another kind keeps it, so it isn't news again.
    reacted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN (" + ",".join(f"'{k}'" for k in REACTION_KINDS) + ")",
            name="ck_comment_reactions_kind",
        ),
        Index("ix_comment_reactions_user_id", "user_id"),
    )


class CommentMention(Base):
    """Somebody picked with @ in a comment (row 151). It opens nothing: only an EntryTag does.
    Only services/mentions.py writes it."""

    __tablename__ = "comment_mentions"

    comment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entry_comments.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # As it was written: a comment is never edited, and its words keep the old name.
    name: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (Index("ix_comment_mentions_user", "user_id"),)


# ---------------------------------------------------------------------------
# Scan jobs & runs
# ---------------------------------------------------------------------------


class ScanJob(TimestampMixin, Base):
    __tablename__ = "scan_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diaries.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    last_scan_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scan_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scan_status: Mapped[str | None] = mapped_column(String(10))
    # The main calendar's sync token; any other's is on its diary_calendar_filters row.
    last_calendar_cursor: Mapped[str | None] = mapped_column(Text)
    last_photos_cursor: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    next_scan_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    diary: Mapped[Diary] = relationship(back_populates="scan_job")

    __table_args__ = (
        CheckConstraint(
            "last_scan_status IS NULL OR last_scan_status IN ('success','partial','failed')",
            name="ck_scan_jobs_last_status",
        ),
    )


class ScanRun(TimestampMixin, Base):
    __tablename__ = "scan_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    triggered_by: Mapped[str] = mapped_column(String(10), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    events_calendar: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    events_photos: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    entries_created: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    entries_updated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    llm_calls_made: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rules_evaluated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rule_matches: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    errors: Mapped[dict | None] = mapped_column(JSONB)

    diary: Mapped[Diary] = relationship(back_populates="scan_runs")

    __table_args__ = (
        Index("ix_scan_runs_diary_started", "diary_id", "started_at"),
        CheckConstraint(
            "triggered_by IN ('beat','manual','backfill','admin')", name="ck_scan_runs_triggered_by"
        ),
        CheckConstraint(
            "status IN ('running','success','partial','failed')", name="ck_scan_runs_status"
        ),
    )


class BackfillRun(TimestampMixin, Base):
    __tablename__ = "backfill_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    from_date: Mapped[date] = mapped_column(Date, nullable=False)
    to_date: Mapped[date] = mapped_column(Date, nullable=False)
    sources: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    events_ingested: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    entries_created: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    diary: Mapped[Diary] = relationship(back_populates="backfill_runs")

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','completed','failed','cancelled')",
            name="ck_backfill_runs_status",
        ),
    )


class DiaryCalendarFilter(TimestampMixin, Base):
    """A Google calendar the owner has chosen for the diary, now or before (row 76).

    A diary with no rows reads the owner's main calendar, "primary", and nothing else.
    """

    __tablename__ = "diary_calendar_filters"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    google_calendar_id: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # As Google lists it. NULL for the main one: its name is the owner's email address.
    name: Mapped[str | None] = mapped_column(Text)
    # Google's sync token belongs to one calendar. The main one's is in scan_jobs.
    sync_token: Mapped[str | None] = mapped_column(Text)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Its past events wait for a choice (workers/name_picks.py). Once made, an event over by
    # past_until makes a draft from a rule only if it was chosen for it.
    choose_past: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    past_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What went wrong the last time it was read: "gone" (deleted or no longer shared) or "failed".
    problem: Mapped[str | None] = mapped_column(String(10))

    diary: Mapped[Diary] = relationship(back_populates="calendar_filters")

    __table_args__ = (
        UniqueConstraint(
            "diary_id", "google_calendar_id", name="uq_diary_calendar_filters_diary_gcal"
        ),
        CheckConstraint(
            "problem IS NULL OR problem IN ('gone','failed')",
            name="ck_diary_calendar_filters_problem",
        ),
    )


# ---------------------------------------------------------------------------
# Auto-creation rules
# ---------------------------------------------------------------------------


class AutoCreationRule(TimestampMixin, Base):
    __tablename__ = "auto_creation_rules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # condition: AND/OR tree — see docs/superpowers/plans for JSON shape
    condition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # options keys: recurring ('per_instance'|'per_series'), multi_day ('per_day'|'spanning'),
    # sharing ('draft'|'ask'|'auto'; none = 'ask') and, for 'auto', sharing_since: when it
    # became that (services/self_share.py)
    options: Mapped[dict] = mapped_column(JSONB, nullable=False)
    last_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # where the rule came from: 'user', 'auto_name', 'auto_learned' or 'ai'
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="user")
    # when the owner last changed the condition; null until then
    conditions_edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Name rule (workers/name_picks.py): events over by past_until are past, and the rule
    # makes drafts from those in past_picks (event ids) alone. Both null: not chosen yet, and
    # every event that is over counts as past.
    # Any other rule: past_picks are the events chosen for it from calendars ticked later, and
    # past_until is when. Which events are past, the calendar's own row says.
    past_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    past_picks: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))

    SHARING_KEYS = ("sharing", "sharing_since")

    @property
    def conditions_edited(self) -> bool:
        return self.conditions_edited_at is not None

    @property
    def sharing(self) -> str:
        return self.options.get("sharing", "ask")

    diary: Mapped[Diary] = relationship(back_populates="auto_creation_rules")
    rule_matches: Mapped[list[EntryRuleMatch]] = relationship(
        back_populates="rule", cascade="all, delete-orphan"
    )
    series_claims: Mapped[list[RuleSeriesClaim]] = relationship(
        back_populates="rule", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_auto_creation_rules_diary_enabled", "diary_id", "enabled"),
        CheckConstraint(
            "source IN ('user','auto_name','auto_learned','ai')",
            name="ck_auto_creation_rules_source",
        ),
        CheckConstraint(
            "(past_until IS NULL) = (past_picks IS NULL)",
            name="ck_auto_creation_rules_past_picks",
        ),
        Index(
            "uq_auto_creation_rules_name_rule",
            "diary_id",
            unique=True,
            postgresql_where=text("source = 'auto_name'"),
        ),
    )


class EntryRuleMatch(Base):
    __tablename__ = "entry_rule_matches"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("auto_creation_rules.id", ondelete="CASCADE"),
        primary_key=True,
    )
    matched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    entry: Mapped[Entry] = relationship(back_populates="rule_matches")
    rule: Mapped[AutoCreationRule] = relationship(back_populates="rule_matches")

    __table_args__ = (Index("ix_entry_rule_matches_rule", "rule_id"),)


class RuleSeriesClaim(Base):
    __tablename__ = "rule_series_claims"

    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("auto_creation_rules.id", ondelete="CASCADE"),
        primary_key=True,
    )
    recurring_event_id: Mapped[str] = mapped_column(Text, nullable=False, primary_key=True)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entries.id", ondelete="CASCADE"), nullable=False
    )
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    rule: Mapped[AutoCreationRule] = relationship(back_populates="series_claims")


class ErasedHappening(Base):
    """A calendar event (or a rule's series) whose entry was erased from the trash.

    Only a keyed one-way fingerprint (services/erasing.py): enough to recognise the event
    when a scan or backfill reads it again, so no rule writes the erased entry anew. It
    goes with the diary.
    """

    __tablename__ = "erased_happenings"

    diary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), primary_key=True
    )
    fingerprint: Mapped[str] = mapped_column(Text, primary_key=True)


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


class NotificationPreferences(TimestampMixin, Base):
    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    push_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    email_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    expo_push_tokens: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    quiet_hours_start: Mapped[time] = mapped_column(Time, nullable=False, server_default="20:00")
    quiet_hours_end: Mapped[time] = mapped_column(Time, nullable=False, server_default="07:00")
    timezone: Mapped[str | None] = mapped_column(Text)
    kinds_disabled: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    email_digest_only: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    user: Mapped[User] = relationship(back_populates="notification_preferences")


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    priority: Mapped[str] = mapped_column(String(10), nullable=False, server_default="normal")
    channel_push_status: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="pending"
    )
    channel_email_status: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="pending"
    )
    channel_inapp_status: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="pending"
    )
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="notifications")

    __table_args__ = (
        CheckConstraint(
            "kind IN ('draft_ready','draft_failed','integration_revoked','entry_published','tier_limit','invite_received','deletion_grace')",
            name="ck_notifications_kind",
        ),
        CheckConstraint("priority IN ('normal','high')", name="ck_notifications_priority"),
    )


class PushSubscription(Base):
    """One browser that gets phone notices: the address its maker's push service gave it and
    the two public values its notices are encrypted with. Personal data; never logged.

    It belongs to the sign-in it was made in (`session_family_id`, the refresh token's
    family): once that session is ended, nothing is sent and the row goes
    (app/services/entry_notices.py).
    """

    __tablename__ = "push_subscriptions"
    __table_args__ = (Index("ix_push_subscriptions_user_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    session_family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    p256dh: Mapped[str] = mapped_column(Text, nullable=False)
    auth: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SpecialDayChoice(Base):
    """Row 140: what one person changed about one special day. Only differences from the list
    in code (services/special_day_list.py) are stored, so most people have no rows.

    Private: which days a family keeps can hint at its religion. Only the person themselves
    is ever sent it, and no key goes into a log, telemetry, the admin panel or an email.
    """

    __tablename__ = "special_day_choices"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # NULL for a holiday. The child's own days are chosen per diary.
    diary_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("diaries.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[str] = mapped_column(Text, nullable=False)  # SpecialDay.key
    is_on: Mapped[bool | None] = mapped_column(Boolean)  # NULL: as the list has it
    # "Not this year": the date that was skipped. A date and not a year, because Ramadan and
    # the Eids can fall twice in one year. A child's day goes when the birth date changes.
    skipped_on: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "diary_id",
            "day",
            name="uq_special_day_choices_user_diary_day",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "is_on IS NOT NULL OR skipped_on IS NOT NULL",
            name="ck_special_day_choices_says_something",
        ),
    )


# ---------------------------------------------------------------------------
# Auth tokens
# ---------------------------------------------------------------------------


class MagicLinkToken(Base):
    __tablename__ = "magic_link_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_magic_link_tokens_email_expires", "email", "expires_at"),)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    device_hint: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="refresh_tokens")

    __table_args__ = (Index("ix_refresh_tokens_family_id", "family_id"),)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target_type: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_audit_log_user_id", "user_id"),
        Index("ix_audit_log_created_at", "created_at"),
    )


class DeletionRecord(Base):
    """What was deleted, handed over or taken back, one row per change (row 67). A restored
    backup is put right with it, or it would bring back what families deleted since.

    Written by database triggers only (migration 0069), in the change's own transaction, so
    no code path can forget it. Each row is the subject's state after the change, and the
    newest `seq` counts. Ids, dates and flags: never a name, an address or a title.

    No foreign keys on purpose, and kept for good: a row has to outlive the account it is
    about. It is the one thing that deleting an account leaves behind (/privacy says so).
    """

    __tablename__ = "deletion_records"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=_sql_text("gen_random_uuid()")
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=False), nullable=False)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_sql_text("clock_timestamp()")
    )
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    gone: Mapped[bool] = mapped_column(Boolean, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hard_delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Diaries only.
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    handover_to_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Accounts only: deleted in the admin panel.
    by_admin: Mapped[bool | None] = mapped_column(Boolean)

    __table_args__ = (
        CheckConstraint(
            "subject IN ('account','diary','entry','photo','member','link','invitation')",
            name="ck_deletion_records_subject",
        ),
        Index("ix_deletion_records_subject", "subject", "subject_id", "seq"),
    )


class TakenBackRecord(Base):
    """A small thing somebody deleted, turned off or replaced: a comment, a wish, a calendar,
    a password (row 141). `DeletionRecord`'s little sister, for the same restores.

    Written by database triggers only (migrations 0073 and 0076). `subject` is a kind in
    services/taken_back.py; no CHECK on it, so a release keeps kinds it doesn't know. `state`
    is "gone", or "back" when it was made or turned on again; for an entry that was hidden
    and an editor made view-only, what it became. The newest `seq` counts. Ids,
    dates and kinds only: of a password, that it changed, never its hash.

    No foreign keys on purpose. Pruned after taken_back.KEEP, but for the newest record of
    each setting.
    """

    __tablename__ = "taken_back_records"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=_sql_text("gen_random_uuid()")
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=False), nullable=False)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_sql_text("clock_timestamp()")
    )
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (Index("ix_taken_back_records_subject", "subject", "subject_id", "seq"),)


class AdminStatus(Base):
    """Small values the admin panel shows (tracker row 62): offsite copy date, model check."""

    __tablename__ = "admin_status"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Place(Base):
    """A GeoNames town (cities1000), for naming a photo's place on the NUC (row 89)."""

    __tablename__ = "places"

    geonameid: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)
    # US: the state's name; elsewhere: the country's name.
    region: Mapped[str] = mapped_column(Text, nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    population: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Map square, 0.1 degree: see app.services.places.cell_of.
    cell: Mapped[int] = mapped_column(Integer, nullable=False, index=True)


class PlaceListStatus(Base):
    """One row: the loaded town list and its last failed refresh (row 89)."""

    __tablename__ = "place_list_status"
    __table_args__ = (CheckConstraint("id = 1", name="ck_place_list_status_one_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    source_date: Mapped[date | None] = mapped_column(Date)
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_count: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeveloperMessage(Base):
    """A family's message to the developers, read in the admin Mailbox (row 111).

    Never sent to the AI, never shown to any user, never logged (only its id and length).
    Andrew replies by email from pd@bdsys.net to `callback_email`, outside Perfect Day.
    """

    __tablename__ = "developer_messages"
    __table_args__ = (
        Index("ix_developer_messages_done_created", "done_at", "created_at"),
        Index("ix_developer_messages_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    callback_email: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Row 123: as the request arrived; NULL when not known or sent before this was recorded.
    # The IP is cleared after LOG_RETENTION_DAYS (app/services/developer_messages.py).
    sender_ip: Mapped[str | None] = mapped_column(Text)
    sender_country: Mapped[str | None] = mapped_column(Text)
    sender_browser: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User] = relationship()


class LogRule(Base):
    """A log line Andrew chose not to count (`quiet`) or not to keep (`drop`), row 117.

    Matching and the two actions: app/services/log_rules.py. Admin only.
    """

    __tablename__ = "log_rules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    contains: Mapped[str] = mapped_column(Text, nullable=False)
    service: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    severities: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (CheckConstraint("action IN ('quiet', 'drop')", name="ck_log_rules_action"),)

    def as_rule(self):  # noqa: ANN201 - avoids importing services into models
        from app.services.log_rules import Rule

        return Rule(self.action, self.contains, self.service, tuple(self.severities))


class EmailOutbox(Base):
    """An email waiting to go, or gone (row 127). Request handlers only add rows here;
    the `dispatch_email` beat task sends them. Holds the body so a retry sends the same
    mail; `last_error` holds a code only, never body text.
    """

    __tablename__ = "email_outbox"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('confirm_email','password_reset','weekly_roundup','account_restore',"
            "'data_downloaded','self_share')",
            name="ck_email_outbox_kind",
        ),
        CheckConstraint(
            "status IN ('pending','sent','failed','skipped')", name="ck_email_outbox_status"
        ),
        Index("ix_email_outbox_status_next", "status", "next_attempt_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    to_address: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    text_body: Mapped[str | None] = mapped_column(Text)
    html_body: Mapped[str | None] = mapped_column(Text)
    headers: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    provider_id: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmailDailySends(Base):
    """How many emails went out on one UTC day (migration 0049). Kept apart from the
    outbox, whose rows go with the account, so the daily cap and the admin panel's "Sent
    today" still count mail to an account deleted since. No addresses, no content.
    """

    __tablename__ = "email_daily_sends"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    sent: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class EmailToken(Base):
    """A single-use link token for confirming an address, resetting a password (row 127)
    or restoring a deleted account (row 49). Only the hash is stored.
    """

    __tablename__ = "email_tokens"
    __table_args__ = (
        CheckConstraint("purpose IN ('confirm','reset','restore')", name="ck_email_tokens_purpose"),
        Index("ix_email_tokens_user_purpose", "user_id", "purpose"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
