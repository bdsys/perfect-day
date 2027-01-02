# The Word Check Marks Names, Not Ordinary Words: Implementation Plan (row 169, step 1)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** "Verify before publishing" stops marking ordinary words that are capitalised only because they stand in a title or start a sentence.

**Architecture:** A word list shipped with the app says which words are ordinary. `_unsupported_words` skips such a word in a title or at a sentence start, and nowhere else. Words for people, number words and names that are also words are never "ordinary".

**Tech Stack:** Python 3.14, pytest. No new package, no migration, no web change.

**Spec:** `docs/superpowers/specs/2027-01-01-self-sharing-entries-design.md`, § The word check comes first

## Measured first (2027-01-01, production, counts only)

On the 11 waiting drafts, this rule takes 38 marked words to 7, and 11 marked drafts to 5. Of the 7: 4 number words, 2 in the middle of a sentence, 1 also a name. Whether each of the 31 cleared words was a false alarm was not checked; they are ordinary English words in a title or at a sentence start.

## Global Constraints

- **Source:** `en_US.txt`, release `rel-2026.02.25` of `en-wl/wordlist-diff` (SCOWL), sha256 `4ff7e0b6d86763e1e042ffd746e94cdf4432618702deac303a1669e2a838db04`. Its licence asks that the copyright and permission notice go with every copy.
- Nothing is downloaded while the app runs or while the tests run.
- A word not on the list is marked, as today.
- Never log or print a marked word, a title or a text, in tests against production either.
- Memory: the list stays one string (about 0.8 MB). No set of 78,000 words in each process.
- The computer: one light job at a time, one test worker. Ask Andrew before the full local run, the push, the merge and the deploy.

## Review Focus

1. A contraction at a sentence start ("Didn't", "Didn’t" with a curly apostrophe): not marked. Today "Didn" is.
2. A name that is also a word ("River", "Willow", "Grace") in a title: marked.
3. A sentence start after an opening quote, or on a line with a "- " bullet: counts as a start.
4. The same word at a sentence start and in the middle of another sentence: still marked, for the second.
5. The list missing from the built image: the app must fail its tests, not quietly mark everything.

---

### Task 1: The list of ordinary words

**Files:**
- Create: `scripts/build_ordinary_words.py`, `apps/api/app/services/ordinary_words.txt` (made by it), `apps/api/app/services/ordinary_words.py`
- Test: `apps/api/tests/unit/test_ordinary_words.py`

**Interfaces:**
- Produces: `is_ordinary(word: str) -> bool`. Any capitals. True only for a word on the list that is not in `PEOPLE`, `NUMBERS` or `ALSO_NAMES` (three `frozenset[str]` in lowercase, same module).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("word", ["Morning", "adventure", "Splashing", "Didn't", "Didn’t"])
def test_ordinary(word): assert is_ordinary(word)

@pytest.mark.parametrize("word", ["Grandma", "Uncle", "Cousins", "Coach", "Friends"])   # people
@pytest.mark.parametrize("word", ["Two", "Three", "Dozen"])                             # numbers
@pytest.mark.parametrize("word", ["Grace", "Rose", "Will", "River", "Willow", "Sky"])   # names
@pytest.mark.parametrize("word", ["Disneyland", "Nandos", "Priya", "Didn", "", "#"])    # not on it
# one test function for each line above
def test_not_ordinary(word): assert not is_ordinary(word)

def test_the_notice_travels_with_the_list():
    text = LIST_FILE.read_text()
    assert "Copyright 2000-2026 by Kevin Atkinson" in text and "rel-2026.02.25" in text

def test_the_list_is_whole():
    assert 75_000 < sum(1 for l in LIST_FILE.read_text().splitlines() if l and l[0] != "#") < 85_000
```

- [ ] **Step 2: Run them.** `pytest tests/unit/test_ordinary_words.py -q` in `apps/api`. Expected: FAIL, no module `app.services.ordinary_words`.
- [ ] **Step 3: Write `scripts/build_ordinary_words.py <en_US.txt> <Copyright>`.** It refuses a file with another sha256. It keeps entries matching `[a-z]{3,}` or `[a-z]+'[a-z]+`, without possessives ending in `'s` and without any word the source also lists with a capital. Output: the notice (the part above `===`) and the release as `# ` lines, then one word a line, sorted.
- [ ] **Step 4: Run it** on the two files of the release, and commit its output.
- [ ] **Step 5: Write `ordinary_words.py`.** `LIST_FILE` is the path. The file is read once, on first use, into one string; a word is on it when `f"\n{word}\n" in text`. Lowercase the word and turn `’` into `'` first.
  - `PEOPLE`: family words with their plurals and short forms (mom, mum, dad, papa, nana, granny, grandpa, aunt, uncle, cousin, brother, sister, son, daughter, husband, wife, niece, nephew, baby, parent and the step-, god- and grand- forms), and friend, neighbor, neighbour, teacher, coach, doctor, nurse, babysitter, sitter, classmate, teammate, buddy.
  - `NUMBERS`: one to twenty, the tens to ninety, hundred, thousand, dozen.
  - `ALSO_NAMES`, names the source has only as words: ace, archer, belle, blaze, brook, chip, coral, destiny, harmony, jade, piper, river, sage, skip, sky, sunny, willow. Then read the list once for more first names of this kind, and add them.
