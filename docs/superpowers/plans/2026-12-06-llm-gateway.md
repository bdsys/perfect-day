# Local AI First Through the Gateway (row 28) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When an admin-panel switch is on, every AI call tries Andrew's LiteLLM gateway (laptop models only) before Anthropic and Gemini; the switch ships off and nothing changes until it is flipped.

**Architecture:** A new `GatewayProvider` (OpenAI-style HTTP via `httpx`) joins the existing provider list in front of Anthropic and Gemini, through one shared `provider_chain()`. A small service module decides whether the gateway may be used (set up, switch on, a fresh "laptop only" check, no timeout skip). A beat task checks the gateway every 10 minutes; the admin panel shows the result and flips the switch (a row in `admin_status`). Perfect Day owns a Docker network that only LiteLLM joins.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy async, Celery beat, Redis, httpx (already a dependency), Jinja admin templates, bash NUC scripts with shell tests, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-06-llm-gateway-design.md`

## Global Constraints

- Switch off (no `admin_status` row `llm_gateway`, or `{"enabled": false}`), or gateway not set up (`LLM_GATEWAY_URL` empty): behaviour identical to today, and no request to the gateway.
- Model group name fixed in code: `perfect-day`. Laptop deployments: `model_info.id` / `x-litellm-model-id` starts with `laptop-`.
- Provider order: `[gateway (only if usable), Anthropic, Gemini]`, each only if configured. Anthropic and Gemini keep every current rule unchanged.
- Gateway time limits: drafts 90 s; rule suggestions 15 s (inside their existing 60 s total). Constants in code.
- After a gateway timeout: skip the gateway for 10 minutes (Redis key, 600 s expiry). Other failures do not start the skip. Redis unreadable: try the gateway.
- Before-check: beat every 10 minutes; the gateway is usable only while the last check is `ok` and less than 30 minutes old.
- After-check: `x-litellm-model-id` must start with `laptop-` and `x-litellm-attempted-fallbacks` must be absent or `0`; a missing model-id header is a failure. A failed after-check writes the check row `ok = false` (reason `not_laptop`).
- A gateway failure of any kind (unreachable, error, not JSON, fact check, timeout, unusable, not laptop) moves on to the next provider at once. Never saved, never retried on the gateway.
- `llm_generations.model` for a gateway draft: `gateway:` + the `x-litellm-model-id` value.
- Logs: `llm_gateway_fell_through` with `reason` only (`unreachable | error | not_json | fact_check | timeout | unusable | not_laptop`); never event text, never the key (row 78).
- Secrets: `LLM_GATEWAY_KEY` never logged, never shown on the admin panel, never printed by scripts.
- Docker network named exactly `perfect-day-llm-gateway`; only `api` and `worker` join it; `admin` does not.
- A draft the gateway writes counts toward the free plan's 5 a month (no change to reservations).

## Review Focus

1. The gateway answers HTTP 200 with an empty `choices`, `content: null`, or `finish_reason: "length"`: the draft falls through to Anthropic (test in Task 2).
2. The switch is turned on before the first check has run (no `llm_gateway_check` row): the gateway is not used until a check passes (test in Task 1).
3. Beat stops (check row older than 30 minutes): the gateway stops being used, and the card warns (tests in Tasks 1 and 6).
4. A local model's context limit refuses a long prompt (HTTP 400 from LiteLLM): the draft falls through, nothing stops (test in Task 3).
5. A person's Regenerate click while the 10-minute skip is active goes straight to Anthropic without waiting (test in Task 3).

## Rulings already made

- The `admin` container already receives every app setting through `apps/api/.env` (`env_file`), so it can see `LLM_GATEWAY_KEY` in its environment. It never uses it and is not on the gateway network; the spec's "never holds its key" is met in practice by "never uses it, cannot reach the gateway". Cost if wrong: a compromise of the admin container could read the key (it could already read the Anthropic key).
- LiteLLM, once on `perfect-day-llm-gateway`, can reach `api:8000` and `worker`, and `api` trusts `X-Forwarded-For` from `172.16.0.0/12`. Accepted: LiteLLM is Andrew's own container and the only other member of the network. Cost if wrong: a compromised LiteLLM could fake a visitor's address to the API's rate limiter.
- `99-teardown.sh` already ignores a failing `docker compose down` (`|| true`); it only gains a message when the network is left behind (no test: an `echo`).

---

### Task 0: Branch and workspace

- [ ] **Step 1:** In `.worktrees/llm-gateway`, rename the branch: `git branch -m docs/row-28-llm-gateway feat/row-28-llm-gateway`.
- [ ] **Step 2:** Create the API venv and web modules as in earlier worktrees (`uv venv --python 3.12 apps/api/.venv`, `uv pip sync … requirements-dev.lock`, `uv pip install --no-deps -e apps/api`, `npm ci` in `apps/web`) and link `apps/api/.env` to the main checkout's (`ln -s /home/andrew/perfect-day/apps/api/.env apps/api/.env`). Never print it.
- [ ] **Step 3:** Baseline: `cd apps/api && .venv/bin/pytest -q tests/unit` → all pass.

---

### Task 1: Settings, switch and "may the gateway be used?"

**Files:**
- Modify: `apps/api/app/core/config.py` (after the Gemini block, ~line 57)
- Modify: `apps/api/app/admin/status_store.py` (new keys)
- Create: `apps/api/app/services/llm_gateway.py`
- Modify: `apps/api/.env.example` (two empty keys with a one-line comment)
- Test: `apps/api/tests/unit/test_llm_gateway_gate.py`

**Interfaces:**
- Produces, in `config.py`: `llm_gateway_url: str = ""`, `llm_gateway_key: str = ""`.
- Produces, in `status_store.py`: `LLM_GATEWAY = "llm_gateway"` (`{"enabled": bool}`), `LLM_GATEWAY_CHECK = "llm_gateway_check"` (`{"checked_at": iso str, "ok": bool, "reason": str | None}`).
- Produces, in `services/llm_gateway.py`:
  - constants `GATEWAY_MODEL = "perfect-day"`, `LAPTOP_PREFIX = "laptop-"`, `DRAFT_SECONDS = 90`, `RULES_SECONDS = 15`, `SKIP_KEY = "llm_gateway:skip"`, `SKIP_SECONDS = 600`, `CHECK_FRESH = timedelta(minutes=30)`
  - `def is_set_up() -> bool` (URL and key both non-empty)
  - `def reply_is_laptop(headers: Mapping[str, str]) -> bool`
  - `async def gateway_usable(*, read_status: Callable[[str], Awaitable[dict | None]] | None = None, redis: Any = None, now: datetime | None = None) -> bool` — defaults: `read_status` reads `admin_status` through `get_session_factory()`, `redis` is `get_redis()`, `now` is `datetime.now(UTC)`.
  - `async def note_gateway_failure(reason: str, *, redis: Any = None, write_status: Callable[[str, dict], Awaitable[None]] | None = None) -> None` — logs `llm_gateway_fell_through` with `reason`; `timeout` sets `SKIP_KEY` with `ex=SKIP_SECONDS`; `not_laptop` writes `LLM_GATEWAY_CHECK` `{"checked_at": now, "ok": False, "reason": "not_laptop"}`. Never raises (a Redis or database error is logged as `llm_gateway_note_failed` with the error class only).

- [ ] **Step 1: Write the failing tests** (`test_llm_gateway_gate.py`; fake `read_status` returns from a dict, fake redis is a small object with async `exists`/`set`):

```python
async def test_not_set_up_is_never_usable(monkeypatch): ...      # url "" -> False, read_status never called
async def test_switch_off_or_missing_is_not_usable(): ...         # no row; {"enabled": False} -> False
async def test_switch_read_failure_counts_as_off(): ...           # read_status raises -> False
async def test_on_without_any_check_is_not_usable(): ...          # LLM_GATEWAY on, no LLM_GATEWAY_CHECK -> False   (Review Focus 2)
async def test_on_with_fresh_ok_check_is_usable(): ...            # checked 29 min ago, ok True -> True
async def test_stale_check_is_not_usable(): ...                   # checked 31 min ago -> False                   (Review Focus 3)
async def test_failed_check_is_not_usable(): ...                  # ok False -> False
async def test_skip_key_blocks_use(): ...                         # redis.exists(SKIP_KEY) -> 1 -> False
async def test_redis_error_does_not_block_use(): ...              # exists raises -> True (everything else good)
def test_reply_is_laptop():
    assert reply_is_laptop({"x-litellm-model-id": "laptop-perfect-day"})
    assert reply_is_laptop({"x-litellm-model-id": "laptop-perfect-day", "x-litellm-attempted-fallbacks": "0"})
    assert not reply_is_laptop({})
    assert not reply_is_laptop({"x-litellm-model-id": "nuc-chat-0.8b"})
    assert not reply_is_laptop({"x-litellm-model-id": "gemini-free"})
    assert not reply_is_laptop({"x-litellm-model-id": "laptop-perfect-day", "x-litellm-attempted-fallbacks": "1"})
