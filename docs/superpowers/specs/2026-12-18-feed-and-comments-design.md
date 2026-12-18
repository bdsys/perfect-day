# Feed, reactions, comments and the bell (tracker rows 121 and 122)

Status: **waiting for Andrew's approval.**

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## Why

The core goal (`design/00-vision.md`): the family sees the diary, privately, "like Facebook but not out in the open since it's kids". Today a person opens the app, picks a diary, then picks an entry. There is no place where new entries simply appear, and no way for the family to answer.

Andrew: a feed "where you can see entries and photos of diaries of other people sharing with you"; "if you're a grandparent and you just want to see entries then it makes more sense to land on feeds asap"; owners land on their diaries because "that way people are encouraged to make more content".

Two releases, in this order:

1. **Row 121:** Feed, unseen counter, landing, Diaries page with access levels.
2. **Row 122:** reactions, comments, the bell and its two settings.

## Goals: row 121

1. **Feed page** (`/feed`). Published entries from diaries other people share with you. Your own diaries are not in it (Andrew).
   - **Card, "the whole story"** (Andrew, mockup A): owner's picture, diary name, owner's name and the day the entry is about; a "New" tag when it is new to you; photos to swipe; title; the story. A long story stops after a few lines and "Read more" opens the rest in place.
   - **Order** (call): most recently published first. An old day published today is at the top. Older entries load as you go.
   - **Nothing shared with you** (Andrew): a short explanation of how sharing works (they tap Share and enter your email; they send you the link; you open it and sign in), that only invited people can see a diary, and a button to share your own diary. Someone who owns several picks one on the Diaries page; someone who owns none sees no button (call).
   - Diaries are shared with you but nothing is published yet (call): "No entries yet. New ones will show up here."
2. **Landing** (Andrew). Own at least one diary: Diaries. Own none but have one shared with you: Feed. Neither: Diaries, as today (call). This applies to `/`, to signing in without a destination, and to the header logo. A link that names a destination (an invite, an entry) still goes there.
3. **Header** (Andrew, mockup). "Feed" with the counter, and "Diaries", on every signed-in page. Pages that show a back link ("← Diaries") show it on its own line under the header, because a phone has no room for both (call).
4. **Counter and what "new" means** (Andrew): anything new to that person, within reason. Someone who just joined, or hasn't been in for a while, gets the last 7 days as new, not the whole history.
   - New = published after you last saw that diary's entries, and within the last 7 days. Not new if you published it or made it by hand yourself (an editor) (call).
   - Opening the Feed sets the counter to zero. The "New" tags stay until you leave the page. Opening one diary clears only that diary's count. (Shown to Andrew, no changes.)
   - Older entries are still in the Feed. They are only not counted.
   - An entry unpublished and published again counts as new again (call).
   - The counter shows "9+" above 9 (call).
5. **Diaries page** (Andrew, mockup A): two headed sections, "Your diaries" and "Shared with you".
   - Yours: name, "You own this", the people count, the read-only note where it applies. The time zone and scan line goes away; both stay in the diary's settings. New diary, Photos and Deleted diaries stay with this section.
   - Shared: the owner's picture, "Shared by …", **Can view** or **Can edit**, and "2 new entries".
   - Access is what the person can do now. An editor whose owner is not on Family sees "Can view".
   - Someone with only shared diaries sees only that section, plus today's small "Want a diary of your own?" link. Guest-photo banners and deletion notices keep working as they do now.
6. **Name clash:** the account menu's "Shared with you" (`/shared`, photos people sent you) becomes "Photos sent to you", in the menu and as the page's title.

## Goals: row 122

1. **Reactions** (Andrew, mockup): 👍 Like, ❤️ Love, 😂 Laugh, 😢 Cry, 🎉 Yay. One per person per entry; pick another to change it, the same one to take it back. The card shows who reacted. Reactions are on entries, not on comments.
2. **Comments** (Andrew, mockup): open in place in the Feed and on the entry's own page. Oldest first, one flat list. No editing and no threads. People delete their own; the diary's owner deletes any. Up to 2,000 characters, plain text (call).
3. **Who can:** everyone in the diary, viewers included, and the owner, on every plan. Published entries only.
4. **Who sees:** everyone in the diary, with the writer's name (Andrew: "sharing the diary is a private enough gesture"). Under the comment box: "Everyone in [diary] can see comments and who wrote them."
5. **Names:** someone without a display name is asked "What should the family call you?" before their first reaction or comment; the answer becomes their display name. **No member ever sees another member's email address** this way. If a name is missing later, the app shows "Someone" (call).
6. **The bell** (Andrew), in the header of every signed-in page, with a count of new notices.
   - The diary's owner is told about every comment and reaction on their entries. Someone who commented on an entry is told about later comments on it. Nobody is told about their own actions.
   - Lines: "Ana commented on 'Swings at Maple Park'", "Ana also commented on …", "Joe and Leo reacted ❤️ 😂 to …". Reactions to one entry are one line. No comment text in the list (call).
   - Opening the bell clears its count. Tapping a line opens the entry at its comments. The list covers the last 30 days (call).
7. **Counts on your own diaries:** "2 new comments" and "1 reaction" on the diary's card; opening the diary clears them. Entries in the diary's list show their own counts.
8. **Two settings on the Profile page** (Andrew): **Comments and replies**, and **Reactions**. Both on by default. Off means no notices of that kind in the bell and no "new" counts of that kind on the Diaries page. The comments and reactions themselves still show on the entry (call).

## Non-goals

