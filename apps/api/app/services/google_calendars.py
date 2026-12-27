"""The Google calendars a person has (row 76), for the diary's "Calendars" card.

https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/list, which
accepts the ``calendar.readonly`` permission every connected owner has given.

Never log what this module handles: a calendar's id is often an email address, and its name
can say as much about a family as an event.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx

from app.services.calendar_choice import MAIN_CALENDAR
from app.services.google_photos import GoogleAuthError, GoogleError, GoogleUnavailable
from app.workers.calendar_sync import rate_limited

CALENDARS_URL = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
TIMEOUT = httpx.Timeout(10.0)
MAX_PAGES = 10  # of 250 calendars: a page token that never ends must not hold the request
TRIES = 3  # someone is waiting for the page, so far fewer than a scan's
MAX_NAME = 200


@dataclass(frozen=True)
class GoogleCalendar:
    id: str  # MAIN_CALENDAR for the main one, whatever Google's id for it is
    name: str
    shared: bool  # someone else's, shared with this person

    @property
    def main(self) -> bool:
        return self.id == MAIN_CALENDAR


async def list_calendars(access_token: str) -> list[GoogleCalendar]:
    """The person's calendars whose events they can read: the main one, theirs, then others'.

    Raises GoogleAuthError when they must reconnect, GoogleUnavailable when it may pass.
    """
    params: dict[str, str | int] = {"minAccessRole": "reader", "maxResults": 250}
    found: dict[str, GoogleCalendar] = {}
    async with httpx.AsyncClient(
        timeout=TIMEOUT, headers={"Authorization": f"Bearer {access_token}"}
    ) as client:
        for _ in range(MAX_PAGES):
            page = await _page(client, params)
            for item in page.get("items") or []:
                calendar = _calendar(item)
                if calendar is not None:
                    found[calendar.id] = calendar
            if not page.get("nextPageToken"):
                break
            params["pageToken"] = page["nextPageToken"]
    return sorted(found.values(), key=lambda c: (not c.main, c.shared, c.name.casefold(), c.id))


async def _page(client: httpx.AsyncClient, params: dict[str, str | int]) -> dict:
    for attempt in range(TRIES):
        if attempt:
            await asyncio.sleep(attempt)
        try:
            resp = await client.get(CALENDARS_URL, params=params)
        except httpx.HTTPError as exc:
            # Its text can hold the address asked for; the type says enough.
            raise GoogleUnavailable(f"calendar list: {type(exc).__name__}") from None
        if resp.status_code < 500 and not rate_limited(resp):
            break
    code = resp.status_code
    if code >= 500 or rate_limited(resp):
        raise GoogleUnavailable(f"calendar list {code}")
    if code in (401, 403):
        raise GoogleAuthError(f"calendar list {code}")
    try:
        body = resp.json() if code == 200 else None
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise GoogleError(f"calendar list {code}")
    return body


def _calendar(item: object) -> GoogleCalendar | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item.get("deleted"):
        return None
    name = str(item.get("summaryOverride") or item.get("summary") or "").strip()[:MAX_NAME]
    return GoogleCalendar(
        id=MAIN_CALENDAR if item.get("primary") else item["id"],
        name=name or "Untitled calendar",
        shared=not item.get("primary") and item.get("accessRole") != "owner",
    )
