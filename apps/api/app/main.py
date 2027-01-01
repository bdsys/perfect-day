from __future__ import annotations

from fastapi import FastAPI
from fastapi.exceptions import HTTPException, RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded

from app.core.config import get_settings
from app.core.errors import (
    http_exception_handler,
    request_validation_handler,
    unhandled_exception_handler,
)
from app.core.logging import configure_logging
from app.core.telemetry import instrument_app, setup_telemetry
from app.middleware.browser_headers import BrowserHeadersMiddleware
from app.middleware.public_headers import PublicHeadersMiddleware
from app.middleware.rate_limit import RateLimitMiddleware, limiter, rate_limited
from app.middleware.request_id import RequestIDMiddleware
from app.middleware.upload_count import UploadCountMiddleware
from app.routers import health


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.env)
    # Row 81: off unless OTEL_EXPORTER_OTLP_ENDPOINT is set.
    setup_telemetry("api")

    app = FastAPI(
        title="Perfect Day API",
        version="0.1.0",
        docs_url="/docs" if settings.env == "dev" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.env == "dev" else None,
    )

    # Rate limiter state
    app.state.limiter = limiter

    # Middleware (outermost first)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(PublicHeadersMiddleware)
    if settings.env != "test":
        app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # The guest photo page retries a busy upload after Retry-After seconds; a
        # cross-origin page can read only the headers listed here.
        expose_headers=["Retry-After"],
        # The browser asks permission before every photo, each at its own address, and
        # remembers the answer this long (10 minutes by default; Chrome allows 2 hours).
        # The answer is only about our web address: each request still proves who it is.
        max_age=7200,
    )
    # Added after the others, so around them: a rate limit's 429 is an upload's answer too.
    app.add_middleware(UploadCountMiddleware)
    # Around everything, so a refusal from any of the above has the headers as well.
    app.add_middleware(BrowserHeadersMiddleware)

    # Exception handlers
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.add_exception_handler(RateLimitExceeded, rate_limited)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)

    # Routers
    app.include_router(health.router)

    # v1 routers (imported lazily to keep startup order explicit)
    from app.routers.v1 import (
        auth,
        bell,
        calendar_events,
        calendars,
        developer_messages,
        diaries,
        draft_review,
        email,
        entries,
        export,
        feed,
        find_entries,
        friends,
        geocode,
        guest_photos,
        integrations,
        on_this_day,
        parties,
        people,
        photo_imports,
        photo_inbox,
        photo_library,
        photo_requests,
        photo_shares,
        photos,
        plans,
        profile,
        public,
        push,
        rules,
        scan,
        sharing,
        special_days,
        talk,
        wish_lists,
    )

    app.include_router(auth.router, prefix="/v1")
    app.include_router(email.router, prefix="/v1")
    app.include_router(email.password_router, prefix="/v1")
    app.include_router(email.unsubscribe_router, prefix="/v1")
    app.include_router(profile.router, prefix="/v1")
    app.include_router(push.router, prefix="/v1")
    app.include_router(diaries.router, prefix="/v1")
    app.include_router(sharing.router, prefix="/v1")
    app.include_router(sharing.invitee_router, prefix="/v1")
    app.include_router(wish_lists.router, prefix="/v1")
    app.include_router(parties.router, prefix="/v1")
    app.include_router(photo_requests.router, prefix="/v1")
    app.include_router(photo_shares.router, prefix="/v1")
    app.include_router(plans.router, prefix="/v1")
    app.include_router(guest_photos.router, prefix="/v1")
    app.include_router(photo_inbox.router, prefix="/v1")
    app.include_router(public.router, prefix="/v1")
    app.include_router(entries.router, prefix="/v1")
    app.include_router(draft_review.router, prefix="/v1")
    app.include_router(find_entries.router, prefix="/v1")
    app.include_router(feed.router, prefix="/v1")
    app.include_router(on_this_day.router, prefix="/v1")
    app.include_router(special_days.router, prefix="/v1")
    app.include_router(people.router, prefix="/v1")
    app.include_router(friends.router, prefix="/v1")
    app.include_router(talk.router, prefix="/v1")
    app.include_router(talk.own_diary, prefix="/v1")
    app.include_router(bell.router, prefix="/v1")
    app.include_router(calendar_events.router, prefix="/v1")
    app.include_router(calendars.router, prefix="/v1")
    app.include_router(integrations.router, prefix="/v1")
    app.include_router(rules.router, prefix="/v1")
    app.include_router(scan.router, prefix="/v1")
    app.include_router(photo_library.router, prefix="/v1")  # before photos
    app.include_router(photos.router, prefix="/v1")
    app.include_router(photo_imports.router, prefix="/v1")
    app.include_router(geocode.router, prefix="/v1")
    app.include_router(export.router, prefix="/v1")
    app.include_router(developer_messages.router, prefix="/v1")

    # Dev mailbox for browser tests: only when DEV_MAILBOX is set, with the log sender
    # (no Resend key), and never in production, whatever the key.
    if (
        settings.dev_mailbox
        and settings.env in ("dev", "test")
        and not settings.resend_api_key
    ):
        from app.routers.v1 import dev_mailbox

        app.include_router(dev_mailbox.router, prefix="/v1")

    # Browser tests choose the day a special day is offered on. Never in production.
    if settings.dev_clock_on:
        from app.core.dev_clock import dev_special_days_now
        from app.services.special_days import special_days_now

        app.dependency_overrides[special_days_now] = dev_special_days_now

    instrument_app(app)
    return app


app = create_app()