async def test_timeout_starts_the_skip(): ...                     # redis.set called with SKIP_KEY, ex=600
async def test_other_failures_do_not_start_the_skip(): ...        # "unreachable", "fact_check": set not called
async def test_not_laptop_marks_the_check_failed(): ...           # write_status called with LLM_GATEWAY_CHECK, ok False, reason "not_laptop"
async def test_note_never_raises(): ...                           # redis.set raises -> returns None
```

Header lookups are case-insensitive (httpx `Headers`); the test passes plain dicts with lower-case keys, so `reply_is_laptop` must accept any `Mapping` and look up lower-case names.

- [ ] **Step 2:** `cd apps/api && .venv/bin/pytest tests/unit/test_llm_gateway_gate.py -q` → FAIL (module missing).
- [ ] **Step 3:** Implement the settings, keys and module.
- [ ] **Step 4:** Same command → PASS; `.venv/bin/pytest -q tests/unit` → all pass.
- [ ] **Step 5: Commit** `feat(llm): gateway settings, switch row and the usable check (row 28)`.

---

### Task 2: `GatewayProvider`

**Files:**
- Modify: `apps/api/app/workers/llm_providers.py` (new class and error after `GeminiProvider`)
- Test: `apps/api/tests/unit/test_llm_gateway_provider.py`

**Interfaces:**
- Consumes: `is_set_up`, `reply_is_laptop`, `GATEWAY_MODEL` (Task 1).
- Produces:
  - `class GatewayFailure(Exception)` with attribute `reason: str` (one of `unreachable | error | timeout | unusable | not_laptop`), built as `GatewayFailure(reason)`; `str()` is the reason only.
  - `class GatewayProvider` with `name = "gateway"`, `__init__(self, transport: httpx.AsyncBaseTransport | None = None)`, `is_configured() -> bool` (= `is_set_up()`), `async generate(system, diary_context, entry_data) -> LLMResult`.
- Request: `POST {LLM_GATEWAY_URL.rstrip('/')}/chat/completions`, header `Authorization: Bearer <key>`, JSON `{"model": "perfect-day", "stream": false, "messages": [{"role": "system", "content": system}, {"role": "user", "content": diary_context + "\n\n" + entry_data}]}`. httpx timeout 120 s (the callers' 90 s / 15 s limits govern).
- Result: `LLMResult(raw_text=choices[0].message.content, input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens, model="gateway:" + headers["x-litellm-model-id"])`.

- [ ] **Step 1: Write the failing tests** with `httpx.MockTransport` (settings patched to a URL and key):

```python
async def test_sends_the_fixed_model_and_both_messages(): ...  # captured request: model == "perfect-day", stream False,
                                                                # messages[0] system text, messages[1] == ctx + "\n\n" + data,
                                                                # Authorization == "Bearer sk-test", URL ends "/chat/completions"
