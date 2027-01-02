"""Plain email templates (row 127).

Each function takes only its arguments (links, counts text) and returns a
subject, a text body and a small inline-styled HTML body. No external images,
no tracking pixels. Links are full URLs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape

FOOTER = "Replies to this address aren't read. To reach us, use Contact on the site."


@dataclass(frozen=True)
class Rendered:
    subject: str
    text: str
    html: str


@dataclass(frozen=True)
class RoundupLine:
    text: str


def _link(url: str, label: str) -> str:
    u = escape(url, quote=True)
    return (
        f'<p style="margin:24px 0"><a href="{u}" style="background:#2f5d50;color:#ffffff;'
        f'padding:10px 18px;border-radius:6px;text-decoration:none">{escape(label)}</a></p>'
        f'<p style="font-size:13px;color:#555">Or paste this address into your browser:<br>'
        f'<a href="{u}">{escape(url)}</a></p>'
    )


def _page(paragraphs: list[str], body_html: str, footer_extra: str = "") -> str:
    ps = "".join(f'<p style="margin:0 0 12px">{escape(p)}</p>' for p in paragraphs)
    return (
        '<!doctype html><html><body style="margin:0;padding:24px;background:#faf8f5">'
        '<div style="max-width:520px;margin:0 auto;font-family:Georgia,serif;'
        'font-size:16px;line-height:1.5;color:#222">'
        f"{ps}{body_html}"
        '<hr style="border:none;border-top:1px solid #ddd;margin:24px 0">'
        f'<p style="font-size:12px;color:#777">{escape(FOOTER)}{footer_extra}</p>'
        "</div></body></html>"
    )


def moment(local: datetime) -> str:
    """A local time with its zone, for an email read who knows where: "December 29 at
    9:04 AM PST". A zone with no letters of its own ("-03") reads "UTC-03"."""
    zone = local.strftime("%Z")
    if not zone[:1].isalpha():
        zone = f"UTC{zone}"
    hour = local.hour % 12 or 12
    return f"{local:%B} {local.day} at {hour}:{local:%M} {'AM' if local.hour < 12 else 'PM'} {zone}"


def confirm_email(link: str) -> Rendered:
    paras = [
        "Welcome to Perfect Day. Please confirm your email address.",
        "This link works for 7 days. If you didn't sign up, you can ignore this email.",
    ]
    text = f"{paras[0]}\n\n{link}\n\n{paras[1]}\n\n{FOOTER}\n"
    return Rendered(
        "Confirm your email for Perfect Day",
        text,
        _page(paras, _link(link, "Confirm your email")),
    )


def password_reset(link: str) -> Rendered:
    paras = [
        "Someone asked to reset the password for your Perfect Day account.",
        "This link works for an hour. If it wasn't you, you can ignore this email.",
    ]
    text = f"{paras[0]}\n\n{link}\n\n{paras[1]}\n\n{FOOTER}\n"
    return Rendered(
        "Reset your Perfect Day password",
        text,
        _page(paras, _link(link, "Choose a new password")),
    )


# Forgot password sends these two emails as well, while the account is waiting to be deleted.
FORGOT_TOO = "Forgot your password? Restore first, then use Forgot password on the sign-in page."


def account_restore(link: str, when: str) -> Rendered:
    """*when* is the deadline as the person would read it (`moment`)."""
    paras = [
        f"Your Perfect Day account will be deleted on {when}.",
        "Changed your mind? This link restores your account until then. Once it's restored, "
        "sign in as usual.",
        "Want a copy of what is yours first? Sign in and choose Download my data.",
        FORGOT_TOO,
        "If you didn't delete your account, restore it, then use Forgot password on the "
        "sign-in page to choose a new password. If you did, there's nothing more to do.",
    ]
    text = f"{paras[0]}\n\n{link}\n\n" + "\n\n".join(paras[1:]) + f"\n\n{FOOTER}\n"
    return Rendered(
        "Your Perfect Day account is set to be deleted",
        text,
        _page(paras, _link(link, "Restore my account")),
    )


