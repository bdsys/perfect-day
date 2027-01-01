"""Reading the backlog and the merged pull requests from GitHub (tracker row 171)."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from structlog.testing import capture_logs

from app.admin import backlog_source as src
from app.admin.backlog_report import Deploy, MergedPr, says_no_row
from app.admin.status_store import BACKLOG, BACKLOG_LIVE, BACKLOG_PRS

NOW = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
REPO = "bdsys/perfect-day"
TOP = "perfect-day-backlog"


def archive(files: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


GOOD = archive(
    {
        f"{TOP}/items/160.md": b"one",
        f"{TOP}/items/AI-3.md": "zwölf".encode(),
        f"{TOP}/order.md": b"160\n",
        f"{TOP}/README.md": b"public",
    }
)


def test_unpack():
    assert src.unpack(GOOD) == {
        "items/160.md": "one",
        "items/AI-3.md": "zwölf",
        "order.md": "160\n",
        "README.md": "public",
    }


def test_unpack_leaves_out_everything_else():
    data = archive(
        {
            f"{TOP}/items/160.md": b"one",
            f"{TOP}/items/run.sh": b"no",
            f"{TOP}/items/sub/1.md": b"no",
            f"{TOP}/../items/2.md": b"no",
            "/items/3.md": b"no",
        },
        links={f"{TOP}/items/4.md": "/etc/passwd"},
    )
    assert src.unpack(data) == {"items/160.md": "one"}


def test_text_that_is_not_utf8_does_not_stop_the_others():
    files = src.unpack(archive({f"{TOP}/items/1.md": b"\xff\xfe", f"{TOP}/items/2.md": b"ok"}))
    assert files["items/2.md"] == "ok"
    assert "items/1.md" in files  # kept, so that it shows as broken


def test_a_nul_byte_is_replaced():
    """PostgreSQL's JSON can't hold one, so it would block every later copy too."""
    assert src.unpack(archive({f"{TOP}/items/1.md": b"a\0b"})) == {"items/1.md": "a\ufffdb"}


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"\x1f\x8b" + b"0" * (5 * 1024 * 1024), id="packed-too-big"),
        pytest.param(
            archive({f"{TOP}/items/{n}.md": b"a" * 190_000 for n in range(60)}),
            id="unpacked-too-big",
        ),
        pytest.param(gzip.compress(b"\0" * (40 * 1024 * 1024)), id="bomb"),
        pytest.param(archive({f"{TOP}/items/1.md": b"a" * 200_001}), id="one-file-too-big"),
        pytest.param(archive({f"{TOP}/items/{n}.md": b"a" for n in range(1001)}), id="too-many"),
        pytest.param(GOOD[: len(GOOD) // 2], id="cut-off"),
        pytest.param(b"<html>Sorry</html>", id="html"),
        pytest.param(b"", id="empty"),
        pytest.param(archive({f"{TOP}/README.md": b"public"}), id="no-items"),
    ],
)
def test_unpack_refuses(data: bytes):
    with pytest.raises(src.BadDownload):
        src.unpack(data)


@pytest.mark.parametrize(
    ("title", "rows"),
    [
        ("Reactions on comments (row 166)", {"166"}),
        ("docs: production runs on the new Google project (rows 35, 129)", {"35", "129"}),
        ("Backlog: replies, and direct messages (rows 166 and 167)", {"166", "167"}),
        ("Three at once (rows 1, 2, and 3)", {"1", "2", "3"}),
        ("AI numbers done (row 135 item 3)", {"135"}),
        ("Row 25.4: deploys by themselves", {"25.4"}),
        ("Recaps (row AI-3)", {"AI-3"}),
        ("Next.js 16.5.3 and other updates", set()),
        ("borrow 12 ideas", set()),
        ("Follow-up to #343", set()),
        ("Rows that share themselves", set()),
        ("Three releases (rows 156 to 158)", {"156", "157", "158"}),
        ("Rows 156-158 are live", {"156", "157", "158"}),
        ("Rows 101–103, 110 and 89", {"101", "102", "103", "110", "89"}),
        ("Viewer (rows 171/172)", {"171", "172"}),
        ("Google (rows 35 & 129)", {"35", "129"}),
        ("Protections (row #160)", {"160"}),
        ("Protections (rows #160, #161)", {"160", "161"}),
        ("ROW 160: headers", {"160"}),
        ("Lint (row 63, 2 fixes)", {"63"}),
        ("Headers (row 160) and 3 more fixes", {"160"}),
        ("Headers (row 160, 161)", {"160", "161"}),
        ("Headers, row 160 and 161", {"160", "161"}),
        ("Headers (row 171-172)", {"171", "172"}),
        ("Headers (rows 160 + 161)", {"160", "161"}),
        ("Headers (rows 156 through 158)", {"156", "157", "158"}),
        ("row 160 and 3 more fixes", {"160"}),
        ("Rows 9 to 2000", {"9", "2000"}),
        ("Rows 158 to 156", {"156", "158"}),
        ("Ideas (rows AI-3, P-5 and 25.4)", {"AI-3", "P-5", "25.4"}),
        ("Borrows 12 ideas", set()),
    ],
)
def test_rows_named(title: str, rows: set[str]):
    assert src.rows_named(title) == rows


@pytest.mark.parametrize(
    ("title", "said"),
    [
        ("Fix a typo (no row)", True),
        ("Fix a typo (No Row)", True),
        ("There is no row for this", False),
        ("Reactions (row 166)", False),
    ],
)
def test_says_no_row(title: str, said: bool):
    assert says_no_row(title) is said


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetches_the_backlog_branch():
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, content=GOOD)

    assert src.fetch_files(client(handler), REPO)["items/160.md"] == "one"
    assert asked == [f"https://codeload.github.com/{REPO}/tar.gz/refs/heads/backlog"]


def test_a_download_that_never_ends_is_cut():
    sent = [0]

    def body():
        while True:
            sent[0] += 1
            assert sent[0] < 200, "went on reading after the limit"
            yield b"0" * 100_000

    with pytest.raises(src.BadDownload):
        src.fetch_files(client(lambda _r: httpx.Response(200, content=body())), REPO)


def test_only_merged_pull_requests():
    pulls = [
        {"number": 381, "title": "A (row 161)", "merged_at": "2026-12-31T19:30:00Z", "body": "x"},
        {"number": 382, "title": "Closed", "merged_at": None},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/repos/{REPO}/pulls"
        assert dict(request.url.params) == {
            "state": "closed",
            "base": "main",
            "sort": "updated",
            "direction": "desc",
            "page": "1",
            "per_page": "100",
        }
        return httpx.Response(200, json=pulls)

    assert src.fetch_prs(client(handler), REPO, NOW) == [
        src.MergedPr(381, "A (row 161)", datetime(2026, 12, 31, 19, 30, tzinfo=UTC))
    ]


def _timeout(_request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow")


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(lambda _r: httpx.Response(500), id="500"),
        pytest.param(lambda _r: httpx.Response(404), id="404"),
        pytest.param(_timeout, id="timeout"),
        pytest.param(lambda _r: httpx.Response(200, content=b"<html>"), id="html"),
        pytest.param(lambda _r: httpx.Response(200, json={"message": "limit"}), id="odd-json"),
    ],
)
def test_failed_read_keeps_the_last_copy(bad):
    store: dict[str, dict] = {}
    merged = [{"number": 1, "title": "A", "merged_at": "2026-12-31T19:30:00Z"}]

    assert src.read_files(
        client(lambda _r: httpx.Response(200, content=GOOD)), REPO, store.__setitem__, NOW
    )
    assert src.read_prs(
        client(lambda _r: httpx.Response(200, json=merged)), REPO, store.__setitem__, NOW
    )
    before = {key: dict(value) for key, value in store.items()}
    assert set(before) == {BACKLOG, BACKLOG_PRS}
    assert before[BACKLOG]["fetched_at"] == NOW.isoformat()

    later = NOW.replace(hour=21)
    with capture_logs() as lines:
        assert not src.read_files(client(bad), REPO, store.__setitem__, later)
        assert not src.read_prs(client(bad), REPO, store.__setitem__, later)
    assert store == before
    assert [line["log_level"] for line in lines] == ["warning", "warning"]
    assert not any("exc_info" in line for line in lines)


def test_the_loop_goes_on_after_a_fault_and_stops_when_told(monkeypatch):
    stop = threading.Event()
    rounds = [0]

    def once(*_args) -> None:
        rounds[0] += 1
        if rounds[0] == 3:
            stop.set()
        raise RuntimeError("database away")

    monkeypatch.setattr(src, "_round", once)
    monkeypatch.setattr(src, "READ_EVERY_SECONDS", 0)
    thread = threading.Thread(target=src.run_forever, args=(stop,), daemon=True)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert rounds[0] == 3


DEPLOY = {"commit": "abc", "finished_at": "2026-12-31T19:00:05Z", "result": "ok"}
AT = datetime(2026, 12, 31, 19, 0, 5, tzinfo=UTC)
BACK = {"rolled_back_to": "old", "rolled_back_at": "2026-12-31T19:30:00Z"}


@pytest.mark.parametrize(
    ("text", "deploy"),
    [
        (json.dumps(DEPLOY), Deploy("abc", AT)),
        (json.dumps({**DEPLOY, "result": "failed"}), None),
        (json.dumps({**DEPLOY, "commit": ""}), None),
        (json.dumps({**DEPLOY, "finished_at": "soon"}), None),
        (json.dumps({**DEPLOY, **BACK}), Deploy("old", AT.replace(minute=30, second=0))),
        (
            json.dumps({**DEPLOY, "result": "failed", **BACK}),
            Deploy("old", AT.replace(minute=30, second=0)),
        ),
        (json.dumps({**DEPLOY, "rolled_back_to": "old"}), None),
        ("{", None),
        ("[]", None),
        (None, None),
    ],
)
def test_reads_the_deploy(tmp_path, text: str | None, deploy: Deploy | None):
    if text is not None:
        (tmp_path / "deploy-status.json").write_text(text)
    assert src.read_deploy(tmp_path) == deploy


def test_remembers_when_each_pull_request_went_live():
    store: dict[str, dict] = {}
    one = MergedPr(1, "a", AT - timedelta(hours=5), "s1")
    two = MergedPr(2, "b", AT - timedelta(hours=1), "s2")

    def update(prs, deploy) -> dict[int, datetime] | None:
        src.update_live(prs, deploy, store.get(BACKLOG_LIVE), store.__setitem__)
        return src.stored_live(store.get(BACKLOG_LIVE))

    assert src.stored_live(None) is None
    assert update([one], Deploy("s1", AT)) == {1: AT}
    later = AT + timedelta(hours=2)
    assert update([two, one], None) is None  # a failed deploy: can't tell, but not forgotten
    assert update([two, one], Deploy("s2", later)) == {1: AT, 2: later}


def test_live_memory_that_makes_no_sense_is_started_again():
    store: dict[str, dict] = {}
    one = MergedPr(1, "a", AT - timedelta(hours=5), "s1")
    src.update_live([one], Deploy("s1", AT), {"at": {"x": 3}}, store.__setitem__)
    assert src.stored_live(store[BACKLOG_LIVE]) == {1: AT}


def test_pull_requests_read_back_as_they_were_stored():
    merged = [
        {"number": 1, "title": "A", "merged_at": "2026-12-31T19:30:00Z", "merge_commit_sha": "s1"}
    ]
    store: dict[str, dict] = {}
    src.read_prs(client(lambda _r: httpx.Response(200, json=merged)), REPO, store.__setitem__, NOW)
    when = datetime(2026, 12, 31, 19, 30, tzinfo=UTC)
    assert src.stored_prs(store[BACKLOG_PRS]) == [MergedPr(1, "A", when, "s1")]
    del store[BACKLOG_PRS]["prs"][0]["sha"]  # a copy from release 1
    assert src.stored_prs(store[BACKLOG_PRS]) == [MergedPr(1, "A", when, "")]


def github(pulls: list[dict], asked: list[int]):
    """GitHub's list: 100 a page, the last touched first."""
    newest = sorted(pulls, key=lambda p: p["updated_at"], reverse=True)

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        asked.append(page)
        return httpx.Response(200, json=newest[(page - 1) * 100 : page * 100])

    return client(handler)


