"""Phone notices: keys, encryption, the signed header and which addresses we post to."""

from __future__ import annotations

import http_ece
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from structlog.testing import capture_logs

from app.core.config import get_settings
from app.services import web_push
from app.services.web_push import _b64, _point, _unb64

SECRET = "11" * 32
FCM = "https://fcm.googleapis.com/fcm/send/abc:DEF-123_x"


def _browser() -> tuple[ec.EllipticCurvePrivateKey, dict[str, str]]:
    key = ec.generate_private_key(ec.SECP256R1())
    return key, {"p256dh": _b64(_point(key.public_key())), "auth": _b64(b"a" * 16)}


@pytest.fixture
def key_set(monkeypatch):
    monkeypatch.setenv("VAPID_PRIVATE_KEY", SECRET)
    monkeypatch.setenv("WEB_BASE_URL", "https://perfectday.example")
    get_settings.cache_clear()
    web_push._tokens.clear()


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_encryption_is_rfc_8291():
    """The example in RFC 8291, section 5 and appendix A: same input, same bytes."""
    as_key = _unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
    body = http_ece.encrypt(
        b"When I grow up, I want to be a watermelon",
        salt=_unb64("DGv6ra1nlYgDCS1FRnbzlw"),
        private_key=ec.derive_private_key(int.from_bytes(as_key, "big"), ec.SECP256R1()),
        dh=_unb64(
            "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
        ),
        auth_secret=_unb64("BTBZMqHH6r4Tts7J_aSIgg"),
        version="aes128gcm",
    )
    assert _b64(body) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS"
        "6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qu"
        "lcy4a-fN"
    )


@pytest.mark.parametrize(
    ("endpoint", "relay"),
    [
        (FCM, "google"),
        ("https://jmt17.google.com/fcm/send/abc", "google"),
        ("https://updates.push.services.mozilla.com/wpush/v2/abc", "mozilla"),
        ("https://updates.push.services.mozilla.com:443/wpush/v2/abc", "mozilla"),
        ("https://web.push.apple.com/QAbc", "apple"),
        ("https://api.push.apple.com/3/abc", "apple"),
    ],
)
def test_known_push_services(endpoint, relay):
    found = web_push.relay_of(endpoint)
    assert found is not None and found[0] == relay


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        "http://fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8080/x",
        "https://fcm.googleapis.com",
        "https://fcm.googleapis.com.evil.example/x",
        "https://evil.example/fcm.googleapis.com/x",
        "https://user@fcm.googleapis.com/x",
        "https://fcm.googleapis.com@evil.example/x",
        "https://fcm.googleapis.com\\@evil.example/x",
        "https://evil.example#@fcm.googleapis.com/x",
        "https://fcm.googleapis.com/x\n",
        "https://fcm.googleapis.com/x y",
        "https://push.apple.com.evil.example/x",
        "https://evilpush.apple.com/x",
        "https://.push.apple.com/x",
        "https://127.0.0.1/x",
        "https://localhost/x",
        "https://[::1]/x",
        "https://garage:3900/x",
        "https://wns2-by3p.notify.windows.com/w/?token=x",
        "https://fcm.googleapis.com/" + "a" * 1000,
    ],
)
async def test_any_other_address_is_refused_and_never_asked(endpoint, key_set):
    assert web_push.relay_of(endpoint) is None

    def handler(request):
        raise AssertionError("asked")

    _, keys = _browser()
    result = await web_push.send(_client(handler), endpoint=endpoint, title="A new entry", **keys)
    assert result.kind == "gone"


@pytest.mark.parametrize("bad", ["", "zz", "11" * 31, "00" * 32, "ff" * 32])
def test_no_usable_key_means_no_public_key(bad, monkeypatch):
    monkeypatch.setenv("VAPID_PRIVATE_KEY", bad)
    get_settings.cache_clear()
    web_push._private_key.cache_clear()
    with capture_logs() as logs:
        assert web_push.public_key() is None
    assert not bad or bad not in str(logs)


def test_browser_keys():
    _, good = _browser()
    assert web_push.valid_browser_keys(**good)
    assert not web_push.valid_browser_keys(good["p256dh"], _b64(b"short"))
    assert not web_push.valid_browser_keys(_b64(b"\x04" + b"\x01" * 64), good["auth"])
    assert not web_push.valid_browser_keys("***", good["auth"])
    assert not web_push.valid_browser_keys("é", good["auth"])


async def test_what_is_sent(key_set):
    browser, keys = _browser()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201)

    client = _client(handler)
    for title in ("A new entry from Dad", "A new entry from Grandma Rosalind"):
        result = await web_push.send(client, endpoint=FCM, title=title, **keys)
        assert (result.kind, result.relay) == ("sent", "google")

    request = seen[0]
    assert (request.method, str(request.url)) == ("POST", FCM)
    assert request.headers["Content-Encoding"] == "aes128gcm"
    assert request.headers["TTL"] == str(12 * 3600)
    # Only that browser can read it, and its size says nothing.
    plain = http_ece.decrypt(
        request.content, private_key=browser, auth_secret=b"a" * 16, version="aes128gcm"
    )
    assert plain.strip() == b'{"title": "A new entry from Dad"}'
    assert b"Dad" not in request.content
    assert len(seen[0].content) == len(seen[1].content)

    # RFC 8292: signed by the key the browser subscribed with, for this service only.
    scheme, rest = request.headers["Authorization"].split(" ", 1)
    token, k = (part.split("=", 1)[1] for part in rest.split(", "))
    assert scheme == "vapid"
    assert k == web_push.public_key()
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _unb64(k))
    claims = jwt.decode(
        token, public, algorithms=["ES256"], audience="https://fcm.googleapis.com"
    )
    assert claims["sub"] == "https://perfectday.example"
    # The same token again: Apple asks not to make new ones all the time.
    assert seen[1].headers["Authorization"] == request.headers["Authorization"]


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (201, "sent"),
        (404, "gone"),
        (410, "gone"),
        (429, "retry"),
        (500, "retry"),
        (503, "retry"),
        (400, "failed"),
        (403, "failed"),
        (413, "failed"),
        (302, "failed"),
    ],
)
async def test_answers(status, kind, key_set):
    asked = []

    def handler(request):
        asked.append(request)
        return httpx.Response(status, headers={"Location": "http://localhost/x"})

    _, keys = _browser()
    result = await web_push.send(_client(handler), endpoint=FCM, title="x", **keys)
    assert (result.kind, result.code) == (kind, str(status))
    assert len(asked) == 1  # a redirect is not followed


async def test_a_network_error_may_pass_and_keeps_the_address_out(key_set):
    def handler(request):
        raise httpx.ConnectTimeout(f"no answer from {request.url}")

    _, keys = _browser()
    result = await web_push.send(_client(handler), endpoint=FCM, title="x", **keys)
    assert (result.kind, result.code) == ("retry", "ConnectTimeout")
    assert "fcm/send" not in repr(result)
