"""Every API route is either open to an account that hasn't accepted the current terms, or
refused (tracker row 133). A new route fails here until it is on one of the two lists.

Refused is the default: use `get_current_user`, and add the route to BLOCKED. OPEN is for
what someone who won't accept still needs, and for routes that nobody signs in to.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.core.auth import (
    get_current_user,
    get_current_user_before_agreeing,
    get_current_user_within_grace,
)

# Nobody signs in to these: guests, links from an email, signing in and out.
NO_ACCOUNT = """
GET /healthz
POST /v1/photos/download/file
POST /v1/export/file
GET /readyz
POST /v1/auth/register
GET /v1/auth/sign-in-notice
POST /v1/auth/login
POST /v1/auth/social/google
POST /v1/auth/refresh
POST /v1/auth/logout
POST /v1/auth/account/restore-link
POST /v1/auth/email/confirm
POST /v1/auth/password/forgot
POST /v1/auth/password/reset
GET /v1/email/unsubscribe
POST /v1/email/unsubscribe
GET /v1/integrations/google/callback
GET /v1/plans
GET /v1/public/{token}
POST /v1/public/{token}/items/{item_id}/claims
DELETE /v1/public/{token}/claims/{claim_id}
POST /v1/public/{token}/rsvps
GET /v1/public/{token}/rsvp
POST /v1/public/{token}/rsvp
DELETE /v1/public/{token}/rsvp
POST /v1/public/{token}/photo-senders
POST /v1/public/{token}/photos
GET /v1/public/{token}/photos
GET /v1/public/{token}/photos/{photo_id}/thumb
DELETE /v1/public/{token}/photos/{photo_id}
"""

# Signed in, and open before accepting: agreeing itself, restoring or deleting the account,
# signing out everywhere, the rest of the Profile page, and Contact.
OPEN = """
GET /v1/auth/me
POST /v1/auth/ai-agreement
POST /v1/auth/account/restore
GET /v1/auth/account/handover-options
DELETE /v1/auth/account
POST /v1/auth/logout-all
POST /v1/auth/email/confirm/send
GET /v1/auth/me/plan
PATCH /v1/auth/me
GET /v1/auth/me/avatar
PUT /v1/auth/me/avatar
DELETE /v1/auth/me/avatar
GET /v1/auth/me/avatars
GET /v1/auth/me/avatars/{avatar_id}
PUT /v1/auth/me/avatars/{avatar_id}/use
DELETE /v1/auth/me/avatars/{avatar_id}
GET /v1/auth/me/push
PUT /v1/auth/me/push
POST /v1/auth/me/push/check
POST /v1/auth/me/push/off
GET /v1/integrations
DELETE /v1/integrations/google
POST /v1/developer-messages
GET /v1/export
POST /v1/export/sign-in-again
POST /v1/export/ticket
"""

BLOCKED = """
GET /v1/diaries
POST /v1/diaries
GET /v1/diaries/trash
GET /v1/diaries/{diary_id}
PATCH /v1/diaries/{diary_id}
DELETE /v1/diaries/{diary_id}
POST /v1/diaries/{diary_id}/restore
POST /v1/diaries/{diary_id}/invitations
GET /v1/diaries/{diary_id}/invitations
DELETE /v1/diaries/{diary_id}/invitations/{invitation_id}
POST /v1/diaries/{diary_id}/invitations/{invitation_id}/new-link
POST /v1/diaries/{diary_id}/members
GET /v1/diaries/{diary_id}/permissions
PATCH /v1/diaries/{diary_id}/permissions/{user_id}
DELETE /v1/diaries/{diary_id}/permissions/{user_id}
GET /v1/diaries/{diary_id}/outside
POST /v1/diaries/{diary_id}/outside/remove
POST /v1/diaries/{diary_id}/handover/decline
GET /v1/friends
POST /v1/friends/remove
POST /v1/friend-links
DELETE /v1/friend-links/{link_id}
POST /v1/friend-links/look
POST /v1/friend-links/accept
GET /v1/invitations/{token}
POST /v1/invitations/{token}/accept
POST /v1/diaries/{diary_id}/wish-lists
GET /v1/diaries/{diary_id}/wish-lists
GET /v1/wish-lists/{wish_list_id}
PATCH /v1/wish-lists/{wish_list_id}
DELETE /v1/wish-lists/{wish_list_id}
POST /v1/wish-lists/{wish_list_id}/items
PATCH /v1/wish-list-items/{item_id}
DELETE /v1/wish-list-items/{item_id}
POST /v1/wish-lists/{wish_list_id}/publish
POST /v1/wish-lists/{wish_list_id}/unpublish
POST /v1/wish-lists/{wish_list_id}/link/off
POST /v1/wish-lists/{wish_list_id}/link/new
POST /v1/wish-lists/{wish_list_id}/send
POST /v1/wish-list-items/{item_id}/claim
DELETE /v1/wish-list-items/{item_id}/claim
DELETE /v1/wish-list-claims/{claim_id}
GET /v1/diaries/{diary_id}/coming-up
POST /v1/diaries/{diary_id}/parties
GET /v1/diaries/{diary_id}/parties
GET /v1/parties/{party_id}
PATCH /v1/parties/{party_id}
DELETE /v1/parties/{party_id}
POST /v1/parties/{party_id}/publish
POST /v1/parties/{party_id}/unpublish
POST /v1/parties/{party_id}/cancel
POST /v1/parties/{party_id}/uncancel
POST /v1/parties/{party_id}/link/off
POST /v1/parties/{party_id}/link/new
POST /v1/parties/{party_id}/send
POST /v1/parties/{party_id}/rsvp
DELETE /v1/parties/{party_id}/rsvp
DELETE /v1/party-rsvps/{rsvp_id}
POST /v1/parties/{party_id}/questions
PATCH /v1/party-questions/{question_id}
DELETE /v1/party-questions/{question_id}
POST /v1/diaries/{diary_id}/photo-requests
GET /v1/diaries/{diary_id}/photo-requests
DELETE /v1/photo-requests/{request_id}
POST /v1/entries/{entry_id}/photo-shares
GET /v1/entries/{entry_id}/photo-shares
DELETE /v1/photo-shares/{share_id}
POST /v1/photo-shares/claim
GET /v1/received-photos
DELETE /v1/received-photos/{received_id}
POST /v1/received-photos/{received_id}/add
GET /v1/diaries/{diary_id}/guest-photos
GET /v1/guest-photos/{photo_id}/image
POST /v1/guest-photos/{photo_id}/add
DELETE /v1/guest-photos/{photo_id}
GET /v1/photo-inbox
GET /v1/diaries/{diary_id}/entries/trash
GET /v1/diaries/{diary_id}/entries/ai-status
POST /v1/diaries/{diary_id}/drafts/seen
GET /v1/diaries/{diary_id}/entries
POST /v1/diaries/{diary_id}/entries
GET /v1/entries/{entry_id}
PATCH /v1/entries/{entry_id}
POST /v1/entries/{entry_id}/publish
PUT /v1/entries/{entry_id}/audience
POST /v1/entries/{entry_id}/suggestion/accept
DELETE /v1/entries/{entry_id}/suggestion
POST /v1/entries/{entry_id}/unpublish
POST /v1/entries/{entry_id}/self-share/stop
GET /v1/self-shares
DELETE /v1/entries/{entry_id}
POST /v1/entries/{entry_id}/restore
POST /v1/entries/{entry_id}/regenerate
GET /v1/diaries/{diary_id}/drafts
GET /v1/diaries/{diary_id}/entries/month
POST /v1/diaries/{diary_id}/entries/search
GET /v1/feed
POST /v1/feed/seen
POST /v1/diaries/{diary_id}/entries/seen
GET /v1/diaries/{diary_id}/talk/new
POST /v1/diaries/{diary_id}/talk/seen
POST /v1/entries/{entry_id}/talk/seen
POST /v1/diaries/{diary_id}/looked
GET /v1/feed/summary
GET /v1/feed/on-this-day
GET /v1/diaries/{diary_id}/on-this-day
GET /v1/diaries/{diary_id}/special-days
POST /v1/diaries/{diary_id}/special-days/entry
GET /v1/diaries/{diary_id}/special-days/childs
GET /v1/special-days
PUT /v1/special-days/choice
PUT /v1/special-days/skip
GET /v1/people/{user_id}/avatar
GET /v1/entries/{entry_id}/talk
GET /v1/entries/{entry_id}/taggable
GET /v1/entries/{entry_id}/who-can-see
GET /v1/entries/{entry_id}/mentionable
POST /v1/entries/{entry_id}/tags
POST /v1/entries/{entry_id}/tags/remove
PUT /v1/entries/{entry_id}/reaction
DELETE /v1/entries/{entry_id}/reaction
POST /v1/entries/{entry_id}/comments
DELETE /v1/entries/{entry_id}/comments/{comment_id}
PUT /v1/entries/{entry_id}/comments/{comment_id}/reaction
DELETE /v1/entries/{entry_id}/comments/{comment_id}/reaction
GET /v1/bell
POST /v1/bell/seen
GET /v1/diaries/{diary_id}/calendar-events
POST /v1/diaries/{diary_id}/entries/from-event
GET /v1/integrations/google/authorize
GET /v1/diaries/{diary_id}/rules
POST /v1/diaries/{diary_id}/rules
GET /v1/diaries/{diary_id}/rules/suggestions
POST /v1/diaries/{diary_id}/rules/suggestions
GET /v1/rules/{rule_id}
PATCH /v1/rules/{rule_id}
DELETE /v1/rules/{rule_id}
POST /v1/diaries/{diary_id}/rules/preview
POST /v1/rules/{rule_id}/apply
GET /v1/entries/{entry_id}/always-rule
POST /v1/entries/{entry_id}/always-rule
GET /v1/diaries/{diary_id}/calendars
PUT /v1/diaries/{diary_id}/calendars
GET /v1/diaries/{diary_id}/scan
POST /v1/diaries/{diary_id}/scan/run
GET /v1/diaries/{diary_id}/scan/runs
POST /v1/diaries/{diary_id}/scan/backfill
GET /v1/diaries/{diary_id}/scan/backfill/{run_id}
DELETE /v1/diaries/{diary_id}/scan/backfill/{run_id}
POST /v1/photos
GET /v1/photos
GET /v1/photos/{photo_id}
DELETE /v1/photos/{photo_id}
POST /v1/photos/delete
GET /v1/photos/deleted
GET /v1/photos/deleted/{photo_id}/thumb
POST /v1/photos/restore
POST /v1/photos/date
POST /v1/photos/own-date
POST /v1/photos/download
GET /v1/photos/{photo_id}/entries
POST /v1/photos/send
POST /v1/photo-entries
POST /v1/entries/{entry_id}/photos
GET /v1/entries/{entry_id}/photo-storage
DELETE /v1/entries/{entry_id}/photos/{photo_id}
GET /v1/photos/{photo_id}/metadata
GET /v1/photos/{photo_id}/copy
POST /v1/entries/{entry_id}/photo-imports
POST /v1/photo-imports
GET /v1/entries/{entry_id}/photo-imports
GET /v1/photo-imports
GET /v1/photo-imports/{import_id}
POST /v1/photo-imports/{import_id}/cancel
POST /v1/photo-imports/{import_id}/dismiss
POST /v1/geocode
"""


def _lines(block: str) -> set[str]:
    lines = block.strip().splitlines()
    assert len(lines) == len(set(lines)), "listed twice"
    return set(lines)


def _included(routes, prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    # FastAPI wraps an included router, so app.routes alone lists only the top level.
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _included(inner.routes, prefix + route.include_context.prefix)
        elif isinstance(route, APIRoute):
            yield prefix + route.path, route


def _asks_for(dependant: Dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _asks_for(sub)
    return found


def _app_routes() -> dict[str, set]:
    from app.main import create_app

    app = create_app()
    routes = {
        f"{method} {path}": _asks_for(route.dependant)
        for path, route in _included(app.routes)
        for method in route.methods
    }
    in_schema = {
        f"{method.upper()} {path}"
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    assert in_schema <= set(routes), "the walk above misses routes"
    return routes


def test_every_route_is_open_or_blocked():
    lists = [_lines(NO_ACCOUNT), _lines(OPEN), _lines(BLOCKED)]
    listed = set().union(*lists)
    assert sum(map(len, lists)) == len(listed), "a route is on two lists"
    routes = set(_app_routes())
    assert routes - listed == set(), "new: say here whether it is open before accepting the terms"
    assert listed - routes == set(), "gone: take it off the list"


def test_each_route_does_what_its_list_says():
    routes = _app_routes()
    signed_in = {get_current_user_before_agreeing, get_current_user_within_grace}
    for name in _lines(NO_ACCOUNT):
        assert not routes[name] & (signed_in | {get_current_user}), name
    for name in _lines(OPEN):
        assert routes[name] & signed_in, name
        assert get_current_user not in routes[name], name
    for name in _lines(BLOCKED):
        assert get_current_user in routes[name], name
