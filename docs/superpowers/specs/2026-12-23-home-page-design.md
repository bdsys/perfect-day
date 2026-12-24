# Public home page

**Status: live since 2026-12-23** (PR #278). Andrew approved the design, wrote the headline, and approved the screenshots. Tracker row 35 (Google wants a public home page), row 137 (it moves to a Cloudflare Worker with the new domain).

## Why

- A parent who has never heard of Perfect Day can see what it is. Today `/` sends every visitor to the sign-in page.
- Google asks for a home page that is public, describes the app and links to the privacy policy.
- Serves goal 2 in `design/00-vision.md` (other parents). Costs the first goal nothing: people who are signed in still go straight to their diary.

## Decided by Andrew (2026-12-23)

- A marketing page, on the NUC for now, in its own folder in the current web app.
- It must be able to move to a Cloudflare Worker later. Static, no database.
- "Create an account" and "Sign in" are both offered.
- Google's name and logo check waits for the new domain.

## Approaches

| | For | Against |
|---|---|---|
| **Own folder in the web app (picked)** | Nothing new to run on the NUC; one deploy; signed-in people still go to their diary | Moving means putting the folder in a small project first |
| A separate site now | Moves without changes | Another thing to run, route and deploy on the NUC; can't tell who is signed in |

## The page

Words below are the page's words. Each claim was taken from the page `/` already serves to AI readers (`agentMarkdown.ts`), `/ai`, `/privacy` and `/plans`. The page never says "nobody else can read it": `/ai` says the people who run Perfect Day can read entry text.

1. **Top:** the rainbow and "Perfect Day". On the right, "Sign in".
2. **Headline:** "Your best days, automatically recorded and sharable to your closest family and friends" (Andrew's words).
   Under it: "Perfect Day reads your Google Calendar and drafts a short diary entry about what you did. You add the photos, and the family you invite can read it."
   Buttons, side by side: **Create an account**, **Sign in**.
3. **An example entry,** marked "Example", about a made-up child, drawn in the app's own style, no photo of a real child:
   "**A morning at the zoo.** Saturday, June 6 · Partly cloudy, 64°F. Maya went to the zoo with Dad and Grandma this morning. They were there from 10 until noon."
4. **How it works:** (1) "Connect your Google Calendar. Perfect Day reads it and never changes it." (2) "Choose which events belong in the diary. A draft is written once the event is over." (3) "Read the draft, change what you like, add photos and publish. Nothing is published until you do."
5. **Private on purpose:** "Your diary is never public. You invite each person who reads it." "The AI never sees your photos." "The AI is told to use only the facts it's given, and not to make up feelings." "Your photos are encrypted before they're stored." Link: "What we do with AI".
6. **Price:** "Free for one diary, with 5 AI drafts a month. Paid plans are coming soon." Link: "See the plans".
7. **Footer:** today's footer, which has the AI page, the privacy policy and the terms.

Works on a phone, in light and dark, and without JavaScript for people who aren't signed in.

## So that it can move

- Everything on the page lives in one folder. It uses no sign-in, API or database code, and takes the app's address as a setting, so "Create an account" can later point at `app.<domain>`.
- One small piece stays behind in the web app: sending signed-in people from `/` to their diary.
- A test fails if the folder imports anything else from the app.
- On Cloudflare, plain static files are free and unlimited (<https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/>).

## Not included

Google's name and logo check, the new domain, visitor tracking beyond what the site has today, any new third party.

## Promise to families

Not touched: nothing new is collected or shared.

## Checks

- Web tests: the words, both buttons, the links, the import rule, and that a signed-in person goes to their diary.
- Browser tests on a phone and a desktop, light and dark, and with JavaScript off. Sign-out and `/` in the existing tests still work.
- Andrew sees screenshots before it ships. After the deploy: `/` answers 200 with the text in the HTML, signed out; Andrew's own `/` opens his diary.
