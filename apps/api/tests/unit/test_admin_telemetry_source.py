"""Where the Performance data card's numbers come from (row 81)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.admin import sources

NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)

METRICS = (
    "# TYPE otelcol_exporter_sent_spans_total counter\n"
    'otelcol_exporter_sent_spans_total{exporter="a",component_id="x"} 10\n'
    'otelcol_exporter_sent_spans_total{exporter="b"} 5\n'
    'otelcol_exporter_sent_metric_points_total{exporter="a"} 7\n'
    'otelcol_exporter_send_failed_spans_total{exporter="a"} 99\n'
    "http_client_request_body_size_bytes_count 3\n"
)


class FakeRedis:
    def __init__(self, broken: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.broken = broken

    def get(self, key):
        if self.broken:
            raise ConnectionError
        return self.data.get(key)

    def set(self, key, value):
        if self.broken:
            raise ConnectionError
        self.data[key] = value


def _serve(monkeypatch, metrics: str = METRICS, ready: int = 200) -> list[str]:
    asked: list[str] = []

    def get(url, **kw):
        asked.append(url)
        assert kw["timeout"] <= 2.0
        req = httpx.Request("GET", url)
        if url.endswith("/-/ready"):
            return httpx.Response(ready, text="Alloy is ready.", request=req)
        return httpx.Response(200, text=metrics, request=req)

    monkeypatch.setattr(sources.httpx, "get", get)
    return asked


def test_empty_url_is_not_configured() -> None:
    assert sources.telemetry_info("", FakeRedis(), NOW) is None


def test_sums_sent_spans_and_points_only(monkeypatch) -> None:
    asked = _serve(monkeypatch)
    info = sources.telemetry_info("http://telemetry:12345/", FakeRedis(), NOW)
    assert info is not None and info.ready and info.sent_total == 22
    assert asked == ["http://telemetry:12345/-/ready", "http://telemetry:12345/metrics"]


def test_no_counters_yet_counts_as_zero(monkeypatch) -> None:
    _serve(monkeypatch, metrics="alloy_build_info 1\n")
    info = sources.telemetry_info("http://t:1", FakeRedis(), NOW)
    assert info is not None and info.ready and info.sent_total == 0


def test_change_time_moves_only_when_the_total_changes(monkeypatch) -> None:
    _serve(monkeypatch)
    r = FakeRedis()
    first = sources.telemetry_info("http://t:1", r, NOW)
    later = sources.telemetry_info("http://t:1", r, NOW + timedelta(minutes=20))
    assert first is not None and later is not None
    assert first.sent_changed_at == NOW and later.sent_changed_at == NOW
    _serve(monkeypatch, metrics=METRICS.replace("} 10", "} 11"))
    moved = sources.telemetry_info("http://t:1", r, NOW + timedelta(minutes=25))
    assert moved is not None
    assert moved.sent_total == 23 and moved.sent_changed_at == NOW + timedelta(minutes=25)


def test_a_total_that_goes_down_counts_as_a_change(monkeypatch) -> None:
    """A collector restart resets its counters: that is traffic, not silence."""
    _serve(monkeypatch)
    r = FakeRedis()
    sources.telemetry_info("http://t:1", r, NOW)
    _serve(monkeypatch, metrics='otelcol_exporter_sent_spans_total{exporter="a"} 2\n')
    later = NOW + timedelta(minutes=30)
    info = sources.telemetry_info("http://t:1", r, later)
    assert info is not None and info.sent_total == 2 and info.sent_changed_at == later


def test_counter_lines_with_a_timestamp_are_read(monkeypatch) -> None:
    line = 'otelcol_exporter_sent_spans_total{exporter="a"} 10 1797466428000\n'
    _serve(monkeypatch, metrics=line)
    info = sources.telemetry_info("http://t:1", FakeRedis(), NOW)
    assert info is not None and info.sent_total == 10


def _build(monkeypatch, tmp_path, url: str) -> list[str]:
    from app.admin.config import AdminSettings

    monkeypatch.setattr(sources, "probe_http", lambda u: True)
    monkeypatch.setattr(sources, "ping_worker", lambda: True)
    monkeypatch.setattr(sources, "beat_fresh", lambda r, now: True)
    monkeypatch.setattr(sources, "garage_info", lambda *a: None)
    settings = AdminSettings(admin_telemetry_url=url, admin_status_dir=tmp_path)
    # No database: every database card is "unreadable" (each source is guarded).
    return [c.title for c in sources.build_cards(None, FakeRedis(), settings, NOW)]


def test_build_cards_hides_the_card_without_a_url(monkeypatch, tmp_path) -> None:
    _serve(monkeypatch)
    assert "Performance data" not in _build(monkeypatch, tmp_path, "")


def test_build_cards_shows_the_card_with_a_url(monkeypatch, tmp_path) -> None:
    _serve(monkeypatch)
    titles = _build(monkeypatch, tmp_path, "http://telemetry:12345")
    assert titles[-1] == "Performance data"


def test_build_cards_shows_the_card_down_when_the_collector_is_unreachable(
    monkeypatch, tmp_path
) -> None:
    def boom(url, **kw):
        raise httpx.ConnectError("no")

    monkeypatch.setattr(sources.httpx, "get", boom)
    assert "Performance data" in _build(monkeypatch, tmp_path, "http://telemetry:12345")


def test_garbage_in_redis_starts_over(monkeypatch) -> None:
    _serve(monkeypatch)
    r = FakeRedis()
    r.data[sources.TELEMETRY_KEY] = "not json"
    info = sources.telemetry_info("http://t:1", r, NOW)
    assert info is not None and info.sent_changed_at == NOW


def test_redis_down_still_renders_with_unknown_change_time(monkeypatch) -> None:
    _serve(monkeypatch)
    info = sources.telemetry_info("http://t:1", FakeRedis(broken=True), NOW)
    assert info is not None and info.ready and info.sent_changed_at is None


def test_not_ready_is_down(monkeypatch) -> None:
    _serve(monkeypatch, ready=503)
    info = sources.telemetry_info("http://t:1", FakeRedis(), NOW)
    assert info is not None and not info.ready


@pytest.mark.parametrize("exc", [httpx.ConnectError("no"), httpx.ReadTimeout("slow")])
def test_connection_errors_are_down_not_exceptions(monkeypatch, exc) -> None:
    def boom(url, **kw):
        raise exc

    monkeypatch.setattr(sources.httpx, "get", boom)
    info = sources.telemetry_info("http://t:1", FakeRedis(), NOW)
    assert info is not None and not info.ready


def test_the_web_probe_asks_the_untraced_path(monkeypatch, tmp_path) -> None:
    """Row 81: the web server traces every request but this one (telemetryConfig.ts), so
    the panel's polling doesn't drown real traffic. Its own route, which Next serves: still
    "web answers"."""
    from app.admin.config import AdminSettings

    asked: list[str] = []
    monkeypatch.setattr(sources, "probe_http", lambda u: asked.append(u) or True)
    monkeypatch.setattr(sources, "ping_worker", lambda: True)
    monkeypatch.setattr(sources, "beat_fresh", lambda r, now: True)
    monkeypatch.setattr(sources, "garage_info", lambda *a: None)

    sources.build_cards(None, FakeRedis(), AdminSettings(admin_status_dir=tmp_path), NOW)
    assert "http://web:3000/healthz" in asked
    # The same path the web's sampler leaves out (apps/web/src/lib/telemetryConfig.ts).
    web = Path(__file__).resolve().parents[3] / "web" / "src" / "lib" / "telemetryConfig.ts"
    assert f"WEB_PROBE_PATH = '{sources.WEB_PROBE_PATH}'" in web.read_text()
