# Entries that share themselves, set per rule (row 169)

Status: **approved by Andrew, 2027-01-01.** Step 1 is live; step 2 is being built.

"Andrew" marks what he decided. "Call" marks what Claude filled in; he can change any of them.

## Why

`design/00-vision.md`: a diary the parent barely touches, that the family actually sees. Today a draft waits until the parent reviews and publishes it, and the family sees nothing meanwhile.

Agreed on 2026-11-20 (`docs/handoff/2026-11-20-diary-sharing.md`, decision 4): each rule says *keep as draft*, *ask me to share*, or *share automatically after 24 hours, with a heads-up*. "Ask me" to begin with; the more careful setting wins when two rules match; entries written by hand never share themselves.

## What production showed (2027-01-01, counts only)

30 live entries were made by rules; 19 are published, 11 are waiting drafts.

- **None of the 30 has a photo that was added within 24 hours of the entry being made.** Google closed automatic access to photo libraries, so people add them by hand. Sharing after a plain 24 hours would have sent text only.
- **All 11 waiting drafts have words marked "Verify before publishing".** Of the 38 marked words, 24 are only in the title, 12 only at the start of a sentence, and 2 in the middle of a sentence. The check marks any capitalised word the calendar event doesn't have, so a title in capitals and ordinary sentence openings are marked too. That most are false alarms is likely, not proven: nobody read the words for this.

## Decided by Andrew, 2027-01-01

1. **An entry with no photo waits for one.** Adding a photo is the parent's OK.
2. **Each entry has its own 24 hours**, rather than everything going out once a day.

## What the parent sees

