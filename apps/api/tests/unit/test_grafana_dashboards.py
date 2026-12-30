"""The Grafana dashboards kept in the repo (tracker row 81, deploy/grafana/).

They read only the two data sources Grafana Cloud provides, and no query groups or filters
by anything private: a person, a diary or a client address."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

DASHBOARD_DIR = Path(__file__).resolve().parents[4] / "deploy" / "grafana"
DASHBOARDS = ("at-a-glance.json", "overview.json", "components.json", "tasks.json")
ALLOWED_DATASOURCES = {"grafanacloud-prom", "grafanacloud-traces"}
# The query text keys of the two data source kinds (Prometheus: expr; Tempo: query).
QUERY_KEYS = ("expr", "query", "rawQuery")
# `client` as a label or attribute (client, client.address, client_addr, client_ip), not as
# a word inside a metric name such as http_client_request_duration_seconds.
FORBIDDEN_QUERY = re.compile(
    r"user_id|diary_id|user\.id|diary\.id|(?<![A-Za-z_])client(?![A-Za-z_])|client_(?:addr|ip)"
)


def _load(name: str) -> dict[str, Any]:
    return json.loads((DASHBOARD_DIR / name).read_text())


def _walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _panels(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in _walk(dashboard.get("panels", [])) if "type" in p and "gridPos" in p]


def test_the_dashboard_files_exist() -> None:
    assert sorted(p.name for p in DASHBOARD_DIR.glob("*.json")) == sorted(DASHBOARDS)
    assert (DASHBOARD_DIR / "README.md").is_file()


@pytest.mark.parametrize("name", DASHBOARDS)
def test_dashboard_parses_and_has_panels(name: str) -> None:
    dashboard = _load(name)
    assert dashboard["title"].startswith("Perfect Day")
    assert dashboard["uid"]
    panels = [p for p in _panels(dashboard) if p["type"] != "row"]
    assert panels
    assert len({p["id"] for p in _panels(dashboard)}) == len(_panels(dashboard))
    for panel in panels:
        assert panel["title"]
        assert panel["targets"], panel["title"]


@pytest.mark.parametrize("name", DASHBOARDS)
def test_every_datasource_is_grafana_clouds(name: str) -> None:
    dashboard = _load(name)
    seen = set()
    # Deploy marks are Grafana's own annotations (datasource "-- Grafana --"), checked below.
    for node in _walk({k: v for k, v in dashboard.items() if k != "annotations"}):
        if "datasource" in node:
            datasource = node["datasource"]
            assert isinstance(datasource, dict), node
            assert datasource["uid"] in ALLOWED_DATASOURCES, datasource
            seen.add(datasource["uid"])
    assert seen
    for panel in _panels(dashboard):
        if panel["type"] == "row":
            continue
        assert panel["datasource"]["uid"] in ALLOWED_DATASOURCES, panel["title"]
        for target in panel["targets"]:
            assert target["datasource"]["uid"] in ALLOWED_DATASOURCES, panel["title"]


@pytest.mark.parametrize("name", DASHBOARDS)
def test_no_query_names_a_person_a_diary_or_a_client(name: str) -> None:
    queries = [
        value
        for node in _walk(_load(name))
        for key, value in node.items()
        if key in QUERY_KEYS and isinstance(value, str)
    ]
    assert queries
    for query in queries:
        assert not FORBIDDEN_QUERY.search(query), query


# Deploy marks (2026-12-23): scripts/nuc/lib/deploy-mark.sh posts an organization
# annotation at the end of each deploy and rollback, tagged perfect-day plus its kind.
DEPLOY_MARKS = {
    "Deploys": (["perfect-day", "deploy"], False, "blue"),
    "Rollbacks": (["perfect-day", "rollback"], False, "orange"),
    "Failed deploys and rollbacks": (["deploy-failed", "rollback-failed"], True, "red"),
}


@pytest.mark.parametrize("name", DASHBOARDS)
def test_every_dashboard_draws_the_deploy_marks(name: str) -> None:
    marks = {a["name"]: a for a in _load(name)["annotations"]["list"]}
    for title, (tags, match_any, colour) in DEPLOY_MARKS.items():
        mark = marks[title]
        assert mark["enable"] is True
        assert mark["datasource"] == {"type": "grafana", "uid": "-- Grafana --"}
        assert mark["target"] == {
            "type": "tags",
            "tags": tags,
            "matchAny": match_any,
            "limit": 100,
        }
        assert mark["iconColor"] == colour


@pytest.mark.parametrize("name", DASHBOARDS)
def test_deploy_marks_read_only_grafanas_own_annotations(name: str) -> None:
    for mark in _load(name)["annotations"]["list"]:
        assert mark["datasource"]["uid"] == "-- Grafana --", mark["name"]


def _exprs(panel: dict[str, Any]) -> str:
    return " ".join(t.get("expr", "") for t in panel.get("targets", []))


def test_at_a_glance_shows_the_real_visitor_check() -> None:
    """Row 135: whether signing in and seeing a photo works, by place, and how long it took."""
    panels = {p.get("title"): p for p in _panels(_load("at-a-glance.json"))}
    assert panels["Sign-in to photo"]["type"] == "row"
    works, took = panels["Sign-in to photo works"], panels["Sign-in to photo, time taken"]
    # The check runs every 15 minutes, and Grafana looks back only 5 for a last value: each
    # query holds the last run for 16 minutes, so the panels have no gaps (final review I2).
    assert _exprs(works) == (
        'max by (probe) (last_over_time(probe_success{job="real-visitor"}[16m]))'
    )
    assert _exprs(took) == (
        'max by (probe) (last_over_time(probe_duration_seconds{job="real-visitor"}[16m]))'
    )
    steps = took["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert [(s["color"], s["value"]) for s in steps] == [
        ("green", None),
        ("orange", 20),
        ("red", 30),
    ]


def test_at_a_glance_shows_the_uptime_target() -> None:
    """Row 135 item 3: the tiles count exactly the requests the SLO counts."""
    slo = json.loads((DASHBOARD_DIR / "slo" / "api-uptime.json").read_text())["query"]["ratio"]
    good = f"sum(increase({slo['successMetric']['prometheusMetric']}[14d]))"
    total = f"sum(increase({slo['totalMetric']['prometheusMetric']}[14d]))"
    panels = {p.get("title"): p for p in _panels(_load("at-a-glance.json"))}
    assert panels["Uptime target (99.5%, 14 days)"]["type"] == "row"
    met = panels["Requests answered well, 14 days"]
    left = panels["Allowance left, 14 days"]
    assert _exprs(met) == f"({good} / {total}) or vector(1)"
    assert _exprs(left) == f"clamp_min(1 - (1 - (({good} / {total}) or vector(1))) / 0.005, -1)"
    for panel in (met, left):
        assert panel["fieldConfig"]["defaults"]["unit"] == "percentunit"
        assert panel["links"][0]["url"] == "/a/grafana-slo-app/manage-slos"
    steps = met["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert [(s["color"], s["value"]) for s in steps] == [("red", None), ("green", 0.995)]
    steps = left["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert [(s["color"], s["value"]) for s in steps] == [
        ("red", None),
        ("orange", 0),
        ("green", 0.25),
    ]


@pytest.mark.parametrize("name", ["at-a-glance.json", "overview.json"])
def test_panels_never_overlap(name: str) -> None:
    taken: set[tuple[int, int]] = set()
    for panel in _panels(_load(name)):
        g = panel["gridPos"]
        xs, ys = range(g["x"], g["x"] + g["w"]), range(g["y"], g["y"] + g["h"])
        cells = {(x, y) for x in xs for y in ys}
        assert not cells & taken, f"{panel.get('title')} overlaps another panel"
        taken |= cells


def test_page_timing_panels_are_in_milliseconds() -> None:
    """k6's web vitals reach Grafana in milliseconds (an LCP of 284 is 284 ms), unlike
    probe_duration_seconds: a panel in seconds would show 284 s."""
    timings = [
        p for p in _panels(_load("overview.json")) if "probe_browser_web_vital_" in _exprs(p)
    ]
    assert len(timings) == 2
    assert {p["fieldConfig"]["defaults"]["unit"] for p in timings} == {"ms"}


AI_PANELS = {
    "AI calls per hour, by outcome": "sum by (outcome) (increase(pd_ai_calls_total[1h]))",
    "AI call time, 95th percentile": (
        "histogram_quantile(0.95, sum by (le, provider) "
        "(rate(pd_ai_call_duration_seconds_bucket[1h])))"
    ),
    "Fell back to Gemini, share of draft calls per day": (
        'sum(increase(pd_ai_calls_total{kind="draft",provider="gemini"}[1d])) / '
        'clamp_min(sum(increase(pd_ai_calls_total{kind="draft"}[1d])), 1)'
    ),
    "Tokens per day": "sum by (direction) (increase(pd_ai_tokens_total[1d]))",
    "AI cost per day (US$)": "sum by (provider) (increase(pd_ai_cost_usd_total[1d]))",
}


def test_overview_has_the_ai_row() -> None:
    """Row 135 item 4: speed and failures of AI calls; money stays on the admin panel."""
    panels = {p.get("title"): p for p in _panels(_load("overview.json"))}
    assert panels["AI (row 135)"]["type"] == "row"
    for title, expr in AI_PANELS.items():
        assert _exprs(panels[title]) == expr, title
    units = {t: panels[t]["fieldConfig"]["defaults"].get("unit") for t in AI_PANELS}
    assert units["AI call time, 95th percentile"] == "s"
    assert units["Fell back to Gemini, share of draft calls per day"] == "percentunit"
    assert units["AI cost per day (US$)"] == "currencyUSD"
    assert "admin panel" in panels["AI cost per day (US$)"]["description"]
    # answered means a full reply came back, not a usable draft: our checks may still reject
    # it (final review). The description must not promise more.
    outcomes = panels["AI calls per hour, by outcome"]["description"]
    assert "full reply" in outcomes and "usable draft" not in outcomes


FAILED_UPLOADS = 'pd_photo_uploads_total{outcome=~"cut_off|error"}'


def test_at_a_glance_shows_failed_uploads_beside_the_uptime_target() -> None:
    """Andrew, 2026-12-30: both tracked, side by side; the uptime target itself unchanged."""
    panels = {p.get("title"): p for p in _panels(_load("at-a-glance.json"))}
    tile, target = panels["Photo uploads failed, last 24 h"], panels["Allowance left, 14 days"]
    assert _exprs(tile) == f"round(sum(increase({FAILED_UPLOADS}[24h]))) or vector(0)"
    assert tile["gridPos"]["y"] == target["gridPos"]["y"]
    steps = tile["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert [(s["color"], s["value"]) for s in steps] == [
        ("green", None),
        ("orange", 1),
        ("red", 6),
    ]


def test_overview_shows_uploads_by_result() -> None:
    panels = {p.get("title"): p for p in _panels(_load("overview.json"))}
    assert panels["Photo uploads"]["type"] == "row"
    chart = panels["Photo uploads per hour, by result"]
    assert _exprs(chart) == "sum by (outcome) (increase(pd_photo_uploads_total[1h]))"
    from app.services.upload_metrics import OUTCOMES

    for outcome in OUTCOMES:
        assert f"{outcome}:" in chart["description"], outcome
