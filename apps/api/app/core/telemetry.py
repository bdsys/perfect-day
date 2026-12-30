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
import uuid
from collections.abc import Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, Any, Literal

import structlog
from celery.signals import before_task_publish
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
from opentelemetry.sdk.metrics import AlwaysOffExemplarFilter, MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import (
    Decision,
    ParentBased,
    Sampler,
    SamplingResult,
    TraceIdRatioBased,
)
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.core.config import get_settings
from app.core.telemetry_scrub import (
    ALLOWED_AI_METRIC_ATTRIBUTES,
    ALLOWED_CELERY_METRIC_ATTRIBUTES,
    ALLOWED_HOST_METRIC_ATTRIBUTES,
    ALLOWED_METRIC_ATTRIBUTES,
    ALLOWED_SERVER_METRIC_ATTRIBUTES,
    ALLOWED_UPLOAD_METRIC_ATTRIBUTES,
    ScrubbingSpanExporter,
)
from app.services import ai_metrics, upload_metrics

if TYPE_CHECKING:
    from fastapi import FastAPI
    from opentelemetry.trace import Link, SpanKind
    from opentelemetry.trace.span import TraceState
    from opentelemetry.util.types import Attributes

ServiceName = Literal["api", "worker", "beat"]

EXPORT_TIMEOUT_SECONDS = 5
METRIC_INTERVAL_MS = 60_000
# Regexes matched against the URL without its query string.
EXCLUDED_URLS = "/healthz$,/readyz$,/metrics$"

# Each instrumentation's meter gets a View keeping only its allowed attributes. A meter
# without one would keep every attribute, so every instrumentation set up below is here.
_INSTRUMENTATION = "opentelemetry.instrumentation."
# The API's own request metrics (http.server.*) come from these two, and keep no
# server.address; the rest are outbound or internal, and keep the host they talk to.
_SERVER_METERS = ("fastapi", "asgi")
_APP_METERS = ("sqlalchemy", "redis", "httpx", "botocore")
_HOST_METER = "system_metrics"
_CELERY_METER = "celery"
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

# Polling, like /healthz: the admin panel's 5-minute beat heartbeat (row 62) would
# otherwise be most of the worker's traces. Neither its publish nor its run is traced.
UNTRACED_TASKS = frozenset({"app.workers.beat_tasks.heartbeat"})
_TASK_NAME_KEY = "celery.task_name"  # set by the Celery instrumentation on both spans

log = structlog.get_logger()

_providers: tuple[TracerProvider, MeterProvider] | None = None


class _Partial:
    """What a setup has done so far, so a failed or finished one can be undone."""

    def __init__(self) -> None:
        self.providers: list[TracerProvider | MeterProvider] = []
        self.instrumented: list[Any] = []
        self.saved_propagator: TextMapPropagator | None = None
        self.task_headers = False


_done = _Partial()


class _NoOutgoingHeaders(TextMapPropagator):
    """Puts our trace context on no outgoing request: Google, Open-Meteo, the AI
    providers, Resend and photo storage never see it. Celery messages get it from
    `_trace_context_into_task` instead, so a task still joins the trace that queued it.

    Incoming context is read only where the caller is ours (the worker reading a Celery
    message). The API is on the public internet: a caller's `traceparent` would decide
    which of our traces get sampled and stitch our spans into its trace, so the API reads
    none. The web server's calls are left unjoined for now (row 81 follow-up)."""

    def __init__(self, inner: TextMapPropagator, *, read_incoming: bool) -> None:
        self._inner = inner
        self._read_incoming = read_incoming

    def extract(
        self,
        carrier: CarrierT,
        context: otel_context.Context | None = None,
        getter: Getter[CarrierT] = default_getter,  # type: ignore[assignment]
    ) -> otel_context.Context:
        if self._read_incoming:
            return self._inner.extract(carrier, context, getter)
        return context if context is not None else otel_context.Context()

    def inject(
        self,
        carrier: CarrierT,
        context: otel_context.Context | None = None,
        setter: Setter[CarrierT] = default_setter,  # type: ignore[assignment]
    ) -> None:
        return None

    @property
    def fields(self) -> set[str]:
        return set()


_W3C = TraceContextTextMapPropagator()


def _trace_context_into_task(headers: dict[str, Any] | None = None, **kwargs: Any) -> None:
    """Connected after Celery's instrumentation, so its publish span is current."""
    if isinstance(headers, dict):
        _W3C.inject(headers)


