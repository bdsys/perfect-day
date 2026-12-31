# Replies to comments and reactions on them: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** people answer one comment and react to it, on the entry and in the Feed (row 166).

**Architecture:** a reply is an `EntryComment` with `reply_to_id`; reactions on comments are a table of their own. The API keeps one flat `comments` list, each comment followed by its replies, so a page open from before the release shows replies as ordinary comments. The web groups them.

**Tech stack:** FastAPI, SQLAlchemy, Alembic; Next.js, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-30-comment-replies-design.md`

## Global constraints
- One level: a reply to a reply is refused. Deleting a comment deletes its replies and every reaction on them.
- Who may reply or react: whoever `_finished_entry` lets through; everybody else gets the same 404.
- Never to the AI, in a log line, in telemetry or an email. No comment's words in the bell.
- The release before must work on the new schema (rollback without a downgrade).
- A name is needed first (`need_a_name`), as for comments.

## Decided here
- **Paging is by last activity** (the newest of the comment, its replies and the reactions on them), shown in the order written. So a new reply to an old comment is always on the first page, "seen" can't pass over it, and a notice finds its comment. The talk gives `oldest`, the comment to send as `before`; an answer may repeat a comment that moved up meanwhile, and the page leaves the repeat out.
- **Sending a reply holds the comment's row** (`FOR KEY SHARE`), so a delete at that moment waits or wins: 409 `comment_deleted`.
- **The bell's kinds:** `replied` (your comment), `reply` (a comment on your entry), `also_replied` (you replied there before), `comment_reactions`; the first that fits. Every comment notice carries `comment_id`, and the link ends in `#comment-<id>`.
- **Somebody who only wrote another comment on the entry** no longer hears about replies that aren't to them; they still hear about new comments.

## Review Focus
- A reply sent while its comment is being deleted: refused, text kept, nothing left behind.
- More than 50 comments with a new reply on the oldest: shown, marked, then seen.
- Two boxes with text, picks and a GIF: neither changes the other, also when sending fails or a name is asked for.
- A deleted friend link, a removed member or a hidden entry: no notice about a reply or a reaction.
- A long name and a long word in a reply at 320 px: nothing sticks out.

---

### Task 1: the tables
Files: `apps/api/alembic/versions/0087_comment_replies.py`, `app/models/__init__.py`, `app/services/taken_back.py`; tests `tests/integration/test_talk_deletion.py`, `test_taken_back_records.py`, `test_taken_back_restore.py`.
Produces: `EntryComment.reply_to_id: UUID | None` (cascade), `CommentReaction(comment_id, user_id, kind, reacted_at)`, record kind `comment_reaction`.
- [ ] Tests: deleting a comment takes its replies and reactions; an account's deletion too; a reaction taken back is recorded and stays away after a restore; a comment deleted after the backup takes its replies along again. See them fail.
- [ ] Migration, models, `KINDS`. Run; commit.

### Task 2: talking
Files: `app/services/talk.py`, `app/routers/v1/talk.py`, `app/services/mentions.py`; tests `tests/integration/test_talk_replies.py` (new), `test_talk.py`.
Produces: `CommentOut.reply_to: UUID | None`, `.reactions: list[ReactionOut]`; `TalkOut.oldest: UUID | None`; `CommentIn.reply_to`; `PUT` and `DELETE /v1/entries/{id}/comments/{comment_id}/reaction -> list[ReactionOut]`.
- [ ] Tests: each role replies and reacts, a stranger gets 404; order; a reply to a reply is 422; a comment of another entry is 409; deleted meanwhile is 409; one reaction each; paging with activity, without gaps; the number of queries doesn't grow. See them fail.
- [ ] Implement. Run; commit.

### Task 3: who hears
Files: `app/services/bell.py`, `app/services/new_talk.py`; tests `test_bell_replies.py` (new), `test_new_talk.py`.
- [ ] Tests: every line of the design's table, once each; nobody about themselves; settings; lost access; the number on the bell equals the lines; reactions on the owner's own comments in the marks, on others' not. See them fail.
- [ ] Implement. Run; commit.

### Task 4: the download
Files: `app/services/export/{contents,coverage,csv_files,page_to_read}.py`, `templates/open_this.html`; their tests.
Produces: `CommentX.reply_to`, `CommentX.reactions: list[CommentReactionX]`, `csv/comment_reactions.csv`.
- [ ] Tests: replies under their comment on the page, reactions in all three. See them fail. Implement; commit.

### Task 5: the comment area
Files: `apps/web/src/components/{EntryTalk,CommentBox,ReactionPicker}.tsx`, `lib/api.ts`, `lib/talk.ts`, `globals.css`; tests `EntryTalkReplies.test.tsx` (new), the old ones unchanged where they can be.
- [ ] Move the box and the picker out first; the old tests stay green. Commit.
- [ ] Tests for replies, reactions, the question before deleting, both boxes, a notice's link. See them fail. Implement; commit.

### Task 6: words and notes
Files: `lib/talk.ts` (bell), `lib/privacyPage.ts` (moves `PRIVACY_VERSION`), `lib/aiPage.ts`, `design/02-data-model.md`, `design/07-notifications.md`, tracker row 166.
- [ ] Tests for the notices' words and links; the pages. Commit.

### Task 7: checks
- [ ] `e2e/replies.spec.ts`: two people under one comment at 360 px, Feed and entry, by keyboard, axe.
- [ ] Look at it in light and dark, 320 px and 1000 px.
- [ ] One review of the whole branch; fixes with a failing test first.
- [ ] GitHub's checks; `make test-all`; the dev stack check; Andrew's yes; release; two accounts on the live site, removed afterwards.
