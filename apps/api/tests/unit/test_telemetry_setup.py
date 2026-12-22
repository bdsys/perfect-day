"""Row 81: telemetry is off unless configured, starts after the fork, and tags log lines."""

from __future__ import annotations

import json
from unittest.mock import call, patch

import pytest
import structlog
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from app.core.logging import configure_logging
from app.core.telemetry import setup_telemetry
from tests.telemetry_helpers import turn_telemetry_off


@pytest.fixture(autouse=True)
def _telemetry_left_off():
    yield
    turn_telemetry_off()


def test_off_without_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)

    assert setup_telemetry("api") is False
    assert not isinstance(trace.get_tracer_provider(), TracerProvider)


def test_on_with_a_test_exporter_and_idempotent(monkeypatch):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    exporter = InMemorySpanExporter()

    assert setup_telemetry("worker", exporter=exporter) is True
    provider = trace.get_tracer_provider()
    assert isinstance(provider, TracerProvider)
    assert setup_telemetry("worker", exporter=exporter) is True
    assert trace.get_tracer_provider() is provider
    assert provider.resource.attributes["service.name"] == "worker"


def test_worker_sets_up_after_fork():
    from celery.signals import beat_init, worker_process_init

    import app.workers.celery_app as celery_module

    with patch.object(celery_module, "setup_telemetry") as setup:
        worker_process_init.send(sender=None)
        beat_init.send(sender=None)

    assert setup.call_args_list == [call("worker"), call("beat")]


def test_structlog_has_trace_id_inside_a_span(capsys):
    configure_logging("test")
    tracer = TracerProvider().get_tracer("test")

    with tracer.start_as_current_span("work") as span:
        structlog.get_logger().info("inside")
    structlog.get_logger().info("outside")

    inside, outside = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert inside["trace_id"] == format(span.get_span_context().trace_id, "032x")
    assert "trace_id" not in outside


@pytest.mark.parametrize(("raw", "ratio"), [("0.25", 0.25), ("0", 0.0), ("abc", 1.0), ("5", 1.0)])
def test_a_bad_sample_ratio_keeps_every_trace(monkeypatch, raw, ratio):
    from app.core.config import get_settings

    monkeypatch.setenv("OTEL_TRACES_SAMPLE_RATIO", raw)
    get_settings.cache_clear()
    assert get_settings().otel_traces_sample_ratio == ratio


def test_a_setup_failure_leaves_the_service_running_without_telemetry(monkeypatch):
    from opentelemetry.instrumentation.redis import RedisInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from structlog.testing import capture_logs

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    exporter = InMemorySpanExporter()

    with (
        patch.object(RedisInstrumentor, "_instrument", side_effect=RuntimeError("boom")),
        capture_logs() as logs,
    ):
        assert setup_telemetry("api", exporter=exporter) is False

    assert [(e["event"], e["log_level"]) for e in logs] == [("telemetry_setup_failed", "warning")]
    assert "boom" not in repr(logs)
    assert not isinstance(trace.get_tracer_provider(), TracerProvider)
    assert not SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry
    # Nothing was left half set up: a later call can still turn it on.
    assert setup_telemetry("api", exporter=exporter) is True