def pull(number: int, merged: datetime, touched: datetime | None = None) -> dict:
    return {
        "number": number,
        "title": f"T{number}",
        "merged_at": merged.isoformat(),
        "updated_at": (touched or merged).isoformat(),
        "merge_commit_sha": f"s{number}",
    }


def test_keeps_every_pull_request_merged_in_the_last_90_days():
    """GitHub lists the last touched, not the last merged: a tidy-up of old branches once
    pushed 15 of the 20 newest out of the first hundred."""
    hour, day = timedelta(hours=1), timedelta(days=1)
    pulls = [pull(n, NOW - hour * (400 - n)) for n in range(150, 400)]
    pulls += [pull(n, NOW - day * 120, NOW - hour) for n in range(1, 121)]  # old, touched now
    store: dict[str, dict] = {}
    asked: list[int] = []

    def read(now: datetime) -> set[int]:
        source = github(pulls, asked)
        assert src.read_prs(source, REPO, store.__setitem__, now, store.get(BACKLOG_PRS))
        return {p.number for p in src.stored_prs(store[BACKLOG_PRS])}

    assert read(NOW) == set(range(150, 400))
    assert asked == [1, 2, 3, 4]
    # Later only what was touched since the last read is asked for, and nothing is lost.
    asked.clear()
    pulls.append(pull(400, NOW + hour * 2))
    assert read(NOW + hour * 3) == set(range(150, 401))
    assert asked == [1, 2]
    # A new title replaces the old one.
    pulls[-1] = {**pulls[-1], "title": "New", "updated_at": (NOW + hour * 4).isoformat()}
    read(NOW + hour * 5)
    assert [p.title for p in src.stored_prs(store[BACKLOG_PRS]) if p.number == 400] == ["New"]
    # After 90 days they go, but the newest hundred always stay.
    assert read(NOW + day * 200) == set(range(301, 401))


def test_a_copy_from_release_1_is_read_again_in_full():
    asked: list[int] = []
    pulls = [pull(n, NOW - timedelta(hours=n)) for n in range(1, 151)]
    old = {"number": 1, "title": "T1", "merged_at": NOW.isoformat()}
    before = {"fetched_at": NOW.isoformat(), "prs": [old]}
    store: dict[str, dict] = {}
    assert src.read_prs(github(pulls, asked), REPO, store.__setitem__, NOW, before)
    assert asked == [1, 2]
    assert len(store[BACKLOG_PRS]["prs"]) == 150


def test_a_fault_on_a_later_page_keeps_the_last_copy():
    """Half a list with a new time on it would hide the other half for good."""
    pulls = [pull(n, NOW - timedelta(hours=n)) for n in range(1, 151)]
    asked: list[int] = []
    good = github(pulls, asked)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(500)
        return good.get(request.url)

    store: dict[str, dict] = {}
    assert not src.read_prs(client(handler), REPO, store.__setitem__, NOW)
    assert store == {}
