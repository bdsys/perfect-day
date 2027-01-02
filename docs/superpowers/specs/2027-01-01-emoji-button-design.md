# An emoji button for comments and entries (row 168)

Status: agreed with Andrew on 2026-12-31 ("a button that inserts into the text field") and put into the 2027-01-01 run ("fit the emoji work in there too please"). The open points were Claude's to settle; they are listed below so he can change them.

## Why

Emoji already work everywhere: typed or pasted, they are saved and read back unchanged. A phone's keyboard has them. On a computer people have to know a shortcut. Core goal: a small help for whoever writes on a computer, kept out of the way of everybody else.

## What it does

A button with a smiling face, by the box for a comment or a reply (before GIF), and by an entry's title and text while editing. It opens a list with a search box. Picking one puts it where the cursor was, or over the text that was selected, closes the list and puts the cursor after it. If the box was never used, the emoji goes at the end. Escape closes the list.

## Settled by Claude

| Question | Answer | Why |
|---|---|---|
| Ours or a package? | `frimousse` 0.4, exact version | See Approaches |
| Which emoji, and search | All of Unicode 18, searched by English words; those this computer can't draw are left out | The package does it |
| Skin tones | A button in the list; it starts at yellow each time | Families differ; remembering it can come later |
| Recently used | Not now | The package has none, and the search is quick |
| On phones | No button where the only pointer is a finger | Their keyboard has emoji, and the comment row is narrow |
| After a pick | The list closes | As the GIF list does |
| Keyboard and screen readers | Arrow keys and Enter in the list; the button says "Add an emoji" and whether it is open | The package does the list |
| The list or its code can't be loaded | "Emoji could not be loaded." with a Try again button; the page and what was typed stay | Never an endless "Loading…", and never a lost text |

## Approaches

1. **`frimousse` (chosen).** MIT, no dependencies, about 10 KB packed, made for React 19. Made by Liveblocks for their own comments product, three maintainers on npm, 2.3 million downloads a week, last release 2026-09-21. Young: since March 2025.
2. **`emoji-picker-element`.** MIT-like (Apache 2.0), since 2020, released this week, but one maintainer, and a web component with styles of its own to fit into React.
3. **`emoji-mart`.** The best known, but no release since April 2024.
4. **Our own.** No package, but search, arrow keys, skin tones and leaving out what a computer can't draw would all be ours to keep.

Checked on 2027-01-01 at registry.npmjs.org and in the published 0.4.0 package.

## Families' data

Not touched, and nothing is loaded from another company. Left to itself the package fetches its list from `cdn.jsdelivr.net`, which would see the internet address of whoever opens it. So the list (emojibase-data 18.0.0, MIT) ships with the app under `/emoji/`, made by `apps/web/scripts/update-emoji.mjs`, which refuses a file whose checksum is not the expected one. The package keeps a copy of the list in the browser's storage; it holds no words anybody typed. A browser test checks that opening the list asks no other server. `/ai` and `/privacy` stay true as they are.

## Left out

More kinds of reactions; an emoji button in invitations, wish lists and the contact form.

## How to check

On a computer: pick one in the middle of a comment, a reply, a title and a text; it lands at the cursor, and is there after saving. On a phone: no button.
