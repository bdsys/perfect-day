# GIFs in comments (row 149)

Status: **waiting for Andrew to pick a way.** Nothing is built. "Andrew" marks what he decided on 2026-12-28; "call" marks what Claude filled in.

## Why

Andrew: "Add the ability to comment a GIF on an entry." And: "No the GIFs doesn't need an off switch. It's just pulling in silly gifs. We aren't sending user data anywhere."

**Against the goal (`design/00-vision.md`):** it makes answering an entry more fun for the family. Point 3 (private) is what the choice below is about.

## What we found on 2026-12-28

The plan was that our server searches and fetches the GIFs, so a GIF company sees search words and nothing about the family. **Both companies forbid that today**, and the third is gone:

- **GIPHY:** "Do not proxy requests to GIPHY, either API calls or media URL loads." and "Do not cache API responses or media URLs or cache or store copies of GIPHY's media assets." ([best practices](https://developers.giphy.com/docs/api/best-practices/)). The price of a production key is discussed by email ([API page](https://developers.giphy.com/docs/api/)). Its API terms could not be opened (403), so they were not read.
- **KLIPY:** "Do not route requests through partner-operated servers, proxies, CDNs, or other intermediaries" without "prior written approval from KLIPY" ([integration requirements](https://docs.klipy.com/integration-requirements)). The API is described as free. It can put ads among the results; whether they can be turned off is not stated on the pages read.
- **Tenor (Google):** its API closed on June 30, 2026 ([9to5Google](https://9to5google.com/2026/06/30/google-tenor-api-gif-updates/)).

So "we aren't sending user data anywhere" is true only with permission, or without a GIF company.

## Ways to do it

| | What the family gets | What leaves Perfect Day | Needs |
|---|---|---|---|
| **A. Ask KLIPY for written permission (recommended)** | Search millions of GIFs | Search words, from our server. Not who, nor their internet address | Andrew to send a request; the answer may be no or slow |
| **B. Our own set** | A few hundred animated emoji, such as Google's Noto set, found by name. Not film scenes or memes | Nothing | A line of credit (the artwork is CC BY 4.0; to be confirmed on its own page before building) |
| **C. Straight from the GIF company** | Search millions of GIFs, at once | Every person who searches, **and everyone who opens an entry with a GIF**, connects to the company: internet address, browser, which GIF, when. Maybe ads | An update of the AI and privacy pages, and by our promise a way to turn it off |

**Recommended: A, and B if the answer is no.** A is the only one with real GIF search that keeps what Andrew said true. C is what most apps do, but a grandparent reading an entry would be connecting to an advertising company without choosing to.

## The same in every way (call)

- A **GIF** button beside the comment box opens a search with the pictures under it; one tap sends the GIF, with or without words.
- A GIF is a comment: same people see it, same delete rule, same bell line, same limit on how many.
- The strictest content filter, and no results until something is searched.
- It has a description for screen readers, and stays still for people whose device asks for less motion, with a tap to play.
- Never sent to the AI, a log line, telemetry or an email.
- If the source is down or a GIF is gone, the comment says "GIF not available" and the rest works.

## Verify

- `make test-all`, the dev stack check, then on the live site with two test accounts at phone and desktop size.
- For A and B: a browser test that reads an entry with a GIF and fails if any request goes to an address that isn't ours.
- For A: the written permission is saved, with its date, before the release.
