""" "Open this.html": the diary to read, without the app or the internet (row 159)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from html.parser import HTMLParser

import pytest

from app.services.export import page_to_read
from app.services.export.contents import CommentReactionX, CommentX, EntryX, ReactionX
from app.services.viewer_entry import ViewerWeather

AT = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)  # the evening before in Seattle

SEATTLE = "America/Los_Angeles"


def _entry(**kw) -> EntryX:
    return EntryX(
        **{
            "id": uuid.uuid4(),
            "day": date(2026, 12, 14),
            "last_day": None,
            "title": "Swings",
            "text": "So high!\n\nAnd again.",
            "status": "published",
            "made_by": "Sam",
            "created_at": AT,
            "updated_at": AT,
            "published_at": AT,
            "time_zone": None,
            "place": None,
            "place_from": None,
            "place_far": False,
            "lat": None,
            "lon": None,
            "weather": [],
            "tagged": [],
            "photo_ids": [],
            "events": [],
            "comments": [],
            "reactions": [],
        }
        | kw
    )


def _page(
    *entries: EntryX, name="Nora's Diary", shown=None, unit="F", whole=True, zone=SEATTLE
) -> str:
    made = page_to_read.write(
        name=name,
        time_zone=zone,
        entries=list(entries),
        shown=shown or {},
        unit=unit,
        whole=whole,
    )
    assert made.name == "Open this.html"
    return made.data.decode()


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.words = ""
        self._style = False

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._style = tag == "style"

    def handle_data(self, data):
        if not self._style:
            self.words += data


def _read(html: str) -> _Tags:
    p = _Tags()
    p.feed(html)
    return p


def _words(html: str) -> str:
    return " ".join(_read(html).words.split())


def test_an_entry_as_it_reads():
    comment = CommentX(
        id=uuid.uuid4(),
        by="Mary",
        at=AT,
        text="Lovely",
        gif=None,
        mentions=[],
        reply_to=None,
        reactions=[],
    )
    html = _page(
        _entry(
            place="Maple Park",
            place_from="parent",
            tagged=["Eve", "Pat"],
            weather=[
                ViewerWeather(condition="Sunny", temperature_min_c=-0.5, temperature_max_c=20.5)
            ],
            comments=[comment],
            reactions=[ReactionX(by=who, kind="love", at=AT) for who in ("Mary", "Eve")],
        )
    )
    said = _words(html)
    for words in (
        "Nora's Diary",
        "Monday, December 14, 2026",
        "Swings",
        "Maple Park",
        "With Eve and Pat",
        "Sunny, 31°F to 69°F",
        "Mary and Eve",
        "Lovely",
        "Mary, Dec 14, 2026 at 8:30 PM",
    ):
        assert words in said, words
    assert "So high!\n\nAnd again." in html  # with its lines as they were typed
    assert "Draft" not in said and "Just for us" not in said


def test_the_marks_and_the_days():
    said = _words(
        _page(
            _entry(status="draft", title=None),
            _entry(status="just_us", day=date(2026, 12, 30), last_day=date(2027, 1, 2)),
        )
    )
    assert "Draft" in said and "Just for us" in said
    assert "Wednesday, December 30, 2026 to Saturday, January 2, 2027" in said


def test_the_weather_of_a_trip_names_its_days():
    days = [
        ViewerWeather(date="2026-07-01", condition="Sunny", temperature_max_c=20),
        ViewerWeather(date="2026-07-02", condition="Rain"),
    ]
    html = _page(_entry(weather=days), unit="C")
    assert "Jul 1: Sunny, 20°C" in _words(html) and "Jul 2: Rain" in _words(html)
    assert "Open-Meteo" in html  # its licence asks for the name and a link
    assert "Open-Meteo" not in _page(_entry())


BAD = "</title><script>alert(1)</script><img src=x onerror=alert(1)>\"'&"


def test_what_people_typed_is_only_text():
    comment = CommentX(
        id=uuid.uuid4(),
        by=BAD,
        at=AT,
        text=BAD,
        gif="https://klipy.com/gifs/a",
        mentions=[],
        reply_to=None,
        reactions=[],
    )
    html = _page(
        _entry(title=BAD, text=BAD, place=BAD, tagged=[BAD], made_by=BAD, comments=[comment]),
        name=BAD,
    )
    page = _read(html)
    assert {t for t, _ in page.tags} & {"script", "img", "iframe", "object", "form"} == set()
    assert not any(name.startswith("on") for _, attrs in page.tags for name in attrs)
    assert page.words.count("<script>alert(1)</script>") >= 7


def test_it_asks_nothing_from_any_website():
    comment = CommentX(
        id=uuid.uuid4(),
        by="Mary",
        at=AT,
        text="",
        gif="https://klipy.com/gifs/a",
        mentions=[],
        reply_to=None,
        reactions=[],
    )
    photo = uuid.uuid4()
    html = _page(
        _entry(photo_ids=[photo], comments=[comment], weather=[ViewerWeather(condition="Sunny")]),
        shown={photo: "photos/a.jpg"},
    )
    for tag, attrs in _read(html).tags:
        assert not (attrs.get("src") or "").startswith(("http", "//")), tag
        if (attrs.get("href") or "").startswith("http"):
            assert (tag, attrs["rel"]) == ("a", "noopener noreferrer")
        assert tag != "link"
    assert "@import" not in html and "url(" not in html
    assert "script-src 'none'" in html


def test_the_photos_of_this_zip():
    seen, heic, gone = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    html = _page(
        _entry(photo_ids=[seen, heic, gone]),
        shown={seen: "photos/2026-12-14 12.00.05 a#1%.jpg", heic: "photos/b.heic"},
    )
    page = _read(html)
    pictures = [a["src"] for t, a in page.tags if t == "img"]
    assert pictures == ["photos/2026-12-14%2012.00.05%20a%231%25.jpg"]
    assert "photos/b.heic" in [a.get("href") for t, a in page.tags if t == "a"]
    assert str(gone) not in html


def test_a_link_to_each_month_and_what_isnt_here():
    entries = [_entry(day=date(2025, 3, 1)), _entry(day=date(2025, 3, 9)), _entry()]
    page = _read(_page(*entries, whole=False))
    links = [a["href"] for t, a in page.tags if t == "a" and (a.get("href") or "").startswith("#")]
    assert links == ["#2025-03", "#2026-12"]
    ids = [a["id"] for _, a in page.tags if a.get("id")]
    assert set(ids) >= {"2025-03", "2026-12"} and len(ids) == len(set(ids))
    assert "The rest of the diary is in the other files" in " ".join(page.words.split())
    assert "The rest of the diary" not in _words(_page(*entries))


@pytest.mark.parametrize(("n", "said"), [(1, "1 entry"), (2, "2 entries")])
def test_how_many(n, said):
    assert re.search(rf"\b{said}\b", _words(_page(*[_entry() for _ in range(n)])))


def test_a_zone_this_computer_does_not_know():
    """The app takes older names, "Asia/Calcutta" among them, that a server may not have."""
    comment = CommentX(
        id=uuid.uuid4(),
        by="Mary",
        at=AT,
        text="Hi",
        gif=None,
        mentions=[],
        reply_to=None,
        reactions=[],
    )
    lost = _entry(comments=[comment], time_zone="Not/There")
    assert "Dec 14, 2026 at 8:30 PM" in _words(_page(lost))  # then the diary's
    assert "Dec 15, 2026 at 4:30 AM (UTC)" in _words(_page(lost, zone="Not/There"))


@pytest.mark.parametrize(
    ("made_by", "said"), [("Sam", "Added by Sam"), ("Perfect Day", None), ("Someone", None)]
)
def test_who_added_it_not_who_wrote_it(made_by, said):
    words = _words(_page(_entry(made_by=made_by)))
    assert "Written by" not in words
    assert (said in words) if said else ("Added by" not in words)


def _credits(html: str) -> list[str | None]:
    return [a["href"] for t, a in _read(html).tags if t == "a" and a.get("rel")]


def test_a_place_with_what_the_app_says_of_it_and_its_credits():
    geonames, open_meteo = "https://www.geonames.org/", "https://open-meteo.com/"
    far = _page(_entry(place="Everett, Washington", place_from="photo", place_far=True))
    assert (
        "Everett, Washington (From a photo; closest location found, further than 25 km away)"
        in _words(far)
    )
    assert _credits(far) == [geonames, open_meteo]
    near = _page(_entry(place="Everett, Washington", place_from="photo"))
    assert "Everett, Washington (From a photo)" in _words(near)
    typed = _page(_entry(place="Grandma's", place_from="parent"))
    assert "From a photo" not in typed
    assert _credits(typed) == [open_meteo]
    assert _credits(_page(_entry())) == []


def test_replies_stand_under_their_comment():
    def said(by: str, text: str, minute: int, to: CommentX | None = None, liked=()) -> CommentX:
        return CommentX(
            id=uuid.uuid4(),
            by=by,
            at=AT.replace(minute=minute),
            text=text,
            gif=None,
            mentions=[],
            reply_to=to.id if to else None,
            reactions=[CommentReactionX(by=who, kind="love", at=AT) for who in liked],
        )

    first = said("Mary", "So happy!", 1, liked=("Sam", "Eve"))
    second = said("Ana", "Next one", 2)
    answer = said("Joe", "Where is this?", 3, to=first, liked=("Mary",))
    html = _page(_entry(comments=[first, second, answer]))
    assert html.startswith("<!doctype html>")
    words = _words(html)
    at = [words.index(t) for t in ("So happy!", "Where is this?", "Next one")]
    assert at == sorted(at)
    assert "Joe replied" in words and "Mary replied" not in words
    assert "❤️ Sam and Eve" in words and "❤️ Mary" in words
    lists = [t for t, a in _read(html).tags if t == "ul" and a.get("class") == "replies"]
    assert len(lists) == 1
