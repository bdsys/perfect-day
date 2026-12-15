"""LLM provider abstraction: the local gateway (row 28, when switched on), Anthropic, Gemini."""

from __future__ import annotations

from typing import Any, NamedTuple, Protocol, runtime_checkable

import httpx
import structlog

from app.core.config import get_settings

log = structlog.get_logger()


# ---------------------------------------------------------------------------
# Result and error types
# ---------------------------------------------------------------------------


class UsagePart(NamedTuple):
    """One billed attempt inside a call, at its own model's rates (row 109)."""

    model: str
    input_tokens: int | None
    output_tokens: int | None
    cache_write_tokens: int | None = None
    cache_read_tokens: int | None = None


class LLMResult(NamedTuple):
    raw_text: str
    input_tokens: int | None
    output_tokens: int | None
    model: str
    # Row 109, for the cost: prompt-cache tokens, billed apart from input_tokens.
    cache_write_tokens: int | None = None
    cache_read_tokens: int | None = None
    # Every billed attempt of the call, when the provider reports them apart (Anthropic's
    # refusal fallback runs a second model inside one call). None: the fields above are
    # the whole bill.
    billed_parts: tuple[UsagePart, ...] | None = None


class LLMTransientError(Exception):
    """5xx / rate-limit / network error — caller may retry or failover."""


class LLMPermanentError(Exception):
    """4xx auth / bad request — caller should NOT retry (config bug)."""


class LLMUnusableResponseError(Exception):
    """The model answered, but not with a draft: it was cut off, or it declined.

    Not retried and not sent to another provider. The caller records a failed
    generation and leaves the entry as it was.

    ``result`` holds the model and token counts of the reply, which was still billed
    (row 109); its text is empty.
    """

    def __init__(self, message: str, result: LLMResult | None = None) -> None:
        super().__init__(message)
        self.result = result


