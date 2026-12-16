from datetime import date
from unittest.mock import AsyncMock, patch

import httpx
import pytest


@pytest.mark.asyncio
async def test_fetch_daily_uses_archive_for_old_date():
    from app.workers.open_meteo import fetch_daily

    payload = {
        "daily": {
            "time": ["2024-01-15"],
            "temperature_2m_max": [4.1],
            "temperature_2m_min": [-1.8],
            "precipitation_sum": [3.2],
            "weathercode": [71],
            "sunrise": ["2024-01-15T07:32"],
            "sunset": ["2024-01-15T16:48"],
        }
    }
    mock_resp = httpx.Response(200, json=payload)
    with patch("httpx.AsyncClient.get", AsyncMock(return_value=mock_resp)) as g:
        result = await fetch_daily(40.4406, -79.9959, date(2024, 1, 15))
    assert result == {
        "date": "2024-01-15",
        "temperature_max_c": 4.1,
        "temperature_min_c": -1.8,
        "precipitation_mm": 3.2,
        "weathercode": 71,
        "condition": "slight snow",
        "sunrise": "2024-01-15T07:32",
        "sunset": "2024-01-15T16:48",
    }
    called_url = g.call_args.args[0]
    assert "archive-api.open-meteo.com" in called_url


@pytest.mark.asyncio
async def test_fetch_daily_uses_forecast_for_recent_date():
    from app.workers.open_meteo import fetch_daily

    today = date.today()
    payload = {
        "daily": {
            "time": [today.isoformat()],
            "temperature_2m_max": [25.0],
            "temperature_2m_min": [12.0],
            "precipitation_sum": [0.0],
            "weathercode": [0],
            "sunrise": [f"{today.isoformat()}T05:42"],
            "sunset": [f"{today.isoformat()}T20:14"],
        }
    }
    mock_resp = httpx.Response(200, json=payload)
    with patch("httpx.AsyncClient.get", AsyncMock(return_value=mock_resp)) as g:
        result = await fetch_daily(40.4406, -79.9959, today)
    assert result["condition"] == "clear sky"
    called_url = g.call_args.args[0]
    assert "api.open-meteo.com/v1/forecast" in called_url


@pytest.mark.asyncio
async def test_fetch_daily_disabled_returns_none(monkeypatch):
    monkeypatch.setenv("WEATHER_ENABLED", "false")
    from app.core import config
    config.get_settings.cache_clear()

    from app.workers.open_meteo import fetch_daily
    result = await fetch_daily(40.4406, -79.9959, date(2024, 1, 15))
    assert result is None


@pytest.mark.asyncio
async def test_fetch_daily_retries_on_429():
    from app.workers.open_meteo import fetch_daily

    bad = httpx.Response(429, headers={"Retry-After": "1"})
    good_payload = {
        "daily": {
            "time": ["2024-01-15"],
            "temperature_2m_max": [4.0], "temperature_2m_min": [-2.0],
            "precipitation_sum": [0.0], "weathercode": [0],
            "sunrise": ["2024-01-15T07:32"], "sunset": ["2024-01-15T16:48"],
        }
    }
    good = httpx.Response(200, json=good_payload)
    with patch("httpx.AsyncClient.get", AsyncMock(side_effect=[bad, good])):
        result = await fetch_daily(40.4406, -79.9959, date(2024, 1, 15))
    assert result is not None
    assert result["weathercode"] == 0


@pytest.mark.asyncio
async def test_fetch_daily_returns_none_on_repeated_failure():
    from app.workers.open_meteo import fetch_daily

    err = httpx.Response(500)
    with patch("httpx.AsyncClient.get", AsyncMock(return_value=err)):
        result = await fetch_daily(40.4406, -79.9959, date(2024, 1, 15))
    assert result is None


def test_weathercode_labels_match_wmo_intensities():
    """Labels are passed to the LLM as facts; intensity words must match the WMO table."""
    from app.workers.open_meteo import _WEATHERCODE_LABELS as labels

    assert (labels[71], labels[73], labels[75]) == ("slight snow", "moderate snow", "heavy snow")
    for code in (56, 57, 66, 67, 77, 85, 86):
        assert code in labels


def _ok_payload(day: str) -> dict:
    return {
        "daily": {
            "time": [day],
            "temperature_2m_max": [10.0],
            "temperature_2m_min": [2.0],
            "precipitation_sum": [0.0],
            "weathercode": [0],
            "sunrise": [f"{day}T07:30"],
            "sunset": [f"{day}T16:30"],
        }
    }


@pytest.mark.asyncio
async def test_fetch_daily_sends_coordinates_rounded_to_about_1_km():
    """Row 114: the weather service gets the place to 2 decimals (about 1 km),
    never the exact spot a photo was taken."""
    from datetime import timedelta

    from app.workers.open_meteo import fetch_daily

    for day in (date(2024, 1, 15), date.today() - timedelta(days=1)):
        resp = httpx.Response(200, json=_ok_payload(day.isoformat()))
        with patch("httpx.AsyncClient.get", AsyncMock(return_value=resp)) as g:
            await fetch_daily(47.6062, -122.3321, day)
        params = g.call_args.kwargs["params"]
        assert params["latitude"] == "47.61"
        assert params["longitude"] == "-122.33"


@pytest.mark.asyncio
async def test_fetch_daily_never_sends_negative_zero():
    from app.workers.open_meteo import fetch_daily

    resp = httpx.Response(200, json=_ok_payload("2024-01-15"))
    with patch("httpx.AsyncClient.get", AsyncMock(return_value=resp)) as g:
        await fetch_daily(-0.004, 0.004, date(2024, 1, 15))
    params = g.call_args.kwargs["params"]
    assert (params["latitude"], params["longitude"]) == ("0.00", "0.00")
