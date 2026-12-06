# Local AI first, through Andrew's gateway, behind a switch (tracker row 28)

Andrew agreed the decisions below in conversation on 2026-12-06. Lines marked *(my call)* are mine and are listed for him to check.

## Why

Andrew runs a second project on the same NUC, `~/local-llm-project` (`bdsys/local-llm-project`): **LiteLLM**, a gateway that speaks the OpenAI API, in front of an Ollama node on his laptop's RTX 3070 (reached over Tailscale). Its guiding principle is "use hardware and subscriptions already owned; avoid buying tokens". His Hermes bots already call that gateway, and it already does "laptop first, else a cloud model" for the public bot (`nuc/litellm.yaml:80`).

Row 28 asks Perfect Day to try that local route before Anthropic and Gemini. Andrew, on today's quality: "it's not great I'll be honest. I'm sort of hoping in the future with LLM tech advancement and better hardware on my end it will be worth writing the code for." So the code is written now and **ships switched off**, with an easy switch to turn it on when a local model is good enough, and back off if it disappoints.

He first asked for every call to go through a gateway; we settled on a middle ground (below, Approaches) so the diary keeps working when the gateway or the laptop is down.

**The core goal** (`design/00-vision.md`): point 3, "private and deliberate". With the switch on, a draft that the laptop writes never leaves Andrew's home network and tailnet: no AI vendor sees that family's calendar text. Point 4, "true", is the cost to watch: a weaker model writes flatter text and is likelier to slip, which is why the fact check gates every local draft and why the switch exists. Point 1 is unaffected: nothing changes for a parent.

## Goals

1. When the switch is on, every AI call in the app (drafts, and "Generate rules with AI") tries the gateway first, then Anthropic, then Gemini.
2. When the switch is off (the default), the app behaves exactly as today: Anthropic, then Gemini, with no call to the gateway and no gateway in the request path.
3. Andrew can flip the switch from the admin panel, with no deploy, restart or SSH.
4. A command answers "is the local model good enough yet?" on real entries, without touching any entry.

## Non-goals

- **Routing Anthropic or Gemini through the gateway.** The app keeps calling them directly, with every setting it uses today (thinking effort, the refusal fallback, the cut-off checks, token counts). Moving them is a later choice, if ever.
- **Making the local model good.** That is model and hardware work in Andrew's other project.
- **Per-diary or per-user choice.** One switch for the whole site.
- **Changing the free plan.** A draft the laptop writes counts toward the free plan's 5 a month like any other (Andrew, 2026-12-06).
- **The NUC's CPU model.** The gateway's `chat-0.8b` on the NUC's own CPU is never used for Perfect Day (minutes per prompt, weak).

## Anti-goals (a failure even if it works)

- The gateway or the laptop being down, slow or broken stops or delays drafts beyond a short, fixed limit.
- A local draft that fails the fact check is saved. (It goes to Anthropic instead.)
- The switch "on" with the gateway not set up breaks drafting.
- Perfect Day failing to start or deploy because Andrew's other project is stopped or removed.
- Diary text stored anywhere new: in the gateway's logs, its usage history, or Perfect Day's logs.
- A request to Hermes (an agent with web, shell and memory tools) instead of the plain gateway.

## Approaches considered

