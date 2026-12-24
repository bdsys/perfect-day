# Diary notifications in the bell: new drafts (tracker row 128)

Status: **built with the choices marked "call"; Andrew can change any of them.**

"Andrew" marks what he decided. "Call" marks what Claude filled in.

## Why

The diary writes a draft from a calendar event, and nobody sees it until the parent opens that diary, looks, and publishes. Row 100 put "Draft (3)" and a card on the diary's own page, so it only helps someone who already went there. The bell is on every page.

Andrew, 2026-12-20: "Have the notification bell system show more stuff. We can call these 'diary notifications' or something in the profile setting for enable/disable. The first thing I want to add is for the notification bell to show when a new draft is ready to review. We can also add an auto-publish has been done when we get that feature built as another example."

## Goals

1. **A line in the bell when drafts are new to you** (Andrew): "1 new draft to look at in Nora's Diary", "3 new drafts to look at in Nora's Diary".
   - **One line per diary, not per draft** (call). A scan can write ten at once. The line carries the number and the time of the newest, and counts as one on the bell, as reactions to one entry do.
   - Tapping it opens the page to review that diary's drafts (Andrew, 2026-12-24; at first it opened the Draft list).
2. **One rule for "new", shared with row 100** (call). The number in the bell is the number in "Draft (3)". New = a draft you didn't make by hand, that the AI finished or someone else made since you last opened that diary's Draft list. A rewrite you asked for yourself isn't news, and a draft still being written waits until it is done.
3. **What clears it:**
   - Opening that diary's Draft list removes the line, wherever it was opened from (call; the tracker row's Verify line asks for it). The bell's number follows at once.
   - Opening the bell clears the bell's number and leaves the line, as for every other line (call). The drafts still need a look.
   - Publishing or deleting the drafts, the AI starting one again, or losing access removes the line or lowers its number by itself. Nothing is stored per notice.
4. **Who:** the diary's owner, and its editors. **Never a viewer**, who never sees drafts (Andrew, row 100). Decided on the server at each read, by the role the person has now: someone removed, changed to "Can view", or whose owner's plan no longer allows editors gets no line and no number.
5. **A switch** (Andrew): Profile → Notices → **"Diary notifications"** (Andrew's working name, kept: call), on by default (call). Off hides these lines and their part of the bell's number. "Draft (3)" and the card on the diary's page stay: they are the page saying what is on it (call).
6. **The last 30 days** (call, the bell's own rule): the line goes when its newest draft has been news for 30 days. Until then the number counts older unseen drafts too, so it always matches "Draft (3)".

## Non-goals

- "An entry was published automatically" (Andrew's second example). There is no automatic publishing yet. It fits as another `kind` with an `entry_id`, behind the same switch.
- Email or phone notices about drafts (`design/07-notifications.md`). When they are built they use the same rule.
- Notices about drafts that failed, or that weren't written because the month's AI drafts ran out.
- Changing what the weekly round-up counts. It says "drafts waiting", made that week, seen or not: a different question with its own agreed wording (row 127).
- Changing the bell while a page stays open. It updates on a page change or on coming back to the tab, as today.

## Anti-goals

- A bell that rings ten times for one scan, or again for the same drafts.
- A number in the bell that differs from the one on the diary's page.
- A viewer learning that a draft exists.

## Constraints

- The bell and the header's summary take a fixed number of queries, however many diaries there are: one more each.
- The header asks on most page changes, so the rule must stay cheap. `llm_generations` had no index by entry; this adds one.
- A line names the diary and a number. Never a draft's title or text. It is shown only inside the app.
- Nothing new is stored but the switch, a column on the account that goes with it. The times come from row 100's `diary_draft_views`, which go with the diary and with the account.
- The release before this one runs on the new schema, so going back needs no downgrade.

## Approaches

**Where the rule lives (call).**
- **One SQL rule in a shared service, used by the diary page's count and by the bell: chosen.** They can't drift apart.
- A copy in the bell. Smaller change now, two rules later, and email and phone would make four.

**How the notice is made (call).**
- **Worked out on each read, as the bell already does: chosen.** Clean-up is free: a published, deleted or revoked draft is gone from the answer.
- A row per person in the unused `notifications` table when the AI finishes. It needs clean-up in each of those cases, grouping, and a second idea of "seen". Phone notices can still write there later.

**One line per diary, or per draft (call).**
- **Per diary: chosen.** A backfill of a year is one line.
- Per draft: a direct link to each, but it would fill the bell's 50 lines and push out what the family said.

## Weighed against the core goal

- **Less effort for the parent: serves it.** They learn from any page that the diary wrote something, and one tap brings them to it. The cost is one more switch, on by default.
- **The family sees it: serves it.** A draft the parent notices is a draft that gets published.
- **Private:** unchanged. Only people who can already open the drafts are told they exist.
- **True:** unchanged. The parent still reads each draft before the family does.

## Promise to families

**Doesn't touch it.** Nothing goes to a third party, the AI gets nothing new, and nobody sees anything they couldn't see before. The "What we do with AI" page stays as it is.

## Verify

- A new AI draft makes a line for the owner and for an editor, and never for a viewer, a removed member, or an editor whose owner isn't on Family.
- Three new drafts in one diary are one line saying 3, count as one on the bell, and match "Draft (3)".
- The switch off hides the line and its count, and leaves comments and reactions alone.
- Opening the bell clears the number and keeps the line. A later draft brings the number back.
- Opening the Draft list, from the line, the card or the button, removes the line for that person only.
- A bell with many diaries costs as many queries as with one.
- Deleting the diary, or the account, leaves nothing behind.
- At 360 px wide, in light and dark, nothing sticks out.