async def test_good_reply_becomes_a_result():
    result = await provider.generate("s", "c", "d")
    assert result.raw_text == '{"title": "x"}'
    assert result.model == "gateway:laptop-perfect-day"
    assert (result.input_tokens, result.output_tokens) == (12, 34)
async def test_reply_not_from_the_laptop_is_refused(): ...     # header "nuc-chat-0.8b" -> GatewayFailure, reason "not_laptop"
async def test_missing_model_header_is_refused(): ...          # -> "not_laptop"
async def test_fallback_count_is_refused(): ...                # attempted-fallbacks "1" -> "not_laptop"
async def test_server_error_is_unreachable(): ...              # 500, 503 -> "unreachable"
async def test_connect_error_is_unreachable(): ...             # transport raises httpx.ConnectError -> "unreachable"
async def test_client_error_is_error(): ...                    # 400, 401 -> "error"
async def test_read_timeout_is_timeout(): ...                  # httpx.ReadTimeout -> "timeout"
async def test_empty_or_cut_off_reply_is_unusable(): ...       # choices [], content None, content "", finish_reason "length" -> "unusable"  (Review Focus 1)
async def test_key_never_in_the_error_text(): ...              # every GatewayFailure: "sk-test" not in str(exc)
def test_not_configured_without_url_or_key(): ...
```

- [ ] **Step 2:** `.venv/bin/pytest tests/unit/test_llm_gateway_provider.py -q` → FAIL.
- [ ] **Step 3:** Implement. The header check runs before the body is used. Malformed JSON body → `unusable`. Import `app.services.llm_gateway` inside the methods, not at module top: Task 3's `provider_chain` in that module imports this one, and a top-level import both ways is circular.
- [ ] **Step 4:** → PASS; full unit suite passes.
- [ ] **Step 5: Commit** `feat(llm): the gateway provider, laptop-only by reply headers (row 28)`.

---

### Task 3: One provider chain, and the draft loop's gateway rules

**Files:**
- Modify: `apps/api/app/services/llm_gateway.py` (add `provider_chain`)
- Modify: `apps/api/app/workers/llm.py` (`_generate_draft`, ~lines 716-845)
- Test: `apps/api/tests/unit/test_llm_gateway_draft.py`; existing `tests/unit/test_llm_failover.py` must still pass unchanged except for what it patches (see Step 3).

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces:
  - `async def provider_chain() -> list[LLMProvider]` in `services/llm_gateway.py`: `[GatewayProvider()]` if `gateway_usable()` else `[]`, then `AnthropicProvider()`, `GeminiProvider()`, keeping only configured ones.
  - In `llm.py`: `async def _gateway_draft(provider: LLMProvider, system_prompt: str, diary_context: str, entry_data: str, check: Callable[[dict], tuple[bool, str | None, list[str]]]) -> tuple[dict, LLMResult, list[str]] | None`. One attempt inside `asyncio.timeout(DRAFT_SECONDS)`. Returns `(parsed, result, flagged)` when the reply parses (`_parse_json_reply`), has Markdown stripped from title and body as the loop does today, and passes `check`. Otherwise calls `note_gateway_failure(reason)` (`timeout` for `TimeoutError`, `GatewayFailure.reason`, `not_json`, `fact_check`) and returns `None`.
- `_generate_draft` builds its list with `await provider_chain()`. For `provider.name == "gateway"` it calls `_gateway_draft` (with `check` = a closure over today's `validate_citation(...)` call) and on `None` goes to the next provider with `citation_exhausted`, `leave_entry_unchanged`, `error_msg`, `model_used` and token counts untouched. On success it sets `llm_result`, `model_used = result.model`, tokens and `flagged_tokens` exactly as the Anthropic path does. Anthropic and Gemini go through the existing loop unchanged.

- [ ] **Step 1: Write the failing tests** (patch `app.workers.llm.provider_chain` to return fakes; reuse `test_llm_failover.py`'s helpers by importing them or copying `_make_provider`/`_make_entry_and_diary`):

```python
async def test_gateway_draft_is_saved_with_its_model(): ...        # gateway valid JSON -> entry body from gateway; LLMGeneration.model == "gateway:laptop-perfect-day"; Anthropic not called
async def test_gateway_unreachable_falls_through_to_anthropic(): ...  # GatewayFailure("unreachable") -> Anthropic draft saved; gateway called once
async def test_gateway_400_falls_through(): ...                    # GatewayFailure("error") -> Anthropic draft saved   (Review Focus 4)
async def test_gateway_not_json_falls_through_without_retry(): ... # gateway called once, Anthropic draft saved
async def test_gateway_fact_check_failure_falls_through(): ...     # invalid facts_used -> Anthropic draft saved; nothing from gateway stored
async def test_gateway_unusable_falls_through(): ...               # not "leave entry unchanged": Anthropic still runs
async def test_gateway_timeout_falls_through_and_starts_skip(): ...  # DRAFT_SECONDS patched to 0.01, fake sleeps; note_gateway_failure("timeout") called
async def test_anthropic_citation_rule_unchanged_after_gateway(): ...  # gateway fails, Anthropic fails citation 3x -> Gemini NOT called (today's rule)
async def test_skip_active_goes_straight_to_anthropic(): ...      # provider_chain built with gateway_usable False -> gateway fake never called   (Review Focus 5)
async def test_provider_chain_order(): ...                         # usable -> ["gateway","anthropic","gemini"]; not usable -> ["anthropic","gemini"]; unconfigured dropped
```

- [ ] **Step 2:** `.venv/bin/pytest tests/unit/test_llm_gateway_draft.py -q` → FAIL.
- [ ] **Step 3:** Implement. Existing tests patch `app.workers.llm.AnthropicProvider` / `GeminiProvider`; keep them working by having `provider_chain` look those names up where the tests patch them, or update those tests to patch `app.workers.llm.provider_chain` (record which in the ledger).
- [ ] **Step 4:** New tests and `tests/unit/test_llm_failover.py`, `test_llm_fallback.py`, `test_llm_modes.py` pass; full unit suite passes.
- [ ] **Step 5: Commit** `feat(llm): drafts try the gateway first and fall through on any failure (row 28)`.

---

### Task 4: Rule suggestions use the same chain

**Files:**
- Modify: `apps/api/app/services/rule_suggestions.py` (`providers()` at line 295, `ask_ai` at 332, `suggest` at 371)
- Test: `apps/api/tests/unit/test_rule_suggestions.py`

**Interfaces:**
- Consumes: `provider_chain`, `note_gateway_failure`, `RULES_SECONDS`, `GatewayFailure`.
- `providers()` is removed; `ask_ai(sent: list[dict], *, usable: Callable[[str], Awaitable[bool]] | None = None) -> str` builds `await provider_chain()`. The gateway gets `asyncio.timeout(RULES_SECONDS)`; others keep `FIRST_PROVIDER_SECONDS` / none and the 60 s total. A gateway answer is returned only if `usable` is `None` or `await usable(raw)` is true; otherwise, and on any gateway exception, `note_gateway_failure(reason)` and the next provider. `LLMUnusableResponseError` from the gateway never escapes (the gateway raises `GatewayFailure` instead).
- `suggest` passes `usable` = runs `check_reply(raw, data)` in a thread and returns `False` on `SuggestionsFailed`.

- [ ] **Step 1: Write the failing tests:**

```python
async def test_gateway_answer_is_used_when_readable(): ...      # gateway raw passes check_reply -> returned; Anthropic not called
async def test_unreadable_gateway_answer_falls_through(): ...   # usable False -> Anthropic's answer returned; note_gateway_failure("not_json")
async def test_gateway_gets_fifteen_seconds(): ...              # gateway fake sleeps > RULES_SECONDS (patched small) -> Anthropic called, its answer returned; note_gateway_failure("timeout")
async def test_gateway_failure_falls_through(): ...             # GatewayFailure("not_laptop") -> Anthropic answer
```

- [ ] **Step 2:** `.venv/bin/pytest tests/unit/test_rule_suggestions.py -q` → new tests FAIL.
- [ ] **Step 3:** Implement; update any existing test that patched `rule_suggestions.providers`.
- [ ] **Step 4:** `tests/unit/test_rule_suggestions.py` and `tests/integration/test_rule_suggestions.py` pass.
- [ ] **Step 5: Commit** `feat(rules): rule suggestions try the gateway first, 15 s at most (row 28)`.

---

### Task 5: The 10-minute gateway check

**Files:**
- Create: `apps/api/app/workers/llm_gateway_check.py`
- Modify: `apps/api/app/workers/celery_app.py` (include list ~line 25; `beat_schedule` entry `"check-llm-gateway"`, `timedelta(minutes=10)`)
- Test: `apps/api/tests/unit/test_llm_gateway_check.py`

**Interfaces:**
- Produces: `async def run_check(*, transport: httpx.AsyncBaseTransport | None = None, now: datetime | None = None) -> dict | None` (returns the value it wrote, or `None` when not set up, writing nothing and making no request); Celery task `check_llm_gateway()` = `run_sync(run_check())`, writing through `set_status_async(..., LLM_GATEWAY_CHECK, value, now)` like `model_check._record`.
- Request: `GET {url}/model/info` (the `/v1` suffix stripped if present, so `http://litellm:4000/v1` → `http://litellm:4000/model/info`), bearer key, 5 s timeout. From `data[]`, the entries with `model_name == "perfect-day"`; reasons: `unreachable` (connect error, timeout, 5xx), `error` (other non-200, bad JSON), `no_group` (none found), `not_laptop_only` (any `model_info.id` not starting with `laptop-`). `ok` only when at least one entry and all are laptop.