class _SkipPolling(Sampler):
    """Drops the spans of `UNTRACED_TASKS`, whatever their parent; asks `inner` about the
    rest. Their child spans (Redis, SQL) follow the dropped parent and are dropped too."""

    def __init__(self, inner: Sampler) -> None:
        self._inner = inner

    def should_sample(
        self,
        parent_context: otel_context.Context | None,
        trace_id: int,
        name: str,
        kind: SpanKind | None = None,
        attributes: Attributes = None,
        links: Sequence[Link] | None = None,
        trace_state: TraceState | None = None,
    ) -> SamplingResult:
        if attributes and attributes.get(_TASK_NAME_KEY) in UNTRACED_TASKS:
            return SamplingResult(Decision.DROP)
        return self._inner.should_sample(
            parent_context, trace_id, name, kind, attributes, links, trace_state
        )

    def get_description(self) -> str:
        return f"SkipPolling{{{self._inner.get_description()}}}"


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
        View(
            meter_name=_INSTRUMENTATION + name,
            attribute_keys=set(ALLOWED_SERVER_METRIC_ATTRIBUTES),
        )
        for name in _SERVER_METERS
    ]
    views += [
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
            attribute_keys=set(ALLOWED_CELERY_METRIC_ATTRIBUTES),
        )
    )
    # Our AI numbers (row 135): one View per instrument, so none is exported twice.
    for name in (ai_metrics.CALLS, ai_metrics.TOKENS, ai_metrics.COST):
        views.append(
            View(
                meter_name=ai_metrics.AI_METER,
                instrument_name=name,
                attribute_keys=set(ALLOWED_AI_METRIC_ATTRIBUTES),
            )
        )
    views.append(
        View(
            meter_name=ai_metrics.AI_METER,
            instrument_name=ai_metrics.DURATION,
            attribute_keys=set(ALLOWED_AI_METRIC_ATTRIBUTES),
            aggregation=ExplicitBucketHistogramAggregation(ai_metrics.DURATION_BUCKETS),
        )
    )
    views.append(
        View(
            meter_name=upload_metrics.UPLOAD_METER,
            attribute_keys=set(ALLOWED_UPLOAD_METRIC_ATTRIBUTES),
        )
    )
    return views


def _quiet_exporter_logs() -> None:
    for name in _EXPORTER_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _QuietExportFailures) for f in logger.filters):
            logger.addFilter(_QuietExportFailures())


def _instrumentors() -> tuple[Any, ...]:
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
    the fork, in each child. A failure here never stops the service: it runs without
    telemetry, and one warning says so."""
    global _providers
    if _providers is not None:
        return True
    settings = get_settings()
    endpoint = settings.otel_exporter_otlp_endpoint.strip().rstrip("/")
    if not endpoint and exporter is None:
        return False
    try:
        _providers = _turn_on(service_name, endpoint, exporter, metric_reader)
    except Exception as exc:
        # The type only: the text could hold anything (row 78).
        log.warning("telemetry_setup_failed", service=service_name, error_class=type(exc).__name__)
        _undo()
        return False
    # Which AI calls this process makes: rule suggestions in the API, drafts in the worker.
    ai_metrics.prime_ai_metrics(_AI_KINDS.get(service_name, ()))
    if service_name == "api":  # the only one that takes uploads
        upload_metrics.prime_upload_metrics()
    return True


_AI_KINDS: dict[str, tuple[str, ...]] = {"api": ("rule_suggestions",), "worker": ("draft",)}


def current_meter_provider() -> MeterProvider | None:
    """This process's meter provider, when telemetry is on."""
    return _providers[1] if _providers is not None else None


def _turn_on(
    service_name: ServiceName,
    endpoint: str,
    exporter: SpanExporter | None,
    metric_reader: MetricReader | None,
) -> tuple[TracerProvider, MeterProvider]:
    settings = get_settings()
    os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", _SEMCONV_OPT_IN)
    resource = Resource(
        {
            "service.name": service_name,
            "service.version": _service_version(),
            # One per process (the worker's prefork children each set up their own), so
            # two children's metrics are two series, not one that flips between them.
            "service.instance.id": uuid.uuid4().hex,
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
        sampler=_SkipPolling(ParentBased(TraceIdRatioBased(settings.otel_traces_sample_ratio))),
    )
    _done.providers.append(tracer_provider)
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
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=readers,
        views=_views(),
        # An exemplar keeps the attributes its View dropped (a full URL, say): none kept.
        exemplar_filter=AlwaysOffExemplarFilter(),
    )
    _done.providers.append(meter_provider)
    _quiet_exporter_logs()

    no_headers = _NoOutgoingHeaders(
        propagate.get_global_textmap(), read_incoming=service_name != "api"
    )
    for instrumentor in _instrumentors():
        instrumentor.instrument(
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
            # botocore adds its own X-Ray header unless given a propagator.
            propagator=no_headers,
        )
        _done.instrumented.append(instrumentor)
    before_task_publish.connect(_trace_context_into_task, weak=False)
    _done.task_headers = True
    _done.saved_propagator = propagate.get_global_textmap()
    propagate.set_global_textmap(no_headers)

    # Last, because OpenTelemetry lets a process set these only once.
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(meter_provider)
    return tracer_provider, meter_provider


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
    global _providers
    _undo()
    _providers = None


def _undo() -> None:
    """Undo whatever `_turn_on` got to, each step on its own: never raises."""
    global _done
    done, _done = _done, _Partial()
    for instrumentor in reversed(done.instrumented):
        with suppress(Exception):
            instrumentor.uninstrument()
    if done.task_headers:
        before_task_publish.disconnect(_trace_context_into_task)
    if done.saved_propagator is not None:
        propagate.set_global_textmap(done.saved_propagator)
    for provider in done.providers:
        with suppress(Exception):
            provider.shutdown()
