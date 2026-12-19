# Row 122: Reactions, Comments and the Bell Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Everyone in a diary can react to and comment on its published entries, and the people concerned find out through a bell in the header, with two Profile settings to turn notices off.

**Architecture:** Two new tables hold reactions and comments. Notices are never stored: the bell and every count are worked out from those tables, the reader's current access, and "last looked" timestamps, so a deleted comment or a removed person disappears by itself. The header's number comes in the `/v1/feed/summary` answer it already fetches.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, pytest; Next.js (app router), Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-18-feed-and-comments-design.md` (§ Goals: row 122).

**Name used in code:** "talk" means an entry's reactions and comments together ("answers" already means party polls).

## Global Constraints

- Reactions, in this order: `like` 👍 Like, `love` ❤️ Love, `laugh` 😂 Laugh, `cry` 😢 Cry, `yay` 🎉 Yay. One per person per entry. On entries only.
- Comments: plain text, 1 to **2,000** characters after trimming, oldest first, flat, no editing. **10 a minute** per person across all entries.
- Everyone in the diary, viewers included, on every plan, and on a read-only diary. Published entries only: a draft's talk is a 404 for its owner too, and comes back when it is published again.
- The writer deletes their own comment; the diary's owner deletes any; another member gets 403; an outsider 404.
- Another person's name is their display name, or exactly `Someone`. `person_name` (falls back to the email) is never used in anything this plan adds.
- Bell: the last **30 days**, newest first, at most **50** lines. Never about your own actions, nothing from before you owned the diary, no comment text.
- Copy, exact: `Everyone in [diary] can see comments and who wrote them.` · `What should the family call you?` · settings `Comments and replies` and `Reactions`, both on by default.
- Comment text never reaches an AI prompt, a log line or a third party.
- Migration 0045 revises 0044; additive only, so the previous release runs unchanged on it.
- Counts on a Feed page, a diary's list and the Diaries page take a fixed number of queries.
- Fits 360 px wide, light and dark, colours through the `globals.css` variables.
- Promise to families: touched. Task 1 is live before anything else ships.

## Review Focus

1. **Tapping a notice for the entry already on screen:** the new comment must appear, though the address doesn't change. Test in Task 6.
2. **A comment fails to send** (no signal, limit reached, entry just unpublished): the text stays in the box and the message says what to do. Test in Task 5.
3. **A person is removed, then invited back:** nothing in their bell while out; their old comments still count as theirs, so they can delete them again. Test in Task 4.
4. **Someone changes their mind several times** (love, laugh, love): one reaction, and the owner's bell counts it once. Tests in Tasks 3 and 4.
5. **Two devices:** opening the bell on one clears the other's count within its next refresh, and a notice that arrived after the list was loaded stays new. Test in Task 4.

---

### Setup (once)

New worktree from `main`, branch `feat/row-122-talk`, linked as in the row 121 plan (§ Setup): `.venv`, `node_modules` and both `.env` files. Expected: `git status --short` is empty.

---

### Task 1: Tell families first (own PR, deployed before the rest)

**Files:**
- Modify: `apps/web/src/lib/aiPage.ts`, `apps/api/app/core/ai_agreement.py`
- Test: `apps/web/src/app/ai/__tests__/page.test.tsx`

Branch `docs/ai-page-comments` from `main`.

- [ ] **Step 1: Failing test**

```tsx
test('says who sees reactions and comments, and that the AI never gets them', () => {
  render(<AiPage />)
  expect(screen.getByRole('heading', { name: 'Who can see reactions and comments?' })).toBeInTheDocument()
  expect(screen.getByText(/everyone in a diary can react to its entries and comment on them/i)).toBeInTheDocument()
  expect(screen.getByText(/never sent to the AI or to any other company/i)).toBeInTheDocument()
})
```

- [ ] **Step 2:** Run `npx jest src/app/ai`. Expected: FAIL, heading not found.
- [ ] **Step 3: The text.** A section after "Who can see your profile picture?":

> **Who can see reactions and comments?**
> Starting in December 2026, everyone in a diary can react to its entries and comment on them. Everyone in that diary sees who did, by name, and a comment shows your profile picture too. Nobody outside the diary sees any of it.
> You can delete your own comments, and the diary's owner can delete any. They are deleted with the entry, the diary, or your account.
> Reactions and comments are never sent to the AI or to any other company.

In "What is encrypted?" and "Who can see a diary?", "Entry text" / "entry text" becomes "Entry text and comments" / "entry text and comments" (they are stored the same way). Set `AI_TERMS_VERSION` in both files to the day it is deployed.

- [ ] **Step 4:** Run the whole web suite and `pytest tests/unit -k "ai_agreement or pinned"`. Expected: PASS.
- [ ] **Step 5:** Commit, PR, full checks, merge, deploy (Task 7, steps 3 to 5, apply to this PR too). Expected: the section is on `https://perfectday.andrewlass.com/ai`.

