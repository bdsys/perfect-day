"""The load test's findings (tracker row 135 item 6): scripts/load/findings.py and the
harness's refusal to run on the NUC. No load is sent: these read made-up points."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[4]


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


findings = _load("load_findings", ROOT / "scripts" / "load" / "findings.py")
Point, Findings = findings.Point, findings.Findings
analyse, markdown, read_k6_json = findings.analyse, findings.markdown, findings.read_k6_json

T0 = 1_000.0


def _points(start: float, count: int, vus: int, ms: float, status: int = 200) -> list:
    return [Point(start + i * (29 / count), vus, ms, status, "home") for i in range(count)]


def test_slow_point_is_first_window_over_one_second() -> None:
    points = _points(T0, 20, 5, 200) + _points(T0 + 30, 18, 12, 300)
    points += _points(T0 + 30.5, 2, 12, 1_400)
    vus = [(T0, 5), (T0 + 30, 12)]
    assert analyse(points, vus).slow_at_vus == 12


def test_errors_start_needs_more_than_one_percent() -> None:
    points = _points(T0, 199, 10, 100) + [Point(T0 + 29.5, 10, 100, 503, "home")]
    points += _points(T0 + 30, 97, 20, 100) + _points(T0 + 30.2, 3, 20, 100, status=0)
    vus = [(T0, 10), (T0 + 30, 20)]
    assert analyse(points, vus).errors_at_vus == 20


def test_rate_limited_counted_apart() -> None:
    points = _points(T0, 10, 3, 100) + _points(T0 + 1, 3, 3, 5, status=429)
    f = analyse(points, [(T0, 3)])
    assert (f.rate_limited, f.errors) == (3, 3)


def test_window_with_nothing_finished_is_stalled_not_fast() -> None:
    points = _points(T0, 10, 20, 100) + _points(T0 + 60, 10, 25, 100)
    vus = [(T0, 20), (T0 + 31, 25), (T0 + 45, 25), (T0 + 61, 25)]
    f = analyse(points, vus)
    assert f.stalled_at_vus == 25 and f.slow_at_vus is None


def test_read_k6_json_joins_people_count(tmp_path: Path) -> None:
    def point(metric: str, second: int, value: float, tags: dict | None = None) -> str:
        # k6 writes nanoseconds and the machine's offset: 10:00 -08:00 is 18:00 UTC
        time = f"2026-12-27T10:00:{second:02d}.123456789-08:00"
        data = {"time": time, "value": value, "tags": tags or {}}
        return json.dumps({"type": "Point", "metric": metric, "data": data})

    request = {"status": "200", "step": "photo"}
    lines = [
        json.dumps({"type": "Metric", "metric": "vus", "data": {}}),
        point("vus", 0, 3),
        point("http_req_duration", 1, 12.5, request),
        point("http_reqs", 1, 1, request),
        point("vus", 2, 7),
        point("http_req_duration", 3, 40.0, request),
    ]
    path = tmp_path / "points.json"
    path.write_text("\n".join(lines) + "\n")
    points, vus_by_time = read_k6_json(path)
    assert [p.vus for p in points] == [3, 7] and [v for _, v in vus_by_time] == [3, 7]
    expected = [(12.5, 200, "photo"), (40.0, 200, "photo")]
    assert [(p.ms, p.status, p.step) for p in points] == expected
    assert points[1].t - points[0].t == 2


def test_markdown_says_not_reached() -> None:
    text = markdown(Findings(None, None, None, {}, 0, 0, 0))
    assert "Slow (p95 over 1 s) at: not reached" in text
    assert "Errors over 1% at: not reached" in text


def test_harness_refuses_on_the_nuc(tmp_path: Path, monkeypatch) -> None:
    import pytest

    run = _load("load_run_unit", ROOT / "scripts" / "load" / "run.py")
    marker = tmp_path / "opt" / "perfect-day" / "scripts" / "nuc"
    monkeypatch.setattr(run, "NUC_MARKER", marker)
    run.refuse_on_nuc()  # not the NUC: nothing happens
    marker.mkdir(parents=True)
    with pytest.raises(SystemExit, match="refusing"):
        run.refuse_on_nuc()