1. **Everything through the gateway** (Andrew's first ask). The app calls only LiteLLM; LiteLLM falls back to Claude and Gemini. One place to change models. But the diary has no AI at all whenever that container is down or mid-upgrade, the Claude-specific settings (thinking effort, Anthropic's refusal fallback beta, stop reasons, exact token counts) depend on how well LiteLLM carries them, and the keys and weekly model check move to the other project.
2. **The gateway as the first provider in the app's own list (chosen).** The app tries LiteLLM's laptop-only model, then calls Anthropic and Gemini directly as today. The diary keeps working when the gateway is down; Claude keeps everything it has. Cost: models are chosen in two places (local in `litellm.yaml`, cloud in Perfect Day's settings), and a laptop that fails slowly costs that draft up to the local time limit.
3. **Perfect Day runs its own LiteLLM.** Dropped: a second copy of what Andrew already runs, on a box with about 3 GB free.

How Perfect Day reaches the gateway:
- A. Join the LLM project's default network. Andrew picked it first, then dropped it after the builder check (2026-12-06): that network also holds a Docker socket proxy that can create and exec containers (in effect root on the NUC), a forwarder to any tailnet address, both Hermes bots and Open WebUI. A break-in through Perfect Day's public API would reach all of them, and Perfect Day could not start after a reboot if that project were removed.
- B. Publish LiteLLM's port beyond the NUC's loopback. Dropped: opens the gateway to every container on the box.
- **C. A small network that Perfect Day owns and only LiteLLM joins (chosen, Andrew, 2026-12-06).** Perfect Day never depends on the other project, and LiteLLM is the only thing Perfect Day can see there. Cost: the other project gains one line (LiteLLM joins that network) and a LiteLLM restart, and from then on depends on Perfect Day's network existing.

## How it works

### The gateway side (Andrew's project, `nuc/litellm.yaml`)

Two changes, in one PR:
- LiteLLM joins Perfect Day's network (`perfect-day-llm-gateway`, declared there as `external`), next to its own default network.
- One new model group, **`perfect-day`**, with laptop deployments only, each with a `model_info.id` that starts with `laptop-`, through the connect guard like the others (fast failover, about 3 s when the laptop is off), and **no entry in `router_settings.fallbacks`**: when the laptop cannot answer, LiteLLM returns an error and Perfect Day moves on. Which laptop model it maps to (`chat-9b` with thinking, or `agent-4b`) is a gateway setting that Perfect Day does not care about; start with `chat-9b` *(my call: quality matters more than speed here, and the time limit bounds the wait)*.

This change belongs to `bdsys/local-llm-project`: a PR there, merged by Andrew, then `scripts/restart-litellm.sh` on the NUC (its canary restart). Restarting the other project's container needs Andrew's OK each time (shared NUC rule).

### Settings (`app.env`, set once)

- `LLM_GATEWAY_URL`, e.g. `http://litellm:4000/v1`. Empty means "not set up".
- `LLM_GATEWAY_KEY`: the gateway's key. LiteLLM runs without a database there (that project's 2026-09-19 decision), so this is its master key; there are no per-app keys. Secret: never logged, never shown on the admin panel.

The model group name is fixed in code (`perfect-day`), not a setting, so a typo cannot send text to another group *(my call, from the builder check)*.

Set with `15-update-config.sh` like the other in-place settings *(my call: a new `--llm-gateway` option that asks for the key without echoing it, like `--ddns-credentials`)*. Andrew types the key at that prompt himself; it is never pasted into a chat. Dev and CI leave them empty.

### The network (option C) — SUPERSEDED 2026-12-06 evening