---

### Task 2: Tables, settings, deletion

**Files:**
- Create: `apps/api/alembic/versions/0045_talk.py`
- Modify: `apps/api/app/models/__init__.py`, `apps/api/app/services/profile.py` (`UserProfile`), `apps/api/app/routers/v1/profile.py` (`ProfilePatch`, `patch_me`)
- Test: `apps/api/tests/integration/test_talk_deletion.py`, `apps/api/tests/integration/test_profile_api.py`

**Interfaces — Produces:**
- `EntryReaction(entry_id, user_id, kind, reacted_at)`, table `entry_reactions`, PK (`entry_id`, `user_id`), CHECK on the five kinds, INDEX (`user_id`).
- `EntryComment(id, entry_id, user_id, body, created_at)`, table `entry_comments`, INDEX (`entry_id`, `created_at`, `id`) and (`user_id`, `entry_id`).
- Both FKs on both tables are `ON DELETE CASCADE`. No relationship on `Entry`, so nothing that loads an entry (the AI worker included) loads comments.
- `User.notify_comments`, `User.notify_reactions`: boolean NOT NULL DEFAULT true. `User.bell_seen_at`: timestamptz NULL.
- `Diary.talk_seen_at`: timestamptz NULL (when the owner last opened the diary).
- `REACTION_KINDS = ("like", "love", "laugh", "cry", "yay")` in models.
- `UserProfile` and `PATCH /v1/auth/me` carry `notify_comments: bool` and `notify_reactions: bool`; an explicit null is a 422, like `theme`.

- [ ] **Step 1: Failing tests**

```python
async def test_settings_default_on_and_change_separately(client, db_session)
    # GET /v1/auth/me → both True; PATCH {"notify_reactions": false} → reactions False, comments True; null → 422

@pytest.mark.parametrize("gone", ["entry", "diary", "writer"])
async def test_nothing_is_left_behind(client, db_session, gone)
    # a comment and a reaction by a member; delete the entry row / hard_delete_diary / hard_delete_user(writer)
    # → no rows in either table; for "writer" the owner's own comment on the same entry is still there

async def test_handover_keeps_comments(client, db_session)
    # owner's deletion runs with the diary handed to a member: the member's comment and a third
    # person's are still there; the old owner's are gone with their account
```

Use the set-up already in `test_hard_delete.py` and `test_handover.py`.

- [ ] **Step 2:** Run them. Expected: FAIL on the missing import `EntryComment`.
- [ ] **Step 3:** Write the migration (docstring as in 0044: what each column is for, and that the previous release ignores them), the models and the two profile fields.
- [ ] **Step 4:** Run the tests plus the repo's migration tests. Then `alembic upgrade head`, `downgrade 0044`, `upgrade head` on a throwaway database. Expected: PASS, no error.
- [ ] **Step 5:** Commit: `feat(api): tables for reactions and comments, and two notice settings (row 122)`.

---

### Task 3: React and comment

**Files:**
- Create: `apps/api/app/services/talk.py`, `apps/api/app/routers/v1/talk.py`
- Modify: `apps/api/app/services/profile.py`, `apps/api/app/middleware/rate_limit.py`, the v1 router list, `apps/api/app/routers/v1/people.py`
- Test: `apps/api/tests/integration/test_talk.py`, `tests/integration/test_people_avatar.py`, `tests/unit/test_talk_privacy.py`

