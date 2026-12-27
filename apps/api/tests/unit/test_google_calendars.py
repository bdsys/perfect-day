"""Reading the list of a person's Google calendars (row 76)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.google_calendars import GoogleCalendar, list_calendars
from app.services.google_photos import GoogleAuthError, GoogleError, GoogleUnavailable


@pytest.fixture(autouse=True)
def no_waiting():
    with patch("app.services.google_calendars.asyncio.sleep", AsyncMock()):
        yield


async def _list(*answers: httpx.Response | Exception) -> tuple[list[GoogleCalendar], list]:
    seen: list[httpx.Request] = []
    left = iter(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        result = next(left)
        if isinstance(result, Exception):
            raise result
        return result

    real = httpx.AsyncClient
    with patch(
        "app.services.google_calendars.httpx.AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(answer), headers=kw["headers"]),
    ):
        return await list_calendars("secret"), seen


def _page(*items: dict, **extra) -> httpx.Response:
    return httpx.Response(200, json={"items": list(items), **extra})


async def test_every_page_main_first_then_own_then_shared():
    calendars, seen = await _list(
        _page(
            {"id": "z@x", "summary": "Zoe's team", "accessRole": "reader"},
            {"id": "f@x", "summary": "Fam", "summaryOverride": "Family", "accessRole": "owner"},
            nextPageToken="two",  # noqa: S106
        ),
        _page(
            {"id": "me@example.com", "summary": "me@example.com", "primary": True,
             "accessRole": "owner"},
            {"id": "gone@x", "deleted": True},
            {"id": "blank@x", "accessRole": "writer"},
            {"summary": "no id"},
        ),
    )
    assert calendars == [
        GoogleCalendar("primary", "me@example.com", shared=False),
        GoogleCalendar("f@x", "Family", shared=False),
        GoogleCalendar("blank@x", "Untitled calendar", shared=True),
        GoogleCalendar("z@x", "Zoe's team", shared=True),
    ]
    assert seen[0].url.params["minAccessRole"] == "reader"
    assert "pageToken" not in seen[0].url.params
    assert seen[1].url.params["pageToken"] == "two"  # noqa: S105
    assert seen[0].headers["Authorization"] == "Bearer secret"


@pytest.mark.parametrize(
    "slow_down",
    [
        httpx.Response(429),
        httpx.Response(503),
        httpx.Response(
            403, json={"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}
        ),
    ],
)
async def test_tries_again_when_google_says_slow_down(slow_down):
    calendars, seen = await _list(slow_down, _page({"id": "f@x", "summary": "Family"}))
    assert [c.name for c in calendars] == ["Family"]
    assert len(seen) == 2


async def test_gives_up_after_three():
    with pytest.raises(GoogleUnavailable):
        await _list(*[httpx.Response(429)] * 3)


async def test_no_network_says_nothing_about_the_address():
    with pytest.raises(GoogleUnavailable) as caught:
        await _list(httpx.ConnectError("https://secret.example"))
    assert "secret.example" not in str(caught.value)


@pytest.mark.parametrize("code", [401, 403])
async def test_refused(code):
    with pytest.raises(GoogleAuthError):
        await _list(httpx.Response(code, json={"error": "x"}))


@pytest.mark.parametrize("answer", [httpx.Response(400), httpx.Response(200, text="<html>")])
async def test_an_odd_answer_is_a_google_error(answer):
    with pytest.raises(GoogleError):
        await _list(answer)
