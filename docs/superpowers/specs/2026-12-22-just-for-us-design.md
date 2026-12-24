# "Just for us" entries

Status: **the feature is approved by Andrew 2026-12-22; built on `feat/just-for-us`, waiting for review.**

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## Why

A published entry is seen by everyone in the diary. Some days are worth writing down but not for the grandparents: an illness before anyone has been told, a hard week, a worry. Today the only private place is a draft, and a draft is unfinished: it can't be commented on, the AI may rewrite it, and it sits in the list of things to do.

## Goals

1. **Publish just for us** (Andrew). A parent can publish an entry that only the diary's owner and editors see. The default stays "everyone".
2. **No trace** (Andrew). Everyone else can't tell it exists: not from a list, a count, a notice, an email, a photo's own address, a link, or an answer that differs from the one for an entry that was never there.
3. **No extra work for the usual case.** Publish is still one tap and means everyone.
4. **Changing your mind** works both ways, at any time (call).

## Non-goals

- Choosing people one by one, or groups ("only Grandma"). Two choices: everyone, or us.
- A setting per diary, or remembering the last choice (call): a remembered "us" would quietly hide entries the family is waiting for.
- Hiding an entry from an editor, or from the diary's owner.

## Anti-goals

- A viewer who works out that something is being kept from them. That hurts more than not having the feature.
- An entry the parents believe the family sees, and nobody does. So the page always says who can see an entry, and private ones carry a label.

## Constraints

- One missed check leaks a private entry, and many branches being built add new places that read entries.
- A deploy can be rolled back by one release, without its migration.

## Approaches

| | What happens where the feature was forgotten |
|---|---|
| A yes/no mark on a published entry | The entry **shows**. Every one of today's `status == "published"` checks, and those being written in other branches, would be a leak until changed |
| **A third status, `just_us`** (chosen, call) | The entry **is hidden**. Code that asks for `published` doesn't find it |
| A separate table of private entries | Hidden too, but photos, comments, the AI, trash and hand-over would all need a second path |

## The rule

`apps/api/app/services/entry_access.py`, used by every read that answers a person:

| Status | Who may know it exists |
|---|---|
| `draft`, `just_us` | the owner, and editors who can edit now |
| `published` | everyone in the diary |

- "Can edit now" is the role a person has at this moment (`effective_role`, `may_edit_diary`): an editor whose owner's plan has no editors is a viewer. An unknown role sees least.
- **404 before 403.** "You may not do that" is only said about an entry the person can see.
- `published` and `just_us` together are "finished": they can be reacted to and commented on, and the AI never writes over them.

**Two tests keep it true:**

1. `tests/unit/test_entry_reads_go_through_the_rule.py` reads the code. Every function that queries entries, their photos, comments or reactions must use the rule, or be named in the test with the reason it needn't. Run against `main` as it was, it names exactly the ten functions that had their own copy of the check.
2. `tests/integration/test_just_us_leaves_no_trace.py` asks the running API everything a person can ask, before and after a private entry with a photo, comments and a reaction is added: every GET endpoint the app has, plus the Sunday email. For a viewer, a downgraded editor, a stranger and someone signed out, every answer must be the same. It also sends every endpoint about an entry a request, and each must answer 404. A second test asks the same questions about a published entry and expects them to notice it.

## Decisions (all "call")

**Publishing.** `POST /entries/{id}/publish` takes `audience` (`everyone`, the default, or `us`). It only acts on a draft: an entry already published comes back unchanged, so the other parent's page, still showing Publish, can't open a private entry to everyone. `PUT /entries/{id}/audience` changes a published one.

**From everyone to us.** Gone for everyone else at once, with its photos, comments, reactions, notices and counts; nothing is sent. What someone has already seen, saved or been emailed can't be taken back, and the question before it says so.

**From us to everyone.** News to the family, as if published now: top of the Feed, counted as new. Its comments and reactions are shown too, including what the parents wrote meanwhile; the question before it and the line under the comment box say so.

**Comments and reactions** stay attached and hidden with the entry. A viewer's own comment is hidden from them too: showing it would show the entry. Counts and notices are worked out on every read, so they go and come back by themselves.

**No Unpublish on a private entry** (409). A draft doesn't remember who it was for, and the next Publish would show it to everyone. It leaves by "Share with everyone" or Delete. The trash gives it back private.

