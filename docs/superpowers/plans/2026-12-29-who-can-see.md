# Who can see this: implementation plan (row 152)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner and editors see, on each entry, exactly who can open it and can close it to somebody from outside; the owner sees the same for the whole diary on its Share page.

**Architecture:** One new read-only service, `who_can_see.py`, answers both lists from the rows that already decide access (`diary_permissions`, `entry_tags`, `photo_shares`). Removing goes through `services/tags.py`, as every write of a tag does. On the web, one component per list; the entry's sentence and "Make it just for us" move into the first.

**Tech Stack:** FastAPI, SQLAlchemy async, Next.js 16, Jest, Playwright. No migration, no new package.

**Spec:** `docs/superpowers/specs/2026-12-28-who-can-see-design.md` (approved 2026-12-29)

## Global constraints

- Only the owner sees who is in a diary; an editor gets the owner's name and a number. No emails, ever.
- An editor gets no name they don't get today. So for an editor, "tagged by" is given only when it is them or the owner, and photos sent only when they sent them or in the last 7 days (`SHARE_DAYS`, what `GET /entries/{id}/photo-shares` shows).
- A draft or "Just for us" entry shows no number, only "you and the people who can edit this diary": how many editors there are is news to an editor.
- A reader and a tagged friend get 404 for both lists. Removing works in a read-only diary.
- Nothing here in a log line, an email, an AI prompt or a web address.
- They/them for people. Error and empty states in plain words.

## Review focus

1. Somebody tagged who then joined the diary: listed once, in the diary, and not counted twice.
2. An editor whose owner left the Family plan acts as a reader: can't see a draft, so isn't counted among those who can.
3. An account being deleted, a member's or a tagged friend's: can't open it, so isn't listed.
4. Photos sent to an account that was since deleted: "Somebody", not a blank or a crash.
5. The list open while the tags, the audience or the sent photos change on the same page: it must not show the old answer, also when two answers arrive out of order.

---

### Task 1: The entry's list, on the server

**Files:** create `apps/api/app/services/who_can_see.py`; modify `apps/api/app/routers/v1/entries.py`; test `apps/api/tests/integration/test_who_can_see.py`.

**Interfaces, produced:** `GET /v1/entries/{entry_id}/who-can-see` → `WhoCanSeeOut`:

```python
class InDiaryOut(BaseModel):    person: PersonOut; can_edit: bool
class OutsideOut(BaseModel):    person: PersonOut; tagged_by: str | None; by_you: bool
class SentOut(BaseModel):       name: str | None; photos: int; share_id: uuid.UUID | None  # set: an unopened link
class WhoCanSeeOut(BaseModel):
    status: str
    owner: PersonOut
    people: int | None          # who can open it now, the caller included; None unless published
    members: list[InDiaryOut] | None   # the owner only
    others: int                 # in the diary, besides the owner and the caller
    invited: int                # the owner only, else 0
    outside: list[OutsideOut]   # tagged and not in the diary
    sent: list[SentOut]
async def who_can_see(db, entry: Entry, diary: Diary, caller: User, now: datetime) -> WhoCanSeeOut
```

- [ ] Tests, seen failing first: `test_the_list_is_who_can_really_open_it` (for draft, just_us, published: ask `GET /v1/entries/{id}` as owner, editor, viewer, tagged friend, stranger, and compare with the list and `people`); `test_an_editor_gets_a_number_not_names`; `test_an_editor_is_not_told_which_other_editor_tagged_them`; `test_somebody_tagged_who_joined_is_listed_once`; `test_an_account_being_deleted_is_not_listed`; `test_photos_sent_are_counted_once_for_each_person` (same photo twice counts 1); `test_photos_sent_to_a_deleted_account_have_no_name`; `test_an_unopened_link_is_listed_until_it_is_turned_off`; `test_an_editor_sees_older_sends_only_if_they_sent_them`; `test_readers_and_tagged_friends_get_404`.
- [ ] Implement; run the file; run the guards (`test_agreement_routes`, `test_entry_reads_go_through_the_rule`, `test_tag_opens_one_entry`, `test_just_us_leaves_no_trace`); commit.