On each rule, for the owner (rules are the owner's):

```
When an entry from this rule is ready
( ) Keep as draft           No notices. It waits until you look.
(•) Ask me to share         You're told about the new draft. Nothing goes out without you.
( ) Share automatically     24 hours after a photo is added, unless you stop it.
                            Nobody checks that the story is true.
                            Read it when you add the photo.
```

When somebody adds a photo to a draft of an automatic rule, the story shows right there, with the time it will be shared and "Keep as draft" (Andrew, 2027-01-01). Adding the photo is the OK, and it may be the only time anybody reads the story before the family does. It is shown, not asked: no extra step.

On a draft whose clock runs, on the diary page, the review page and the entry:

```
Zoo with Grandma                  Draft · 3 photos
Shares with 2 people tomorrow at 4:10 PM
[ Share now ]  [ Keep as draft ]
```

On a draft of an automatic rule that isn't going out, one line says why: "Add a photo and this shares itself 24 hours later", or "Has words to check, so it waits for you".

**Very clear and obvious** (Andrew, 2027-01-01, because there is no phone notice yet): while a clock runs, a banner stands at the top of the diary list, the diary's page on every tab, and the Feed, for the owner and editors, until the entry goes out or is stopped:

```
'Zoo with Grandma' will be shared with 2 people tomorrow at 4:10 PM.
[ Read it ]  [ Keep as draft ]
```

The draft's own badge says "Shares itself tomorrow at 4:10 PM" in a colour of its own, instead of "Draft".

In the bell: "'Zoo with Grandma' will be shared tomorrow at 4:10 PM", and afterwards "'Zoo with Grandma' was shared with 2 people".

## Rules of behaviour

**When the clock starts.** As soon as all of these are true, and always for a full 24 hours:

- The entry was made by a rule, at least one rule that matched it still exists, and all of those say "share automatically". A rule that is off counts as "ask me" (call).
- It was made after the rule was set to automatic. **Drafts already waiting never share themselves** (Andrew was told; call).
- It is a draft with text the AI finished, and the AI isn't working on it. The plain list of events used when the AI fails doesn't count (call).
- It has a photo that the owner or an editor put there (call: editors can publish today). A guest's photo counts once one of them adds it to the entry.
- It has no marked words, and no AI suggestion waiting.
- Nobody from outside the diary is tagged. Publishing would open the entry to them, so it asks instead (call).
- None of its events is marked private in Google (call).
- The diary can be written to on the owner's plan, and somebody is in it to share with (call).

**What restarts the clock.** Any change to what a reader would see: title, text, date, photos or tags. This is the fingerprint the Publish button already compares (`review_version`), so the place and weather that arrive by themselves don't restart it.

**What stops it.**

- **"Keep as draft"** stops this entry for good. An editor can press it too.
- Any condition above that stops being true, such as changing the rule or removing the last photo. If it becomes true again, a new full 24 hours starts.
- Publishing it, "Just for us", or deleting it.
- **Unpublishing** an entry, however it was published: it never shares itself again.

**An email too** (Andrew, 2027-01-01: "Yeah ok sounds good"), for a parent who doesn't open the app in those 24 hours: one to each owner and editor, 15 minutes after the last change that started a clock, for all entries that started together. It says how many, when, and with how many people, never a title or a diary's name, because Resend keeps a copy. It can be turned off in Profile or from the email.

**What sharing does.** The same as pressing Publish for everyone. Family hear of it as of any new entry: the Feed, and a phone notice outside their quiet hours.

**Where the more careful setting wins:** keep as draft, then ask me, then automatic. "Ask me" is exactly what happens today. "Keep as draft" leaves the draft out of the bell and out of "Draft (3)".

## The word check comes first

Without this, almost nothing would share itself. It also helps every parent who reviews by hand.

- **Change:** a capitalised word is not marked when it is an ordinary English word and its capital is explained by its position, in a title or at the start of a sentence. Ordinary words come from a list shipped with the app.
- **Still marked:** any word not on that list; any capitalised word in the middle of a sentence; and, wherever they stand, words for people ("Grandma", "Uncle"), number words, and words that are also names ("Grace", "Rose").
- **Cost:** an invented ordinary word in a title is no longer marked. The same word in small letters inside a sentence isn't marked today either: the check has always looked for names.
- **Measure before the next step:** rerun it on the stored rule-made drafts, counts only, and report how many are still marked. If it is still most of them, stop and come back to Andrew.
- Drafts already marked keep their marks until they are written again or edited.
- **Measured 2027-01-01, before building:** the rule takes the 38 marked words to 7, and the 11 marked drafts to 5. The list is SCOWL's American one, release 2026.02.25. Names it has only as words ("River") are kept in a short list of our own. Plan: `docs/superpowers/plans/2027-01-01-word-check.md`.

## Goals, non-goals, anti-goals

- **Goal:** the parent adds photos and does nothing else; the family sees the entry a day later.
- **Not in this:** phone notices to the parent (below); adding photos automatically (row 150); sharing once a day; a waiting time people can choose.
- **Would make it a failure:** an entry going out that the parent stopped; one going out early; old drafts going out in a batch after a release, a restore or a rule change; a viewer learning that a draft exists.

## Approaches

**When an entry goes out (Andrew chose the first).**

- **Each entry has its own 24 hours: chosen.** Closest to what was agreed. Several entries can go out at different times of day.
- Once a day at a set time. Calmer, but the wait varies, and an entry that just misses a day waits for the next.

**An entry without a photo (Andrew chose the first).**

- **It waits for one: chosen.** Costs the parent the step of adding a photo.
- It goes out as text. No work, but no pictures, and nobody has looked at the words.

**How the clock works (call).**

- **A task every 5 minutes checks the conditions and compares the fingerprint: chosen.** No edit, photo or tag code has to remember to restart the clock, so a new way to change an entry can't skip it. The phone notices to family work this way. An entry goes out up to about 10 minutes late, never early.
- A message queued for 24 hours later. Every change would have to find and cancel it.

## For the builder

- New table `entry_self_shares`: the entry (deleted with it), the fingerprint, when it shares, when it was stopped and by whom, when it was shared. The rule's setting goes in `auto_creation_rules.options`, with the time it became automatic.
- Put the conditions in one function that returns the reason an entry waits. The task, the pages and the bell all use it.
- The task takes the entry's lock, checks every condition and the fingerprint again, and publishes through the same code as the button. `published_by_user_id` stays empty.
- A page shows the stored time only if the fingerprint still matches. Otherwise it says "24 hours after the last change".
- "Keep as draft" and "Share now" answer clearly when the entry went out a moment before.
- **After a restore from a backup**, every draft made by a rule is marked as stopped, whether its clock was running or not, and asks instead. A stop pressed after the backup was made would otherwise be lost, also when the clock itself started after it.
- The bell lines sit behind the "Diary notifications" switch; the line on the draft itself always shows.
- The data export lists every table and column; decide the new ones there. Logs hold ids and reasons, never a title.
- **When row 150 adds photos automatically, those must not start the clock** without a new decision by Andrew: nobody has given an OK then. Row 150's design must say so.

## What this needs from the shared phone notice (rows 100 and 140)

Designed separately. This design needs only: **who**, the owner and editors, never a viewer; **when**, once as the clock starts, several together as one, outside quiet hours; **what it may say**, that an entry will be shared and when, without a title or a name. Until it exists, a parent who doesn't open the app misses the heads-up. Adding the photo was their OK.

## Against the core goal

- **Less effort:** serves it. No review and no Publish button.
- **The family sees it:** the point of it.
- **Private:** the same people as Publish, never anyone outside the diary.
- **True:** the cost. An entry can go out without anybody having read it. The word check finds names, not every mistake: "we fed the ducks" is never marked, and no marked words doesn't mean true. So the rule says it, and the story shows when the photo is added. Kept small by: off until the owner chooses it, a photo first, marked words hold it back, and 24 hours to stop it.
- **Planted calendar text:** `design/THREATMODEL.md` accepts that an invitation from a stranger could steer a draft, because a person reviews it. That no longer holds for these entries. The same four limits apply; the threat model is updated in the same release.

## Promise to families

Touched: an entry can be read by family before the parent has read it. Nothing new goes to a third party and the setting is off to begin with, so nobody is asked to agree again (call).

Corrected in the same release:

- `/ai`: "Nothing is published until you publish it" and "You read every draft before anyone else can" (`apps/web/src/lib/aiPage.ts`), and its date. `/privacy` is checked too.
- The home page and the text for agents: "nothing is published until you do" (`HomePage.tsx`, `agentMarkdown.ts`).
- `CLAUDE.md`, `README.md`, `design/04-llm-integration.md`, `design/06-scan-worker.md`, `design/07-notifications.md` and `design/THREATMODEL.md`, where they say a person always reviews first.

## Order

1. **The word check**, alone. Measure, and report to Andrew.
2. **The setting, the clock, the bell lines and the pages**, in one release.
3. **The phone notice**, with rows 100 and 140.

## Verify

- **Word check:** tests that an invented name is still marked in a title, at the start of a sentence and inside one; that ordinary title words aren't; and the before and after counts on production.
- **Each of the three settings** with test accounts, and two rules that disagree: the careful one wins.
- **Each condition alone** holds an entry back, with its reason shown.
- **The clock:** with a test clock, not sent at 23 h 59 min, sent after 24 h; an edit, a photo or a tag restarts it; the weather arriving doesn't.
- **Stopping:** an entry kept as draft, unpublished, or changed in the same moment as the task runs is not shared.
- **No batch:** old drafts stay when a rule is switched to automatic; after a practice restore nothing goes out by itself.
- **The story when adding a photo:** shown from every way to add one (upload, Google Photos, a guest's photo, one sent by a friend), with the time and "Keep as draft".
- **Viewers** see no trace of a draft, its time or its bell line.
- **The pages:** tests for the new wording, and a search that no text still promises a review of every entry.
- **Live:** one entry in a test diary with a second test account goes out after 24 hours, and the second account gets it once.
