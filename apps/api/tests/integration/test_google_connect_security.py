"""Google connect is tied to the starting browser (S-5) and uses PKCE (row 129);
disconnect revokes at Google (S-8)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_redis
from app.core.security import encrypt_oauth_token
from app.models import OAuthToken, User
from tests.integration.google_helpers import CONNECT_COOKIE, connect_cookie_for

SCOPE_CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"


def _id_token(email: str) -> str:
    def b64url(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    return f"{b64url(b'{}')}.{b64url(json.dumps({'email': email, 'name': 'P'}).encode())}.sig"


async def _register(client: AsyncClient, email: str) -> dict:
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": "Password1!"}
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _authorize(client: AsyncClient, auth: dict) -> tuple[str, httpx.Response]:
    r = await client.get("/v1/integrations/google/authorize?scopes=calendar", headers=auth)
    assert r.status_code == 200, r.text
    return parse_qs(urlparse(r.json()["url"]).query)["state"][0], r


async def _callback(client: AsyncClient, state: str, headers: dict | None = None):
    token_response = {
        "access_token": "ya29.a",
        "refresh_token": "1//r",
        "expires_in": 3600,
        "scope": SCOPE_CALENDAR,
        "id_token": _id_token("p@gmail.com"),
    }
    with patch(
        "httpx.AsyncClient.post", AsyncMock(return_value=httpx.Response(200, json=token_response))
    ):
        return await client.get(
            "/v1/integrations/google/callback",
            params={"code": "c", "state": state, "scope": SCOPE_CALENDAR},
            headers=headers or {},
            follow_redirects=False,
        )


async def _token_count(db: AsyncSession, email: str) -> int:
    db.expire_all()
    uid = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
    rows = (await db.execute(select(OAuthToken).where(OAuthToken.user_id == uid))).scalars().all()
    return len(rows)


def _query(r) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}


async def test_callback_without_cookie_saves_nothing(client: AsyncClient, db_session: AsyncSession):
    auth = await _register(client, "sec-nocookie@example.com")
    state, _ = await _authorize(client, auth)

    r = await _callback(client, state)

    assert _query(r) == {"google": "failed", "reason": "browser_mismatch"}
    assert await _token_count(db_session, "sec-nocookie@example.com") == 0


async def test_callback_with_other_browsers_cookie_saves_nothing(
    client: AsyncClient, db_session: AsyncSession
):
    victim = await _register(client, "sec-victim@example.com")
    attacker = await _register(client, "sec-attacker@example.com")
    victim_state, _ = await _authorize(client, victim)
    attacker_state, _ = await _authorize(client, attacker)

    # The victim's browser holds a cookie from a different authorize.
    r = await _callback(client, attacker_state, headers=connect_cookie_for(victim_state))

    assert _query(r) == {"google": "failed", "reason": "browser_mismatch"}
    assert await _token_count(db_session, "sec-attacker@example.com") == 0

    # The refused attempt did not burn the legitimate user's nonce.
    ok = await _callback(client, attacker_state, headers=connect_cookie_for(attacker_state))
    assert _query(ok) == {"google": "connected"}


async def test_callback_with_matching_cookie_saves(client: AsyncClient, db_session: AsyncSession):
    auth = await _register(client, "sec-ok@example.com")
    state, _ = await _authorize(client, auth)

    r = await _callback(client, state, headers=connect_cookie_for(state))

    assert _query(r) == {"google": "connected"}
    assert await _token_count(db_session, "sec-ok@example.com") == 1


async def test_authorize_sets_the_cookie_the_callback_expects(client: AsyncClient):
    auth = await _register(client, "sec-set@example.com")
    state, resp = await _authorize(client, auth)

    header = resp.headers["set-cookie"]
    expected = connect_cookie_for(state)["Cookie"]
    assert header.startswith(expected)
    low = header.lower()
    assert "httponly" in low and "secure" in low and "samesite=lax" in low
    assert "path=/;" in low or low.endswith("path=/")
    assert "domain" not in low
    assert "max-age=600" in low


async def test_connect_cookie_is_host_prefixed(client: AsyncClient):
    auth = await _register(client, "sec-host@example.com")
    _, resp = await _authorize(client, auth)

    header = resp.headers["set-cookie"]
    assert header.startswith("__Host-pd_google_connect=")
    low = header.lower()
    assert "path=/" in low and "path=/v1" not in low
    assert "secure" in low and "httponly" in low and "samesite=lax" in low
    assert "domain" not in low


async def test_old_cookie_name_is_ignored(client: AsyncClient, db_session: AsyncSession):
    auth = await _register(client, "sec-old@example.com")
    state, _ = await _authorize(client, auth)
    value = connect_cookie_for(state)["Cookie"].split("=", 1)[1]

    r = await _callback(client, state, headers={"Cookie": f"pd_google_connect={value}"})

    assert _query(r) == {"google": "failed", "reason": "browser_mismatch"}
    assert await _token_count(db_session, "sec-old@example.com") == 0


async def test_non_ascii_cookie_is_a_mismatch_not_500(client: AsyncClient):
    auth = await _register(client, "sec-utf@example.com")
    state, _ = await _authorize(client, auth)

    r = await _callback(
        client, state, headers={"Cookie": f"{CONNECT_COOKIE}=é".encode()}
    )

    assert r.status_code == 307  # RedirectResponse's default
    assert _query(r) == {"google": "failed", "reason": "browser_mismatch"}
    assert r.headers["set-cookie"].lower().startswith(f"{CONNECT_COOKIE.lower()}=")
    assert "max-age=0" in r.headers["set-cookie"].lower()


async def test_cookie_cleared_after_callback(client: AsyncClient):
    auth = await _register(client, "sec-clear@example.com")

    def cleared(r) -> bool:
        h = r.headers.get("set-cookie", "").lower()
        return (
            h.startswith(f"{CONNECT_COOKIE.lower()}=")
            and "max-age=0" in h
            and "path=/" in h
        )

    state, _ = await _authorize(client, auth)
    assert cleared(await _callback(client, state, headers=connect_cookie_for(state)))  # success
    assert cleared(await _callback(client, state))  # refused (no cookie)
    state2, _ = await _authorize(client, auth)
    r = await client.get(
        "/v1/integrations/google/callback",
        params={"error": "access_denied", "state": state2},
        follow_redirects=False,
    )
    assert cleared(r)  # cancelled
    r = await client.get(
        "/v1/integrations/google/callback", params={"error": "boom"}, follow_redirects=False
    )
    assert cleared(r)  # failed


# --- PKCE (tracker row 129) --------------------------------------------------------


def _nonce(state: str) -> str:
    return json.loads(state.rsplit(".", 1)[0])["nonce"]


def _tokens_ok() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": "ya29.a",
            "refresh_token": "1//r",
            "expires_in": 3600,
            "scope": SCOPE_CALENDAR,
            "id_token": _id_token("p@gmail.com"),
        },
    )


async def _finish(client: AsyncClient, state: str, post: AsyncMock) -> httpx.Response:
    with patch("httpx.AsyncClient.post", post):
        return await client.get(
            "/v1/integrations/google/callback",
            params={"code": "the-code", "state": state, "scope": SCOPE_CALENDAR},
            headers=connect_cookie_for(state),
            follow_redirects=False,
        )


async def test_authorize_sends_an_s256_challenge_for_the_stored_verifier(client: AsyncClient):
    auth = await _register(client, "pkce-challenge@example.com")
    state, resp = await _authorize(client, auth)

    params = parse_qs(urlparse(resp.json()["url"]).query)
    key = f"oauth_nonce:{_nonce(state)}"
    verifier = await get_redis().get(key)
    assert re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)  # RFC 7636 section 4.1
    digest = hashlib.sha256(verifier.encode()).digest()
    assert params["code_challenge"] == [base64.urlsafe_b64encode(digest).decode().rstrip("=")]
    assert params["code_challenge_method"] == ["S256"]
    assert 0 < await get_redis().ttl(key) <= 600


async def test_verifier_never_reaches_the_browser(client: AsyncClient):
    auth = await _register(client, "pkce-hidden@example.com")
    state, resp = await _authorize(client, auth)
    verifier = await get_redis().get(f"oauth_nonce:{_nonce(state)}")

    assert len(verifier) >= 43
    assert verifier not in state
    assert verifier not in resp.text  # the URL and the rest of the reply
    assert verifier not in str(resp.headers)  # the cookie
    assert "code_verifier" not in resp.text

    r = await _finish(client, state, AsyncMock(return_value=_tokens_ok()))
    assert verifier not in r.headers["location"] and verifier not in str(r.headers)


async def test_each_connect_has_its_own_verifier(client: AsyncClient):
    auth = await _register(client, "pkce-fresh@example.com")
    first, _ = await _authorize(client, auth)
    second, _ = await _authorize(client, auth)

    r = get_redis()
    assert await r.get(f"oauth_nonce:{_nonce(first)}") != await r.get(
        f"oauth_nonce:{_nonce(second)}"
    )


async def test_token_exchange_posts_the_verifier(client: AsyncClient):
    auth = await _register(client, "pkce-exchange@example.com")
    state, _ = await _authorize(client, auth)
    verifier = await get_redis().get(f"oauth_nonce:{_nonce(state)}")
    post = AsyncMock(return_value=_tokens_ok())

    r = await _finish(client, state, post)

    assert _query(r) == {"google": "connected"}
    assert post.await_count == 1
    assert post.await_args.args[0] == "https://oauth2.googleapis.com/token"
    assert post.await_args.kwargs["data"]["code_verifier"] == verifier
    assert post.await_args.kwargs["data"]["code"] == "the-code"


async def test_a_connect_started_before_pkce_fails_without_calling_google(
    client: AsyncClient, db_session: AsyncSession
):
    auth = await _register(client, "pkce-old@example.com")
    state, _ = await _authorize(client, auth)
    # What the release before row 129 stored: no challenge went to Google.
    await get_redis().setex(f"oauth_nonce:{_nonce(state)}", 600, "1")
    post = AsyncMock(return_value=_tokens_ok())

    r = await _finish(client, state, post)

    assert _query(r) == {"google": "failed"}
    assert post.await_count == 0
    assert await _token_count(db_session, "pkce-old@example.com") == 0


async def test_second_callback_with_the_same_state_is_nonce_reuse(client: AsyncClient):
    auth = await _register(client, "pkce-reuse@example.com")
    state, _ = await _authorize(client, auth)
    post = AsyncMock(return_value=_tokens_ok())

    assert _query(await _finish(client, state, post)) == {"google": "connected"}
    r = await _finish(client, state, post)

    assert _query(r) == {"google": "failed", "reason": "nonce_reuse"}
    assert post.await_count == 1
    assert await get_redis().get(f"oauth_nonce:{_nonce(state)}") is None


@pytest.mark.parametrize(
    ("reply", "logged"),
    [
        (
            httpx.Response(
                400, json={"error": "invalid_grant", "error_description": "Missing code verifier."}
            ),
            "status=400 error=invalid_grant pkce=True",
        ),
        (
            httpx.Response(
                400, json={"error": "invalid_grant", "error_description": "Bad Request the-code"}
            ),
            "status=400 error=invalid_grant pkce=False",
        ),
        (httpx.Response(502, text="<html>the-code</html>"), "status=502 error=unknown pkce=False"),
        (httpx.Response(400, json=["the-code"]), "status=400 error=unknown pkce=False"),
        (
            httpx.Response(400, json={"error": "the-code\nforged line"}),
            "status=400 error=unknown pkce=False",
        ),
    ],
)
async def test_a_refused_exchange_is_logged_without_secrets(
    client: AsyncClient, caplog, reply: httpx.Response, logged: str
):
    auth = await _register(client, "pkce-log@example.com")
    state, _ = await _authorize(client, auth)
    verifier = await get_redis().get(f"oauth_nonce:{_nonce(state)}")

    r = await _finish(client, state, AsyncMock(return_value=reply))

    assert _query(r) == {"google": "failed", "reason": "token_exchange_failed"}
    lines = [m for m in caplog.messages if "Google token exchange failed" in m]
    assert len(lines) == 1 and lines[0].endswith(logged)
    assert verifier not in lines[0] and "the-code" not in lines[0]


async def _seed_token(db: AsyncSession, email: str, refresh: str | None = "1//refresh-secret"):
    uid = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
    db.add(
        OAuthToken(
            user_id=uid,
            provider="google",
            access_token_ciphertext=encrypt_oauth_token("ya29.access-secret"),
            refresh_token_ciphertext=encrypt_oauth_token(refresh) if refresh else None,
            scopes_granted=["calendar.readonly"],
            expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            google_email="p@gmail.com",
        )
    )
    await db.commit()


# --- A connect that saves nothing gives Google's grant back -------------------------


def _google(scope: str, email: str | None = "p@gmail.com", revoke_status: int = 200) -> AsyncMock:
    """Google's token and revoke endpoints; the tokens it hands out are new-*."""

    async def post(url: str, **_kwargs) -> httpx.Response:
        if url.endswith("/revoke"):
            return httpx.Response(revoke_status)
        body = {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
            "scope": scope,
        }
        if email:
            body["id_token"] = _id_token(email)
        return httpx.Response(200, json=body)

    return AsyncMock(side_effect=post)


