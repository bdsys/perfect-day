# Who can see this: one list for each entry, and one for the diary (row 152)

Status: **waiting for Andrew's OK.** He chose way A on 2026-12-28.

## Why

Andrew, 2026-12-28: "a visibility helper to show what's visible to whom would be nice", and "if tags make an entry visible to someone who can't see an entire diary then we need a way to revoke that and make it obvious."

Today the answer is spread over the "With" line, a sentence under the buttons and a note under the comments, and nowhere can a parent see everything one person from outside can open. This serves point 3 of `design/00-vision.md`, private and deliberate. It costs one more line on an entry.

## Ways considered

- **A (chosen).** A list on each entry, and one on the diary's Share page of everybody from outside.
- **B.** Only on each entry: smaller, but finding what Kate can open means opening every entry.
- **C.** "See it as Kate": reassuring, but neither lists people nor removes them.

## On an entry

A line under the title for the owner and editors: **"Who can see this: 4 people, 1 from outside the diary"**. It opens a list:

1. **In the diary.** The owner sees names, and who can edit; "Manage sharing" leads to the Share page. An editor sees the owner's name and how many others: only the owner sees who is in a diary (today's rule).
2. **From outside the diary: this entry only.** Everybody tagged who isn't in the diary, and who tagged them, with **Remove** beside each. It asks first: "Kate will no longer be able to open this entry. Anything they saved stays with them."
3. **Were sent photos from this entry.** Who, and how many photos: they have their own copies, which can't be taken back. A link nobody has opened yet is listed too, with "Turn off".

- **The number** counts everybody who can open the entry now, you included. People who were only sent photos are not in it.
- **A draft** says "Only you and the people who can edit this diary", then who will see it once it is published for everyone. **"Just for us"** says the same; somebody tagged is listed as "can't see it now".
- The sentence and the "Make it just for us" / "Share with everyone" button move from under the entry's buttons into this list. A draft's "Just for us" box stays beside Publish.
- "Change who is tagged", after deleting a comment, opens this list.
- People who only read the diary, and tagged friends, don't get the line. They still see the "With" line.

## On the diary's Share page (the owner)

A section under "People": **"From outside the diary"**. "Kate: 3 entries", which opens to those entries by title and date, each with Remove, and **Remove from all**. It includes entries editors tagged them in. A tag in a draft or a "Just for us" entry is listed with "can't see it now", because publishing would open it.

Removing somebody here only takes off tags. It doesn't remove the friend, and it says so.

## Left out

- Hiding an entry from one person in the diary. Andrew didn't ask for it.
- Wish lists, invitations and "send me photos" pages: whoever has the link can open those, so there is no list of people to show. The section says so in one line and leads to them.

## Calls made here

- An editor may Remove somebody the owner tagged, as on the "With" line today.
- The person removed isn't told.
- The line is always there for the owner and editors, also when nobody is from outside, so that its absence never needs explaining.

## Privacy

Shows nobody anything new: the owner already sees members and tags, and an editor's view keeps today's limits. No emails, no new company, no AI: **the promise to families isn't touched.** `/privacy` § Friends gets one sentence on where to take access back. No database change.

## Verify

- For an entry in each state, the list equals who can really open it: a test asks the server as every person, and compares.
- Remove closes the entry at once to a friend who has it open; "Remove from all" closes all of them and no other diary's.
- An editor gets no name they don't get today. A reader and a tagged friend get 404 for both lists.
- On a phone: the line, the list and Remove can be reached with a thumb, and a long name doesn't push the button off the screen.
