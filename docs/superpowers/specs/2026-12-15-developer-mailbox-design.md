# Contact the developers: a mailbox in the admin panel (tracker row 111)

Status: design approved by Andrew 2026-12-15. Came out of row 95's design: the "What we do with AI" page needs a way for families to reach us.

## Intent

Andrew, 2026-12-15: "Let's give the admin page a mailbox. Users can submit a form from their authenticated session 'to the developers'. These will show up in a new mailbox featue in the admin portal. If we keep it contained to PD then it's a win-win for everyone." And: "Give a 'callback email' so we can reach out to people. I don't want to make a two-way communications tool within PD." And: "Replies will always come from pd@bdsys.net."

No personal address goes on a public page; families ask questions, or tell us what they think of a change announced on the "What we do with AI" page (row 95), inside Perfect Day.

## Goals

- Signed-in families send a message to the developers, with a callback email.
- The admin panel has a Mailbox where messages are read and marked done.
- Andrew replies by email, from pd@bdsys.net, outside Perfect Day.

## Non-goals

- Replies inside Perfect Day; any conversation thread (Andrew: no two-way tool).
- Messages from signed-out visitors.
- Perfect Day sending email.

## Anti-goals

- Messages reaching the AI or anyone outside the admin panel.

## Approaches

On replies, three were weighed: reply inside the app; no replies; reply by email. Andrew chose email, outside Perfect Day, with a callback address on the form.

## Promise to families

Does not send data anywhere new: messages stay in Perfect Day. The callback email leaves Perfect Day only when the family is answered, from pd@bdsys.net, to the address the family typed for that purpose.

## Design

- **Form** ("Contact the developers"), signed-in only: a message box (up to 5,000 characters, Claude's call) and a callback email, filled in with the account's email and editable. Linked from the "What we do with AI" page, the site footer (shown to signed-in users) and the profile page. After sending: "Sent. We'll reply by email from pd@bdsys.net." The form says the callback email is used only to reply to that message.
- **API:** `POST /v1/developer-messages` (path is the builder's call): signed in; checks the email's form; at most 3 messages per account per day (Andrew, 2026-12-15: "Let's move the limit from 5 to 3"; was 5, Claude's call), 429 past that.
- **Data:** a table of messages: id, user (deleted with the account, so the message and callback email go with it), callback email, text, sent at, done at.
- **Admin panel:**
  - A **Mailbox** page in the top menu: open messages newest first, each with the sender's account (link to the Users page), when, the text, the callback email as a `mailto:` link, and a "Done" button. Done messages move to a second list and stay.
  - The home page shows "N new messages" until each is marked done.
- **Never:** sent to the AI, in logs (log only the message id and length), or shown to any user.

## Verify

- A signed-in user sends a message; it appears on the Mailbox page with the callback email; the home page counts it; "Done" moves it and lowers the count.
- A signed-out request is refused (401); the 4th message in a day gets 429.
- Account deletion removes the user's messages.
- The message text is not in the API's logs.

## Left to the builder

Paths, page layout, the migration number.