**An editor made viewer, or whose owner's plan stops allowing editors,** loses private entries, their own too, as they lose drafts today; they come back with the role. They keep photos they uploaded themselves. Nothing opens to anyone meanwhile.

**Someone made editor** sees all private entries and drafts, old ones too. The Sharing page now says so. **A hand-over** gives the new owner everything; the choice now says so.

**In an editor's Feed** private entries appear, labelled. In the Sunday email the parents' line counts comments on them.

**Send photos** is hidden and refused (409). Links already sent stop while the entry is private, take no place on the plan, and work again within their week if it opens. Photos someone already took stay theirs.

**Already loaded pages.** The entry page, the Feed and a diary's list look again when the person comes back to the tab, and take away what is gone. The Feed looks at the newest 30, a diary's list at the newest 20; older ones go at the next load. Photo answers now say `Cache-Control: private, no-store`, so the browser asks again each time.

**The AI** gets nothing new. Rule suggestions keep using events behind entries published for everyone. The local-model comparison leaves private entries out.

**The admin panel** still lists entry titles, private ones too: it is for the person who runs Perfect Day, on the home network, and `/ai` already says they can read entries.

**On every plan.** Privacy isn't something to pay for. Free diaries have no editors, so there "us" is the owner.

## What it looks like

- On a draft, under the buttons: a small unticked box, **Just for us**. Ticked, a line says "Only you and the people who can edit this diary will see it." and the button reads **Publish just for us**.
- After publishing, the same place says who can see it, with one button:
  - "Everyone in this diary can see this entry." **Make it just for us**
  - "Only you and the people who can edit this diary can see this entry." **Share with everyone**
- Both ask first:
  - "Make this just for us? People who can only view this diary won't see it any more, or its photos and comments. Some of them may have seen it already."
  - "Share this with everyone in the diary? They will see the entry, its photos and all its comments."
- The label **Just for us** replaces "published" on the entry, in the diary's list (under Published) and in an editor's Feed.
- Viewers see none of this.

## Every place that reads or reveals an entry

File and line on `main` at ac41f536, under `apps/api/app/` unless said otherwise. "Rule" means it now goes through `entry_access.py`.

### Answers to a person