def _revoked(post: AsyncMock) -> list[str]:
    calls = [c for c in post.await_args_list if c.args[0].endswith("/revoke")]
    return [c.kwargs["data"]["token"] for c in calls]


async def _connect(client: AsyncClient, auth: dict, post: AsyncMock, scopes: str, granted: str):
    r = await client.get(f"/v1/integrations/google/authorize?scopes={scopes}", headers=auth)
    state = parse_qs(urlparse(r.json()["url"]).query)["state"][0]
    with patch("httpx.AsyncClient.post", post):
        return await client.get(
            "/v1/integrations/google/callback",
            params={"code": "c", "state": state, "scope": granted},
            headers=connect_cookie_for(state),
            follow_redirects=False,
        )


@pytest.mark.parametrize("scopes", ["calendar", "photos"])
async def test_nothing_saved_and_nothing_connected_revokes_the_new_grant(
    client: AsyncClient, db_session: AsyncSession, scopes: str
):
    email = f"grant-none-{scopes}@example.com"
    auth = await _register(client, email)
    post = _google("openid email profile")

    r = await _connect(client, auth, post, scopes, "openid email profile")

    assert _query(r) == {"google": "partial", "missing": scopes}
    assert await _token_count(db_session, email) == 0
    assert _revoked(post) == ["new-refresh"]


