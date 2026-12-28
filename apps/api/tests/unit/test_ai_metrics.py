"""AI call numbers (tracker row 135 item 4): counts, time, tokens and cost per AI call, as
OpenTelemetry metrics. Only provider, model, outcome, kind and token direction go with them:
never a prompt, a reply, a diary, an entry or a person."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app.core.config import get_settings
from app.core.telemetry import setup_telemetry
from app.core.telemetry_scrub import ALLOWED_AI_METRIC_ATTRIBUTES
from app.services import ai_metrics
from app.services.ai_meter import AiMeter
from app.workers.llm_providers import LLMResult, LLMUnusableResponseError
from tests.telemetry_helpers import turn_telemetry_off

PROMPT = "Mia went to the PRIVATEWORD park"
REPLY = "A sunny day at the PRIVATEREPLY park"
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
RESULT = LLMResult(
    raw_text=REPLY,
    input_tokens=1000,
    output_tokens=500,
    model="claude-opus-5-5-20261201",  # a dated name back; the label keeps the configured one
    cache_write_tokens=0,
    cache_read_tokens=2000,
)


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    metrics = InMemoryMetricReader()
    assert setup_telemetry("worker", exporter=InMemorySpanExporter(), metric_reader=metrics)
    yield metrics
    turn_telemetry_off()


def _provider(name: str, *, answer: Any = RESULT) -> MagicMock:
    p = MagicMock()
    p.name = name

    async def generate(*_: str) -> LLMResult:
        if isinstance(answer, BaseException):
            raise answer
        return answer

    p.generate = AsyncMock(side_effect=generate)
    return p


def _points(reader: InMemoryMetricReader) -> dict[str, list[tuple[dict[str, Any], Any]]]:
    """Every AI data point, by instrument: (attributes, value or histogram count)."""
    data = reader.get_metrics_data()
    out: dict[str, list[tuple[dict[str, Any], Any]]] = {}
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            if sm.scope.name != ai_metrics.AI_METER:
                continue
            for metric in sm.metrics:
                for point in metric.data.data_points:
                    value = getattr(point, "value", None)
                    if value is None:
                        value = point.count
                    out.setdefault(metric.name, []).append((dict(point.attributes), value))
    return out


def _value(points: list[tuple[dict[str, Any], Any]], **attrs: str) -> Any:
    found = [v for a, v in points if a == attrs]
    assert len(found) == 1, (attrs, points)
    return found[0]


def test_ai_metrics_carry_only_the_allowed_labels(reader: InMemoryMetricReader) -> None:
    diary = uuid.uuid4()
    meter = AiMeter("draft", diary)
    asyncio.run(meter.generate(_provider("anthropic"), PROMPT, "ctx", "data"))
    points = _points(reader)
    text = repr(points)
    assert not UUID.search(text) and str(diary) not in text
    assert "PRIVATEWORD" not in text and "PRIVATEREPLY" not in text
    for series in points.values():
        for attrs, _ in series:
            assert set(attrs) <= ALLOWED_AI_METRIC_ATTRIBUTES
    model = get_settings().anthropic_model
    labels = {"kind": "draft", "provider": "anthropic", "model": model}
    assert _value(points["pd.ai.calls"], **labels, outcome="answered") == 1
    assert _value(points["pd.ai.call.duration"], **labels, outcome="answered") == 1
    tokens = points["pd.ai.tokens"]
    assert _value(tokens, **labels, direction="in") == 1000
    assert _value(tokens, **labels, direction="out") == 500
    assert _value(tokens, **labels, direction="cache_write") == 0
    assert _value(tokens, **labels, direction="cache_read") == 2000
    assert _value(points["pd.ai.cost_usd"], **labels) == pytest.approx(float(meter.calls[0].cost))


def test_ai_metrics_count_failures_by_outcome(reader: InMemoryMetricReader) -> None:
    meter = AiMeter("draft", None)
    for answer in (LLMUnusableResponseError("cut off"), TimeoutError(), RuntimeError("down")):
        with pytest.raises(type(answer)):
            asyncio.run(meter.generate(_provider("anthropic", answer=answer), "p", "c", "d"))
    points = _points(reader)
    labels = {"kind": "draft", "provider": "anthropic", "model": get_settings().anthropic_model}
    for outcome in ("unusable", "abandoned", "error"):
        assert _value(points["pd.ai.calls"], **labels, outcome=outcome) == 1
    # Nothing came back: no tokens, and no cost (abandoned: not known; the others: none).
    assert [v for a, v in points.get("pd.ai.tokens", []) if v] == []
    assert [v for a, v in points.get("pd.ai.cost_usd", []) if v] == []


def test_unknown_cost_is_not_recorded_as_free(reader: InMemoryMetricReader) -> None:
    ai_metrics.record_ai_call(
        "draft", "gemini", "gemini-x", "answered", 2.0, (10, 5, None, None), None
    )
    points = _points(reader)
    assert _value(points["pd.ai.calls"], kind="draft", provider="gemini", model="gemini-x",
                  outcome="answered") == 1  # fmt: skip
    assert not any(a["model"] == "gemini-x" for a, _ in points.get("pd.ai.cost_usd", []))


def test_a_broken_meter_never_fails_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any) -> Any:
        raise RuntimeError("meter broke")

    monkeypatch.setattr(ai_metrics, "_instruments", broken)
    meter = AiMeter("draft", None)
    result = asyncio.run(meter.generate(_provider("anthropic"), "p", "c", "d"))
    assert result is RESULT and len(meter.calls) == 1


def test_priming_makes_zero_series_for_configured_providers(
    reader: InMemoryMetricReader,
) -> None:
    calls = _points(reader)["pd.ai.calls"]  # the worker primed its own at setup
    settings = get_settings()
    for provider, model in (
        ("anthropic", settings.anthropic_model),
        ("gemini", settings.gemini_model),
    ):
        for outcome in ("answered", "unusable", "error", "abandoned"):
            assert _value(calls, kind="draft", provider=provider, model=model, outcome=outcome) == 0
    assert not any(a["provider"] == "gateway" for a, _ in calls) or settings.llm_gateway_url
    assert not any(a["kind"] == "rule_suggestions" for a, _ in calls), "the API's, not ours"


def test_priming_starts_tokens_and_cost_at_zero_too(reader: InMemoryMetricReader) -> None:
    """The first call's tokens and cost after a restart reach the daily tiles (2026-12-27:
    a draft's 746 tokens and $0.0057 read as 0, because only the call count was primed)."""
    points = _points(reader)
    settings = get_settings()
    for provider, model in (
        ("anthropic", settings.anthropic_model),
        ("gemini", settings.gemini_model),
    ):
        labels = {"kind": "draft", "provider": provider, "model": model}
        for direction in ("in", "out", "cache_write", "cache_read"):
            assert _value(points["pd.ai.tokens"], **labels, direction=direction) == 0
        assert _value(points["pd.ai.cost_usd"], **labels) == 0


def test_no_numbers_when_telemetry_is_off() -> None:
    ai_metrics.record_ai_call("draft", "anthropic", "m", "answered", 1.0, (1, 1, 0, 0), None)
    ai_metrics.prime_ai_metrics(("draft",))  # nothing to prime into: no error either
