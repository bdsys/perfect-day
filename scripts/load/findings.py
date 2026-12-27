"""Turn k6's raw points into the load test's findings (tracker row 135 item 6).

k6 writes every request as a line (`k6 run --out json=points.json`). This reads them, cuts
the run into 30-second windows, and says at how many people at once the API first got slow
(95th percentile over 1 s), first failed more than 1% of requests (no answer, or a 5xx), first
had more than 1% rate-limited (429: the limit, not the machine running out), or finished
nothing for 75 s (longer than a person's minute between visits). Any other answer that isn't
2xx (a 401, a 404) means the test itself is wrong: it is listed, and run.py fails.

Standard library only: run.py imports it, and so do the unit tests.
"""

from __future__ import annotations

import json
import re
from collections import Counter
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
    rate_limited_at_vus: int | None
    stalled_at_vus: int | None
    p95_by_step: dict[str, float]
    requests: int
    errors: int  # no answer, or a 5xx
    rate_limited: int  # 429
    unexpected: dict[int, int]  # any other answer that isn't 2xx: status -> count


def p95(values: list[float]) -> float:
    """The same rank as scripts/bench/photo_burst.py's percentile_ms."""
    ordered = sorted(values)
    return ordered[round(0.95 * (len(ordered) - 1))]


def is_error(status: int) -> bool:
    return status == 0 or status >= 500


def is_unexpected(status: int) -> bool:
    return not is_error(status) and status != 429 and not 200 <= status < 300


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
    if not durations or not vus_by_time or any(not step for *_, step in durations):
        raise ValueError(
            f"k6's output in {path} has no requests, no people count, or requests without a "
            "step tag: k6 may have changed its output, so these numbers can't be trusted"
        )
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
    stall_s: float = 75,
) -> Findings:
    if not points:
        return Findings(None, None, None, None, {}, 0, 0, 0, {})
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

    slow = errors = limited = None
    for w in sorted(requests):
        ps = requests[w]
        if slow is None and p95([p.ms for p in ps]) > slow_ms:
            slow = people[w]
        if errors is None and sum(is_error(p.status) for p in ps) / len(ps) > error_share:
            errors = people[w]
        if limited is None and sum(p.status == 429 for p in ps) / len(ps) > error_share:
            limited = people[w]

    # Stuck: people were there but nothing finished for longer than a person's minute,
    # between two requests or after the last one.
    stalled = None
    finished = sorted(p.t for p in points)
    gaps = list(zip(finished, finished[1:], strict=False))
    if vus_by_time and vus_by_time[-1][0] > finished[-1]:
        gaps.append((finished[-1], vus_by_time[-1][0]))
    for a, b in gaps:
        if b - a > stall_s:
            during = [n for t, n in vus_by_time if a < t <= b]
            if during and max(during) > 0:
                stalled = max(during)
                break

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
        unexpected=dict(
            sorted(Counter(p.status for p in points if is_unexpected(p.status)).items())
        ),
        rate_limited_at_vus=limited,
    )


def problems(f: Findings) -> list[str]:
    """Reasons the numbers can't be trusted: run.py prints them and fails."""
    out = []
    if f.requests == 0:
        out.append("no requests were measured")
    if f.unexpected:
        out.append(f"unexpected answers ({_listed(f.unexpected)}): the test itself is wrong")
    return out


def _listed(statuses: dict[int, int]) -> str:
    return ", ".join(f"{status} ×{n}" for status, n in statuses.items()) or "none"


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
            f"Requests: {f.requests}; failed (no answer or 5xx): {f.errors}; rate-limited "
            f"(429): {f.rate_limited}. Unexpected answers: {_listed(f.unexpected)}.",
            "",
            f"- Slow (p95 over 1 s) at: {_at(f.slow_at_vus)}",
            f"- Errors over 1% at: {_at(f.errors_at_vus)}",
            f"- Rate-limited (429) over 1% at: {_at(f.rate_limited_at_vus)}",
            f"- Nothing finished for 75 s at: {_at(f.stalled_at_vus)}",
            "",
        ]
    )