async def test_wrong_account_keeps_the_grant(client: AsyncClient, db_session: AsyncSession):
    """It may be the connected account under a new address; revoking would end it."""
    auth = await _register(client, "grant-wrong@example.com")
    await _seed_token(db_session, "grant-wrong@example.com")  # p@gmail.com
    post = _google(SCOPE_CALENDAR, email="other@gmail.com")

    r = await _connect(client, auth, post, "calendar", SCOPE_CALENDAR)

    assert _query(r)["google"] == "wrong_account"
    assert _revoked(post) == []
    assert await _token_count(db_session, "grant-wrong@example.com") == 1


@pytest.mark.parametrize("scopes", ["calendar", "photos"])
async def test_a_working_connection_to_the_same_google_account_is_never_revoked(
    client: AsyncClient, db_session: AsyncSession, scopes: str
):
    email = f"grant-live-{scopes}@example.com"
    auth = await _register(client, email)
    await _seed_token(db_session, email)
    post = _google("openid email profile", email="P@Gmail.com")

    r = await _connect(client, auth, post, scopes, "openid email profile")

    assert _query(r) == {"google": "partial", "missing": scopes}
    assert _revoked(post) == []


async def test_a_working_connection_under_another_address_is_never_revoked(
    client: AsyncClient, db_session: AsyncSession
):
    auth = await _register(client, "grant-renamed@example.com")
    await _seed_token(db_session, "grant-renamed@example.com")
    post = _google("openid email profile", email="renamed@gmail.com")

    r = await _connect(client, auth, post, "calendar", "openid email profile")

    assert _query(r) == {"google": "partial", "missing": "calendar"}
    assert _revoked(post) == []