**Interfaces — Produces:**
- `profile.member_out(user) -> PersonOut`: name is the trimmed `display_name` or `"Someone"`.
- `GET /v1/entries/{id}/talk?before={comment id}` → `TalkOut {reactions: [ReactionOut], comments: [CommentOut], has_earlier: bool}`. The newest 50 comments, oldest first; `before` gives the 50 before that one; an unknown `before` is 400 `invalid_cursor`.
- `ReactionOut {kind, name, mine}`, oldest first. `CommentOut {id, author: PersonOut, body, created_at, can_delete}`.
- `PUT /v1/entries/{id}/reaction {kind}` → `list[ReactionOut]`; `DELETE` the same path → `list[ReactionOut]`, also when there was none.
- `POST /v1/entries/{id}/comments {body}` → 201 `CommentOut`; `DELETE /v1/entries/{id}/comments/{comment_id}` → 204.
- 409 `{"code": "display_name_required", "details": {"caller_is_owner": true}}` (the existing shape) for a first PUT or POST without a name.
- `COMMENT_LIMIT = "10/minute"`, applied with `limiter.shared_limit(COMMENT_LIMIT, scope="comments")`: `limiter.limit` would count each entry's address separately.

- [ ] **Step 1: Failing tests** (`family` fixture as in `test_feed.py`, plus a second member and an outsider)

```python
async def test_a_viewer_reacts_and_comments_and_everyone_sees_who()
async def test_outsider_and_removed_member_get_404()            # every route, one parametrized test
async def test_a_draft_has_no_talk_and_it_comes_back()          # unpublish → 404 for owner, editor, viewer; publish → same comment
async def test_one_reaction_each_changing_keeps_its_time()      # love, laugh → one row, kind laugh, reacted_at unchanged
async def test_take_back_a_reaction_twice_is_fine()
async def test_unknown_reaction_is_422()
async def test_comment_length()                                 # "", "   " and 2,001 characters → 422; 2,000 → 201, trimmed
async def test_a_null_character_is_dropped_not_a_500()          # "a\x00b" → "ab"
async def test_html_is_stored_and_returned_as_text()            # "<b>hi</b>" comes back unchanged
async def test_who_can_delete()                                 # writer 204, owner 204, other member and an editor 403, outsider 404
async def test_comment_of_another_entry_is_404()                # right comment id, wrong entry id
async def test_works_on_a_read_only_diary()
async def test_a_name_is_needed_first()                         # display_name None and "  " → 409, nothing stored; after PATCH /me → 201
async def test_no_email_in_any_answer()                         # a writer whose name was cleared in the database → "Someone"; "@" in no response
async def test_comments_page_back_without_gaps()                # 120 comments, some at the same moment: 3 pages, each once
async def test_comment_limit_counts_across_entries()            # 10 over two entries, the 11th is 429; another person still can
async def test_commenter_picture_for_people_in_the_diary()      # 200 for owner and members; 404 for an outsider, for a member
                                                                # who has not commented, once the comment is deleted or the entry
                                                                # unpublished, and once the writer has left the diary
```

`test_talk_privacy.py`:

```python
def test_the_ai_and_the_workers_never_touch_comments():
    # no file under app/workers, nor any file importing app.workers.llm, contains "EntryComment" or "services.talk"

def test_a_failed_save_does_not_log_the_comment(capsys):
    # an engine made by app.core.database with env "production": an insert that fails with the body
    # "MARKERCOMMENT", logged by unhandled_exception_handler → "MARKERCOMMENT" not in the output
```

