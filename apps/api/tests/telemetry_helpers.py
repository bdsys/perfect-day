"""Undo `setup_telemetry` between tests (row 81).

OpenTelemetry lets a process set its tracer and meter providers once; production never
needs more. A test that turns telemetry on must leave the next test with it off, so
this also clears the API's set-once guards (private names, used here only).
"""

from __future__ import annotations


def turn_telemetry_off() -> None:
    from opentelemetry import trace
    from opentelemetry.metrics import _internal as metrics_internal
    from opentelemetry.util._once import Once

    from app.core.telemetry import shutdown_telemetry

    shutdown_telemetry()
    trace._TRACER_PROVIDER_SET_ONCE = Once()
    trace._TRACER_PROVIDER = None
    metrics_internal._METER_PROVIDER_SET_ONCE = Once()
    metrics_internal._METER_PROVIDER = None