async def test_another_persons_connection_to_the_same_google_account_is_never_revoked(
    client: AsyncClient, db_session: AsyncSession
):
    await _register(client, "grant-partner@example.com")
    await _seed_token(db_session, "grant-partner@example.com")
    auth = await _register(client, "grant-shared@example.com")
    post = _google("openid email profile")

    r = await _connect(client, auth, post, "calendar", "openid email profile")

    assert _query(r) == {"google": "partial", "missing": "calendar"}
    assert _revoked(post) == []


async def test_a_grant_is_kept_when_google_does_not_say_whose_it_is(client: AsyncClient):
    auth = await _register(client, "grant-unnamed@example.com")
    post = _google("openid", email=None)

    r = await _connect(client, auth, post, "calendar", "openid")

    assert _query(r) == {"google": "partial", "missing": "calendar"}
    assert _revoked(post) == []


async def test_a_grant_is_kept_when_a_working_connection_has_no_saved_account(
    client: AsyncClient, db_session: AsyncSession
):
    """Older rows have no Google address, so any of them could be this account."""
    await _register(client, "grant-oldrow@example.com")
    await _seed_token(db_session, "grant-oldrow@example.com")
    await db_session.execute(update(OAuthToken).values(google_email=None))
    await db_session.commit()
    auth = await _register(client, "grant-newcomer@example.com")
    post = _google("openid email profile")

    await _connect(client, auth, post, "calendar", "openid email profile")

    assert _revoked(post) == []


