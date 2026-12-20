"""The visit counts: what a source is called, who counts as coming back, and
that a visitor's code cannot be carried from one week into the next."""

import datetime as dt

from app.routes import visits as v


def row(i, day, who, session, path="/", **kw):
    d = dt.date.fromisoformat(day)
    return {"id": i, "day": d, "week": v.week_of(d), "visitor": who, "session": session,
            "path": path, "landing": kw.get("landing", False), "source": kw.get("source"),
            "campaign": kw.get("campaign"), "seconds": kw.get("seconds"),
            "narrow": kw.get("narrow"), "event": kw.get("event")}


def test_source_names():
    assert v.source_of(None, None) == "direct"
    assert v.source_of("https://l.instagram.com/?u=x", None) == "instagram"
    assert v.source_of("https://www.google.com/search", None) == "google"
    assert v.source_of("https://t.co/abc", None) == "x"
    assert v.source_of("https://priorline.io/record", None) == "internal"
    assert v.source_of("https://some.blog.example/post", None) == "some.blog.example"
    # A tag on the link wins over whatever the browser reports.
    assert v.source_of("https://www.google.com/", "Instagram") == "instagram"


def test_code_changes_with_the_salt():
    a = v.visitor_code("salt-one", "203.0.113.9", "Firefox")
    assert a == v.visitor_code("salt-one", "203.0.113.9", "Firefox")
    assert a != v.visitor_code("salt-two", "203.0.113.9", "Firefox")
    assert "203.0.113.9" not in a and len(a) == 16


def test_home_to_board():
    rows = [row(1, "2026-11-23", "aaa", "s1", "/", landing=True),
            row(2, "2026-11-23", "aaa", "s1", "/signals"),
            row(3, "2026-11-23", "bbb", "s2", "/", landing=True),
            row(4, "2026-11-23", "ccc", "s3", "/signals", landing=True)]
    got = v.summarise(rows, 7)
    assert (got["home_sessions"], got["home_to_board"]) == (2, 1)


def test_summary_counts_people_sources_and_returns():
    rows = [
        # One person, two days of one week, arriving from Instagram by a tagged link.
        row(1, "2026-11-23", "aaa", "s1", "/", landing=True, source="instagram",
            campaign="bio", seconds=20, narrow=True),
        row(2, "2026-11-23", "aaa", "s1", "/signals", seconds=40, narrow=True),
        row(3, "2026-11-25", "aaa", "s2", "/record", landing=True, source="direct", seconds=10),
        # Someone else, once, from a search.
        row(4, "2026-11-24", "bbb", "s3", "/", landing=True, source="google", seconds=5),
        # The same code in another week is, by design, another visitor.
        row(5, "2026-11-30", "aaa", "s4", "/", landing=True, source="direct"),
        row(6, "2026-11-23", "aaa", "s1", "/signals", event="signup"),
    ]
    s = v.summarise(rows, 28)
    assert s["views"] == 5 and s["visitors"] == 3 and s["returning"] == 1
    assert s["sessions"] == 4 and s["phones"] == 1
    by = {x["source"]: x for x in s["sources"]}
    # Both pages of the first session are credited to where it started.
    assert by["instagram"]["views"] == 2 and by["instagram"]["visitors"] == 1
    assert by["direct"]["visitors"] == 2 and by["google"]["visitors"] == 1
    assert s["campaigns"] == [{"campaign": "bio", "visitors": 1, "views": 2}]
    home = next(p for p in s["pages"] if p["path"] == "/")
    assert home["views"] == 3 and home["landings"] == 3
    assert s["median_seconds"] == 10          # sessions of 60, 10 and 5 seconds
    assert s["events"] == [{"name": "signup", "count": 1, "sources": {"instagram": 1}}]