- [ ] **Step 1: Write the failing tests:**

```python
async def test_not_set_up_writes_nothing(): ...               # returns None; transport never called
async def test_laptop_only_group_is_ok(): ...                 # two laptop- ids -> {"ok": True, "reason": None, "checked_at": ...}
async def test_cloud_deployment_in_group_fails(): ...         # ids ["laptop-perfect-day", "anthropic-capped"] -> ok False, "not_laptop_only"
async def test_missing_group_fails(): ...                     # only "chat" entries -> "no_group"
async def test_unreachable_and_error(): ...                   # ConnectError / 503 -> "unreachable"; 401 / bad JSON -> "error"
async def test_url_with_v1_suffix_checks_model_info(): ...    # request URL == "http://litellm:4000/model/info"
def test_beat_schedule_has_the_check(): ...                   # celery_app.conf.beat_schedule["check-llm-gateway"]["schedule"] == timedelta(minutes=10)
```

- [ ] **Step 2:** → FAIL. **Step 3:** implement. **Step 4:** → PASS; unit suite passes.
- [ ] **Step 5: Commit** `feat(llm): beat checks every 10 minutes that the gateway group is laptop-only (row 28)`.

---

### Task 6: Admin panel card and switch

**Files:**
- Modify: `apps/api/app/admin/cards.py` (new `llm_gateway_card`), `apps/api/app/admin/sources.py` (`gateway_drafts_day`, read both rows in `build_cards`, append the card after "Scans and AI"), `apps/api/app/admin/pages.py` (new route), `apps/api/app/admin/templates/home.html` (button form, mirroring the `/offsite` form at line 15 with its CSRF field)
- Test: `apps/api/tests/unit/test_admin_cards.py`, `apps/api/tests/integration/test_admin_home.py` (or `test_admin_ops.py`, whichever holds the offsite-button test)

