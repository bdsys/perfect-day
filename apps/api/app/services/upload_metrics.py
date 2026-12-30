"""Photo upload tries for Grafana: how many, and how each ended.

`UploadCountMiddleware` calls `record_upload` once per try. The labels are only who sent it
(an account or a guest) and the outcome (`ALLOWED_UPLOAD_METRIC_ATTRIBUTES`, enforced by a
View in `app.core.telemetry`): never a person, a diary, a link or a photo. With telemetry off,
nothing is recorded.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import structlog

if TYPE_CHECKING:
    from opentelemetry.metrics import Counter

log = structlog.get_logger()

UPLOAD_METER = "perfectday.uploads"
UPLOADS = "pd.photo.uploads"

Sender = Literal["account", "guest"]
Outcome = Literal["stored", "cut_off", "error", "refused"]
SENDERS: tuple[Sender, ...] = ("account", "guest")
OUTCOMES: tuple[Outcome, ...] = ("stored", "cut_off", "error", "refused")

_made: tuple[int, Counter] | None = None  # (id of the meter provider, the counter)


def _counter() -> Counter | None:
    """The counter on the current meter provider; None when telemetry is off.

    Made again when the provider changes (tests turn telemetry on more than once)."""
    global _made
    from app.core.telemetry import current_meter_provider

    provider = current_meter_provider()
    if provider is None:
        return None
    if _made is None or _made[0] != id(provider):
        counter = provider.get_meter(UPLOAD_METER).create_counter(
            UPLOADS, description="Photo upload tries"
        )
        _made = (id(provider), counter)
    return _made[1]


def record_upload(sender: Sender, outcome: Outcome) -> None:
    """Add one try. Never raises: a number is not worth failing an upload over."""
    try:
        counter = _counter()
        if counter is not None:
            counter.add(1, {"sender": sender, "outcome": outcome})
    except Exception as e:  # noqa: BLE001
        log.warning("upload_metrics_not_recorded", error=type(e).__name__)


def prime_upload_metrics() -> None:
    """Start every series at 0, so the first failure after a restart counts: Prometheus's
    `increase()` cannot see a series' first value. Never raises."""
    try:
        counter = _counter()
        if counter is None:
            return
        for sender in SENDERS:
            for outcome in OUTCOMES:
                counter.add(0, {"sender": sender, "outcome": outcome})
    except Exception as e:  # noqa: BLE001
        log.warning("upload_metrics_not_primed", error=type(e).__name__)