- [ ] **Step 2:** Run them. Expected: FAIL with 404s and import errors.
- [ ] **Step 3: Implement.** One access helper, used by all five routes: load the entry (live and `published`, else 404), then `_get_diary_or_404`. The reaction is an `INSERT … ON CONFLICT (entry_id, user_id) DO UPDATE SET kind`, so two taps at once can't fail and `reacted_at` keeps its first value. `people.py` gains one more allowed case: the person wrote a comment on a live published entry of a live diary, and both they and the caller are its owner or a member now.
- [ ] **Step 4:** Run the two new files, `test_people_avatar.py` and the whole unit suite. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(api): react to and comment on shared entries (row 122)`.

---

### Task 4: Counts and the bell

**Files:**
- Create: `apps/api/app/services/bell.py`, `apps/api/app/routers/v1/bell.py`
- Modify: `apps/api/app/services/talk.py`, `routers/v1/feed.py`, `routers/v1/entries.py` (`list_entries`), `routers/v1/diaries.py` (`_diaries_out`)
- Test: `apps/api/tests/integration/test_bell.py`, `test_talk_counts.py`

**Interfaces**
- Consumes: Task 2's tables and columns, Task 3's naming rule.
- Produces:
  - `talk.counts(db, entry_ids) -> dict[UUID, TalkCounts]`, `TalkCounts {reactions: int, comments: int}`. `FeedEntryOut.talk: TalkCounts`; `EntryOut.talk: TalkCounts | None`, set by `list_entries` for published entries only.
  - `FeedEntryOut.reactions: list[ReactionOut]`, so a card shows who reacted without another call.
  - `DiaryOut.new_comments`, `DiaryOut.new_reactions`: `int | None`, for the owner only.
  - `GET /v1/bell` → `BellOut {notices: [NoticeOut], as_of}`; `POST /v1/bell/seen {up_to}` → 204, capped at now, never moves back.
  - `NoticeOut {kind: "comment" | "also_commented" | "reactions", entry_id, entry_title: str | None, diary_name, names: [str], reactions: [str], at, is_new}`.
  - `FeedSummaryOut.new_notices: int`.
  - `POST /v1/diaries/{id}/entries/seen` also works for the owner: it sets `talk_seen_at`.

**Rules** (one function gives the notices; the count is how many of them are new):
- *Owner:* each comment, and one line per entry for its reactions, by anyone else, made after `Diary.owned_since`. Names newest first, each once; kinds in the fixed order.
- *Earlier commenter,* not the owner, in the diary now: each comment by someone else after their own first comment that still exists on that entry → `also_commented`.
- Entry published and live, diary live, within 30 days. New = `at` after `bell_seen_at`, or everything when that is NULL; a reactions line is as new as its newest reaction.
- `notify_comments` off removes both comment kinds and `new_comments`; `notify_reactions` off removes the reactions lines and `new_reactions`. With a setting off the Diaries number is 0.

- [ ] **Step 1: Failing tests**

```python
async def test_owner_hears_about_comments_and_reactions()       # three lines: two comments, one reactions line with both names
async def test_nobody_hears_about_themselves()                  # owner comments and reacts on their own entry → empty bell, all counts 0
async def test_earlier_commenter_hears_about_later_ones_only()  # not those before theirs; not after deleting their only comment
async def test_a_member_who_only_reacted_hears_nothing()
async def test_changing_a_reaction_is_not_new_again()
async def test_what_is_gone_leaves_the_bell()                   # comment deleted, reaction taken back, entry unpublished, diary in the trash
async def test_removed_member_hears_nothing_and_can_return()    # removed → empty; invited back → lines again, can_delete on their old comment
async def test_thirty_days_and_fifty_lines()
async def test_seen_clears_up_to_what_was_shown()               # a comment after as_of stays new; an earlier up_to never moves it back; a future one counts as now
async def test_new_owner_hears_nothing_from_before()            # after a hand-over
@pytest.mark.parametrize("off", ["notify_comments", "notify_reactions"])
async def test_each_setting_stops_its_own_kind(off)             # bell, summary count and the diary card; talk itself unchanged
async def test_diary_card_counts_clear_for_the_owner_only()     # owner opens diary → 0; a member opening it changes nothing; members get null
async def test_no_email_and_no_comment_text_in_the_bell()
async def test_feed_and_list_counts()                           # right numbers; None on drafts
async def test_query_count_does_not_grow()                      # Feed, diary list, /diaries, summary and bell: same number of queries for 1 and for 4 diaries
```

- [ ] **Step 2:** Run them. Expected: FAIL (404 on `/v1/bell`, missing fields).
- [ ] **Step 3:** Implement. Setting `talk_seen_at` uses a direct `UPDATE`, as `mark_seen` does.
- [ ] **Step 4:** Run the new files, `test_feed*.py`, the diary and entry list tests, then the whole server suite. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(api): the bell, and counts of reactions and comments (row 122)`.

