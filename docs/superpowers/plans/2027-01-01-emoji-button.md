# Emoji button Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:test-driven-development. Steps use checkbox syntax.

**Goal:** pick an emoji with the mouse, and it lands at the cursor.

**Spec:** `docs/superpowers/specs/2027-01-01-emoji-button-design.md`

## Global Constraints

- `frimousse` at exactly 0.4.0. `emojibaseUrl` is always set to `/emoji`; nothing from another host.
- The list's code loads when it is first opened (`next/dynamic`), not with the page.
- Copy: "Add an emoji", "Search emoji", "No emoji found.", "Loading…", "Emoji could not be loaded. Try again."

## Review Focus

- Picking with text selected, in the middle of a word, and next to an "@" name that was picked.
- A title never focused: the emoji goes at the end.
- An emoji that would take a comment over 2,000 characters.
- The list doesn't load.
- The GIF list and the emoji list are not open at once.

### Task 1: the list ships with the app

`apps/web/scripts/update-emoji.mjs` (new), `apps/web/public/emoji/en/{data,messages}.json` and `apps/web/public/emoji/LICENSE` (made by it), `package.json`, `package-lock.json`. The script downloads emojibase-data 18.0.0, checks SHA-256 and writes the files.

### Task 2: putting it at the cursor

`apps/web/src/lib/insertText.ts`: `insertText(text, start, end, piece) -> { text, caret }`. `apps/web/src/components/useEmojiButton.tsx`: `useEmojiButton(box: RefObject<HTMLInputElement | HTMLTextAreaElement | null>, value, onChange) -> { button, list, close }`. `apps/web/src/components/EmojiList.tsx`: the package's parts. `MentionBox` takes an optional `boxRef`. Tests: the unit, and the hook in a small form with the package replaced by two plain buttons, because jsdom has no layout for it to draw in.

### Task 3: the three places

`CommentBox`, the entry page's title and body, `globals.css`. Tests: a comment keeps its picked names after an emoji goes in; opening one list closes the other; the title and the body each get their own.

### Task 4: a real browser

`apps/web/e2e/emoji.spec.ts`: search, pick by mouse and by keyboard in the middle of a comment, save, read back; no request leaves our hosts; with a touch-only phone there is no button.
