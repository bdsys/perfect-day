"""Turn k6's raw points into the load test's findings (tracker row 135 item 6).

k6 writes every request as a line (`k6 run --out json=points.json`). This reads them, cuts
the run into 30-second windows, and says at how many people at once the API first got slow
(95th percentile over 1 s), first failed more than 1% of requests, or stopped finishing
requests at all. A 429 (the per-person rate limit) counts as a failure and is also counted
on its own line, so it is never mistaken for the machine running out.

Standard library only: run.py imports it, and so do the unit tests.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

STEPS = ("sign-in", "refresh", "home", "diary", "entry", "photo")


@dataclass(frozen=True)
class Point:
    t: float  # seconds since the epoch
    vus: int  # people at once when it finished
    ms: float
    status: int  # 0: no answer (timeout, refused)
    step: str


@dataclass(frozen=True)
class Findings:
    slow_at_vus: int | None
    errors_at_vus: int | None
    stalled_at_vus: int | None
    p95_by_step: dict[str, float]
    requests: int
    errors: int
    rate_limited: int


def p95(values: list[float]) -> float:
    """The same rank as scripts/bench/photo_burst.py's percentile_ms."""
    ordered = sorted(values)
    return ordered[round(0.95 * (len(ordered) - 1))]


def is_error(status: int) -> bool:
    return status == 0 or status == 429 or status >= 500


_FRACTION = re.compile(r"(\.\d{6})\d+")


def _seconds(stamp: str) -> float:
    # k6 writes nanoseconds; datetime takes at most microseconds.
    return datetime.fromisoformat(_FRACTION.sub(r"\1", stamp)).timestamp()


def read_k6_json(path: Path) -> tuple[list[Point], list[tuple[float, int]]]:
    durations: list[tuple[float, float, int, str]] = []
    vus_by_time: list[tuple[float, int]] = []
    with path.open() as lines:
        for line in lines:
            row = json.loads(line)
            if row.get("type") != "Point":
                continue
            data = row["data"]
            if row["metric"] == "vus":
                vus_by_time.append((_seconds(data["time"]), int(data["value"])))
            elif row["metric"] == "http_req_duration":
                tags = data.get("tags") or {}
                status = int(tags.get("status") or 0)
                durations.append(
                    (_seconds(data["time"]), float(data["value"]), status, tags.get("step", ""))
                )
    vus_by_time.sort()
    points: list[Point] = []
    i, people = 0, 0
    for t, ms, status, step in sorted(durations):
        while i < len(vus_by_time) and vus_by_time[i][0] <= t:
            people = vus_by_time[i][1]
            i += 1
        points.append(Point(t, people, ms, status, step))
    return points, vus_by_time


def analyse(
    points: list[Point],
    vus_by_time: list[tuple[float, int]],
    window_s: int = 30,
    slow_ms: float = 1000,
    error_share: float = 0.01,
) -> Findings:
    if not points:
        return Findings(None, None, None, {}, 0, 0, 0)
    start = min([points[0].t, *(t for t, _ in vus_by_time)])

    def window(t: float) -> int:
        return int((t - start) // window_s)

    requests: dict[int, list[Point]] = {}
    for p in points:
        requests.setdefault(window(p.t), []).append(p)
    people: dict[int, int] = {}
    for t, n in vus_by_time:
        people[window(t)] = max(people.get(window(t), 0), n)
    for w, ps in requests.items():
        people[w] = max(people.get(w, 0), *(p.vus for p in ps))

    slow = errors = stalled = None
    first, last = min(requests), max(requests)
    for w in range(first, last + 1):
        ps = requests.get(w, [])
        if not ps:
            if stalled is None and people.get(w, 0) > 0:
                stalled = people[w]
            continue
        if slow is None and p95([p.ms for p in ps]) > slow_ms:
            slow = people[w]
        if errors is None and sum(is_error(p.status) for p in ps) / len(ps) > error_share:
            errors = people[w]

    by_step: dict[str, list[float]] = {}
    for p in points:
        by_step.setdefault(p.step, []).append(p.ms)
    return Findings(
        slow_at_vus=slow,
        errors_at_vus=errors,
        stalled_at_vus=stalled,
        p95_by_step={step: p95(ms) for step, ms in by_step.items()},
        requests=len(points),
        errors=sum(is_error(p.status) for p in points),
        rate_limited=sum(p.status == 429 for p in points),
    )


def _at(people: int | None) -> str:
    return "not reached" if people is None else f"{people} people at once"


def markdown(f: Findings) -> str:
    order = [s for s in STEPS if s in f.p95_by_step]
    order += sorted(s for s in f.p95_by_step if s not in STEPS)
    rows = ["| Step | 95th percentile |", "|---|---|"]
    rows += [f"| {step} | {f.p95_by_step[step]:.0f} ms |" for step in order]
    return "\n".join(
        [
            *rows,
            "",
            f"Requests: {f.requests}; failed: {f.errors}, of which rate-limited (429): "
            f"{f.rate_limited}.",
            "",
            f"- Slow (p95 over 1 s) at: {_at(f.slow_at_vus)}",
            f"- Errors over 1% at: {_at(f.errors_at_vus)}",
            f"- Nothing finished for 30 s at: {_at(f.stalled_at_vus)}",
            "",
        ]
    )
