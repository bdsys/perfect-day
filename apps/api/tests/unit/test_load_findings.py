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
problems = findings.problems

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
    assert (f.rate_limited, f.errors) == (3, 0)
    assert (f.rate_limited_at_vus, f.errors_at_vus) == (3, None)


def test_unexpected_answers_are_listed_not_counted_as_fine() -> None:
    points = _points(T0, 10, 2, 100) + _points(T0 + 1, 2, 2, 5, status=404)
    points += [Point(T0 + 2, 2, 5, 401, "home")]
    f = analyse(points, [(T0, 2)])
    assert f.unexpected == {401: 1, 404: 2}
    assert "Unexpected answers: 401 ×1, 404 ×2" in markdown(f)
    assert problems(f)


def test_window_with_nothing_finished_is_stalled_not_fast() -> None:
    points = _points(T0, 10, 20, 100) + _points(T0 + 120, 10, 25, 100)
    vus = [(T0, 20), (T0 + 31, 25), (T0 + 90, 25), (T0 + 121, 25)]
    f = analyse(points, vus)
    assert f.stalled_at_vus == 25 and f.slow_at_vus is None


def test_one_person_between_visits_is_not_stalled() -> None:
    # one healthy person: 25 requests in 6 s, then a 54 s pause, three times
    points = [p for m in range(3) for p in _points(T0 + 60 * m, 25, 1, 50)]
    vus = [(T0 + s, 1) for s in range(0, 180, 10)]
    assert analyse(points, vus).stalled_at_vus is None


def test_nothing_after_the_last_request_is_stalled() -> None:
    points = _points(T0, 10, 25, 100)
    vus = [(T0, 25), (T0 + 60, 25), (T0 + 130, 25)]
    assert analyse(points, vus).stalled_at_vus == 25


def test_read_k6_json_refuses_output_without_people_or_steps(tmp_path: Path) -> None:
    import pytest

    stamp = "2026-12-27T10:00:01.5-08:00"
    no_step = {"time": stamp, "value": 1.0, "tags": {"status": "200"}}
    path = tmp_path / "points.json"
    path.write_text(json.dumps({"type": "Point", "metric": "http_req_duration", "data": no_step}))
    with pytest.raises(ValueError, match="k6's output"):
        read_k6_json(path)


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
    text = markdown(Findings(None, None, None, None, {}, 0, 0, 0, {}))
    assert "Slow (p95 over 1 s) at: not reached" in text
    assert "Errors over 1% at: not reached" in text
    assert "Rate-limited (429) over 1% at: not reached" in text


def test_harness_refuses_on_the_nuc(tmp_path: Path, monkeypatch) -> None:
    import pytest

    run = _load("load_run_unit", ROOT / "scripts" / "load" / "run.py")
    marker = tmp_path / "opt" / "perfect-day" / "scripts" / "nuc"
    monkeypatch.setattr(run, "NUC_MARKER", marker)
    run.refuse_on_nuc()  # not the NUC: nothing happens
    marker.mkdir(parents=True)
    with pytest.raises(SystemExit, match="refusing"):
        run.refuse_on_nuc()


run = _load("load_run_unit2", ROOT / "scripts" / "load" / "run.py")


def _fake_k6(tmp_path: Path) -> tuple[bytes, str]:
    import hashlib
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        body = b"#!/bin/sh\necho fake k6\n"
        info = tarfile.TarInfo(f"{run.K6_DIR}/k6")
        info.size, info.mode = len(body), 0o755
        tar.addfile(info, io.BytesIO(body))
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()


def test_k6_binary_refuses_a_wrong_checksum(tmp_path: Path) -> None:
    import pytest

    with pytest.raises(SystemExit, match="checksum"):
        run.k6_binary(tmp_path, fetch=lambda: b"not k6")
    assert not (tmp_path / run.K6_DIR / "k6").exists()


def test_k6_binary_unpacks_once_then_uses_the_copy(tmp_path: Path) -> None:
    data, digest = _fake_k6(tmp_path)
    first = run.k6_binary(tmp_path, fetch=lambda: data, sha256=digest)
    assert first.read_bytes().startswith(b"#!/bin/sh") and first.stat().st_mode & 0o111

    def no_fetch() -> bytes:
        raise AssertionError("fetched again")

    assert run.k6_binary(tmp_path, fetch=no_fetch, sha256=digest) == first


def test_k6_runs_on_this_machine_not_in_a_container(tmp_path: Path) -> None:
    argv = run.k6_command(Path("/c/k6"), 8123, tmp_path, "visits", 30, 10)
    assert argv[0] == "/c/k6" and "docker" not in argv
    assert "BASE=http://127.0.0.1:8123" in argv
    assert f"ACCOUNTS={tmp_path / 'accounts.json'}" in argv
    assert f"json={tmp_path / 'points.json'}" in argv


def test_api_env_lifts_both_limits_for_the_one_address() -> None:
    env = run.api_env(
        db="u:p@h:1/d",
        redis_url="redis://h:2/0",
        store="http://h:3",
        key="k",
        secret="s",  # noqa: S106
    )
    assert env["RATE_LIMIT_AUTH"] == env["RATE_LIMIT_DEFAULT"] == "100000/minute"
    assert env["ENV"] == "production"


def test_preflight_stops_when_the_api_does_not_answer() -> None:
    import socket

    import pytest

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # nothing listens here once closed
    with pytest.raises(SystemExit, match="did not answer"):
        run.preflight(port, attempts=2)


def test_problems_when_nothing_was_measured() -> None:
    assert problems(Findings(None, None, None, None, {}, 0, 0, 0, {}))
    healthy = Findings(None, None, None, None, {"home": 50.0}, 10, 0, 0, {})
    assert problems(healthy) == []