async def test_a_lost_connection_does_not_keep_the_new_grant(
    client: AsyncClient, db_session: AsyncSession
):
    auth = await _register(client, "grant-lost@example.com")
    await _seed_token(db_session, "grant-lost@example.com")
    await db_session.execute(update(OAuthToken).values(revoked_at=datetime.now(tz=UTC)))
    await db_session.commit()
    post = _google("openid email profile", revoke_status=503)

    r = await _connect(client, auth, post, "calendar", "openid email profile")

    # Google refusing the revoke changes nothing for the person.
    assert _query(r) == {"google": "partial", "missing": "calendar"}
    assert _revoked(post) == ["new-refresh"]
    assert await _token_count(db_session, "grant-lost@example.com") == 1


async def test_result_goes_before_a_fragment_in_return_to(client: AsyncClient):
    auth = await _register(client, "frag@example.com")
    for return_to, path, query in (
        ("/photos#top", "/photos", {"google": "connected"}),
        ("/photos?tab=a#top?x", "/photos", {"tab": "a", "google": "connected"}),
    ):
        r = await client.get(
            "/v1/integrations/google/authorize",
            params={"scopes": "calendar", "return_to": return_to},
            headers=auth,
        )
        state = parse_qs(urlparse(r.json()["url"]).query)["state"][0]
        done = await _finish(client, state, AsyncMock(return_value=_tokens_ok()))

        assert _query(done) == query
        assert urlparse(done.headers["location"]).path == path
        assert urlparse(done.headers["location"]).fragment == return_to.split("#", 1)[1]


async def test_disconnect_revokes_at_google_and_deletes_tokens(
    client: AsyncClient, db_session: AsyncSession
):
    auth = await _register(client, "sec-revoke@example.com")
    await _seed_token(db_session, "sec-revoke@example.com")
    post = AsyncMock(return_value=httpx.Response(200))

    with patch("httpx.AsyncClient.post", post):
        r = await client.delete("/v1/integrations/google", headers=auth)

    assert r.status_code == 204
    assert post.await_count == 1
    assert post.await_args.args[0] == "https://oauth2.googleapis.com/revoke"
    assert post.await_args.kwargs["data"] == {"token": "1//refresh-secret"}
    assert await _token_count(db_session, "sec-revoke@example.com") == 0
    assert (await client.get("/v1/integrations", headers=auth)).json() == []


async def test_disconnect_revokes_access_token_when_no_refresh_token(
    client: AsyncClient, db_session: AsyncSession
):
    auth = await _register(client, "sec-noref@example.com")
    await _seed_token(db_session, "sec-noref@example.com", refresh=None)
    post = AsyncMock(return_value=httpx.Response(200))

    with patch("httpx.AsyncClient.post", post):
        await client.delete("/v1/integrations/google", headers=auth)

    assert post.await_args.kwargs["data"] == {"token": "ya29.access-secret"}


async def test_disconnect_deletes_tokens_even_if_google_down(
    client: AsyncClient, db_session: AsyncSession, caplog
):
    auth = await _register(client, "sec-down@example.com")

    for failure in (
        AsyncMock(side_effect=httpx.ConnectTimeout("slow")),
        AsyncMock(return_value=httpx.Response(503)),
    ):
        await _seed_token(db_session, "sec-down@example.com")
        with patch("httpx.AsyncClient.post", failure):
            r = await client.delete("/v1/integrations/google", headers=auth)
        assert r.status_code == 204
        assert await _token_count(db_session, "sec-down@example.com") == 0

    assert "refresh-secret" not in caplog.text
    assert "access-secret" not in caplog.text