def _count(value: object) -> int | None:
    """A token count from a provider's usage block, or None when it gave none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# ---------------------------------------------------------------------------
# Provider protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    async def generate(
        self,
        system: str,
        diary_context: str,
        entry_data: str,
    ) -> LLMResult: ...


# ---------------------------------------------------------------------------
# Anthropic provider
# ---------------------------------------------------------------------------

# Thinking happens before the text and counts against max_tokens, so the cap
# has to cover both. A draft itself is a few hundred tokens.
_ANTHROPIC_MAX_TOKENS = 16000
# If the model declines a request, the API re-runs it once on Anthropic's
# recommended substitute inside the same call. The scalar "default" form is
# sent through extra_body: the SDK types only the list form.
_REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_UNUSABLE_STOP_REASONS = frozenset({"max_tokens", "refusal"})


class AnthropicProvider:
    name = "anthropic"

    def is_configured(self) -> bool:
        return bool(get_settings().anthropic_api_key)

    async def generate(self, system: str, diary_context: str, entry_data: str) -> LLMResult:
        import anthropic

        settings = get_settings()
        model = settings.anthropic_model

        try:
            async with anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key) as client:
                response = await client.beta.messages.create(
                    model=model,
                    max_tokens=_ANTHROPIC_MAX_TOKENS,
                    # The model's own default, stated so a change of default
                    # upstream cannot change drafts unnoticed.
                    output_config={"effort": "medium"},
                    betas=[_REFUSAL_FALLBACK_BETA],
                    extra_body={"fallbacks": "default"},
                    system=system,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "text",
                                    "text": diary_context,
                                    # Has no effect today: this block is below the
                                    # minimum cacheable size (review finding L-2).
                                    "cache_control": {"type": "ephemeral"},
                                },
                                {"type": "text", "text": entry_data},
                            ],
                        }
                    ],
                )
        except anthropic.AuthenticationError as e:
            raise LLMPermanentError(str(e)) from e
        except anthropic.BadRequestError as e:
            raise LLMPermanentError(str(e)) from e
        except anthropic.APIError as e:
            raise LLMTransientError(str(e)) from e

        usage = response.usage
        billed = LLMResult(
            raw_text="",
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            # The model that answered, which is the substitute after a refusal fallback.
            model=response.model or model,
            cache_write_tokens=_count(getattr(usage, "cache_creation_input_tokens", None)),
            cache_read_tokens=_count(getattr(usage, "cache_read_input_tokens", None)),
            billed_parts=_anthropic_billed_parts(response, model),
        )
        if response.stop_reason in _UNUSABLE_STOP_REASONS:
            raise LLMUnusableResponseError(f"stop_reason={response.stop_reason}", billed)
        # The reply opens with a thinking block; the draft is the first text block.
        raw = next((block.text for block in response.content if block.type == "text"), None)
        if raw is None:
            raise LLMUnusableResponseError("no text block in response", billed)

        return billed._replace(raw_text=raw)


# Refusals before any output that are billed all the same, from "How refusals are billed" on
# https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback (checked
# 2026-12-15; Anthropic says the list may change). Any refusal that produced output is billed.
BILLED_REFUSAL_CATEGORIES = frozenset({"bio", "frontier_llm", "reasoning_extraction"})


def _declined_and_free(output_tokens: int | None, category: object) -> bool:
    return not output_tokens and category not in BILLED_REFUSAL_CATEGORIES


def _anthropic_billed_parts(response: Any, requested: str) -> tuple[UsagePart, ...] | None:
    """What the call is billed for, attempt by attempt (row 109).

    With the refusal fallback, `usage.iterations` lists every attempt and the top-level usage
    only the one that wrote the reply; each attempt is billed at its own model's rates. An
    attempt that declined before any output is free unless its category is billed. A `fallback`
    content block marks each declined hop, in order, with its category.
    """
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    final_declined = getattr(response, "stop_reason", None) == "refusal"
    stop = getattr(response, "stop_details", None)
    final_category = getattr(stop, "category", None)
    iterations = getattr(usage, "iterations", None) or []
    if not iterations:
        out = _count(getattr(usage, "output_tokens", None))
        if final_declined and _declined_and_free(out, final_category):
            return ()
        return None
    hops = [
        getattr(getattr(block, "trigger", None), "category", None)
        for block in getattr(response, "content", None) or []
        if getattr(block, "type", None) == "fallback"
    ]
    parts: list[UsagePart] = []
    declined_seen = 0
    for it in iterations:
        out = _count(getattr(it, "output_tokens", None))
        if getattr(it, "type", None) == "message" and declined_seen < len(hops):
            category = hops[declined_seen]
            declined_seen += 1
            if _declined_and_free(out, category):
                continue
        elif final_declined and _declined_and_free(out, final_category):
            continue
        parts.append(
            UsagePart(
                model=getattr(it, "model", None) or requested,
                input_tokens=_count(getattr(it, "input_tokens", None)),
                output_tokens=out,
                cache_write_tokens=_count(getattr(it, "cache_creation_input_tokens", None)),
                cache_read_tokens=_count(getattr(it, "cache_read_input_tokens", None)),
            )
        )
    return tuple(parts)


# ---------------------------------------------------------------------------
# Gemini provider
# ---------------------------------------------------------------------------


class GeminiProvider:
    name = "gemini"

    def is_configured(self) -> bool:
        return bool(get_settings().gemini_api_key)

    async def generate(self, system: str, diary_context: str, entry_data: str) -> LLMResult:
        from google import genai
        from google.genai import errors as genai_errors
        from google.genai import types as genai_types

        settings = get_settings()
        model_id = settings.gemini_model
        client = genai.Client(api_key=settings.gemini_api_key)

        contents = diary_context + "\n\n" + entry_data

        config_kwargs: dict = {
            "system_instruction": system,
            "max_output_tokens": 2048,
        }
        # 2.5 Flash supports thinking_budget=0 to disable thinking entirely.
        # 2.5 Pro does not — its minimum is 128 and passing 0 returns HTTP 400.
        # Conditioning on "flash" covers gemini-2.5-flash and gemini-2.5-flash-lite;
        # Pro and unknown models get the API's default (dynamic thinking).
        if "flash" in model_id.lower():
            config_kwargs["thinking_config"] = genai_types.ThinkingConfig(thinking_budget=0)

        try:
            response = await client.aio.models.generate_content(
                model=model_id,
                contents=contents,
                config=genai_types.GenerateContentConfig(**config_kwargs),
            )
        except genai_errors.APIError as e:
            # 401/403 → permanent (bad key); 429/5xx → transient
            if hasattr(e, "code") and e.code in (401, 403):
                raise LLMPermanentError(str(e)) from e
            raise LLMTransientError(str(e)) from e
        except Exception as e:
            raise LLMTransientError(str(e)) from e

        raw = response.text or ""
        usage = response.usage_metadata if hasattr(response, "usage_metadata") else None
        return LLMResult(
            raw_text=raw,
            input_tokens=getattr(usage, "prompt_token_count", None) if usage else None,
            output_tokens=getattr(usage, "candidates_token_count", None) if usage else None,
            model=model_id,
        )


# ---------------------------------------------------------------------------
# Local AI gateway (tracker row 28)
# ---------------------------------------------------------------------------

# The callers' own limits (90 s for a draft, 15 s for rule suggestions) govern; this
# only keeps a forgotten request from hanging for ever.
_GATEWAY_HTTP_TIMEOUT = 120.0


class GatewayFailure(Exception):
    """The gateway did not produce a usable laptop answer. Always: next provider.

    ``reason`` is one of unreachable | error | timeout | unusable | not_laptop. The
    message is the reason only: an error's own text could carry the key or event text.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class GatewayProvider:
    """Andrew's LiteLLM gateway, OpenAI-style, laptop models only.

    Design: docs/superpowers/specs/2026-12-06-llm-gateway-design.md
    """

    name = "gateway"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def is_configured(self) -> bool:
        from app.services.llm_gateway import is_set_up

        return is_set_up()

    async def generate(self, system: str, diary_context: str, entry_data: str) -> LLMResult:
        from app.services.llm_gateway import GATEWAY_MODEL, reply_is_laptop

        settings = get_settings()
        url = settings.llm_gateway_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": GATEWAY_MODEL,
            "stream": False,
            # LiteLLM itself may never fall back for this request, whatever its config
            # says: https://docs.litellm.ai/docs/proxy/reliability (final review I-3).
            "disable_fallbacks": True,
            # No hidden reasoning: the laptop's qwen3.5 otherwise spends its whole answer
            # thinking and every draft hits the time limit (measured on the NUC 2026-12-07:
            # 0.9 s instead of none in 90 s). LiteLLM turns this into Ollama's think=false.
            "reasoning_effort": "none",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": diary_context + "\n\n" + entry_data},
            ],
        }
        headers = {"Authorization": f"Bearer {settings.llm_gateway_key}"}
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=_GATEWAY_HTTP_TIMEOUT
            ) as client:
                response = await client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            raise GatewayFailure("timeout") from None
        except httpx.HTTPError:
            raise GatewayFailure("unreachable") from None

        if response.status_code >= 500:
            raise GatewayFailure("unreachable")
        if response.status_code != 200:
            raise GatewayFailure("error")
        if not reply_is_laptop(response.headers):
            raise GatewayFailure("not_laptop")
        try:
            body = response.json()
            choice = body["choices"][0]
            text = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise GatewayFailure("unusable") from None
        if not isinstance(text, str) or not text.strip() or choice.get("finish_reason") == "length":
            raise GatewayFailure("unusable")
        usage = body.get("usage") or {}
        return LLMResult(
            raw_text=text,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            model="gateway:" + response.headers["x-litellm-model-id"],
        )
