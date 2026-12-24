# Review the waiting drafts in one sitting

Status: **built with the choices marked "call"; Andrew can change any of them.**

"Andrew" marks what he decided. "Call" marks what Claude filled in.

## Why

The app writes the drafts, but publishing them is still a chore: open the diary, open a draft, scroll, Publish, go back, open the next. Ten drafts after a scan is about forty taps. A draft nobody publishes is a day the family never sees.

`design/00-vision.md` asks for "almost no effort from the parent who keeps the diary" and says every step the parent has to take is a cost. Reading is the one step that must stay: the public "What we do with AI" page promises "You read every draft before anyone else can" (`apps/web/src/lib/aiPage.ts`), and entries are always saved as drafts for human review (`CLAUDE.md`).

## Goals

1. **One page with every waiting draft, in full** (`/diaries/[diaryId]/review`), oldest day first (call). Date, title, photos, the whole story, the place and weather the family will see, and the "Verify before publishing" words right above the buttons.
2. **Three buttons under each** (call): **Publish**, **Edit**, **Not this one**.
   - Publish folds the draft into one line, "Published", with a link to it, and the next draft comes up under it.
   - Not this one moves it to the trash, as Delete does today, and leaves a line with **Undo**.
   - Edit opens the entry's own page with the text ready to change. Saving comes back to the same place in the list. Cancel stays on the entry, where its photos and place can be changed; the back link returns to the list.
3. **Who will see it, in one short line** above the buttons (call): the owner reads names ("Ana and Ben will see this."), an editor reads a number ("3 other people will see this."), and with nobody invited "Only you can see this."
4. **Never publish what the person hasn't read** (call). If the draft changed after the page loaded (a co-parent edited it, the AI rewrote it, a photo was added), Publish refuses, shows the new version and says so.
5. **A draft the AI is still writing** shows as such and turns into the draft when it is ready, without a reload.
6. **After the last one: "All caught up."** (call), and only after asking the server, so a draft that arrived meanwhile is shown instead.
7. **Opening the page counts as having seen the drafts**, the rule of tracker row 100: the diary's "new drafts" card and "Draft (3)" clear for that person.
8. **The ways in** are a "Review them" button in the diary page's "new drafts" card, and the same button above its Draft list (call). The card goes away once the drafts were seen, and the bell's "new drafts" line (row 128) opens the Draft list, so without the second button someone who came from the bell, or stopped halfway, would never find this page.

## Non-goals

- **"Publish all"** (call). It would publish drafts nobody read, which is what goal 4 and the promise on the AI page rule out.
- Editing in the list. The entry page already does it, with photos, place and dates.
- Undo for Publish. The line links to the entry, which has Unpublish.
- Reviewing drafts of several diaries at once.
- The same check on the entry page's own Publish button. The API accepts it from there too; see "Left for later".

## Anti-goals

- A tap that publishes something other than what was on the screen.
- A viewer learning that a draft exists.
- An editor learning who else is in the diary; anyone reading an email address here.
- The list jumping under the thumb, so that a tap meant for one draft lands on another.

## Constraints

- **Owners and editors only, on the server.** A viewer, an editor whose owner's plan no longer allows editors, and a stranger all get the same 404.
- A diary over its plan's limit is read-only: the drafts can be read, and Publish and Not this one are off (Undo would be refused).
- Nothing new is stored. No migration, and nothing to add to the deletion cascade.
- A fixed number of queries per page of 20 drafts, however many there are. Photos load only as they come near the screen: the server decrypts each one on request.
- No draft text, title or name in a log line or a web address.
- 360 px wide, light and dark, with today's styles.

## Approaches

**Knowing that a draft changed (call).**
- **A fingerprint of what is on the card, made by the server: chosen.** `review_version` covers the title, story, dates, photos, words to check and a waiting AI suggestion. The page sends it back with Publish; the server takes the entry's lock, reads the entry again, and answers 409 `draft_changed` when it differs.
- `updated_at`. It already exists, but weather and place updates move it (false alarms), and adding a photo doesn't (a miss).
- A version number column. Exact, but every writer (the page, the worker, the scan, guest photos) must remember to raise it, and it needs a migration.

The place and weather are left out of the fingerprint: the worker fills them in by itself shortly after a draft is made, and they aren't text.

**The AI writing at the same moment.** The worker read the entry, then wrote its text, without holding the entry in between, so text finished in the same instant as Publish could land on a published entry. It now holds the entry while it decides, as the page's own save does.

**When the AI finishes a draft whose text is already on the screen (call).** Swapping the text under a reader could publish words they never saw. The card keeps what they are reading and offers "Show the new version".

**A new list endpoint, or the existing one (call).**
- **New, `GET /v1/diaries/{id}/drafts`: chosen.** The diary's list answers a viewer with published entries, newest first. This one must refuse a viewer, run oldest first and say who will see the entry.
- A "draft, oldest first" option on the existing list. Less code, but one more rule in an endpoint three pages depend on.

**Photos: a grid or the Feed's swipe (call).**
- **The entry page's grid: chosen.** All photos are visible at once, so a wrong one is noticed before the family gets it.
- Swiping hides every photo but the first, which defeats the point of a review.

## Weighed against the core goal

- **Almost no effort: serves it.** Ten drafts take one tap to open, then one tap each.
- **The family sees it: serves it.** More drafts get published, and the page says who they go to.
- **Private: serves it.** The "who will see this" line is a check at the moment it matters. No one new sees anything.
- **True: serves it.** The words to check sit next to the button, and what is published is what was read.

## Promise to families

**Doesn't touch it.** Nothing goes to a third party, the AI gets nothing new, and no one new sees anything. The page keeps the sentence "You read every draft before anyone else can" true, so `/ai` does not change.

## How we'll know it works

- Three drafts show oldest day first, each in full. Publish one: one line remains, the family sees that entry and not the others.
- Not this one, then Undo: the draft is back as it was.
- Change a draft in a second window, then press Publish in the first: nothing is published and the new text is shown. The same with a photo added.
- Someone else published it first: Not this one doesn't remove it from the family.
- A viewer, an editor on a plan without editors, and a stranger get a 404 from the API.
- An editor's answer holds a number and no name; nobody's holds an email address.
- After opening the page, the diary's "new drafts" card is gone for that person and stays for the co-parent.
- A draft being written shows "AI is writing", then the draft.
- Photos below the screen aren't requested until scrolled near.

## Left for later

- The entry page's Publish doesn't send the fingerprint yet, so a page left open there can still publish text that changed. The API is ready for it.
- The bell's "new drafts" line (row 128) opens the Draft list, one tap away from this page. It could open this page directly.