**Interfaces:**
- `def llm_gateway_card(set_up: bool, switch: dict | None, check: dict | None, drafts_day: int | None, now: datetime) -> Card`, title `"Local AI (gateway)"`:
  - not set up → state `ok`, line `("Status", "Not set up")`, no button.
  - off → `ok`, `("Status", "Off: drafts go to Claude")`.
  - on, check ok and fresh → `ok`, `("Status", "On")`, `("Last check", "<ago> ago, laptop only")`, `("Drafts by the laptop, last 24 h", str(n))`.
  - on, check missing, stale (older than `CHECK_FRESH`) or failed → `warning`, `("Status", "On, but not in use: drafts go to Claude")`, `("Last check", reason or "none yet")`.
  - Wording beyond these values is the builder's.
- `def gateway_drafts_day(db: Session, now: datetime) -> int`: `LLMGeneration` rows with `status == "success"`, `model` starting `gateway:`, `created_at >= now - 24 h`.
- Route `POST /llm-gateway` (form `csrf`): when not set up, changes nothing and redirects to `/`; otherwise flips `LLM_GATEWAY` `{"enabled": not current}` and records audit `admin.llm_gateway.on` or `admin.llm_gateway.off`; redirect `/`.
- The page never shows the URL's credentials or the key.

- [ ] **Step 1: Write the failing tests:** the four card states above (unit, with `now` fixed; stale = 31 min) (Review Focus 3); integration: the button flips off→on→off and writes the two audit actions; a POST when not set up changes nothing; a POST without the CSRF value is refused like `/offsite`; `gateway_drafts_day` counts only `gateway:` successes in the last 24 h; the home page HTML does not contain the configured key.
- [ ] **Step 2:** → FAIL. **Step 3:** implement. **Step 4:** `tests/unit/test_admin_cards.py` and the admin integration tests pass.
- [ ] **Step 5: Commit** `feat(admin): Local AI card and on/off switch (row 28)`.