---

### Task 5: Reactions and comments on the web

**Files:**
- Create: `apps/web/src/lib/talk.ts`, `apps/web/src/components/EntryTalk.tsx`
- Modify: `lib/api.ts`, `components/FeedCard.tsx`, `components/DisplayNameForm.tsx` (optional `label` prop, today's text as default), `app/entries/[entryId]/page.tsx`, `app/diaries/[diaryId]/page.tsx` (`EntryCard`), `globals.css`
- Test: `components/__tests__/EntryTalk.test.tsx`, `lib/__tests__/talk.test.ts`, and the existing tests of the three pages

**Interfaces — Produces:**
- `REACTIONS: { kind: ReactionKind; emoji: string; label: string }[]`, in the fixed order.
- `reactionSummary(reactions: Reaction[]): string` → `❤️ You, Ana and Grandpa Joe · 😂 Leo`: you first, then in order; every name shown.
- `timeAgo(iso: string, now: Date): string` → `just now`, `5 min ago`, `2 h ago`, then the weekday within 7 days, then `Dec 3`.
- `<EntryTalk entryId diaryName start?: {reactions, comments: number} alwaysOpen? />`. With `start` (the Feed) it shows the summary and the two buttons without asking the server, and loads the comments when opened. With `alwaysOpen` (the entry's page) it loads itself.
- `api.talk.{get, react, unreact, comment, deleteComment}`.

**Behaviour:** the React button opens the five choices (a labelled group; Escape closes it and returns to the button) and then shows your own, e.g. `❤️ Love`; tapping your own choice takes it back. Delete asks first (`window.confirm`, as elsewhere). Comments render as text with line breaks kept; long words wrap. On the entry's page the section is headed "Comments", has `id="comments"`, and sits after the photos, clearly outside the entry's own card; it is not there for a draft or while editing. The diary's list shows `3 reactions · 2 comments` on an entry that has any.

- [ ] **Step 1: Failing tests**

```tsx
test('react, change it, and take it back')
test('the summary names everyone, you first')
test('comments open in place, oldest first, with "Show earlier comments"')
test('says who can see comments, with the diary name')           // the exact sentence
test('a comment that could not be sent stays in the box')         // network error, 429 ("Wait a minute, then send it again."), 404 ("This entry is no longer shared.")
test('Send is off while sending, and for blank text')             // a double tap sends once
test('asks "What should the family call you?" once, then finishes what you started')  // both for a reaction and for a comment
test('Delete shows only where can_delete, and asks first')
test('a comment that looks like HTML is shown as typed')
test('no comments on a draft or while editing')                    // the entry's page
test('the Feed asks the server nothing about comments until you open them')
test('the list shows counts only where there are some')           // "1 reaction · 1 comment" in the singular
```

- [ ] **Step 2:** Run them. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement. Taps in the Feed change the card at once and go back if the server refuses.
- [ ] **Step 4:** Run the whole web suite, `tsc --noEmit` and lint. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(web): react and comment in the Feed and on the entry (row 122)`.

---

### Task 6: The bell, the Diaries page and Profile on the web

**Files:**
- Create: `apps/web/src/components/Bell.tsx`
- Modify: `components/AppHeader.tsx`, `lib/api.ts`, `lib/talk.ts`, `lib/navigate.ts`, `app/diaries/page.tsx` (`OwnCard`), `app/diaries/[diaryId]/page.tsx`, `app/entries/[entryId]/page.tsx`, `app/profile/page.tsx`, `globals.css`
- Test: `components/__tests__/Bell.test.tsx`, `AppHeader.test.tsx`, and the pages' tests

**Interfaces**
- Consumes: `FeedSummary.new_notices`, `api.bell.{list, seen}`, `useFeedSummary().refresh`.
- Produces: `noticeText(n: Notice): string`, and `openAt(url: string)` in `navigate.ts`: goes to the address, and reloads when it is the page already shown.

**Copy**, `noticeText`:
- `Ana commented on 'Swings at Maple Park'` · `Ana also commented on '…'`
- `Joe and Leo reacted ❤️ 😂 to '…'`; three or more: `Joe, Leo and 2 others reacted …`
- No title: `an entry in Nora's Diary` in place of the quoted title.
- Under each line: the diary's name and `timeAgo`. Empty: `Nothing new yet. Comments and reactions will show up here.`

**Behaviour:** the bell sits between Diaries and the account picture, count as on Feed (`9+` above 9), label `Notices, 2 new`. Opening it loads the list, shows new lines with the New mark, sends `seen(as_of)` and refreshes the count. Escape or a tap outside closes it. The count refreshes with the summary: on a page change and on coming back to the tab. The diary's page now calls `entriesSeen` for the owner too. `OwnCard` shows `2 new comments` and `1 reaction` as tags. Profile gets a section "Notices" with two switches and the line "Off means no notices. Comments and reactions still show on the entry."

- [ ] **Step 1: Failing tests**

```tsx
test.each([/* each kind; 1, 2 and 4 names; no title */])('noticeText')
test('the bell shows the count, and opening it clears it')
test('a list that fails to load says so, can be tried again, and keeps the count')
test('tapping a notice opens the entry at its comments')           // /entries/{id}#comments
test('tapping a notice for the entry on screen loads it again')     // openAt called with the same address → reload
test('the bell closes with Escape and returns focus; opening the account menu closes it')
test('your diary shows new comments and reactions, and opening it clears them')
test('each switch saves only its own setting, and goes back if saving fails')
```

- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. The entry's page scrolls to `#comments` itself once the comments have loaded: the browser's own jump happens too early.
- [ ] **Step 4:** Run the whole web suite, types, lint. Take screenshots of the Feed card (choices open, comments open), the entry's page, the bell open and Profile, at 360 px in light and dark. Expected: PASS, nothing wider than the screen. Send them to Andrew.
- [ ] **Step 5:** Commit: `feat(web): the bell, counts on your diaries, and two notice settings (row 122)`.

---

### Task 7: Prove it, ship it, write it down

**Files:**
- Create: `apps/web/e2e/talk.spec.ts`
- Modify after production works: `design/02-data-model.md`, `03-api-surface.md` (no longer non-goals), `07-notifications.md`, `08-security-privacy.md`, `COMPETITION.md`, `docs/superpowers/specs/2026-11-20-diary-sharing-design.md` (its non-goal points to the new design), tracker row 122

- [ ] **Step 1: Browser test.** Owner, Grandma (a viewer with no display name) and Ana share a diary with one published entry. Grandma taps Love in the Feed, is asked for her name, gives it, and comments. The owner's header shows `Notices, 2 new` and the diary's card `1 new comment`; a notice opens the entry at the comment. Ana comments; Grandma's bell shows `Ana also commented`. Ana can't delete Grandma's comment; the owner can, and it is gone for Ana. The owner turns Reactions off; Ana reacts; no notice. On no page of Grandma's or Ana's does another member's email address appear. 360 px in both themes: nothing wider than the screen, the open bell included.
- [ ] **Step 2: One fresh review of the whole branch** (most capable model), with the Review Focus. Fix Critical and Important findings, each with a test that failed first.
- [ ] **Step 3:** `make test-all`. Expected: all green. Then `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Expected: 17 passed. Never at the same time as another session's run: check with the other sessions first.
- [ ] **Step 4:** PR; CI 12/12; **ask Andrew before merging and deploying.** Task 1 must be live.
- [ ] **Step 5:** Check that nothing is running on the NUC and it isn't near 11:00 UTC. Dump the database (`deploy/nuc-ops.md` § B-Update), run `40-update.sh`, then check `/readyz`, smoke 17/17, migration 0045, `/v1/bell` answers 401 signed out, unchanged row counts, no new errors. Rollback: `50-rollback.sh`; the migration can stay.
- [ ] **Step 6: Andrew's phone check,** light and dark, Safari included: react and comment from a family member's phone; his bell and the diary's card count it and clear; a notice opens at the comment; each switch does only its own job.
- [ ] **Step 7:** The docs above in one docs-only PR. The final report lists every ruling and every deferred minor.
