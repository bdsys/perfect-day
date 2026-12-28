# Tagging friends in entries (row 148)

Status: approved by Andrew, 2026-12-28.

Andrew, 2026-12-28: "I want to be able to tag PD users in entries. This will automatically expose that entry to the user if they don't have the diary shared to them. It'll show up in the bell and in their feed."

"(call)" marks a choice of mine that Andrew hasn't confirmed.

## What Andrew decided

- A tag opens **one published entry with its photos and all its comments**, those from before the tag too. Never the diary. Taking the tag off closes the entry again.
- **Two ways to tag:** a "With" line on the entry, and typing @ in the text.
- **Removing a friend ends everything you shared with them**, unless you choose to let them keep it.
- It is an exception to point 3 of the core goal (only people invited to the diary see anything).

## Goal

- **Serves** "the family sees it": the friend who was there gets that one day, without being let into a child's whole diary.
- **Serves** "almost no effort": two taps, or @ while writing.
- **Costs** "private and deliberate": someone outside the diary sees an entry, and what family wrote under it. So only a deliberate pick opens an entry, everyone who can read it sees who is tagged, and it can be undone.
- **Not in this:** tagging people who aren't on Perfect Day, tagging faces in photos, suggestions of whom to tag, @ in comments, email or phone notices about tags.

## What you see

**The "With" line**, under the entry's title, for everyone who can read the entry:

    Beach day
    With Kate and Sam                    [Tag someone]

- **Tag someone** opens your friends as buttons, the ones you tagged lately first. A tap adds one, another tap takes one off.
- It is there on drafts as well. **A draft opens nothing**; the tag starts to work when the entry is published for everyone. "Just for us" opens nothing either.
- **Nobody publishes to somebody they weren't shown:** a tag the other parent adds meanwhile stops Publish, and the page shows the draft as it is now.
- The line that says who will see an entry names them: "Grandma and Mom will see this, and so will Kate, who is tagged."

**Typing @ in the text**, while editing an entry:

    We built a castle with @ka
                           +--------+
                           | Kate   |
                           +--------+

- After "@" and a letter, friends whose names match show just above the text, and stay in view however long it is (under it, a phone's keyboard hid them). Picking one writes "Kate" in the text, without the @, and puts Kate on the "With" line. The tag is saved with the text; Cancel drops both.
- **Only the "With" line opens the entry.** Changing or deleting the name in the text never opens or closes anything. (call: it takes away the one danger of typing tags)
- An @ that isn't picked from the list stays plain text.

**The friend:**

- **Bell:** "Andrew tagged you in Beach day", once the entry is published. It leads to the entry. Someone already in the diary gets the line too.
- **The diary's owner:** when an editor tags somebody from outside the diary, the owner's bell says "Uma tagged Kate in Beach day", at once and also on a draft. (Added while building, 2026-12-28: the approved design didn't tell the owner, and Andrew was told of that.)
- **Feed:** the entry is there, placed by when it was opened to them, so an old entry tagged today isn't buried. (call)
- **The entry page** shows the words, photos, place, weather, reactions and comments, and later changes to them. They can react, comment and save photos, as a viewer can.
- **Left out for them** (call): the child's age, the diary's name, and every way on to the rest of the diary.
- **Remove my tag** takes them off, and closes the entry for them.

**By the comment box**, for everyone, when somebody outside the diary is tagged: "Kate, who is tagged, sees the comments too."

## Rules

- **Who can tag** (call): the owner and anyone who can edit the diary, each from their own friends with a name. Viewers can't.
- **Who can take a tag off** (call): the owner, anyone who can edit, and the tagged person.
- **At most 10 people per entry** (call). Tagged friends don't count toward the plan's people per diary (Free: 3).
- **What ends a tag:**
  - Removing a friend: in every diary you keep, whoever tagged them, and the tags you made in other diaries. "Let Kate keep Emma's Diary" becomes "Let Kate keep what you've shared", and covers both.
  - Being removed from a diary, or leaving it: all their tags in it. (call: otherwise "removed" would leave entries open)
  - Deleting the entry, the diary or the account.
- **What pauses it:** the entry going back to draft or "Just for us", and the diary or the account being in the trash.
- **Copies stay:** saved photos can't be taken back, and "Tag someone" says so the first time, as the Sharing page does.
- **A new owner** of the diary finds the tags as they were, and can take them off.

## Ways to build it

- **A stored tag per entry and person (picked).** One row that every read checks, so taking it off works at the next read.
- **The tag as part of the text** ("@Kate" is the tag). One thing fewer to store, but editing a sentence would open or close the entry, and an AI rewrite could drop or add a person.
- **A copy in the friend's account**, as for sent photos. It couldn't be taken back, and corrections and comments wouldn't reach them.

## How it is built

- **Table `entry_tags`** (the next free migration): entry, person, who tagged, when, and when the person saw it. One row per entry and person.
- **One rule for reading.** `services/entry_access.py` stays the only place that says who sees an entry. Today everything asks "which role in the diary?"; a tagged person has none. They get their own read of one entry, with an allow list like `viewer_entry.py`, so a field added later is hidden from them until someone decides otherwise. The diary itself keeps answering 404.
- **The places that must know the rule:** the entry, its photos and their saved copies, reactions and comments, the feed and its counts, the bell, and profile pictures beside comments. Everything else stays closed: the diary, search, "On this day", special days, last looked, wish lists, the photo inbox, the round-up email and phone notices.
- **Restoring a backup** doesn't bring back a tag that was taken off (a kind in `services/taken_back.py`).

## Promise to families

This changes who can see an entry, so these pages change in the same release:

- `/ai`, "Who can see a diary?": "Only you and the people you invite" gains "and a friend you tag in an entry sees that one entry, with its photos and comments."
- `/ai`, "Who can see reactions and comments?": "Nobody outside the diary sees any of it" is no longer true, and says who does.
- `/privacy`, § Friends: tags, and what ends them.
- `design/00-vision.md`, point 3: the exception, next to the two that are there.

**AI:** the "With" line is never sent. A name in the text goes where the text goes: when somebody asks the AI for a new version of their own writing, it is sent that writing, as today.

**No new company** receives anything.

## How we'll know it works

- **Nothing else opens.** A test signs in as a tagged friend and asks every address of the API about the diary, its other entries, their photos and a "Just for us" entry: each answers as for a stranger. A new address fails the test until it is listed.
- **It closes.** Each way a tag can end: the entry, its photos and its comments are a 404 at the next request.
- **Both ways of tagging**, in a browser at phone and desktop size: tag, publish, bell, feed, comment, remove.
- **On the live site**, with two test accounts, then deleted. A restore drill for a removed tag.