---

### Task 7: `admin.sh llm compare`

**Files:**
- Create: `apps/api/app/services/llm_compare.py`
- Modify: `scripts/manage.py` (new `llm` group, `compare` command), `scripts/ADMIN_CLI.md`
- Test: `apps/api/tests/integration/test_llm_compare.py`

**Interfaces:**
- `@dataclass CompareRow: entry_id: uuid.UUID; entry_date: date; passed: bool; reason: str | None; seconds: float; local_title: str | None; local_body: str | None; stored_title: str | None; stored_body: str | None`
- `async def compare_entries(limit: int = 10, *, provider: LLMProvider | None = None) -> list[CompareRow]`: the `limit` most recent entries (by their latest successful `LLMGeneration.created_at`) that are not deleted and have at least one event; for each, `build_prompt(diary, entry, events, enrichments, mode="events", body_seed="", temperature_unit=<owner's>)`, one `provider.generate` (default `GatewayProvider()`) inside `asyncio.timeout(DRAFT_SECONDS)`, then `_parse_json_reply`, Markdown strip, `validate_citation(..., mode="events", body_seed="", known_words=diary.subject_name or "", ...)`. `reason` ∈ `not_json | fact_check: <err> | timeout | <GatewayFailure.reason>`. Writes nothing to the database, reserves nothing, never calls Anthropic or Gemini, never calls `note_gateway_failure`.
- `manage.py llm compare [--limit 10] [--summary]`: exits 1 with "The gateway is not set up (LLM_GATEWAY_URL, LLM_GATEWAY_KEY)." when not set up; first runs `run_check()` (Task 5) and exits 1 naming the reason unless `ok`; then prints per entry `date  PASS|FAIL (reason)  <seconds>s`, and unless `--summary` the local and stored title and body, the stored one labelled `stored (may be edited by the parent)`; ends with `passed N of M, median Xs`. Works whether the switch is on or off.

