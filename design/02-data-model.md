# Data Model

The Postgres schema, as in `apps/api/app/models/__init__.py`; `tests/unit/test_data_model_doc.py` fails when a table or column is missing here. Most tables have `created_at`, and `updated_at` where rows change (left out of the listings below unless they matter). UUID primary keys unless noted. Accounts, diaries, entries and photos are soft deleted via `deleted_at`; hard delete is a background job triggered by user-initiated account/diary deletion (see [08-security-privacy.md](08-security-privacy.md)).

## Entity diagram

```
users ──┬──< social_identities
        ├──< oauth_tokens
        ├──< user_avatars
        ├──< agreement_acceptances
        ├──< photos ──< diary_photos >── diaries
        ├──< received_photos
        ├──< push_subscriptions
        ├──< notification_preferences (1:1)
        └──< diaries ──┬──< diary_permissions >── users
                       ├──< invitations
                       ├──< scan_jobs (1:1)
                       ├──< auto_creation_rules
                       ├──< wish_lists ──< wish_list_items ──< wish_list_claims
                       ├──< parties ──< party_rsvps
                       ├──< photo_requests, photo_shares, guest_photos
                       └──< entries ──┬──< events
                                      ├──< entry_photos >── photos
                                      ├──< enrichments
                                      ├──< llm_generations
                                      ├──< entry_reactions >── users
                                      ├──< entry_comments >── users ; ──< comment_reactions >── users
                                      └──< entries (parent_entry_id, future use)
```

## Tables