def data_downloaded() -> Rendered:
    """Row 159. It says nothing of what was in it."""
    paras = [
        "A copy of your Perfect Day data was just downloaded from your account.",
        "If that was you, there's nothing more to do.",
        "If it wasn't, open your Profile in Perfect Day and choose Sign out of all devices. "
        "Then choose a new password with Forgot password on the sign-in page. If you sign in "
        "with Google, check your Google account too.",
    ]
    text = "\n\n".join(paras) + f"\n\n{FOOTER}\n"
    return Rendered("Your Perfect Day data was downloaded", text, _page(paras, ""))


LAST_CHANCE_SUBJECT = "Last chance to restore your Perfect Day account"


def account_last_chance(link: str, when: str) -> Rendered:
    """The day before. It names the deadline and never says "tomorrow": it may go late."""
    paras = [
        f"Your Perfect Day account will be deleted for good on {when}. After that it "
        "can't be restored.",
        "This link restores your account until then. Once it's restored, sign in as usual.",
        "Want a copy of what is yours first? Sign in and choose Download my data.",
        FORGOT_TOO,
        "If you didn't delete your account, restore it, then use Forgot password on the "
        "sign-in page to choose a new password. If you did, there's nothing more to do.",
    ]
    text = f"{paras[0]}\n\n{link}\n\n" + "\n\n".join(paras[1:]) + f"\n\n{FOOTER}\n"
    return Rendered(
        LAST_CHANCE_SUBJECT,
        text,
        _page(paras, _link(link, "Restore my account")),
    )


def google_only(sign_in_link: str) -> Rendered:
    paras = [
        "Someone asked to reset the password for this address, but this account "
        "signs in with Google, so it has no password to reset.",
        "Use the link to sign in with Google. If it wasn't you, you can ignore this email.",
    ]
    text = f"{paras[0]}\n\n{paras[1]}\n\n{sign_in_link}\n\n{FOOTER}\n"
    return Rendered(
        "Signing in to Perfect Day",
        text,
        _page(paras, _link(sign_in_link, "Sign in")),
    )


def share_notice(
    entries: int, people: int, when: str, open_link: str, unsubscribe_link: str
) -> Rendered:
    """Row 169: entries that share themselves, before they do. *when*: the first of them."""
    if entries == 1:
        subject, button = "An entry is about to be shared", "Read it"
        with_whom = "1 person" if people == 1 else f"{people} people"
        paras = [
            f"An entry will be shared with {with_whom} on {when}, unless you stop it.",
            "Nobody checks that the story is true, so read it first.",
        ]
    else:
        subject, button = f"{entries} entries are about to be shared", "Read them"
        paras = [
            f"{entries} entries will be shared, the first on {when}, unless you stop them.",
            "Nobody checks that the stories are true, so read them first.",
        ]
    text = (
        "\n\n".join(paras) + f"\n\n{button}: {open_link}\n\n"
        f"{FOOTER}\nTurn off the emails before an entry shares itself: {unsubscribe_link}\n"
    )
    u = escape(unsubscribe_link, quote=True)
    extra = (
        f' <a href="{u}" style="color:#777">Turn off</a> the emails before an entry shares itself.'
    )
    return Rendered(subject, text, _page(paras, _link(open_link, button), extra))


def weekly_roundup(lines: list[RoundupLine], open_link: str, unsubscribe_link: str) -> Rendered:
    intro = "Here is what's new this week."
    body_lines = "\n".join(ln.text for ln in lines)
    text = (
        f"{intro}\n\n{body_lines}\n\nOpen Perfect Day: {open_link}\n\n"
        f"{FOOTER}\nUnsubscribe from the weekly round-up: {unsubscribe_link}\n"
    )
    items = "".join(f'<p style="margin:0 0 8px">{escape(ln.text)}</p>' for ln in lines)
    u = escape(unsubscribe_link, quote=True)
    extra = f' <a href="{u}" style="color:#777">Unsubscribe</a> from the weekly round-up.'
    html = _page([intro], items + _link(open_link, "Open Perfect Day"), extra)
    return Rendered("This week on Perfect Day", text, html)