| Place | What it could give away | Now |
|---|---|---|
| `routers/v1/entries.py:334` `_get_entry_or_404`: the entry, edit, publish, audience, suggestion, unpublish, delete, regenerate, attach and detach photos, Google Photos import, always-rule | the entry; a 403 said "it exists" before the draft check | rule, 404 first |
| `routers/v1/entries.py:491` list | the entry, its counts; the page cursor accepted hidden ids | rule for both |
| `routers/v1/entries.py:775` restore | 403 for anything in the trash | 404 for viewers |
| `routers/v1/entries.py:407` trash | everything deleted | owner only, unchanged |
| `routers/v1/entries.py:444` AI status, `:467` drafts seen | drafts being written | empty for viewers, unchanged |
| `services/feed.py:21` `feed_conditions`: Feed, its counter, "new" ids (`:60`), a diary's new count (`:67`), the round-up | entry, count | rule |
| `routers/v1/talk.py:49`: reactions and comments, read and write | names, words | rule |
| `services/bell.py:68` `_readable`: notices (`:116`), the bell's number (`:199`), the owner's card counts (`:239`) | title, who said something | rule |
| `services/new_drafts.py:41` draft notices | how many drafts | acting editors only, unchanged |
| `routers/v1/people.py:30` profile picture | that the person commented somewhere | rule |
| `routers/v1/photos.py:153` `_readable_photo`: a photo at its own address, every size | the photo | rule; answers not kept |
| `routers/v1/photo_shares.py:42` send, list links | 403 said "it exists"; the photos | rule; 409 while private |
| `routers/v1/photo_shares.py:114` turn a link off | 403 said the link exists | 404 for viewers |
| `services/photo_shares.py:223` `share_live`: the public `/s/` page (`:296`) and taking the photos (`:310`) | photos, to anyone with the link | dead while private |
| `services/photo_shares.py:88` links left on the plan | a number, to editors | private ones not counted |
| `routers/v1/photo_imports.py:110,225` | through `_get_entry_or_404` | rule |
| `routers/v1/rules.py:201`, `routers/v1/calendar_events.py:103,135`, `services/rule_suggestions.py:110` | | owner only, unchanged |
| `services/guest_photos.py:600`, `services/photo_shares.py:462`, `services/photo_inbox.py` | | acting editors only, or no entry data; unchanged |
| `routers/v1/sharing.py` invitation preview, `routers/v1/public.py`, party and photo-request pages | diary name only, no entry | unchanged |
| `routers/v1/scan.py` runs | how many drafts a scan made, not how they were published | unchanged (#251 closes it to viewers) |

### Email

| Place | Now |
|---|---|
| `services/email/roundup.py:222` new entries and photos | the Feed's rule |
| the same, comment count | rule. It also counted comments on entries taken back to draft, which nobody can open; no longer |
| Other emails (confirm, reset, deletion) | no entries in them |

### Background work, which tells nobody

`workers/llm.py:650,693,963,970` treated "not published" as "a draft the AI may write in"; now both finished statuses are safe from it. `workers/tasks.py:572`, `workers/event_changes.py:57,69`, `workers/twins.py`, `services/ai_catch_up.py:52` ask for `draft`, so they leave private entries alone. Hand-over, deletion, weather and places work on every entry whatever its status. The full list with reasons is `NO_NEED` in the guard test.

### Admin

`admin/action_routes.py:372` (titles), `services/admin_ops.py`, `services/llm_compare.py:48` (now leaves them out), `admin/sender.py:128` (counts them as published; it lost them otherwise).

### Web (`apps/web/src/`)

| Place | Now |
|---|---|
| `app/entries/[entryId]/page.tsx:146` load, `:435` label, `:681` Send photos, `:704` comments, `:756` buttons | label, no Send photos, comments shown to those who see it, looks again on return |
| `app/diaries/[diaryId]/page.tsx:47` label, `:147` list, `:177` older | label, looks again on return, starts again if the last entry shown is gone |
| `app/feed/page.tsx:63,112`, `components/FeedCard.tsx` | label for editors, looks again on return |
| `components/EntryTalk.tsx:282` "Everyone in … can see comments" | says who really can |
| `components/Bell.tsx:28`, `lib/feed-summary.tsx:53`, `app/diaries/page.tsx:59,84` | show what the API answers; asked again on return or when opened |
| `lib/usePhotoBlob.ts:19`, the full-screen view | pictures live in memory and go with the page |
| Link previews, sitemap, the copies for AI readers | never held entries |
| Service worker, browser storage | there are none for entries |

## Weighed against the core goal

Serves "private and deliberate", and gets more days written down: a hard day no longer has to wait as a draft. Costs one small box under Publish. The danger is a family that sees less than the parents think; the default, the label and the line under each entry are there for that.

## Promise to families

Touched lightly: fewer people see something, nobody new does, and nothing new leaves Perfect Day. `/ai` says who sees such an entry and its comments. `AI_TERMS_VERSION` is 2026-12-23, the day of this change; if it ships on a later day, move it in both files.

## Release and rolling back

Migration 0067 allows the status and covers it in the Feed's index. **Before rolling the app back past this release, run its downgrade.** It makes private entries drafts, never published. Without it the old release would show a private entry to a viewer who still has its address, and the AI could write over it.

## Docs to change after it works

`design/02-data-model.md` (status), `design/03-api-surface.md` (audience endpoint, 404 first), `design/THREATMODEL.md:119` (photo rule), `design/08-security-privacy.md`, `deploy/nuc-ops.md` § rolling back (the line above).

## How we'll know it works

- The two guard tests, and `tests/integration/test_just_us.py`: publish, both directions, trash, stale pages, Feed, bell, photos, sent links, round-up, downgraded editor.
- `e2e/just-for-us.spec.ts` on a 360 px screen: Grandma finds nothing; then it is news; then it goes from her open page.
- After deploy, with a throwaway diary and two test accounts: publish one just for us, and ask as the viewer for `/v1/feed`, `/v1/diaries/{id}/entries`, `/v1/entries/{id}` and the photo's address. Nothing, 404, 404.

## Questions for Andrew (nothing waits on them)

1. When you share a private entry with everyone later, should the comments the two of you wrote on it show too? Built as yes, with a clear question first.
2. "Send photos" is switched off on a private entry. Is that right? Built as yes.
