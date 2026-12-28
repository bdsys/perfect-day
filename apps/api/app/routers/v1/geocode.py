"""City search for the place boxes on an entry and in diary settings (item 24).

Proxies Open-Meteo's geocoding search, so the browser never calls it
directly. Signed-in users only; the default per-user rate limit applies.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from app.core.auth import get_current_user
from app.core.text import InputModel
from app.models import User
from app.services.geocoding import GeocodingUnavailable, search_places

router = APIRouter(tags=["geocode"])

_MAX_RESULTS = 5
_SEARCH_TIMEOUT_SECONDS = 5  # someone is typing and waiting


class GeocodeIn(InputModel):
    q: Annotated[str, StringConstraints(min_length=2, max_length=100)]


class GeocodeResult(BaseModel):
    name: str
    admin1: str | None
    country: str | None
    lat: float
    lon: float
    timezone: str | None
    label: str  # "Mukilteo, Washington, United States", as the search box lists it


@router.post("/geocode", response_model=list[GeocodeResult])
async def geocode(body: GeocodeIn, user: User = Depends(get_current_user)) -> list[GeocodeResult]:
    """Towns matching what someone typed.

    A POST that changes nothing: an address, query string included, is written to the
    access logs. Never log the text here either."""
    try:
        places = await search_places(body.q, count=_MAX_RESULTS, timeout=_SEARCH_TIMEOUT_SECONDS)
    except GeocodingUnavailable:
        raise HTTPException(status_code=503, detail="geocoding_unavailable") from None
    return [
        GeocodeResult(
            name=p.name,
            admin1=p.admin1,
            country=p.country,
            lat=p.lat,
            lon=p.lon,
            timezone=p.timezone,
            label=", ".join(part for part in (p.name, p.admin1, p.country) if part),
        )
        for p in places[:_MAX_RESULTS]
    ]