- [ ] **Step 1: Write the failing tests** (integration, with a seeded diary, entries, events and a successful generation; a fake provider):

```python
async def test_compare_uses_events_mode_even_for_a_parent_edited_entry(): ...  # entry body_source "user": the prompt passed to the fake has no parent's-text section
async def test_compare_reports_pass_and_fact_check_failure(): ...
async def test_compare_writes_nothing(): ...           # LLMGeneration count and entry text unchanged; no ai_draft_spends row
async def test_compare_skips_entries_without_events_or_deleted(): ...
def test_cli_refuses_when_not_set_up(cli_runner): ...  # exit code 1 and the message
```

- [ ] **Step 2:** → FAIL. **Step 3:** implement. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `feat(admin-cli): llm compare, to judge the local model on real entries (row 28)`.

---

### Task 8: Network, config script, teardown note

**Files:**
- Modify: `docker-compose.yml` (top-level `networks:` with `llm-gateway: {name: perfect-day-llm-gateway}`; `api` and `worker` get `networks: [default, llm-gateway]`)
- Modify: `scripts/nuc/15-update-config.sh` (`--llm-gateway`), `scripts/nuc/tests/update-config.test.sh`
- Modify: `scripts/nuc/99-teardown.sh` (after `down`: if `docker network inspect perfect-day-llm-gateway` still succeeds, print that LiteLLM is still attached and the network was left; remove it after `llm-hub` lets go)
- Test: `apps/api/tests/unit/test_compose_storage.py` (or a new `test_compose_networks.py`)

**Interfaces:**
- `15-update-config.sh --llm-gateway`: prompts `LiteLLM gateway URL [http://litellm:4000/v1]: ` (empty input = the default) and `LiteLLM gateway key (hidden): ` (`read -r -s`). Validates in the Python block: URL starts with `http://` or `https://`; key starts with `sk-` and is at least 20 characters; otherwise exits non-zero with "Nothing changed." Sets `LLM_GATEWAY_URL` and `LLM_GATEWAY_KEY` in `app.env` with the existing backup and `write_like`. Never prints the key. Options combine with the existing ones.

- [ ] **Step 1: Write the failing tests:**

```python
def test_only_api_and_worker_join_the_gateway_network():
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())
    assert compose["networks"]["llm-gateway"]["name"] == "perfect-day-llm-gateway"
    joined = {s for s, d in compose["services"].items() if "llm-gateway" in (d.get("networks") or [])}
    assert joined == {"api", "worker"}
    for s in ("api", "worker"):
        assert "default" in compose["services"][s]["networks"]
```

Shell (`update-config.test.sh`, feeding stdin `printf 'http://litellm:4000/v1\nsk-0123456789abcdefghij\n' | run --llm-gateway`): URL and key written; mode stays 600; backup kept; key not in output; an empty URL line gives the default; a key without `sk-` exits non-zero and leaves `app.env` unchanged; `--llm-gateway` together with `--google-client` does both.

- [ ] **Step 2:** `.venv/bin/pytest tests/unit/test_compose_*.py -q` and `bash scripts/nuc/tests/update-config.test.sh` → new checks FAIL.
- [ ] **Step 3:** Implement (including the teardown message).
- [ ] **Step 4:** Both → PASS; `make test-scripts` passes.
- [ ] **Step 5: Commit** `feat(nuc): perfect-day-llm-gateway network and --llm-gateway config (row 28)`.

---

### Task 9: Operating docs (needed to set it up)

Architecture and design docs wait for Task 11 (Andrew, 2026-12-06: "update architecture and design docs AFTER we get this thing working local and in prod").

