"""Unit tests: the local AI gateway provider (tracker row 28)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from app.workers.llm_providers import GatewayFailure, GatewayProvider

KEY = "sk-test-0123456789abcdef"
LAPTOP = {"x-litellm-model-id": "laptop-perfect-day"}


def _settings(url: str = "http://litellm:4000/v1", key: str = KEY):
    return SimpleNamespace(llm_gateway_url=url, llm_gateway_key=key)


@pytest.fixture(autouse=True)
def configured():
    with (
        patch("app.workers.llm_providers.get_settings", return_value=_settings()),
        patch("app.services.llm_gateway.get_settings", return_value=_settings()),
    ):
        yield


def _body(content='{"title": "x"}', finish="stop", choices=True):
    data = {"usage": {"prompt_tokens": 12, "completion_tokens": 34}}
    data["choices"] = (
        [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}]
        if choices
        else []
    )
    return data


def _provider(handler):
    return GatewayProvider(transport=httpx.MockTransport(handler))


async def _failure(handler) -> GatewayFailure:
    with pytest.raises(GatewayFailure) as info:
        await _provider(handler).generate("s", "c", "d")
    return info.value


async def test_sends_the_fixed_model_and_both_messages():
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=_body(), headers=LAPTOP)

    await _provider(handler).generate("system text", "ctx", "data")
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "http://litellm:4000/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    sent = json.loads(request.content)
    assert sent["model"] == "perfect-day"
    assert sent["stream"] is False
    assert sent["messages"] == [
        {"role": "system", "content": "system text"},
        {"role": "user", "content": "ctx\n\ndata"},
    ]


async def test_good_reply_becomes_a_result():
    result = await _provider(lambda r: httpx.Response(200, json=_body(), headers=LAPTOP)).generate(
        "s", "c", "d"
    )
    assert result.raw_text == '{"title": "x"}'
    assert result.model == "gateway:laptop-perfect-day"
    assert (result.input_tokens, result.output_tokens) == (12, 34)


async def test_reply_not_from_the_laptop_is_refused():
    exc = await _failure(
        lambda r: httpx.Response(200, json=_body(), headers={"x-litellm-model-id": "nuc-chat-0.8b"})
    )
    assert exc.reason == "not_laptop"


async def test_missing_model_header_is_refused():
    exc = await _failure(lambda r: httpx.Response(200, json=_body()))
    assert exc.reason == "not_laptop"


async def test_fallback_count_is_refused():
    headers = {**LAPTOP, "x-litellm-attempted-fallbacks": "1"}
    exc = await _failure(lambda r: httpx.Response(200, json=_body(), headers=headers))
    assert exc.reason == "not_laptop"


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_server_error_is_unreachable(status):
    exc = await _failure(lambda r: httpx.Response(status, json={"error": "laptop down"}))
    assert exc.reason == "unreachable"


async def test_connect_error_is_unreachable():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    assert (await _failure(handler)).reason == "unreachable"


@pytest.mark.parametrize("status", [400, 401, 404])
async def test_client_error_is_error(status):
    exc = await _failure(lambda r: httpx.Response(status, json={"error": "bad"}))
    assert exc.reason == "error"


async def test_read_timeout_is_timeout():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    assert (await _failure(handler)).reason == "timeout"


@pytest.mark.parametrize(
    "body",
    [
        _body(choices=False),
        _body(content=None),
        _body(content=""),
        _body(finish="length"),
        {"usage": {}},
    ],
)
async def test_empty_or_cut_off_reply_is_unusable(body):
    exc = await _failure(lambda r: httpx.Response(200, json=body, headers=LAPTOP))
    assert exc.reason == "unusable"


async def test_malformed_json_body_is_unusable():
    exc = await _failure(lambda r: httpx.Response(200, content=b"<html>", headers=LAPTOP))
    assert exc.reason == "unusable"


async def test_key_never_in_the_error_text():
    def handlers():
        yield lambda r: httpx.Response(401, json={"error": f"bad key {KEY}"})
        yield lambda r: httpx.Response(503, text=f"down {KEY}")

        def boom(request):
            raise httpx.ConnectError(f"refused {KEY}", request=request)

        yield boom

    for handler in handlers():
        exc = await _failure(handler)
        assert KEY not in str(exc)
        assert KEY not in repr(exc)


def test_not_configured_without_url_or_key():
    for settings in (_settings(url=""), _settings(key="")):
        with patch("app.services.llm_gateway.get_settings", return_value=settings):
            assert GatewayProvider().is_configured() is False
    assert GatewayProvider().is_configured() is True
    assert GatewayProvider.name == "gateway"


async def test_request_disables_litellm_fallbacks():
    """Belt and braces: LiteLLM itself may never fall back for this request.

    https://docs.litellm.ai/docs/proxy/reliability ("Disable Fallbacks (Per Request/Key)")
    """
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=_body(), headers=LAPTOP)

    await _provider(handler).generate("s", "c", "d")
    assert json.loads(seen[0].content)["disable_fallbacks"] is True


@pytest.mark.asyncio
async def test_request_turns_off_thinking():
    """The laptop model (qwen3.5 9B) thinks before answering unless told not to: on the NUC
    (2026-12-07) a 400-token answer was all reasoning and no text, and 5 real drafts all hit the
    90 s limit. With reasoning_effort "none" the same request answered in under a second
    through LiteLLM, served by laptop-perfect-day."""
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=_body(), headers=LAPTOP)

    await _provider(handler).generate("s", "c", "d")
    assert json.loads(seen[0].content)["reasoning_effort"] == "none"
