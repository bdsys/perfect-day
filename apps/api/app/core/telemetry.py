"""Row 81: OpenTelemetry for the api, worker and beat, off unless configured.

Nothing is set up, and nothing is sent, unless `OTEL_EXPORTER_OTLP_ENDPOINT` names the
collector (the NUC's `app.env`); dev, CI and tests leave it unset. Spans leave only
through `ScrubbingSpanExporter` (`telemetry_scrub.py`), in the background: a slow or
absent collector never holds up a request or a task.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal

from opentelemetry import context as otel_context
from opentelemetry import metrics, propagate, trace
from opentelemetry.propagators.textmap import (
    CarrierT,
    Getter,
    Setter,
    TextMapPropagator,
    default_getter,
    default_setter,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from app.core.config import get_settings
from app.core.telemetry_scrub import (
    ALLOWED_HOST_METRIC_ATTRIBUTES,
    ALLOWED_METRIC_ATTRIBUTES,
    ScrubbingSpanExporter,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

ServiceName = Literal["api", "worker", "beat"]

EXPORT_TIMEOUT_SECONDS = 5
METRIC_INTERVAL_MS = 60_000
# Regexes matched against the URL without its query string.
EXCLUDED_URLS = "/healthz$,/readyz$,/metrics$"

# Each instrumentation's meter gets a View keeping only its allowed attributes. A meter
# without one would keep every attribute, so every instrumentation set up below is here.
_INSTRUMENTATION = "opentelemetry.instrumentation."
_APP_METERS = ("fastapi", "asgi", "sqlalchemy", "redis", "httpx", "botocore")
_HOST_METER = "system_metrics"
_CELERY_METER = "celery"
# Celery's task-runtime histogram labels each task by name ("task") and by worker host
# name ("worker", a container id). The task name is ours and useful; the host isn't.
_CELERY_METRIC_ATTRIBUTES = frozenset({"task"})
# The process's own memory and CPU only: no Docker socket, so this is how each app's
# memory shows up (spec, "The collector").
_PROCESS_METRICS: dict[str, list[str] | None] = {
    "process.memory.usage": None,
    "process.cpu.time": ["user", "system"],
}
# Stable HTTP names (`server.address`, `http.route`, `http.server.request.duration`). An
# operator's own OTEL_SEMCONV_STABILITY_OPT_IN wins.
_SEMCONV_OPT_IN = "http"
_EXPORTER_LOGGERS = (
    "opentelemetry.exporter.otlp.proto.http.trace_exporter",
    "opentelemetry.exporter.otlp.proto.http.metric_exporter",
)

_providers: tuple[TracerProvider, MeterProvider] | None = None
_saved_propagator: TextMapPropagator | None = None


class _OutboundOnly(TextMapPropagator):
    """Sends our trace context on (to Celery tasks) but never takes one in.

    The API is on the public internet: a caller's `traceparent` would decide which of
    our traces get sampled and stitch our spans into its trace. The web server's calls
    are left unjoined for now (row 81 follow-up)."""

    def __init__(self, inner: TextMapPropagator) -> None:
        self._inner = inner

    def extract(
        self,
        carrier: CarrierT,
        context: otel_context.Context | None = None,
        getter: Getter[CarrierT] = default_getter,  # type: ignore[assignment]
    ) -> otel_context.Context:
        return context if context is not None else otel_context.Context()

    def inject(
        self,
        carrier: CarrierT,
        context: otel_context.Context | None = None,
        setter: Setter[CarrierT] = default_setter,  # type: ignore[assignment]
    ) -> None:
        self._inner.inject(carrier, context, setter)

    @property
    def fields(self) -> set[str]:
        return self._inner.fields


class _QuietExportFailures(logging.Filter):
    """A collector that is down fails every batch: say so as one warning every 10 minutes,
    not an error every few seconds per process. The admin panel shows the collector's
    own health."""

    def __init__(self, every_seconds: float = 600) -> None:
        super().__init__()
        self._every = every_seconds
        self._last: float | None = None

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return True
        now = time.monotonic()
        if self._last is not None and now - self._last < self._every:
            return False
        self._last = now
        record.levelno, record.levelname = logging.WARNING, "WARNING"
        return True


def _service_version() -> str:
    """The deployed commit, as the web footer shows it (row 99); `dev` when unbuilt."""
    return os.environ.get("PD_BUILD_SHA", "").strip() or "dev"


def _views() -> list[View]:
    views = [
        View(meter_name=_INSTRUMENTATION + name, attribute_keys=set(ALLOWED_METRIC_ATTRIBUTES))
        for name in _APP_METERS
    ]
    views.append(
        View(
            meter_name=_INSTRUMENTATION + _HOST_METER,
            attribute_keys=set(ALLOWED_HOST_METRIC_ATTRIBUTES),
        )
    )
    views.append(
        View(
            meter_name=_INSTRUMENTATION + _CELERY_METER,
            attribute_keys=set(_CELERY_METRIC_ATTRIBUTES),
        )
    )
    return views


def _quiet_exporter_logs() -> None:
    for name in _EXPORTER_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _QuietExportFailures) for f in logger.filters):
            logger.addFilter(_QuietExportFailures())


def _instrumentors() -> Iterable[Any]:
    from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
    from opentelemetry.instrumentation.celery import CeleryInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.redis import RedisInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.instrumentation.system_metrics import SystemMetricsInstrumentor

    return (
        SQLAlchemyInstrumentor(),
        RedisInstrumentor(),
        HTTPXClientInstrumentor(),
        BotocoreInstrumentor(),
        CeleryInstrumentor(),
        SystemMetricsInstrumentor(config=_PROCESS_METRICS),
    )


def setup_telemetry(
    service_name: ServiceName,
    *,
    exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
) -> bool:
    """Turn telemetry on for this process; False (and nothing done) when not configured.

    `exporter` and `metric_reader` are for tests: they replace the OTLP exporters. Once
    per process; later calls return True and change nothing. The worker calls this after
    the fork, in each child."""
    global _providers, _saved_propagator
    if _providers is not None:
        return True
    settings = get_settings()
    endpoint = settings.otel_exporter_otlp_endpoint.strip().rstrip("/")
    if not endpoint and exporter is None:
        return False

    os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", _SEMCONV_OPT_IN)
    resource = Resource(
        {
            "service.name": service_name,
            "service.version": _service_version(),
            "deployment.environment": settings.env,
        }
    )

    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(
            endpoint=f"{endpoint}/v1/traces", timeout=EXPORT_TIMEOUT_SECONDS
        )
    tracer_provider = TracerProvider(
        resource=resource,
        sampler=ParentBased(TraceIdRatioBased(settings.otel_traces_sample_ratio)),
    )
    tracer_provider.add_span_processor(BatchSpanProcessor(ScrubbingSpanExporter(exporter)))

    readers: list[MetricReader] = []
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        readers.append(
            PeriodicExportingMetricReader(
                OTLPMetricExporter(
                    endpoint=f"{endpoint}/v1/metrics", timeout=EXPORT_TIMEOUT_SECONDS
                ),
                export_interval_millis=METRIC_INTERVAL_MS,
            )
        )
    if metric_reader is not None:
        readers.append(metric_reader)
    meter_provider = MeterProvider(resource=resource, metric_readers=readers, views=_views())

    _quiet_exporter_logs()
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(meter_provider)
    if service_name == "api":
        _saved_propagator = propagate.get_global_textmap()
        propagate.set_global_textmap(_OutboundOnly(_saved_propagator))

    for instrumentor in _instrumentors():
        instrumentor.instrument(tracer_provider=tracer_provider, meter_provider=meter_provider)
    _providers = (tracer_provider, meter_provider)
    return True


def instrument_app(app: FastAPI) -> None:
    """Trace the API's requests, named by route pattern; health and metrics routes left out."""
    if _providers is None:
        return
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    tracer_provider, meter_provider = _providers
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
        excluded_urls=EXCLUDED_URLS,
        # One span per request, not one per chunk of the body sent or received.
        exclude_spans=["receive", "send"],
    )


def shutdown_telemetry() -> None:
    """Send what is queued, then undo `setup_telemetry` (tests; one-off scripts)."""
    global _providers, _saved_propagator
    if _providers is None:
        return
    for instrumentor in _instrumentors():
        instrumentor.uninstrument()
    if _saved_propagator is not None:
        propagate.set_global_textmap(_saved_propagator)
        _saved_propagator = None
    tracer_provider, meter_provider = _providers
    tracer_provider.shutdown()
    meter_provider.shutdown()
    _providers = None