- Email or phone notifications (sharing project 2).
- Muting a diary in the Feed. Reactions on comments, threads, editing, mentions, photos in comments.
- A list of who is in a diary, for anyone but its owner. Names appear only when someone reacts or comments.
- Your own entries in your own Feed.

## Anti-goals

- A grandparent having to understand diaries, roles or settings before seeing an entry.
- Anyone outside a diary, or removed from it, seeing an entry, comment, name or notice from it.
- A comment looking like part of the entry, which the family trusts to be true to the source data.
- Comment text reaching the AI, the logs or a third party.

## Constraints

- The Feed shows published entries only, also to editors. No drafts, AI badge, event count, source events or exact coordinates.
- Access is checked when the Feed, a comment list or the bell is read, with the same rules as opening the diary. Someone outside the diary gets the same 404 as today.
- **Profile pictures become visible to others.** Today only you can load your own picture. Row 121 shows the owner's picture to people in their diary; row 122 shows a commenter's to everyone in that diary. Only to people who share a live diary with them, and through the app, never by a public address.
- **Deleting:** a comment or reaction goes with its entry, its diary, and its writer's account (CLAUDE.md, cascade). While an entry is unpublished or in the trash, its comments are hidden, and they come back with it.
- Someone who leaves or is removed: their comments stay until the owner deletes them or their account is deleted (call). A diary handed to a new owner keeps its comments, and the new owner can delete any.
- A read-only diary (over the plan's limit) can still be read, reacted to and commented on (call).
- Comments are shown as plain text, and the number one person can post in a minute is limited.
- Phones first: header, cards and bell fit a 360-pixel-wide screen, in light and dark.
- The server is small (8 GB, shared): one page of the Feed takes a fixed number of queries, however many diaries there are, and loads photos at screen size only as they come into view.

## Approaches

**Where notices live (Andrew chose A, the bell).**
- **A. A bell in the header: chosen.** One list for every diary. Costs one more thing in the header.
- B. A strip at the top of the Feed and Diaries pages. Nothing new in the header, but notices are split over two pages and push the entries down.

**How the Feed is built (call).**
- **Read it from the diaries a person can open right now: chosen.** Removing someone takes effect at once, and there is nothing to clean up.
- Keep a copy per person, filled when an entry is published. Faster with thousands of followers, which a family diary doesn't have, and every removal, unpublish and delete must also fix the copies.

**How the bell is built (call; differs from what Claude first told Andrew).**
- **Work it out from the comments and reactions themselves, plus when the person last opened the bell: chosen.** A deleted comment, a reaction taken back or a removed person disappears from the bell by itself.
- Write a row per person into the unused `notifications` table. It was made for email and phone delivery, so it would need new kinds, grouping, and clean-up in every case above. When email and phone notifications are built, they can write to it at the moment a comment is posted; nothing here blocks that.

**Layouts (Andrew chose from mockups, 2026-12-18).** Feed: the whole story, over one photo with two lines, and over a compact list. Diaries page: two sections, over a switch.

## Weighed against the core goal

- **Family sees it:** the main gain. Entries appear without hunting for them, and a grandparent lands on them.
- **Less parent effort:** nothing new to do. The parent hears back from the family.
- **Private:** still only invited people. The cost: people in a diary can learn each other's names and pictures, when they choose to react or comment.
- **True:** entries don't change. Comments are clearly from people.

## Promise to families

**Touches it.** Nothing goes to a third party and the AI gets nothing new, so no off switch is needed. What other members can see does change, so the `/ai` page says so before each release ships, and its date moves:
- Row 121: people you share a diary with see your profile picture next to it.
- Row 122: everyone in a diary sees who reacted and commented, with their name and picture; comments and reactions are never sent to the AI.

The date moving does not ask anyone to agree again.

## Docs to change with the build

`design/02-data-model.md`, `design/03-api-surface.md` (reactions and comments are no longer non-goals), `design/07-notifications.md` (the bell), `design/08-security-privacy.md` (pictures, names, deletion), `COMPETITION.md`, the 2026-11-20 sharing design (its "Comments or reactions" non-goal points here), tracker rows 121 and 122. As Andrew prefers, architecture and design pages change after it works locally and in production.

## How we'll know it works

**Row 121**
- An owner lands on Diaries. A person with only shared diaries lands on Feed. An invite link still opens its diary.
- A published entry raises the counter for members and not for its owner; opening the Feed clears it. An entry published 8 days ago is in the Feed and not counted, for a new member too.
- Publishing an entry about an old day puts it at the top.
- A draft never appears, for an editor either. Removing a member empties that diary from their Feed on the next load.
- Moving the owner off Family changes "Can edit" to "Can view".
- Someone who shares no diary with a person can't load their picture.

**Row 122**
- A viewer reacts and comments; another member sees both with the name; an outsider gets a 404.
- The writer and the owner can delete a comment; another member can't.
- The owner's bell and card count go up, and clear. An earlier commenter's bell goes up on a later comment. Nobody's goes up for their own.
- Each setting turned off stops its notices and counts, and leaves the other alone.
- Someone without a display name is asked for one, and no response to a member holds another member's email address.
- Deleting an account, an entry or a diary leaves no comment or reaction behind. A hand-over keeps them.
- No AI prompt and no log line contains comment text.

**Both:** `make test-all`, then the dev-stack check, CI, a database backup before the deploy, and Andrew's phone check in light and dark (Safari included).

## Left to the builder

Tables, endpoints and names; paging; how the header learns its counts without slowing each page; swipe details; exact wording beyond what is quoted; test layout; the order of work inside each release.

The mockups are on Andrew's computer, not in git: `.superpowers/brainstorm/2330-1797635894/content/` in the main checkout.
