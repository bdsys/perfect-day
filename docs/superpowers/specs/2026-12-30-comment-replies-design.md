# Replies to comments, and reactions on them (row 166)

Status: **approved by Andrew, 2026-12-30; live since 2026-12-31 (#378).**

**Why.** Andrew, 2026-12-30: "Can you add comment reactions and comments on comments to the backlog?", then "go ahead and start 166". Today people can react to an entry and comment on it, but can't answer one comment or react to it, so an answer lands at the end, away from what it answers.

**Decided by Andrew (2026-12-30)**
- Replies go one level deep "for now". Longer conversation: direct messages, row 167.
- Deleting a comment also deletes its replies.
- The bell tells the comment's writer about reactions and replies, and the entry's owner about replies.

## What people see

    [M]  Mary
         She looks so happy!
         ❤️ You and Grandpa Joe
         2 h   React   Reply   Delete

         [J]  Grandpa Joe
              She really does. Where is this?
              1 h   React

         [A]  Andrew
              At the lake, by the big swing.
              5 min   React   Delete

- **React** offers the same five as on an entry, one for each person; tapping it again takes it back. Names are shown as under an entry.
- **Reply** opens a box under that comment, with @ names and a GIF like any comment. One box is open at a time, and what was typed in the other stays.
- Replies are under their comment, the oldest first. They have no Reply of their own: the one under the comment adds to the same conversation.
- The same on the entry's page and in the Feed.
- **Deleting a comment that has replies says so first:** "Delete this comment and its 3 replies? This cannot be undone."
- **A notice opens the entry at that comment**, also when it is among the earlier ones that aren't shown yet.

## Rules
- Whoever can see and write comments on an entry can do both, tagged friends too. On every plan.
- A comment's writer and the diary's owner can delete it, as today. Its replies go with it, whoever wrote them. The same when the writer deletes their account: their comments are erased, and so are the replies under them.
- A reply sent while its comment is being deleted is refused: "That comment was deleted, so your reply was not sent." The text stays in the box.
- A reply counts as a comment: in "3 comments", in the owner's marks for new comments (row 155) and in the weekly email. A new reply stays marked as new until it has been on screen.
- A reaction on a comment is news to its writer only. For a diary's owner that is their own comments, and it then also counts as "1 new reaction" in the marks.
- Changing a reaction is not news again.

**Who the bell tells about a reply**

| Who | What it says |
|---|---|
| The writer of the comment | "Joe replied to your comment on 'At the lake'" |
| The entry's owner | "Joe replied to a comment on 'At the lake'" |
| Others who replied under the same comment (Claude's addition; Andrew: yes) | "Joe also replied to a comment on 'At the lake'" |
| Somebody mentioned with @ | as today |

Without the third line, Joe asks "Where is this?" under Mary's comment, Andrew answers, and Joe never hears of it. Somebody who only wrote another comment on the entry is not told about replies. The settings stay two: "Comments and replies" and "Reactions".

## Approaches
1. **A reply is a comment that names the comment it answers. Picked.** One new column. @ names, GIFs, who may see it, limits, deleting, the weekly email and restores work as they do for comments.
2. A table of its own for replies. Every one of those would have to be built and kept right twice.
3. Replies without a place of their own, as "@Mary …" at the end. Nothing to build, but it's what people can do now.

Reactions on comments get their own small table, as the ones on entries have.

## What else has to follow
- **"Download my data":** replies under their comment and the reactions on comments, in "Open this.html", JSON and CSV. A test already fails when a new column or table is forgotten.
- **Restores** must not bring back a deleted comment, its replies or a reaction taken back.
- **A page still open from before the release** shows replies as ordinary comments.
- **Privacy pages:** `/privacy` and `/ai` say today that people can react to entries and comment on them. They will also say: you can reply and react to a comment, and replies are deleted with the comment they are under, or with its writer's account.

## Goal and promise
Serves "a diary his family can see privately": they answer each other where it was said. Costs the parent nothing: no setting and no step. **Promise to families:** touched only in the words above. The same people see the same things, nothing goes to a third party, and none of it is ever sent to the AI.

## Not now
Replies to replies, editing a comment, muting a conversation, marks for people who aren't the owner, direct messages (row 167).

## How it is checked
- Tests first: who may reply and react (owner, editor, viewer, tagged friend; a stranger gets the same answer as today), each line of the table above, deleting with replies, the deleted-meanwhile reply, counts and marks, a restore, the download.
- Browser tests: two people talking under one comment, on a phone's width, in the Feed and on the entry; by keyboard, and with an accessibility check.
- `make test-all`, the dev stack check, GitHub's checks; after the release, two test accounts on the live site, removed afterwards.