- [ ] **Step 6: Run the tests.** Expected: all pass.
- [ ] **Step 7: Commit** `feat(api): a list of ordinary words for the word check (row 169)`.

### Task 2: The check uses it

**Files:**
- Modify: `apps/api/app/workers/llm.py` (`_unsupported_words`), `design/04-llm-integration.md` (§ Anti-hallucination)
- Test: `apps/api/tests/unit/test_llm_text_rules.py`, `apps/api/tests/unit/test_llm_validator.py`

**Interfaces:**
- Consumes: `is_ordinary(word: str) -> bool` from Task 1.
- Produces: `_unsupported_words` keeps its signature and return value.

- [ ] **Step 1: Write the failing tests** in `test_llm_text_rules.py`. Give the helper `_flagged` a `title: str = ""` argument. The source event is `{"summary": "Park"}` throughout.

| Test | Title | Body | Marked |
|---|---|---|---|
| ordinary title words | `Splashing Morning Adventure` | | none |
| ordinary sentence start | | `Lunch came next.` | none |
| after a quote, and a bullet | | `“Lunch came next.”` and `- Lunch came next.` | none |
| contraction, both apostrophes | | `Didn't stop.` and `Didn’t stop.` | none |
| invented name in a title | `Lunch With Priya` | | `Priya` |
| name that is also a word | `Morning With River` | | `River` |
| person in a title | `Lunch With Grandma` | | `Grandma` |
| number in a title | `Two Slides` | | `Two` |
| capital inside a sentence | | `We saw the Museum.` | `Museum` |
| start and middle | | `Museum day. We saw the Museum.` | `Museum`, once |

- [ ] **Step 2: Run them.** Expected: the first four rows and the last fail; the others pass already.
- [ ] **Step 3: Change `_unsupported_words`.** In the title, every position counts as a start. In the body, a start is the beginning of the text or a line, or after `.`, `!` or `?`, looking past an opening quote (`"`, `“`, `‘`, `'`) and a leading `- `. At a start, skip a word that `is_ordinary`; for a contraction, ask about the whole of it. `_SENTENCE_STARTERS` stays as it is.
- [ ] **Step 4: Change one old expectation:** `test_hybrid_checks_the_title_too` now expects `["Nandos"]`: "Lunch" is an ordinary word in a title.
- [ ] **Step 5: Run** `pytest tests/unit -q -k "llm or ordinary or flagged"`, then `make test-fast TEST_WORKERS=1`. Expected: all pass.
- [ ] **Step 6: Describe the rule** in `design/04-llm-integration.md` § Anti-hallucination: which words, which positions, the three exceptions, the source, and the cost (an invented ordinary word in a title isn't marked).
- [ ] **Step 7: Commit** `fix(api): the word check leaves ordinary title words alone (row 169)`.

### Task 3: Prove it, then release

- [ ] **Step 1:** Lint and types: `make lint`, `make typecheck`. Expected: clean.
- [ ] **Step 2:** Build the API image and run `is_ordinary("Morning")` in it. Expected: `True` (the list is in the image).
- [ ] **Step 3:** One fresh reviewer over the whole branch; fix what it finds.
- [ ] **Step 4:** With Andrew's yes: push, draft pull request "… (row 169)", GitHub's checks.
- [ ] **Step 5:** With Andrew's yes, and no other session testing: `make test-all`, then the dev stack check (`make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`).
- [ ] **Step 6:** With Andrew's yes: merge and deploy. Agree the moment with the other session first.
- [ ] **Step 7:** On production, read-only and counts only: apply the new rule to the stored marks. Expected: about 7 of 38 left, in about 5 of 11 drafts. The drafts themselves keep their marks until they are edited or written again.
- [ ] **Step 8:** After the next real drafts: how many of them are marked. Update backlog item 169, and report to Andrew before step 2 of the design is planned.