> **Changed after the first deploy (Andrew, 2026-12-06):** "Perfect day is just a user of that gateway. The gateway is independent. We need a new gateway just for PD if it needs to be tightly coupled." Option C below made llm-hub depend on Perfect Day (LiteLLM could not start if Perfect Day's network was missing), which breaks that. **Now:** llm-hub owns a network, `llm-hub-clients`, with only LiteLLM on it. Perfect Day's compose file names no gateway network; `scripts/nuc/llm-gateway-attach.sh` joins Perfect Day's own `api` and `worker` to it at run time when the gateway is set up and the network exists (after each deploy and rollback, and from a 10-minute timer), recreates them if they are stuck on a deleted network, and removes the old `perfect-day-llm-gateway` once empty. Neither project needs the other to start; with the network missing, drafts go to Claude. `LLM_GATEWAY_URL` stays `http://litellm:4000/v1`. Runbook: `deploy/nuc-ops.md` § B-LocalAI. The text below is kept as the record of the first version.


`docker-compose.yml` declares one more network, named exactly `perfect-day-llm-gateway` (compose `name:`), created by Perfect Day like its own default network. Only `api` and `worker` (the two that call the AI) join it, always: no override file and no condition. It is empty until LiteLLM joins from the other project, so in dev, CI and production with the gateway not set up it does nothing. The `admin` container does not join it. With LiteLLM on it, `LLM_GATEWAY_URL` is `http://litellm:4000/v1`.

A `docker compose down` of Perfect Day (only `99-teardown.sh` does one) cannot remove the network while LiteLLM is attached; the teardown should say so rather than fail *(builder to confirm the behaviour)*.

### The switch (database)

- One row in the existing `admin_status` table: key `llm_gateway`, value `{"enabled": true|false}`. No row means off. No migration.
- **The admin panel** gets a "Local AI (gateway)" card:
  - Not set up (no `LLM_GATEWAY_URL`): says so and offers no button.
  - Set up: shows On or Off and one button to flip it; each flip is written to the audit log (`admin.llm_gateway.on` / `.off`), like the offsite button.
  - Shows when the gateway last answered. The admin container stays off the gateway's network and never holds its key: a beat task every 10 minutes asks the gateway for its model list (short timeout) and writes the result to `admin_status` (`llm_gateway_check`: `{"checked_at", "ok", "reason"}`), the way the weekly model check already works (`workers/model_check.py`). The card shows "answered at <time>" or the failure reason *(my call, from the builder check)*.
  - When on, how many of the last day's drafts the gateway wrote: `llm_generations` rows with `status = success` whose `model` starts with `gateway:` *(my call)*. Each draft run writes one row naming the provider that finally answered, so falls-through to Claude are not countable there; they are in the logs (`llm_gateway_fell_through`). No new column.
- **The worker and the API** read the row at the start of each AI call (one primary-key lookup). If the read fails, treat it as off. A flip takes effect on the next call.

### The order of providers

`[Gateway (only if set up and switched on), Anthropic, Gemini]`, each kept only if configured, as today. Both call sites build the list the same way, from one shared function (today they each list `[AnthropicProvider(), GeminiProvider()]`: `workers/llm.py:718`, `services/rule_suggestions.py:296`).

**The gateway provider** (`llm_providers.py`, next to the other two) calls the OpenAI-style chat endpoint with the same system text and user message as the others. Its failures map onto the existing error types; what is new is how the draft loop treats a gateway failure:

| What happened at the gateway | Today's rule for that kind | For the gateway |
|---|---|---|
| Unreachable, 5xx, timeout | transient: retry with backoff, then next provider | **no retry**: next provider at once (LiteLLM already failed over inside; a retry only adds waiting) |
| 401/403/400 | permanent: stop | next provider, and log a warning (a gateway config problem must not stop drafting) |
| Reply not JSON | one more try, then next provider | next provider at once *(my call: a small model that misses the format once usually misses it again; Claude is the cheaper fix)* |
| Fact check fails (`validate_citation`) | retry up to 3 times, then **stop** (no other provider) | **next provider at once**; never saved |
| Cut off or declined | stop, leave the entry as it was | next provider |

Anthropic and Gemini keep today's rules exactly.

**Time limit.** The whole gateway attempt has one hard limit; when it passes, the draft moves on to Anthropic. Drafts: 90 s *(my call: the laptop's 9B writes about 20 tokens/s and a draft is a few hundred tokens; LiteLLM's own first-token limit for the group is 60 s)*. Rule suggestions run inside a web request with 60 s in total (`rule_suggestions.py:48-49`): the gateway gets 15 s there, so Anthropic still has 45 s *(my call)*. Both are constants in code, not settings.

**Skip a hung laptop for a while.** A laptop that is off fails in about 3 s, but one that hangs costs every draft the full 90 s and holds one of the NUC's two worker slots. After a gateway **timeout**, the app skips the gateway for 10 minutes (a Redis key with a 10-minute expiry, shared by the worker and the API); drafts in that window go straight to Anthropic. Other failures do not start the skip. If Redis cannot be read, try the gateway *(my call, from the builder check)*.

**Laptop only, checked before and after** (Andrew, 2026-12-06: refuse any reply that did not come from the laptop). A check after the reply can only catch a wrong model once the text has already reached it, so there are two:
- **Before:** the 10-minute beat check (above) also reads the gateway's deployments for `perfect-day` (`/v1/model/info`) and records `ok = false` (reason `not_laptop_only`) if the group is missing or any deployment's `model_info.id` does not start with `laptop-`. The provider is used only while the last check is `ok` and less than 30 minutes old *(my call)*.
- **After:** every gateway reply must carry `x-litellm-model-id` starting with `laptop-`, and `x-litellm-attempted-fallbacks` absent or `0` (both documented at <https://docs.litellm.ai/docs/proxy/response_headers>; whether the model-id header names a fallback deployment is not documented, which is why the fallback count is checked too). A missing header counts as a failure. A failed check: the reply is discarded, the draft goes on to Anthropic, the log says `llm_gateway_not_laptop`, and the provider records `ok = false` so nothing more is sent until the next good check.

Together they leave one gap: a cloud fallback added to the gateway's `router_settings` for `perfect-day` is not visible in `/v1/model/info`, so at most one request could reach it before the after-check stops the rest. The runbook says never to add one.

**What gets recorded.** The `llm_generations` row records the model that answered, as today. For the gateway that is `gateway:` plus the `x-litellm-model-id` header (e.g. `gateway:laptop-perfect-day`): the reply body's `model` is usually just the alias the app asked for. A draft that fell through records the provider that finally answered; the gateway's failure is a log line with the reason category only (`llm_gateway_fell_through`, reason `unreachable | error | not_json | fact_check | timeout | unusable`), never event text (row 78's rule).

**What the gateway's reply must look like.** The same JSON as today (`_parse_json_reply`). Asking the gateway for JSON output (OpenAI `response_format`) is the builder's call, if LiteLLM passes it to Ollama correctly; the parse and the fact check decide either way.

### "Is it good enough yet?" (`manage.py llm compare`)

An admin command *(my call: on `scripts/admin.sh`, so it runs on the NUC against real entries)*:

- Picks the N most recent entries that have an AI draft (default 10).
- For each, builds the prompt in **events mode** from the entry's events and enrichments (a parent may since have edited or published the text, which would turn today's prompt into polish or hybrid mode and compare against the parent's words), sends it to the gateway, and runs the parse and the fact check. The comparison is the entry's stored text, labelled "stored (may be edited by the parent)" *(my call, from the builder check)*. Nothing is saved, no entry changes, no draft is counted against anyone's plan, and Anthropic is not called (the stored draft is the comparison).
- Prints per entry: passed or failed (and why), seconds taken, and the local title and body next to the stored one. With `--summary`, only the counts and timings.
- Refuses to run when the gateway is not set up. Works whether the switch is on or off.

It prints entry text to Andrew's own terminal on the NUC, which `admin.sh` already does for other commands; nothing is written to a log.

### Privacy

- With the switch on, a draft's calendar text, weather and the parent's words go to the gateway on the NUC, then over Tailscale (WireGuard-encrypted) to Andrew's laptop. Only if that fails do they go to Anthropic, as today.
- The gateway's usage log keeps routing and token counts only, no prompt or reply text (`nuc/litellm-callbacks/cost_log_impl.py:8`). Whether LiteLLM's own container log or Ollama's prints prompt text on an error has to be checked before the switch is first turned on in production (see "Open for the builder").
- `design/08-security-privacy.md` § "What goes to the AI" gains one line saying where the text goes when the switch is on.

## Testing

- Unit tests for the provider order: off, on, on-but-not-set-up, and a failed switch read.
- The draft loop with a fake gateway, for each row of the table above, ending in Anthropic's draft being saved; and the gateway's draft saved when it passes.
- Rule suggestions: the gateway's 15 s limit leaves Anthropic its time.
- Admin card: not set up, off, on, the flip and its audit row, the last check's time and reason.
- The before and after checks: a non-laptop deployment in the group, a missing or wrong `x-litellm-model-id`, a non-zero fallback count, a stale check; each ends with Anthropic's draft and nothing more sent to the gateway.
- The 10-minute skip after a timeout.
- Compose: `api` and `worker` (and nothing else) join `perfect-day-llm-gateway` (a unit test reading `docker-compose.yml`, like `test_compose_storage.py`).
- No test calls a real gateway or a real model. Dev and CI run with the gateway not set up.

**After it ships (still off):** set up the settings on the NUC, add the `perfect-day` model on the gateway (Andrew's OK), run `llm compare` with the laptop on, and show Andrew the results. Turning the switch on stays his decision.

## Open for the builder

- What `99-teardown.sh` does when LiteLLM is still attached to the network.
- Whether to send `response_format` for JSON.
- Check that neither LiteLLM's container log nor Ollama logs prompt text on errors, before the first production use; if one does, say so to Andrew and propose the fix in the other project.
- Exact admin card wording.
