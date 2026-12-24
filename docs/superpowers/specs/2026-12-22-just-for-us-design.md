# "Just for us" entries: design (WORK IN PROGRESS, first notes)

Approved by Andrew 2026-12-22: a parent can publish an entry that only the diary's owner and
editors see; the default stays "everyone"; everyone else sees no trace of it.
House style to follow when finishing this: `2026-12-18-feed-and-comments-design.md`.

## Where the work stands

Built and committed on `feat/just-for-us`: API, migration 0067 (down_revision 0052), web, tests.
Run so far, one file at a time: the two new unit files; Jest for the audience, entry page, Feed,
diary page, FeedCard, EntryTalk and agentMarkdown files; tsc and eslint. All passed.
NOT run: every integration test, the migration, the browser test, the full suites, mypy.

Next steps:

1. Run mypy (through heavy.sh) and a few unit files the change touches (test_llm_modes,
   test_worker_imports_smoke, test_email_no_diary_contents).
2. Run `_readers` from `tests/unit/test_entry_reads_go_through_the_rule.py` against each open
   branch's `apps/api/app` (git archive), to list what each must add to `NO_NEED` or change.
3. Finish this document (inventory with file:line, web included) and write the plan in
   `docs/superpowers/plans/2026-12-22-just-for-us.md`.
4. Review the whole diff, merge origin/main, push, open a DRAFT PR (no build is waiting on it).
5. When CI is green, once: `gh workflow run e2e.yml --ref feat/just-for-us`. If CI fails only on
   Docker Hub's pull limit, report it and don't rerun. Then the final report.

## Decisions (all "call" unless marked)

- A third status, `just_us`, not a yes/no mark: code that asks for `published` then hides a
  private entry instead of showing it, also in branches not merged yet.
- One rule, `apps/api/app/services/entry_access.py`. A 404 comes before any 403, so a refusal
  never says that an entry exists.
- Two guards: a unit test that lists every function reading entries, and an integration test
  that asks every GET endpoint before and after a private entry is added.
- Publish takes `audience`, default everyone, and never changes an entry that is already
  published, so a page left open can't show a private entry. `PUT /entries/{id}/audience`
  changes it later. Opening is news to the family (published now); closing sends nothing.
- No Unpublish on a private entry (409): a draft forgets who it was for. Trash and restore keep it.
- Comments and reactions stay attached, hidden with the entry, and are shown when it is opened;
  the confirm says so. Counts and notices are worked out on read, so they follow by themselves.
- An editor who becomes a viewer, or whose owner's plan stops allowing editors, loses these
  entries (their own too, except photos they uploaded) and gets them back with the role.
  Someone made editor sees them all; the Sharing page says so. A hand-over gives them all too.
- They are in an acting editor's Feed, tagged. Sending photos is off, and links already sent
  stop while the entry is private; photos someone already took can't be recalled.
- Photo answers carry `Cache-Control: private, no-store`. A page left open checks again when
  the person comes back to it.
- Nothing new goes to the AI. The admin panel still lists titles: it is the operator's.
- Before rolling the app back past this release, run the downgrade: it makes these entries
  drafts, never published. The old release would show one to a viewer who has its address.

## Lines the open PRs need (read from the branches on 2026-12-23; finish with step 2)

- #240 On This Day: `for_feed` follows `feed_conditions`. `for_diary` and `_a_month_ago` ask for
  `published`, so they are safe as they are.
- #293 phone notices: `claim` follows `new_entries`. In `people_with_news`, change
  `Entry.status == "published"` to `Entry.status.in_(FINISHED)`, or editors miss notices.
- #248 late photos: follows `feed_conditions`.
- #290 saved copy: already goes through `_readable_photo`.
- #253 review page: `PublishIn` gets both `version` and `audience`; `publish_entry` keeps both
  the version check and `_lock_status`. Its `only_draft` check already works.
- #251 viewer details: keep `finished_for(uid)` in the round-up's comment count.
- #295 child age: `set_audience` must pass `diary` to `_entry_out_from_orm`.
- Find entries (`feat/search-entries`, no PR): in `findable` use `seen_by(role)`;
  `FoundEntry.status` must allow `just_us`.

## Questions for Andrew (nothing waits on them)

1. When a private entry is shared with everyone later, should the comments you two wrote on it
   show too? Built as yes, with a warning first.
2. Should "Send photos" be off on a private entry? Built as yes.
