#!/usr/bin/env python3
"""Give the real-visitor check's test account its made-up diary (tracker row 135).

The account itself is made on the NUC first (`deploy/nuc-ops.md` § Real-visitor check):

    sudo ./scripts/admin.sh users create --email real-visitor-check@example.com \
        --tier free --password-stdin < password-file

Then, from a computer that can reach the API, with the password on stdin:

    apps/api/.venv/bin/python scripts/grafana/real_visitor_account.py \
        --api https://perfectday-api.andrewlass.com < password-file

It signs in as the account and, only where something is missing, agrees to the terms and
the AI (the check can't get past that screen otherwise: run this again in the release that
adds a change to app/core/agreement.py), turns every email off, makes one diary and one
published entry with one generated picture (shapes, no people), and signs out. It never
connects Google, so the account never scans and never reaches the AI. Running it again
changes nothing. The password is never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import sys
from dataclasses import dataclass
from datetime import date

import httpx

EMAIL = "real-visitor-check@example.com"
DIARY = "Synthetic check"
ENTRY = "Synthetic check entry"
TIMEZONE = "America/Los_Angeles"
# Not the diary's name, so the check's "click the diary" finds one thing on the page.
DISPLAY_NAME = "Uptime check"


@dataclass
class SeedResult:
    diary_id: str
    entry_id: str
    photo_id: str
    created: bool


class SeedError(Exception):
    pass


def picture() -> bytes:
    """A 640x480 PNG of coloured shapes: nothing anyone could mistake for a family photo."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (640, 480), (238, 242, 247))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 300, 220), fill=(66, 133, 244))
    draw.ellipse((340, 60, 600, 320), fill=(52, 168, 83))
    draw.rectangle((120, 260, 520, 440), fill=(251, 188, 5))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


async def _call(client: httpx.AsyncClient, method: str, path: str, **kw) -> httpx.Response:
    response = await client.request(method, path, **kw)
    if response.status_code >= 400:
        # Never the request body: it may hold the password.
        raise SeedError(f"{method} {path}: HTTP {response.status_code}")
    return response


async def seed(client: httpx.AsyncClient, email: str, password: str) -> SeedResult:
    login = await _call(
        client, "POST", "/v1/auth/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    created = False
    try:
        me = (await _call(client, "GET", "/v1/auth/me", headers=headers)).json()
        if me.get("agreement_needed", not me.get("ai_agreed_at")):
            await _call(
                client,
                "POST",
                "/v1/auth/ai-agreement",
                headers=headers,
                json={"version": me.get("agreement_version", 1)},
            )
        quiet = {"notify_comments": False, "notify_reactions": False, "notify_roundup": False}
        if any(me.get(k) is not False for k in quiet) or me.get("display_name") != DISPLAY_NAME:
            await _call(
                client,
                "PATCH",
                "/v1/auth/me",
                headers=headers,
                json={**quiet, "display_name": DISPLAY_NAME},
            )

        diaries = (await _call(client, "GET", "/v1/diaries", headers=headers)).json()
        diary = next((d for d in diaries if d["name"] == DIARY), None)
        if diary is None:
            diary = (
                await _call(
                    client,
                    "POST",
                    "/v1/diaries",
                    headers=headers,
                    json={"name": DIARY, "timezone": TIMEZONE},
                )
            ).json()
            created = True

        entries = (
            await _call(
                client,
                "GET",
                f"/v1/diaries/{diary['id']}/entries",
                headers=headers,
                params={"limit": 100},
            )
        ).json()
        entry = next((e for e in entries if e.get("title") == ENTRY), None)
        if entry is None:
            entry = (
                await _call(
                    client,
                    "POST",
                    f"/v1/diaries/{diary['id']}/entries",
                    headers=headers,
                    json={
                        "entry_date": date.today().isoformat(),
                        "title": ENTRY,
                        "body_markdown": "A made-up entry the site's uptime check opens.",
                    },
                )
            ).json()
            created = True

        if not entry.get("photos"):
            photo = (
                await _call(
                    client,
                    "POST",
                    "/v1/photos",
                    content=picture(),
                    headers={**headers, "Content-Type": "image/png"},
                )
            ).json()
            await _call(
                client,
                "POST",
                f"/v1/entries/{entry['id']}/photos",
                headers=headers,
                json={"photo_id": photo["id"]},
            )
            created = True
        if entry.get("status") != "published":
            await _call(client, "POST", f"/v1/entries/{entry['id']}/publish", headers=headers)
            created = True

        entry = (await _call(client, "GET", f"/v1/entries/{entry['id']}", headers=headers)).json()
        if len(entry["photos"]) != 1:
            raise SeedError(f"the entry has {len(entry['photos'])} photos, not 1")
        return SeedResult(
            diary_id=str(diary["id"]),
            entry_id=str(entry["id"]),
            photo_id=str(entry["photos"][0]["id"]),
            created=created,
        )
    finally:
        await client.post("/v1/auth/logout")


async def _main(api: str, password: str) -> int:
    async with httpx.AsyncClient(base_url=api, timeout=30) as client:
        result = await seed(client, EMAIL, password)
    print(
        f"{'Seeded' if result.created else 'Already seeded'}: diary {result.diary_id}, "
        f"entry {result.entry_id}, photo {result.photo_id}"
    )
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", required=True, help="the API's base URL")
    args = parser.parse_args(argv)
    password = sys.stdin.readline().rstrip("\n")
    if not password:
        print("No password on stdin.", file=sys.stderr)
        return 2
    try:
        return asyncio.run(_main(args.api.rstrip("/"), password))
    except SeedError as exc:
        print(f"Seeding failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