### `users`
- `id` UUID PK
- `email` citext UNIQUE NOT NULL
- `email_verified_at` timestamptz NULL
- `password_hash` text NULL  *(NULL when only social login is used)*
- `display_name` text
- `subscription_tier` text NOT NULL DEFAULT `'free'`  *(`free | plus | family`)*
- `stripe_customer_id` text NULL  *(placeholder, not used in PoC)*
- `is_admin` boolean NOT NULL DEFAULT false
- `temperature_unit` char(1) NOT NULL DEFAULT `'F'`  *(`F | C`)*
- `theme` varchar(6) NOT NULL DEFAULT `'system'`  *(`system | light | dark`, check `ck_users_theme`; migration 0028. The web app copies it into the browser, and it wins over the browser's own choice. Guests' choices are never sent here.)*
- `deleted_at` timestamptz NULL
- `hard_delete_after` timestamptz NULL  *(set on account deletion request; 7-day grace)*
- `deleted_by_admin` boolean NOT NULL DEFAULT false  *(row 142, migration 0075: deleted in the admin panel, so its owner can't undo it)*
- `ai_agreed_at` timestamptz NULL  *(when the account agreed to the AI, tracker row 112, migration 0039; set by email sign-up or `POST /v1/auth/ai-agreement`. NULL for Google sign-ups and accounts from before row 112 until they agree: no AI call is made for a diary whose owner has none)*
- `ai_agreement_version` text NULL  *(the `AI_TERMS_VERSION` agreed to, `app/core/ai_agreement.py`; also the date the "What we do with AI" page last changed. Both columns say since when the AI may be used: accepting a later change moves them only if that change had stopped the AI)*
- `agreed_change` integer NULL  *(row 133, migration 0071: the newest change to the terms, the privacy policy or the AI agreement the account accepted, a number from `CHANGES` in `app/core/agreement.py`. NULL until it next agrees; `accepted_version()` then works it out from `ai_agreement_version`)*
- `show_gifs` boolean NOT NULL DEFAULT true  *(row 158, migration 0084: whether GIFs in comments load by themselves; KLIPY then sees this person's internet address)*
- `notify_comments`, `notify_reactions` boolean NOT NULL DEFAULT true  *(row 122, migration 0045: whether the bell and the Diaries page tell this person about comments, and about reactions)*
- `notify_diary` boolean NOT NULL DEFAULT true  *(row 128, migration 0052: "Diary notifications", whether the bell tells this person about new drafts)*
- `bell_seen_at` timestamptz NULL  *(row 122: when they last opened the bell. It only moves forward.)*
- `notify_self_share` boolean NOT NULL DEFAULT true  *(row 169, migration 0089: the email before an entry shares itself)*
- `notify_roundup` boolean NOT NULL DEFAULT true  *(row 127, migration 0047: the weekly round-up email; off from Profile or one click in the email)*
- `roundup_sent_at` timestamptz NULL  *(row 127: when the last round-up was queued; the next waits at least 6 days)*
- `session_version` integer NOT NULL DEFAULT 0  *(PR #221, migration 0048: stamped into access tokens as `sv` and checked on every request; a password reset, a Google takeover of an unconfirmed account and logout-all raise it, ending every access token at once)*
- `avatar_icon` text NULL  *(a preset icon name, check `ck_users_avatar_icon`)*
- `avatar_s3_key` text NULL, `avatar_dek_ciphertext` bytea NULL  *(the picture in use; never with an icon, `ck_users_avatar_exclusive`. Since row 94 a pointer to a `user_avatars` row; kept as columns so the release before row 94 runs on the same schema)*

### `agreement_acceptances`
Row 133, migration 0071: every time an account accepted the terms. An account that agreed
before the table existed gets its earlier acceptance copied in when it next agrees.
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE, indexed
- `change_version` integer NOT NULL  *(as `users.agreed_change`; 0: only the AI part, before 2026-12-23)*
- `terms_version` text NULL  *(`AI_TERMS_VERSION` at the time)*
- `accepted_at` timestamptz NOT NULL

### `user_avatars`
Row 94, migration 0043: every profile picture a person uploaded and keeps, up to 5
(`AVATAR_KEEP_LIMIT`; a 6th upload is refused, never makes room). Owner-only; each file
encrypted under its own key, like `photos`.
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE
- `s3_key` text UNIQUE NOT NULL  *(`{user_id}/avatar/{hex}.jpg`)*
- `dek_ciphertext` bytea NOT NULL
- `created_at` timestamptz NOT NULL DEFAULT now()  *(newest first on screen; index `(user_id, created_at)`)*
- `missing_since` timestamptz NULL  *(set when storage answers that the file does not exist: hidden and not counted while set, cleared if the file is found again, row deleted after 7 days, `AVATAR_MISSING_FORGET`. Any other storage error changes nothing)*

### `social_identities`
- `id` UUID PK
- `user_id` UUID FK → users
- `provider` text NOT NULL  *(`google | facebook | apple`)*
- `provider_user_id` text NOT NULL  *(Apple: durable `sub` value — not email)*
- `relay_email` citext NULL  *(Apple Private Relay address; stored for reference only; never used as a lookup key)*
- UNIQUE (`provider`, `provider_user_id`)

### `oauth_tokens`
*(per user, per provider — partial-grant aware via `scopes_granted`)*
- `id` UUID PK
- `user_id` UUID FK → users
- `provider` text NOT NULL  *(`google | spotify`)*  *(Facebook login does not create a row)*
- `access_token_ciphertext` bytea NOT NULL  *(AES-256-GCM, app-level)*
- `refresh_token_ciphertext` bytea NULL
- `scopes_granted` text[] NOT NULL  *(e.g., `['calendar.readonly', 'photospicker.mediaitems.readonly']`)*
- `expires_at` timestamptz NULL
- `revoked_at` timestamptz NULL
- `google_email` varchar(320) NULL, `google_name` text NULL  *(which Google account is connected, to show on Profile)*
- UNIQUE (`user_id`, `provider`)

### `diaries`
- `id` UUID PK
- `owner_user_id` UUID FK → users
- `name` text NOT NULL
- `slug` text NOT NULL  *(derived from name; used in display URLs; UNIQUE per owner — see M17)*
- `subject_name` text NULL  *(e.g., child's name; used in LLM prompt)*
- `subject_relation` text NOT NULL DEFAULT `'self'`  *(CHECK: `self | child | family | other_person`)*
- `birth_date` date NULL  *(migration 0064: the child's, optional, only when `subject_relation` is `child`; choosing anyone else clears it. Sent to the owner only. Everyone else gets each entry's `child_age`, worked out on read and stored nowhere.)*
- `voice_override` text NULL  *(CHECK: `first_singular | first_plural | second | third`; overrides derivation)*
- `tone_hint` text NOT NULL DEFAULT `'warm, narrative'`
- `timezone` text NOT NULL  *(IANA tz — all `entry_date` values in this diary are interpreted in this timezone; see [design/time-and-tz.md](time-and-tz.md))*
- `scan_interval_minutes` int NOT NULL DEFAULT 60
- `scan_enabled` boolean NOT NULL DEFAULT true
- `cover_photo_id` UUID FK → photos NULL
- `notifications_muted` boolean NOT NULL DEFAULT false
- `photos_backfill_days_max` int NOT NULL DEFAULT 90  *(not read by anything; how far back an owner may go is in `services/tier.py`)*
- `location_name` text NULL, `lat` / `lon` numeric(9,6) NULL  *(the home place, item 24)*
- `deleted_at` timestamptz NULL
- `hard_delete_after` timestamptz NULL  *(set on diary deletion request; 30-day grace)*
- `owned_since` timestamptz NOT NULL  *(when the current owner got the diary: creation, or the hand-over at an account deletion)*
- `handover_to_user_id` UUID FK → users NULL, ON DELETE SET NULL  *(the member the owner chose to receive this diary when their account is hard-deleted; cleared on restore, on Decline, and when that member is removed. NULL means the diary is deleted with the account.)*
- `name_rule_made_at` timestamptz NULL  *(set when the diary's name rule is made, and by migration 0027 on every diary that already had a rule. Never cleared, so a name rule the owner deleted is not made again. See `auto_creation_rules`.)*
- `talk_seen_at` timestamptz NULL  *(row 122, migration 0045: what others said up to here is seen by the owner. Until row 155 it moved when they opened the diary; now only "Mark all as seen" moves it, and `entry_talk_views` has each entry's own time.)*

App-layer check: per-user diary count vs tier (free=1, plus=2, family=4).

Display URLs: `perfectday.andrewlass.com/d/{slug}/entries/{entry_date}`. Internal IDs remain UUIDs. Slugs are UNIQUE per `(owner_user_id, slug)` — not globally unique. A global slug uniqueness constraint leaks diary existence across users (if a slug is taken, an attacker can enumerate whether a user with a given diary name exists).

### `diary_permissions`
- `id` UUID PK
- `diary_id` UUID FK → diaries
- `user_id` UUID FK → users
- `role` text NOT NULL  *(`viewer | editor`)*  *(owner is implied by `diaries.owner_user_id`)*
- `notifications_muted` boolean NOT NULL DEFAULT false
- `entries_seen_at` timestamptz NULL  *(row 121, migration 0044: when this person last saw the diary's entries. An entry is new to them when it was published after this and within the last 7 days, and they neither published nor hand-made it. NULL = the last 7 days are new. It only moves forward.)*
- `last_looked_on` date NULL  *(migration 0066: the latest day, in the diary's time zone, this person looked at the diary, one of its entries, or a Feed page showing it. NULL = not yet; `0001-01-01` = in the diary since before looks were counted, and nothing is said about them until they look again. Only the owner sees it, on Plus and Family, as one of five coarse words.)*
- `entries_notified_at`, `notify_after` timestamptz NULL  *(phone notices, migration 0059: entries published up to the first were told; no other notice from this diary before the second)*
- `added_by_user_id` UUID FK → users NULL, ON DELETE SET NULL  *(row 147, migration 0077: the owner who picked this person from their friends, for the bell. NULL = they accepted an invite.)*
- UNIQUE (`diary_id`, `user_id`)
- INDEX `ix_diary_permissions_user_id` (`user_id`)  *(migration 0057: the diaries shared with a person)*

### `diary_draft_views`
*(row 100, migration 0033)* When a person last opened a diary's Draft list: a draft the AI finished, or someone else made, after this is new to them.
- `user_id` UUID FK → users, `diary_id` UUID FK → diaries, both ON DELETE CASCADE; together the PK
- `seen_at` timestamptz NOT NULL

### `entry_talk_views`
*(row 155, migration 0082)* When a diary's owner last opened one of its entries: comments and reactions by others after this, and after `diaries.talk_seen_at` and `owned_since`, are marked as new on it. Only the owner has rows, and nobody else sees them.
- `user_id` UUID FK → users, `entry_id` UUID FK → entries, both ON DELETE CASCADE; together the PK
- `seen_at` timestamptz NOT NULL  *(only moves forward)*
- INDEX `ix_entry_talk_views_entry_id` (`entry_id`)

### `invitations`
- `id` UUID PK
- `diary_id` UUID FK → diaries
- `invited_email` citext NOT NULL
- `role` text NOT NULL  *(`viewer | editor`)*
- `token` text NOT NULL UNIQUE  *(the SHA-256 hash of the link token, never the token itself; the raw token is returned only when the invite is created or given a new link. Single-use, 7 days.)*
- `expires_at` timestamptz NOT NULL
- `accepted_at` timestamptz NULL
- `accepted_by_user_id` UUID FK → users NULL

### `friendships`
*(row 147, migration 0077)* Two people who agreed to pick each other by name. It opens nothing but the other's name and profile picture. Made by a friend link, by accepting a diary invite (with the diary's owner), and for the new owner when a diary changes hands. Only `services/friends.py` reads or writes it.
- `user_a_id`, `user_b_id` UUID FK → users, both ON DELETE CASCADE  *(the lower id first: CHECK `user_a_id < user_b_id`)*
- UNIQUE (`user_a_id`, `user_b_id`), INDEX (`user_b_id`)

### `friend_links`
*(row 147, migration 0077)* A link, `/s/friend-…`, that makes its owner and the one person who accepts it friends. Works for 7 days; at most 20 open per person.
- `user_id` UUID FK → users, ON DELETE CASCADE  *(whose link it is)*
- `token_hash` text NOT NULL UNIQUE, `token_encrypted` bytea NOT NULL  *(the hash finds it; the encrypted token lets its owner copy it again)*
- `expires_at` timestamptz NOT NULL, `accepted_at`, `revoked_at` timestamptz NULL
- `accepted_by_user_id` UUID FK → users NULL, ON DELETE SET NULL

### `friend_sends`
*(row 147 release 2, migration 0079)* A wish list or an invitation a friend was told about by name, for their bell. It gives no access: the page's link does, looked up when the bell is read. Rows go with the friendship, also after a restore; one whose sender may no longer edit the diary, or that is over 30 days old, isn't shown, and sending again renews it. Only `services/friend_sends.py` reads and adds them.
- `id` UUID PK
- `from_user_id`, `to_user_id` UUID FK → users NOT NULL, both ON DELETE CASCADE
- `wish_list_id` UUID FK → wish_lists NULL, `party_id` UUID FK → parties NULL, both ON DELETE CASCADE; exactly one is set
- `created_at` timestamptz NOT NULL
- UNIQUE (`to_user_id`, `wish_list_id`), UNIQUE (`to_user_id`, `party_id`)
- INDEX (`from_user_id`, `to_user_id`), INDEX (`wish_list_id`), INDEX (`party_id`)

### `entry_tags`
*(row 148, migration 0078)* A friend tagged in an entry. It opens that one entry to them while it is published, never the diary. At most 10 an entry. Only `services/tags.py` writes it.
- PRIMARY KEY (`entry_id`, `user_id`): UUID FK → entries and users, both ON DELETE CASCADE
- `tagged_by_user_id` UUID FK → users NULL, ON DELETE SET NULL
- `created_at` timestamptz NOT NULL
- `seen_at` timestamptz NULL  *(when the tagged person last saw it, for "new" in their Feed)*
- INDEX (`user_id`), INDEX (`tagged_by_user_id`)

### `entries`
- `id` UUID PK
- `diary_id` UUID FK → diaries
- `entry_date` date NOT NULL  *(start date, interpreted in `diaries.timezone` — never in server/UTC time; see [design/time-and-tz.md](time-and-tz.md))*
- `entry_end_date` date NULL  *(NULL = single-day; non-null = multi-day span)*
- `parent_entry_id` UUID FK → entries NULL  *(reserved; not used in PoC — supports future nesting/merge UX)*
- `title` text
- `title_kept_from_ai` text NULL  *(row 140, migration 0074: the title the app gave the entry when it gives the child's birth date away, "Emma's birthday" or "5 months old". While `title` is still this one, no prompt holds it: `title_for_ai` in `workers/llm.py`. Never in an API answer.)*
- `body_markdown` text  *(narrative)*
- `body_source` varchar(20) NOT NULL DEFAULT `'llm'`  *(`llm | fallback | llm_polished | llm_hybrid | user`: who wrote the text)*
- `flagged_tokens` text[] NULL  *(words of the AI's that aren't in the source data, to check before publishing)*
- `suggested_title`, `suggested_body_markdown` text, `suggested_flagged_tokens` text[], `suggested_body_source` varchar(20), `suggested_at` timestamptz, all NULL  *(the AI's pending version of an entry that already has text; the person accepts or dismisses it)*
- `status` text NOT NULL  *(`draft | published | just_us`. `just_us`, migration 0067: finished, but only for the owner and editors; the rule is in `services/entry_access.py`)*
- `created_by` text NOT NULL  *(`auto | manual`)*
- `creation_source` varchar(20) NOT NULL DEFAULT `'manual'`  *(`manual | calendar_pick | rule`)*
- `created_by_user_id`, `ai_requested_by_user_id` UUID FK → users NULL ON DELETE SET NULL  *(row 100: who made it by hand, and who asked for the AI's latest draft, so it isn't new to them)*
- `published_at` timestamptz NULL
- `published_by_user_id` UUID FK → users NULL ON DELETE SET NULL  *(row 121: who published it, so nobody's own entry counts as new to them)*
- `deleted_at` timestamptz NULL
- `location_name` text NULL, `lat` / `lon` numeric(9,6) NULL  *(where the entry happened; item 24)*
- `location_far` boolean NOT NULL DEFAULT false  *(a photo place whose nearest town is more than 25 km away; the web adds "closest location found, further than 25 km away". Row 89, migration 0037)*
- `location_source` text NULL  *(CHECK: `parent | photo | event | home`. A `photo` place is named from the offline town list (`places`, row 89), or unnamed until that list loads. First match wins: the parent's choice, a photo's GPS, the calendar event's location text, the diary's home place. A `parent` place is never replaced automatically. See [the item 24 spec](../docs/superpowers/specs/2026-11-12-per-entry-location-design.md).)*
- `tz_override` text NULL  *(IANA zone; when set, the entry's event times are shown in it and its dates follow its events there. NULL = `diaries.timezone`.)*

Coordinates in API responses go to the diary owner only; co-parents and viewers get the place name (a photo's GPS can pinpoint a home or a school).

INDEX on (`diary_id`, `published_at` DESC, `id` DESC) for published and `just_us`, live entries (`ix_entries_feed`): the Feed (row 121) is read from the diaries a person can open right now; nothing is copied per person.

INDEX on (`diary_id`, `entry_date`) for timeline. Timeline order: `entry_date` DESC, then `created_at` DESC. Multi-day entries display under their `entry_date` with the range.

### `entry_reactions`
*(row 122, migration 0045)*
- `entry_id` UUID FK → entries ON DELETE CASCADE, `user_id` UUID FK → users ON DELETE CASCADE; together the PK, so one per person per entry
- `kind` varchar(5) NOT NULL  *(`like | love | laugh | cry | yay`, check `ck_entry_reactions_kind`)*
- `reacted_at` timestamptz NOT NULL  *(when they first reacted; changing the kind keeps it, so a change is not new again)*

### `entry_comments`
*(row 122, migration 0045)*
- `id` UUID PK
- `entry_id` UUID FK → entries ON DELETE CASCADE, `user_id` UUID FK → users ON DELETE CASCADE
- `reply_to_id` UUID NULL FK → entry_comments ON DELETE CASCADE  *(row 166, migration 0087: the comment it stands under, on the same entry; one level, so never a reply itself. Deleting a comment, also with its writer's account, deletes its replies)*
- `body` text NOT NULL  *(plain text, up to 2,000 characters; empty when there is only a GIF; not encrypted by the app, like entry text. Never in an AI prompt or a log line)*
- `gif_slug` text NULL  *(row 149, migration 0081: a GIF's short name at KLIPY, without the ending search adds. Never an address or a file: the browser asks KLIPY for it on a tap)*
- `created_at` timestamptz NOT NULL

INDEX on (`reply_to_id`) where it is set (`ix_entry_comments_reply_to`).

### `comment_reactions`
*(row 166, migration 0087)*
- `comment_id` UUID FK → entry_comments ON DELETE CASCADE, `user_id` UUID FK → users ON DELETE CASCADE; together the PK, so one per person per comment
- `kind`, `reacted_at` as in `entry_reactions`

### `comment_mentions`
*(row 151, migration 0080)*
- `comment_id` UUID FK → entry_comments ON DELETE CASCADE, `user_id` UUID FK → users ON DELETE CASCADE; the two are the PK
- `name` text NOT NULL  *(as it was written: a comment is never edited, and its words keep the old name)*

A mention opens nothing; an editor's pick from outside the diary adds an `entry_tags` row in the same save.

Notices are never stored: the bell and the counts are worked out on each read from these tables, the reader's current access and the seen times. See [07-notifications.md](07-notifications.md) § The bell.

### `events`
*(raw source data tied to an entry — what the LLM prompt is built from)*
- `id` UUID PK
- `diary_id` UUID FK → diaries NULL
- `entry_id` UUID FK → entries NULL  *(NULL until an entry is made from it)*
- `source` text NOT NULL  *(`google_calendar | google_photos | manual | spotify`)*  *(`weather` removed — weather is an enrichment, not an event)*
- `external_id` text NULL  *(provider's id; for dedup)*
- `occurred_at` timestamptz NULL  *(used for ordering events within an entry)*
- `ends_at` timestamptz NULL, `rules_evaluated_at` timestamptz NULL  *(rules make an entry only once the event is over, and look at each event once)*
- `payload` jsonb NOT NULL  *(provider-specific normalized data)*
- `calendar_id` text NOT NULL DEFAULT 'primary'  *(which of the owner's Google calendars this copy came from; `primary` is Google's name for the main one; row 56, migration 0050)*
- UNIQUE (`diary_id`, `source`, `calendar_id`, `external_id`) WHERE external_id IS NOT NULL  *(one meeting in two calendars is two rows, so the copies never overwrite each other)*
- INDEX `ix_events_entry_id` (`entry_id`)  *(migration 0057: an entry's events, on every entry page and AI draft)*

### `places`
*(the offline town list for naming a photo's place on the NUC: GeoNames `cities1000`, CC BY 4.0, about 170,000 towns in December 2026; row 89, migration 0037. Spec: [2026-12-15-photo-place-names-design.md](../docs/superpowers/specs/2026-12-15-photo-place-names-design.md))*
- `geonameid` int PK, `name` text, `lat`/`lon` float8, `region` text *(the state's name in the US, the country's elsewhere)*, `country_code` char(2), `population` bigint
- `cell` int, INDEX  *(the 0.1 degree map square, `app.services.places.cell_of`; the lookup reads the photo's square and the rings around it)*
- Replaced whole, in one transaction, by `app.workers.place_list` (hourly check; refreshed once older than `PLACE_LIST_MAX_AGE_DAYS`, default 30, 0 = never).

### `place_list_status`
*(one row, `id = 1`: the loaded town list and the last failed refresh; the admin Site card's "Town list" line)*
- `source_date` date, `loaded_at` timestamptz, `row_count` int, `last_error` text, `last_error_at` timestamptz

### `developer_messages`
*(row 111: a family's message to the developers, read in the admin Mailbox and answered by email from pd@bdsys.net, outside Perfect Day; never sent to the AI, never shown to users, never logged)*
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE  *(goes with the account)*
- `callback_email` text NOT NULL  *(prefilled from the account, editable; used only to reply)*
- `body` text NOT NULL  *(1–5,000 characters after trimming)*
- `created_at` timestamptz NOT NULL default now()
- `done_at` timestamptz NULL  *(set by "Done" in the Mailbox; kept until the admin deletes the message or the account goes)*
- `sender_ip` text NULL  *(row 123: the visitor's address when they sent it; cleared after `LOG_RETENTION_DAYS`)*
- `sender_country` text NULL  *(row 123: Cloudflare's two-character `CF-IPCountry`)*
- `sender_browser` text NULL  *(row 123: the `User-Agent`, first 300 characters)*
- Indexes: `(done_at, created_at)`, `(user_id, created_at)` *(the 3-a-day count)*

### `photos`
*(per-user library — read authorization rules are defined in [03-api-surface.md](03-api-surface.md) § Photo authorization)*
- `id` UUID PK
- `user_id` UUID FK → users  *(photo belongs to the user, not a specific diary)*
- `s3_key` text NOT NULL UNIQUE  *(object key in Garage — ciphertext stored at this key)*
- `mime_type` text
- `bytes` bigint
- `taken_at` timestamptz NULL  *(EXIF. A file that doesn't name its time zone, in an offset or by the GPS time beside its clock, is read in the diary's zone when the photo is for a diary, else in the person's saved zone, else as UTC. Rows from before that (2026-12-27) were read as UTC, and nothing marks them. A photo's `fingerprint` never depends on the zone.)*
- `own_taken_at` timestamptz NULL, `date_changed` boolean NOT NULL DEFAULT false  *(migration 0085, row 156: the owner may change `taken_at`, which stays the date everything uses; then these keep what the photo itself says, NULL if nothing. The stored file is never changed.)*
- `lat` numeric(9,6) NULL
- `lon` numeric(9,6) NULL
- `source` text NOT NULL  *(`google_photos | upload | guest | shared`: `guest` came through a party or photo-request link, `shared` from another parent)*
- `external_id` text NULL  *(Google Photos media item id; the Picker item id for imported photos)*
- `thumbnail_s3_key` text NULL
- `display_s3_key` text NULL  *(encrypted JPEG display copy of a HEIC/HEIF photo, at most 2560 px; served for `kind=full`, never for saving. NULL for other types.)*
- `display_attempted_at` timestamptz NULL  *(migration 0016; stamped on every display-copy attempt. The backfill orders by `display_attempted_at NULLS FIRST, created_at`, so never-tried photos go before ones that already failed.)*
- `ai_description` text NULL  *(reserved for future vision LLM L3; unused in PoC)*
- `dek_ciphertext` bytea NOT NULL  *(wrapped DEK for AES-GCM photo encryption; see security doc)*
- `finalized_at` timestamptz NULL  *(set after upload confirmed; orphan sweeper uses this)*
- `fingerprint` bytea NULL  *(migration 0072: HMAC-SHA256 of the picture and when and where it was taken, with a key made for this account, so the same photo uploaded again is recognised. Only for `source = 'upload'`; NULL for photos from before, and after a photo changes owner. Never leaves the server; see [08-security-privacy.md](08-security-privacy.md) § Photo encryption at rest)*
- `deleted_at` timestamptz NULL
- UNIQUE (`user_id`, `source`, `external_id`) WHERE external_id IS NOT NULL AND deleted_at IS NULL  *(`ux_photos_user_source_external_id`; per user, because two people may pick the same Google item)*
- UNIQUE (`user_id`, `fingerprint`) WHERE fingerprint IS NOT NULL AND deleted_at IS NULL  *(`ux_photos_user_fingerprint`, migration 0072)*
- INDEX `ix_photos_user_created` (`user_id`, `created_at`)  *(migration 0057: the photo library, newest first)*

### `erased_happenings`
*(migration 0063)* The calendar events of entries erased from the trash, so no rule writes them again.
- `diary_id` UUID FK → diaries ON DELETE CASCADE, `fingerprint` text; together the PK  *(HMAC-SHA256 of the event's Google id, or of its start with its iCalUID or title, or of a rule and a series; no text and no date)*

### `photo_imports`
*(one Google Photos picker import into an entry, or into the library only; migrations 0013, 0015 and 0036)*
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE
- `entry_id` UUID NULL FK → entries ON DELETE CASCADE  *(NULL: picked on the Photos page, into the library only, row 110)*
- `google_session_id` text NOT NULL  *(the Picker session at Google)*
- `status` varchar(20) NOT NULL DEFAULT `waiting`  *(CHECK: `waiting | copying | done | failed | cancelled | expired | needs_reconnect`)*
- `expires_at` timestamptz NULL  *(when the Google session ends)*
- `added_count` int NOT NULL DEFAULT 0
- `already_there` int NOT NULL DEFAULT 0  *(row 113, migration 0040: picks already on the entry; picks found on the entry in the copy pass less `added_count`, so a re-delivered pass never counts the import's own links; 0 for a library import)*
- `over_limit` int NOT NULL DEFAULT 0  *(row 116, migration 0042: picks the diary owner's plan photo limit left out; once the entry is full the copy pass sorts the rest without downloading; reset each pass; 0 for a library import)*
- `over_storage` int NOT NULL DEFAULT 0  *(migration 0068: picks left out because the photo storage is full: the diary owner's, or the caller's own for a library import; nothing more is downloaded after the first; reset each pass)*
- `skipped_videos` int NOT NULL DEFAULT 0
- `failed_names` jsonb NOT NULL DEFAULT `[]`  *(file names that could not be copied)*
- `dismissed_at` timestamptz NULL  *(the parent hid the outcome)*
- `created_at`, `updated_at` timestamptz
- INDEX `ix_photo_imports_entry_user` (`entry_id`, `user_id`)  *(entry page lists a user's imports; entry delete cascades)*

### `diary_photos`
*(many-to-many — diary-level photo membership before entry attachment; not used yet)*
- `diary_id` UUID FK → diaries
- `photo_id` UUID FK → photos
- PK (`diary_id`, `photo_id`)

### `entry_photos`
*(many-to-many; one photo can appear in multiple entries)*
- `entry_id` UUID FK → entries
- `photo_id` UUID FK → photos
- `position` int  *(display order; worker sets from `taken_at`)*
- `added_at` timestamptz NULL, `added_by_user_id` UUID FK → users NULL ON DELETE SET NULL  *(migration 0056: photos added after the entry was published are new to the family, except to who added them. NULL for older rows)*
- PK (`entry_id`, `photo_id`)
- INDEX `ix_entry_photos_photo_id` (`photo_id`)  *(migration 0016; the PK leads with `entry_id`, so lookups by photo, such as the read-authorization check and photo deletes, need their own index)*

### `enrichments`
- `id` UUID PK
- `entry_id` UUID FK → entries
- `kind` text NOT NULL  *(only `weather` so far; a place is on the entry itself)*
- `payload` jsonb NOT NULL  *(shape depends on kind)*
- `source` text  *(`open_meteo`)*
- `captured_for_at` timestamptz NULL  *(the moment the enrichment describes)*
- `fetched_at` timestamptz NOT NULL
- UNIQUE (`entry_id`, `kind`, `captured_for_at`)

### `llm_generations`
- `id` UUID PK
- `entry_id` UUID FK → entries
- `model` text NOT NULL
- `prompt_hash` text NOT NULL
- `input_tokens` int
- `output_tokens` int
- `cost_usd` numeric(10,6) NULL
- `latency_ms` int
- `status` text NOT NULL  *(`success | failed`)*
- `mode` varchar(10) NOT NULL  *(`events | polish | hybrid | none`)*
- `error` text NULL
- `reservation_key` text NULL  *(the `ai_draft_spends.key` it spent, if any)*

### `ai_calls`
*(row 109, migration 0035)* One call to an AI provider and what it cost, retries included. Admin only; no text, no names.
- `id` UUID PK
- `diary_id` UUID FK → diaries NULL ON DELETE SET NULL  *(the cost outlives the diary)*
- `purpose` varchar(20) NOT NULL  *(`draft | rule_suggestions`)*, `mode` varchar(10) NULL
- `provider` varchar(20), `model` text NOT NULL
- `outcome` varchar(10) NOT NULL  *(`answered | unusable | error | abandoned`)*
- `input_tokens`, `output_tokens`, `cache_write_tokens`, `cache_read_tokens`, `latency_ms` int NULL
- `cost_usd` numeric(12,6) NULL  *(NULL when not known)*
- `estimated` boolean NOT NULL  *(copied from `llm_generations` when this table was made)*

### `ai_draft_spends`
One AI draft spent in a calendar month. It outlives its entry, so deleting never refunds.
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE, `entry_id` UUID FK → entries NULL ON DELETE SET NULL
- `month` varchar(7) NOT NULL  *(`2026-12`; index with `user_id`)*
- `key` text UNIQUE NOT NULL  *(one reservation, one spend)*
- `sweepable` boolean NOT NULL DEFAULT false  *(may be given back when the draft was lost)*

### `ai_draft_jobs`
An AI draft queued or being written; drives "Writing…".
- `id` UUID PK
- `entry_id` UUID FK → entries ON DELETE CASCADE
- `queued_at`, `run_after` timestamptz NOT NULL, `started_at` timestamptz NULL

### `entry_edit_diffs`
*(for user edits to LLM drafts, as a future fine-tuning signal. Not used yet: nothing writes it)*
- `id` UUID PK
- `entry_id` UUID FK → entries
- `llm_generation_id` UUID FK → llm_generations
- `body_before_markdown` text NOT NULL
- `body_after_markdown` text NOT NULL
- `captured_at` timestamptz NOT NULL DEFAULT now()

### `scan_jobs`
*(1:1 with diaries; config + state)*
- `id` UUID PK
- `diary_id` UUID FK → diaries UNIQUE
- `last_scan_started_at` timestamptz NULL
- `last_scan_completed_at` timestamptz NULL
- `last_scan_status` text NULL  *(`success | partial | failed`)*
- `last_calendar_cursor` text NULL  *(the main calendar's Google syncToken; any other's is on its `diary_calendar_filters` row)*
- `last_photos_cursor` text NULL  *(not used)*
- `consecutive_failures` int NOT NULL DEFAULT 0
- `next_scan_after` timestamptz NULL  *(backoff control)*

### `scan_runs`
*(per-scan audit trail)*
- `id` UUID PK
- `diary_id` UUID FK → diaries
- `triggered_by` text NOT NULL  *(`beat | manual | backfill | admin`)*
- `started_at` timestamptz NOT NULL
- `completed_at` timestamptz NULL
- `status` text NOT NULL  *(`running | success | partial | failed`)*
- `events_calendar` int NOT NULL DEFAULT 0
- `events_photos` int NOT NULL DEFAULT 0
- `entries_created` int NOT NULL DEFAULT 0
- `entries_updated` int NOT NULL DEFAULT 0
- `llm_calls_made` int NOT NULL DEFAULT 0
- `rules_evaluated`, `rule_matches` int NOT NULL DEFAULT 0
- `errors` jsonb NULL  *(per-source error details — schema: `[{source, error_class, message, retried_count}]`)*
- INDEX `ix_scan_runs_diary_started` (`diary_id`, `started_at`)  *(migration 0057: a diary's latest scans)*

### `backfill_runs`
- `id` UUID PK
- `diary_id` UUID FK → diaries
- `from_date` date NOT NULL
- `to_date` date NOT NULL
- `sources` text[] NOT NULL
- `status` text NOT NULL  *(`pending | running | completed | failed | cancelled`)*
- `started_at` timestamptz NULL
- `completed_at` timestamptz NULL
- `error` text NULL
- `events_ingested` int NOT NULL DEFAULT 0
- `entries_created` int NOT NULL DEFAULT 0

### `diary_calendar_filters`
*(per-diary calendar selection; primary calendar used by default)*
- `id` UUID PK
- `diary_id` UUID FK → diaries
- `google_calendar_id` text NOT NULL
- `enabled` boolean NOT NULL DEFAULT true
- `name` text NULL  *(as Google lists it; NULL for the main calendar, whose name is an email address)*
- `sync_token` text NULL  *(this calendar's Google syncToken; the main one's is in `scan_jobs`)*
- `last_read_at` timestamptz NULL, `problem` text NULL  *(`gone | failed` at the last read)*
- `choose_past` boolean NOT NULL DEFAULT false, `past_until` timestamptz NULL  *(the choice among its past events, for each rule; see [06-scan-worker.md](06-scan-worker.md))*
- UNIQUE (`diary_id`, `google_calendar_id`)

### `auto_creation_rules`
*(the owner's rules for turning calendar events into entries; see [06-scan-worker.md](06-scan-worker.md))*
- `id` UUID PK
- `diary_id` UUID FK → diaries ON DELETE CASCADE
- `name` text NOT NULL
- `enabled` boolean NOT NULL DEFAULT true
- `condition` jsonb NOT NULL  *(an AND/OR tree; a leaf has `field`, `op` and `value`, and `op` is `contains`, `contains_word`, `equals` or `not_contains`)*
- `options` jsonb NOT NULL  *(`recurring`: `per_instance | per_series`; `multi_day`: `per_day | spanning`; `sharing`: `draft | ask | auto`, none is `ask`; for `auto`, `sharing_since`: when it became that. The API shows `sharing` as a field of its own)*
- `last_applied_at` timestamptz NULL
- `source` varchar(20) NOT NULL DEFAULT `'user'`  *(where the rule came from: `user | auto_name | auto_learned | ai`. CHECK `ck_auto_creation_rules_source`. Only the server sets `auto_name` and `auto_learned`; a client may send `user` or `ai` when it creates a rule, and can't change it later.)*
- `conditions_edited_at` timestamptz NULL  *(set when the owner saves a condition that differs from the stored one. It stops the name rule from following the diary's name. Never cleared.)*
- `past_until` timestamptz NULL, `past_picks` jsonb NULL  *(which past events it may make drafts from, as event ids: at most 5 for the name rule; for any other rule, those chosen from calendars ticked later. Both null until chosen; CHECK `ck_auto_creation_rules_past_picks` keeps them null together. See [06-scan-worker.md](06-scan-worker.md) § The name rule.)*
- Index `ix_auto_creation_rules_diary_enabled` on (`diary_id`, `enabled`).
- Unique partial index `uq_auto_creation_rules_name_rule` on `diary_id` WHERE `source = 'auto_name'`: a diary has at most one name rule, even when two saves race.

Migration `0027_name_rule` added `source`, `conditions_edited_at`, `diaries.name_rule_made_at`, the check and the index, and made the name rule for every live diary that has a usable name and no rules. The release before it keeps working on this schema: `source` has a default, the other two columns are nullable, and it never matches `contains_word`, so a name rule does nothing there. An event that ends while the previous release is running (after a rollback) is checked by that release and marked done, so the next scan does not give it to the name rule. It stays in the event picker. "Apply to past days" on the name rule recovers it; so does a backfill over its dates, or a name change within 30 days. Downgrade deletes the name rules and drops `name_rule_made_at`, so the database forgets that an owner deleted a name rule: upgrading again can make it again.

Migration `0029_name_rule_past_picks` added `past_until` and `past_picks`. A name rule whose diary was scanned before (it has a calendar cursor or any event) starts with `past_until` in 1970 and no picks, so nothing changes for it. The release before it ignores both columns and has no limit on past events. After a rollback, a name changed there keeps its old choice.

### `special_day_choices`
*(row 140: what one person changed about one special day. The days and their dates are code, `services/special_day_list.py` and `special_days_child.py`; only differences from it are stored. Private: it can hint at a family's religion, so nobody else is sent it and no key goes into a log, telemetry, the admin panel or an email.)*
- `id` UUID PK
- `user_id` UUID NOT NULL FK → users, CASCADE
- `diary_id` UUID NULL FK → diaries, CASCADE  *(NULL for a holiday; the child's own days are chosen per person and diary)*
- `day` text NOT NULL  *(the day's key in the code)*
- `is_on` boolean NULL  *(NULL: as the list has it)*
- `skipped_on` date NULL  *("Not this year": the date skipped. A date, because Ramadan and the Eids can fall twice in a year. A child's day is forgotten when the diary's birth date changes or goes)*
- UNIQUE NULLS NOT DISTINCT (`user_id`, `diary_id`, `day`)

### `entry_rule_matches`
Which rules made an entry.
- `entry_id` UUID FK → entries, `rule_id` UUID FK → auto_creation_rules, both ON DELETE CASCADE; together the PK
- `matched_at` timestamptz NOT NULL

### `entry_self_shares`
*(migration 0089, row 169)* The clock of a draft that will share itself, and whether somebody stopped it. Written only by `services/self_share.py`. No row: nothing has happened yet.
- `entry_id` UUID PK, FK → entries ON DELETE CASCADE
- `version` text NULL, `shares_at` timestamptz NULL *(the running clock, for the draft as `version` says it was; any change starts a full 24 hours again)*
- `started_at` timestamptz NULL *(when it first started; a change keeps it)*
- `emailed_at` timestamptz NULL *(when its owner and editors got the email about it; a change keeps it)*
- `stopped_at` timestamptz NULL, `stopped_by_user_id` UUID FK → users ON DELETE SET NULL *(for good: "Keep as draft", unpublished, or a restore from a backup)*
- `shared_at` timestamptz NULL, `shared_with` int NULL *(when it shared itself, and with how many people)*

### `rule_series_claims`
For a `per_series` rule: the one entry a repeating event got.
- `rule_id` UUID FK → auto_creation_rules ON DELETE CASCADE, `recurring_event_id` text; together the PK
- `entry_id` UUID FK → entries ON DELETE CASCADE
- `claimed_at` timestamptz NOT NULL

### `public_links`
*(migration 0022)* A page anyone with the link can open: a wish list, an invitation to a party, a request for photos, or photos sent to another parent.
- `id` UUID PK
- `diary_id` UUID FK → diaries ON DELETE CASCADE
- `kind` varchar(20) NOT NULL  *(`wish_list | party | photo_request | photo_share`)*
- `target_id` UUID NOT NULL  *(no FK: it points into one of four tables, and deleting the target removes its links)*
- `token_hash` text UNIQUE NOT NULL, `token_encrypted` bytea NOT NULL  *(looked up by the hash; the encrypted copy lets the owner copy the link again)*
- `revoked_at` timestamptz NULL
- UNIQUE (`kind`, `target_id`) WHERE revoked_at IS NULL

### `wish_lists`, `wish_list_items`, `wish_list_claims`
Lists, their items, and who is bringing what. All ON DELETE CASCADE from the diary down.
- `wish_lists`: `diary_id`, `title` varchar(120), `list_date` date, `pasted_list_url` text NULL, `status` *(`draft | published`)*, `published_at` NULL, `created_by_user_id` NULL
- `wish_list_items`: `wish_list_id`, `position`, `name` varchar(200), `url` text NULL, `note` varchar(500) NULL, `many` boolean *(more than one person may bring it)*
- `wish_list_claims`: `item_id`, then `user_id` NULL for someone signed in, or `name` varchar(60) NULL and `secret_hash` text NULL for a guest  *(the secret lets the guest change it; only its hash is kept)*

### `parties`, `party_rsvps`, `party_questions`, `party_question_choices`, `party_poll_answers`
A party's invitation page, the answers to it, and the parent's questions to guests. All ON DELETE CASCADE from the diary down.
- `parties`: `diary_id`, `title` varchar(120), `party_date` date, `start_time` time, `end_time` time NULL, `place` *(the venue's name)* and `address` varchar(300) NULL, `note` varchar(500) NULL, `rsvp_by` date NULL, `wish_list_id` NULL, `no_gifts` boolean *(never with a wish list)*, `status` *(`draft | published`)*, `published_at` NULL, `cancelled_at` NULL, `created_by_user_id` NULL
- `party_rsvps`: `party_id`, `user_id` NULL or a guest's `name` varchar(60) NULL and `secret_hash` text NULL, `answer` *(`yes | no | maybe`)*, `adults` and `children` smallint *(0 to 20)*, `food_note` varchar(500) NULL *(cleared 30 days after the party)*
- `party_questions`: `party_id`, `position`, `prompt` varchar(200), `kind` *(`one | many | text`)*
- `party_question_choices`: `question_id`, `position`, `label` varchar(100)
- `party_poll_answers`: `rsvp_id`, `question_id`, and either `choice_id` or `text` varchar(500)  *(one row per choice)*

### `photo_requests`
"Ask for photos": a link through which strangers send photos of one day, for a week.
- `id` UUID PK
- `diary_id` UUID FK → diaries ON DELETE CASCADE
- `day` date NOT NULL, `expires_at` timestamptz NOT NULL
- `created_by_user_id` UUID FK → users NULL ON DELETE SET NULL

### `guest_photo_senders`, `guest_photos`
Who sent photos through a party or photo-request link, and the photos, waiting for the parent to add or delete them.
- `guest_photo_senders`: `diary_id`, `party_id` NULL, `photo_request_id` NULL, `source_kind` *(`party | photo_request`; still says so once the party is deleted)*, `name` text, `secret_hash` text UNIQUE
- `guest_photos`: `diary_id`, `sender_id`, `status` *(`processing | ready | failed | added`)*, `upload_s3_key`, `s3_key`, `thumbnail_s3_key` text NULL, `dek_ciphertext` bytea *(encrypted like `photos`)*, `bytes` bigint NULL, `taken_at` NULL, `photo_id` NULL and `added_at` NULL *(once added)*, `attempts` int *(decodes started; given up after 3)*, `upload_id` UUID NULL *(row 163, migration 0088: the random id the guest's page made for the picked photo; UNIQUE with `sender_id`, so one sent again after a cut-off is stored once)*

### `photo_shares`, `photo_share_items`, `received_photos`
Photos sent from an entry to one other parent (row 72). The link works for a week and for one claim; the photos are copied to whoever claims it. Sent to a friend by name (row 147), a share is claimed from the start and has no `public_links` row.
- `photo_shares`: `diary_id` NULL *(sent from the sender's own library: no diary and no entry, row 156)*, `entry_id` NULL, `created_by_user_id` NULL, `expires_at`, `claimed_by_user_id` NULL, `claimed_at` NULL
- `photo_share_items`: `share_id` and `position`, together the PK; `photo_id` NULL
- `received_photos`: `user_id` *(the receiver)*, `share_id` NULL, `source_photo_id` NULL, `photo_id` NULL *(their own copy, once made)*, `from_name` text, `status` *(`processing | ready | failed`)*, `attempts` int, `received_at`

### `notification_preferences`
*(1:1 with users)*
- `user_id` UUID PK FK → users
- `push_enabled` boolean NOT NULL DEFAULT true
- `email_enabled` boolean NOT NULL DEFAULT true
- `expo_push_tokens` text[] NOT NULL DEFAULT `'{}'`  *(multi-device)*
- `quiet_hours_start` time NOT NULL DEFAULT `'20:00'`  *(in user's timezone)*
- `quiet_hours_end` time NOT NULL DEFAULT `'07:00'`
- `timezone` text NULL  *(an IANA name; the web app saves the browser's at sign-in, row 127. The round-up's Saturday 09:00 is read in it; else the first diary's zone, else America/Los_Angeles)*
- `kinds_disabled` text[] NOT NULL DEFAULT `'{}'`  *(per-kind opt-out)*
- `email_digest_only` boolean NOT NULL DEFAULT false  *(batch to daily 09:00 when true)*

### `notifications`
*(coalescing, in-app feed, and delivery tracking. Not used yet: nothing writes it. The bell is worked out on each read, phone notices use `push_subscriptions`, emails `email_outbox`)*
- `id` UUID PK
- `user_id` UUID FK → users
- `kind` text NOT NULL  *(`draft_ready | draft_failed | integration_revoked | entry_published | tier_limit | invite_received | deletion_grace`)*
- `payload` jsonb NOT NULL  *(entry_ids array, diary_id, error message, etc.)*
- `priority` text NOT NULL DEFAULT `'normal'`  *(`normal | high`)*
- `channel_push_status` text NOT NULL DEFAULT `'pending'`  *(`pending | sent | skipped | failed`)*
- `channel_email_status` text NOT NULL DEFAULT `'pending'`
- `channel_inapp_status` text NOT NULL DEFAULT `'pending'`  *(`pending | read | dismissed`)*
- `scheduled_for` timestamptz NULL  *(delayed delivery; set for quiet-hours deferrals)*
- `sent_at` timestamptz NULL
- `read_at` timestamptz NULL
- `created_at` timestamptz NOT NULL DEFAULT now()

### `push_subscriptions`
*(migration 0059)* One browser that gets phone notices. Personal data; never logged.
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE
- `session_family_id` UUID NOT NULL  *(the sign-in it was made in, `refresh_tokens.family_id`: once that ends, nothing is sent and the row goes)*
- `endpoint` text UNIQUE NOT NULL, `p256dh`, `auth` text NOT NULL  *(where the browser's maker takes notices, and the public values they are encrypted with)*

### `magic_link_tokens`
*(Not used yet: signing in by an emailed link isn't built)*
- `id` UUID PK
- `email` citext NOT NULL
- `token_hash` text NOT NULL UNIQUE  *(token itself is sent in email; only hash stored)*
- `expires_at` timestamptz NOT NULL  *(15-minute TTL)*
- `consumed_at` timestamptz NULL  *(single-use)*
- `created_at` timestamptz NOT NULL DEFAULT now()
- INDEX on (`email`, `expires_at`) for rate limiting

### `email_outbox`
*(row 127, migration 0047)* An email waiting to go, or gone. Request handlers only add rows; the `dispatch_email` beat task sends them.
- `id` UUID PK  *(also Resend's `Idempotency-Key`)*
- `user_id` UUID FK → users ON DELETE CASCADE
- `to_address` text NOT NULL
- `kind` text NOT NULL  *(`confirm_email | password_reset | weekly_roundup | account_restore | data_downloaded | self_share` (the last three: migrations 0051, 0086, 0089), check `ck_email_outbox_kind`)*
- `subject` text NOT NULL
- `text_body`, `html_body` text NULL  *(cleared once a confirm, reset or restore email is sent or fails; other bodies after 7 days)*
- `headers` jsonb NOT NULL DEFAULT `'{}'`  *(the round-up's `List-Unsubscribe` pair)*
- `status` text NOT NULL DEFAULT `'pending'`  *(`pending | sent | failed | skipped`, check `ck_email_outbox_status`)*
- `attempts` int NOT NULL DEFAULT 0
- `next_attempt_at` timestamptz NOT NULL DEFAULT now()  *(index `ix_email_outbox_status_next` with `status`)*
- `provider_id` text NULL  *(Resend's id for the email)*
- `last_error` text NULL  *(a code only, e.g. `reserved_domain`; never body text)*
- `created_at` timestamptz NOT NULL DEFAULT now()
- `sent_at` timestamptz NULL
- Rows are deleted 30 days after creation (`prune_email_outbox`, daily).

### `email_daily_sends`
*(migration 0049)* How many emails went out on each UTC day: the daily cap and the admin card's "Sent today" read it. Kept apart from `email_outbox`, whose rows go with the account. No addresses, no content.
- `day` date PK  *(the UTC day)*
- `sent` int NOT NULL DEFAULT 0  *(raised in the same transaction that marks a row `sent`)*
- Days over 30 days old are deleted by `prune_email_outbox`.

### `email_tokens`
*(row 127, migration 0047)* Single-use link tokens for confirming an address, resetting a password or restoring a deleted account (row 49).
- `id` UUID PK
- `user_id` UUID FK → users ON DELETE CASCADE  *(index `ix_email_tokens_user_purpose` with `purpose`)*
- `purpose` text NOT NULL  *(`confirm | reset | restore` (the last: migration 0051), check `ck_email_tokens_purpose`)*
- `token_hash` text UNIQUE NOT NULL  *(the raw token is only in the emailed link)*
- `expires_at` timestamptz NOT NULL  *(confirm 7 days, reset 1 hour, restore: the account's `hard_delete_after`)*
- `used_at` timestamptz NULL  *(also set when a newer token, a reset, a takeover or, for a restore link, any restore voids it; the last-chance email's link leaves the first one working)*
- `created_at` timestamptz NOT NULL DEFAULT now()

### `refresh_tokens`
- `id` UUID PK
- `user_id` UUID FK → users
- `token_hash` text NOT NULL UNIQUE
- `family_id` UUID NOT NULL  *(all rotations of same token share this; used for theft detection)*
- `device_hint` text NULL  *(user-agent or device name; set at login/register time when the token is first issued, not at refresh time)*
- `expires_at` timestamptz NOT NULL
- `revoked_at` timestamptz NULL
- `created_at` timestamptz NOT NULL DEFAULT now()

### `audit_log`
- `id` UUID PK
- `user_id` UUID NULL  *(nulled on account anonymization)*
- `action` text NOT NULL  *(`diary.delete | account.delete | permission.grant | …`)*
- `target_type` text
- `target_id` UUID
- `metadata` jsonb
- `created_at` timestamptz NOT NULL DEFAULT now()

### `deletion_records`

Row 67: what a restore from backup must repeat (`08-security-privacy.md` § Backup). Written only by database triggers (migration 0069), so no code path can forget it; one row per change, holding the state after it. No foreign keys: it outlasts what it names.

- `seq` BIGINT identity, the order of the changes; `id` UUID, the same in every copy of the list
- `at` TIMESTAMPTZ
- `subject` (`account`, `diary`, `entry`, `photo`, `member`, `link`, `invitation`) and `subject_id` UUID
- `gone` BOOLEAN: erased, or for a person, link or invitation, removed
- `deleted_at`, `hard_delete_after` TIMESTAMPTZ NULL; for a diary also `owner_user_id` and `handover_to_user_id` UUID NULL
- `by_admin` BOOLEAN NULL: for an account, deleted in the admin panel (migration 0075)

What goes along with something bigger is not listed one by one: the code sets `perfectday.cascading` for that transaction (`services/deletion_records.py`). `admin_status` holds `deletions_recording_since`, `last_restore` and `deletions_held`.

### `taken_back_records`

Row 141: the same for small things, such as a deleted comment, a calendar turned off or a changed password, and for who may see an entry or edit. Written only by database triggers (migrations 0073 and 0076). No foreign keys.

- `seq` BIGINT identity; `id` UUID, the same in every copy of the list; `at` TIMESTAMPTZ
- `subject` TEXT, the kind (`KINDS` in `services/taken_back.py`), and `subject_id` UUID: the row, the account or the diary; for a reaction, a photo on an entry, a tag and a removed friend, a hash of the two ids they join; for `member_viewer`, the member or the invitation they came in with
- `state` TEXT: `gone`, or `back` when it was made or turned on again. For `entry_hidden` it is `just_us` or `draft`, for `member_viewer` it is `viewer`; `back` when it was shared, or they were made an editor, again

Records older than 130 days are deleted daily (`prune-taken-back`), except the newest one of a setting of an account, a diary, an entry or a member. `admin_status` holds `taken_back`: since when they are recorded and up to when they were deleted.

### `admin_status`
*(row 62, migration 0031)* Small values, mostly for the admin panel: the offsite copy's date, the model check, the last restore.
- `key` text PK, `value` jsonb NOT NULL

### `log_rules`
*(row 117, migration 0041)* Admin only. Seeded with the starting rules; what each action does: `app/services/log_rules.py`.
- `id` UUID PK
- `action` text NOT NULL  *(`quiet` = don't count, `drop` = don't keep)*
- `contains` text NOT NULL  *(3–200 characters, matched case-insensitively as plain text)*
- `service` text, `severities` text[] NOT NULL  *(empty = any)*
- `note` text NOT NULL, `created_by` UUID FK → users NULL ON DELETE SET NULL

---

## The logs database (row 115)

Not part of the app's schema and not managed by Alembic: `perfectday_logs`, on the same
PostgreSQL server, created and kept in step by `deploy/logs/setup.sql` on every deploy.
One table, in the layout Fluent Bit's `pgsql` output writes:

| Column | Type | |
|---|---|---|
| `tag` | text | `perfect-day/<container>` or `journal` |
| `time` | timestamp (no zone, UTC) | when the line was written |
| `data` | jsonb | `service`, `severity` (critical, error, warning, info, debug), `message`, and `stream` for container lines |

Indexes on `time`, and on `(data->>'severity', time)` and `(data->>'service', time)`.
Rows older than `LOG_RETENTION_DAYS` are deleted nightly. Not backed up. Accounts and
privacy: `design/08-security-privacy.md` § Collected logs.

## Behavior decisions locked

- **Sharing visibility:** Owner sees raw `events` + drafts, published and `just_us`. Editors see drafts, published and `just_us`, and an entry's events without address and attendees. Viewers see published entries + their attached photos only, never the events behind them (Andrew, 2026-12-22). Enforced at API layer: a viewer's entry is built from the allow list in `services/viewer_entry.py`.
- **Photo ownership on account deletion (2026-11-22):** Photos stay with the diary they are in. When an account is hard-deleted, each diary the owner chose a recipient for moves to that person; then every photo of the departing user that is attached to an entry in someone else's diary moves to the owner of the diary holding its earliest attachment (`entries.created_at`, then id). A move re-wraps the photo's DEK for the new owner and copies the objects server-side to the new owner's prefix; the old copies go with the prefix scrub. A diary with no chosen recipient is deleted with the account, and its photos with it unless another diary still links them. Migration `0021_diary_sharing`.
- **Photo attribution heuristic (PoC):** Time + location only. Layered roadmap:
  - L1 (PoC): time + location heuristic — narrower entry range wins.
  - L2 (PoC if cheap, else v1.1): surface ambiguous attachments in draft review UI.
  - L3 (v1.1+): vision LLM on ambiguous photos only, gated by paid tier; cached in `photos.ai_description`.
- **Multi-day grouping (Model 3):** Multi-day calendar events become one entry; everything else is day-bounded. User can manually merge/nest in draft review later.
- **Soft/hard delete hybrid:**
  - Account: soft on request, hard delete after 7-day grace.
  - Diary: soft on request, hard delete after 30-day grace.
  - Single entries: soft on request, recoverable from the UI, erased 30 days after `deleted_at`.
  - Photos: soft on request, not recoverable from the UI, erased 30 days after `deleted_at`.
- **`entry_edit_diffs` limitation (PoC, not built yet):** Only the last LLM generation → published diff is captured per publish event. All intermediate regenerations between two publish events are not stored. This is a known PoC limitation — if fine-tuning data quality matters, we would store all generations. Revisit post-launch.
- **Slug uniqueness:** UNIQUE per `(owner_user_id, slug)`, not global. Global uniqueness leaks diary existence; per-owner uniqueness is sufficient for URL routing.
- **Table retention.** Only `scan_runs` has a job so far; the other lines are the plan:
  - `notifications`: delete rows where `created_at < now() - 90 days AND read_at IS NOT NULL`
  - `audit_log`: retain for 1 year (legal/compliance signal)
  - `scan_runs`: retain for 90 days  *(nightly `delete_old_scan_runs`, 2026-12-24)*
  - `llm_generations`: retain for 1 year (cost + fine-tuning signal)
- **Subscription tier downgrade mid-cycle:** extra diaries beyond the new tier limit become read-only immediately (scans disabled; entries still readable). The user must delete diaries to re-enable scans. Diary count over the new limit: all over-limit diaries sorted by `created_at ASC` become read-only; the oldest diary is always the active one. Document this behaviour in the UI before allowing tier changes.