### Task 2: The diary's list, on the server

**Files:** modify `services/who_can_see.py`, `routers/v1/sharing.py`; test `tests/integration/test_diary_from_outside.py`.

**Interfaces, produced:** `GET /v1/diaries/{diary_id}/outside` → `list[OutsiderOut]`, by name; `POST /v1/diaries/{diary_id}/outside/remove` `{user_id}` → 204, 404 when there was no tag.

```python
class TaggedInOut(BaseModel):   entry_id: uuid.UUID; title: str | None; entry_date: date; can_see_now: bool
class OutsiderOut(BaseModel):   person: PersonOut; entries: list[TaggedInOut]   # newest day first
```

- [ ] Tests, seen failing first: includes an editor's tag; draft and just_us have `can_see_now=False`; not a member, not an entry in the trash; remove closes all of this diary's entries and no other diary's, and the friendship stays; an editor, a reader and a tagged friend get 404 for both; both work in a read-only diary.
- [ ] Implement with `end_tags_in_diary`; run; guards; commit.

### Task 3: The entry's list, on the page

**Files:** create `apps/web/src/components/WhoCanSee.tsx`; modify `lib/api.ts` (`api.entries.whoCanSee`, `api.sharing.outside`, `api.sharing.removeOutside`), `EntryTags.tsx` (no longer opened by `#tags`), `EntryAudience.tsx` (keeps only the draft's box), `SendPhotos.tsx` (`onSent`), `app/entries/[entryId]/page.tsx`, `globals.css`; tests `components/__tests__/WhoCanSee.test.tsx`, and the page's `tags` and `just-us` tests.

**Interfaces, produced:** `<WhoCanSee entryId diaryId isOwner status tags sentCount disabled onTags(tags) onAudience(audience) />`.

- [ ] Tests, seen failing first: the line's words for each state ("Who can see this: 4 people, 1 from outside the diary"; nobody else: "only you"; draft and just_us: "you and the people who can edit this diary"); opens and closes; Remove asks "Kate will no longer be able to open this entry. Anything they saved stays with them.", takes them off and tells the page; 404 on Remove counts as done; Turn off; "Make it just for us" and "Share with everyone" ask as today; "can't see it now" for somebody tagged in a draft; `#tags` and `showTags` open it and put it in view; asks again when `status`, `tags` or `sentCount` change, and an older answer never replaces a newer one; a failure says so with "Try again".
- [ ] Implement; type check, lint, the page's tests; commit.

### Task 4: The Share page's section

**Files:** create `apps/web/src/components/OutsidePeople.tsx`; modify `app/diaries/[diaryId]/sharing/page.tsx`; test `components/__tests__/OutsidePeople.test.tsx`.

- [ ] Tests, seen failing first: "Kate: 3 entries" opens to title and date, each a link with Remove; "can't see it now"; Remove from all asks, and says they stay your friend; nobody: "Nobody from outside the diary is tagged in it."; one line that wish lists, invitations and photo pages open for whoever has the link, and leads to them; a failure doesn't take the page down.
- [ ] Implement; commit.

### Task 5: Words, browser test, whole check

**Files:** `lib/privacyPage.ts`, `design/02-data-model.md` if a guard asks, `POC_PHASE2_TODO.md`; e2e `who-can-see.spec.ts`, `tags.spec.ts`, `just-for-us.spec.ts`.

- [ ] Browser test, at phone width with a 60-letter name: Sam opens the list, removes Kate, and Kate's open page gives 404 on reload; Sam's Share page then removes Leo from all.
- [ ] `/privacy` § Friends: one sentence on where to take access back.
- [ ] Look at pictures of both lists, phone and desktop.
- [ ] Code review; fix; `check.sh` (test-all, then the restart check); draft PR; Andrew's yes before merge and deploy; then the live check with test accounts.