**Files:**
- `deploy/nuc-ops.md`: new § "B-LocalAI — the local AI gateway (row 28)": what it is; set-up order (deploy Perfect Day first, which creates the network; then the `local-llm-project` PR: LiteLLM joins `perfect-day-llm-gateway` and gets the `perfect-day` group with `laptop-` ids and **no fallback**, merged by Andrew, `scripts/restart-litellm.sh` with his OK; then `sudo ./scripts/nuc/15-update-config.sh --llm-gateway`, then a Perfect Day deploy so `api`/`worker` read it; wait for the card's check; `sudo ./scripts/admin.sh llm compare`); flipping the switch; never add a cloud fallback to `perfect-day` (the one gap in the checks); how to turn it off (the button), and how to remove it (empty the two settings).
- `scripts/ADMIN_CLI.md` (`llm compare`, done in Task 7) and `apps/api/.env.example` (done in Task 1): check both are in.
- [ ] **Step 1:** Write them. **Step 2: Commit** `docs(nuc-ops): B-LocalAI runbook (row 28)`.

---

### Task 10: The gateway-side change (Andrew's repo, PR only)

In a clone or worktree of `bdsys/local-llm-project` (never on the NUC's checkout):
- `nuc/compose.yml`: `litellm` gets `networks: [default, perfect-day-llm-gateway]`, and top-level `networks: perfect-day-llm-gateway: {external: true}`.
- `nuc/litellm.yaml`: a `perfect-day` model group with one deployment (`ollama_chat/chat-9b`, laptop `api_base` through the connect guard, `order: 1`, `stream_timeout: 60`, `timeout: 900`, `model_info: { id: laptop-perfect-day }`), and a comment that it must never get a `fallbacks` entry (Perfect Day refuses non-laptop replies, and its check cannot see fallbacks).
- Run that repo's own checks if it has any for the config; open the PR; **do not merge, deploy or restart anything**. Andrew merges; restarting LiteLLM on the NUC needs his OK.

---

### Finish

- [ ] `make test-all` (COMPOSE_PROJECT_NAME, ANTHROPIC_API_KEY, ANTHROPIC_BASE_URL, GEMINI_API_KEY unset) → green; then the dev-stack check (`make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`).
- [ ] **Working locally.** On the dev stack, a throwaway fake gateway (a scratch script outside the repo, run as a container named `litellm` on the dev `perfect-day-llm-gateway` network) answers `/model/info` with a `laptop-` deployment and `/chat/completions` with a valid draft and laptop headers. With `LLM_GATEWAY_URL`/`KEY` set in the dev `.env`: the check row turns ok; the switch flips in the dev admin panel; a Regenerate writes a draft whose generation model is `gateway:laptop-…` and the card counts it; with the fake answering a non-laptop header, the next draft comes from Anthropic and the check row says `not_laptop`; with the fake stopped, the next draft comes from Anthropic; switch off → no request reaches the fake. Remove the fake and the dev settings afterwards.
- [ ] Final whole-branch review; PR with rulings and deferred minors in the body; 12/12 CI; merge with `--match-head-commit` (standing OK).
- [ ] Deploy (clock outside 10:30-11:30 UTC, database dump with `umask 077` inside the command): creates the empty network; switch stays off. Check: smoke 17/17, `docker network inspect perfect-day-llm-gateway` lists only `perfect-day-api-1` and `perfect-day-worker-1`, the card says "Not set up".
- [ ] **Stop and ask Andrew** before Task 10's LiteLLM restart and the `--llm-gateway` set-up.
- [ ] **Working in production** (each step with Andrew's OK): Task 10 merged by Andrew; LiteLLM restarted with its canary script; `--llm-gateway` set (Andrew types the key); Perfect Day redeployed; the card's check is ok; `admin.sh llm compare` with the laptop on, results shown to Andrew; with Andrew, the switch on and one Regenerate on his own diary written by the laptop (`gateway:laptop-perfect-day`, card count 1); the switch then left as Andrew decides.

### Task 11: Architecture and design docs (after it works locally and in production)

A docs-only PR (no local tests; CI must pass). Describe what was built and verified, with the switch, the order of providers, the laptop-only checks and the fall-through rules, including a flow diagram:
- `design/01-architecture.md`: the diagram (worker/API → gateway → laptop; else Anthropic, then Gemini), "LLM placement (C1)" and "Worker ↔ LLM".
- `design/04-llm-integration.md`: "Where LLM calls happen", a new § "The local gateway and its switch" (order, switch, before/after checks, time limits, the 10-minute skip, what is recorded), "Model choice and cost", "Rule suggestions", "Failure handling" (the gateway's rules next to Anthropic's).
- `design/08-security-privacy.md` § "What goes to the AI"; `design/THREATMODEL.md` (the new network and its one member, the shared master key, the laptop-only checks and their one gap); `design/secrets.md` (`LLM_GATEWAY_KEY`); `design/testing.md` (the fake gateway); `design/README.md` index line; `docs/local-dev.md` (optional, off by default).
- `CLAUDE.md`: tech-stack LLM row and the "LLM integration" constraints.
- `POC_PHASE2_TODO.md` row 28: done, with PRs and the production check.

