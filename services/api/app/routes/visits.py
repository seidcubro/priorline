"""Counting visits to the site without knowing who anyone is.

Until now the site counted nothing, and the privacy page said so. I still want
that page to be able to say the two things that matter most on it: no cookies,
and nothing saved in the visitor's browser. So this counts visits the hard way.

What arrives from the browser is the page, where the visitor came from (the
referring site's host name and any campaign tag on the link), and how long the
page was open. Nothing that names a person, and no identifier the browser keeps.

To count people rather than page loads, the server makes a short code for each
visitor out of their IP address, the browser description and a random salt.
The address and the description are used for that sum and thrown away: neither
is ever written to this table. The salt is replaced every week and the old one
deleted, so last week's codes cannot be tied to this week's, by me or by anyone
who took the database. That is why "came back" here means came back on another
day of the same week, and why nothing can follow a visitor from one week to the
next. I would rather not know.

A browser that sends Global Privacy Control or Do Not Track is not counted at
all, and the page does not send anything in the first place.

    POST /api/v1/visits             one page view, one leave, or one named event
    GET  /api/v1/visits/summary     the counts, behind a read-only secret
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import statistics
import threading
from urllib.parse import urlparse

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..db import engine

router = APIRouter()

KEEP_DAYS = 400
BOTS = re.compile(r"bot|crawl|spider|slurp|preview|monitor|headless|lighthouse|curl|wget|"
                  r"python|http-client|facebookexternalhit|scrapy|uptime", re.I)
# The names worth reading in a table. Anything else is shown as its host.
KNOWN = (("instagram", "instagram"), ("facebook", "facebook"), ("fb.", "facebook"),
         ("t.co", "x"), ("twitter", "x"), ("x.com", "x"), ("reddit", "reddit"),
         ("google", "google"), ("bing", "bing"), ("duckduckgo", "duckduckgo"),
         ("youtube", "youtube"), ("youtu.be", "youtube"), ("tiktok", "tiktok"),
         ("threads", "threads"), ("linkedin", "linkedin"), ("lnkd.in", "linkedin"))
OWN = ("priorline.io", "localhost", "127.0.0.1", "vercel.app")
_salt: dict[str, str] = {}
_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    if os.getenv("TRUST_PROXY_HEADERS", "0") == "1":
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


def week_of(day: dt.date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def salt_for(conn, week: str) -> str:
    """This week's salt, made once and shared by every worker. Last week's is
    deleted here, which is the moment its visitor codes stop meaning anything."""
    with _lock:
        if week in _salt:
            return _salt[week]
        conn.execute(text("INSERT INTO site_visit_salts (week, salt) VALUES (:w, :s) "
                          "ON CONFLICT (week) DO NOTHING"), {"w": week, "s": secrets.token_hex(24)})
        conn.execute(text("DELETE FROM site_visit_salts WHERE week <> :w"), {"w": week})
        got = conn.execute(text("SELECT salt FROM site_visit_salts WHERE week = :w"),
                           {"w": week}).scalar()
        _salt.clear()
        _salt[week] = got
        return got


def visitor_code(salt: str, ip: str, agent: str) -> str:
    return hashlib.sha256(f"{salt}|{ip}|{agent}".encode()).hexdigest()[:16]


def source_of(referrer: str | None, tagged: str | None) -> str:
    """Where a visit came from, as one short word."""
    if tagged:
        return re.sub(r"[^a-z0-9_.-]", "", tagged.lower())[:40] or "direct"
    host = (urlparse(referrer).hostname or "") if referrer else ""
    host = host.lower().removeprefix("www.")
    if not host:
        return "direct"
    if any(host == o or host.endswith("." + o) for o in OWN):
        return "internal"
    for needle, name in KNOWN:
        if needle in host:
            return name
    return host[:60]


MOST = 2000        # bytes. A count is a few hundred.


async def small_body(request: Request) -> bytes | None:
    """The body, if it is small. None if it is not.

    This route is public and needs no key, so what it will read has to be
    bounded before it is read. A stated length over the limit is refused at
    once. A body with no stated length is read a piece at a time and dropped
    the moment it passes the limit, so nobody can make this process hold more
    than a couple of kilobytes by sending it something enormous."""
    stated = request.headers.get("content-length")
    if stated is not None:
        try:
            if int(stated) > MOST:
                return None
        except ValueError:
            return None
    got = b""
    async for piece in request.stream():
        got += piece
        if len(got) > MOST:
            return None
    return got


def clean(value, limit):
    return str(value)[:limit] if value not in (None, "") else None


@router.post("/visits", status_code=204)
async def visit(request: Request) -> Response:
    """Take one count from the page. Always answers 204: a counting fault must
    never show up as an error on the site."""
    done = Response(status_code=204)
    if request.headers.get("sec-gpc") == "1" or request.headers.get("dnt") == "1":
        return done
    agent = request.headers.get("user-agent", "")
    if not agent or BOTS.search(agent):
        return done
    try:
        raw = await small_body(request)
        if raw is None:
            return done
        b = json.loads(raw)
        kind = b.get("kind", "view")
        session = clean(b.get("session"), 40)
        path = clean(b.get("path"), 200)
        if kind not in ("view", "leave", "event") or not session or not path \
                or not path.startswith("/"):
            return done
        today = dt.datetime.now(dt.timezone.utc).date()
        with engine.begin() as conn:
            if kind == "leave":
                secs = max(0, min(int(b.get("seconds") or 0), 3600))
                conn.execute(text(
                    "UPDATE site_visits SET seconds = :s WHERE id = (SELECT id FROM site_visits "
                    "WHERE session = :n AND path = :p AND event IS NULL ORDER BY id DESC LIMIT 1)"),
                    {"s": secs, "n": session, "p": path})
                return done
            week = week_of(today)
            who = visitor_code(salt_for(conn, week), _client_ip(request), agent)
            conn.execute(text(
                "INSERT INTO site_visits (day, week, visitor, session, path, landing, source, "
                "campaign, medium, narrow, event) VALUES (:day, :week, :who, :session, :path, "
                ":landing, :source, :campaign, :medium, :narrow, :event)"),
                {"day": today, "week": week, "who": who, "session": session, "path": path,
                 "landing": bool(b.get("landing")),
                 "source": source_of(b.get("referrer"), b.get("source")),
                 "campaign": clean(b.get("campaign"), 80), "medium": clean(b.get("medium"), 40),
                 "narrow": bool(b.get("narrow")) if b.get("narrow") is not None else None,
                 "event": clean(b.get("name"), 40) if kind == "event" else None})
    except (ValueError, TypeError, SQLAlchemyError):
        pass
    return done


def require_reader(x_visits_token: str | None = Header(default=None),
                   x_admin_token: str | None = Header(default=None)) -> None:
    """The counts are mine to read, not the public's. A secret of their own, so
    the machine that reads them does not have to hold the one that can spend
    money. Fails closed like the admin one."""
    for sent, name in ((x_visits_token, "VISITS_TOKEN"), (x_admin_token, "ADMIN_TOKEN")):
        want = os.getenv(name, "").strip()
        if want and sent and hmac.compare_digest(sent, want):
            return
    if not os.getenv("VISITS_TOKEN", "").strip() and not os.getenv("ADMIN_TOKEN", "").strip():
        raise HTTPException(status_code=503, detail="VISITS_TOKEN is not configured.")
    raise HTTPException(status_code=401, detail="Missing or invalid X-Visits-Token header.")


def summarise(rows: list[dict], days: int) -> dict:
    """The counts, from rows already read. Kept apart from the database so it
    can be tested on its own."""
    views = [r for r in rows if not r["event"]]
    people = {(r["week"], r["visitor"]) for r in views}
    seen: dict = {}
    for r in views:
        seen.setdefault((r["week"], r["visitor"]), set()).add(r["day"])
    back = sum(1 for d in seen.values() if len(d) > 1)
    # A session belongs to wherever its first page came from.
    first: dict = {}
    for r in sorted(rows, key=lambda r: r["id"]):
        first.setdefault(r["session"], r)
    came = lambda r: first[r["session"]]["source"] or "direct"       # noqa: E731
    tag = lambda r: first[r["session"]]["campaign"]                   # noqa: E731

    def group(key, items):
        out: dict = {}
        for r in items:
            k = key(r)
            if k is None:
                continue
            g = out.setdefault(k, {"views": 0, "people": set(), "sessions": set()})
            g["views"] += 1
            g["people"].add((r["week"], r["visitor"]))
            g["sessions"].add(r["session"])
        return out

    def med(vals):
        vals = [v for v in vals if v is not None]
        return statistics.median(vals) if vals else None

    length: dict = {}
    for r in views:
        if r["seconds"] is not None:
            length[r["session"]] = length.get(r["session"], 0) + r["seconds"]
    pages = group(lambda r: r["path"], views)
    events: dict = {}
    for r in rows:
        if r["event"]:
            e = events.setdefault(r["event"], {"count": 0, "sources": {}})
            e["count"] += 1
            e["sources"][came(r)] = e["sources"].get(came(r), 0) + 1
    by_day = group(lambda r: str(r["day"]), views)
    # Of the visits that began on the home page, how many went on to the board.
    paths: dict = {}
    for r in views:
        paths.setdefault(r["session"], set()).add(r["path"])
    home = [s for s, r in first.items() if r["path"] == "/" and s in paths]
    return {
        "home_sessions": len(home),
        "home_to_board": sum(1 for s in home if "/signals" in paths[s]),
        "ok": True, "days": days, "views": len(views), "visitors": len(people),
        "returning": back, "sessions": len({r["session"] for r in views}),
        "median_seconds": med(length.values()),
        "phones": len({(r["week"], r["visitor"]) for r in views if r["narrow"]}),
        "sources": sorted(({"source": k, "visitors": len(g["people"]), "views": g["views"],
                            "sessions": len(g["sessions"])}
                           for k, g in group(came, views).items()),
                          key=lambda x: -x["visitors"]),
        "campaigns": sorted(({"campaign": k, "visitors": len(g["people"]), "views": g["views"]}
                             for k, g in group(tag, views).items()),
                            key=lambda x: -x["visitors"]),
        "pages": sorted(({"path": k, "views": g["views"], "visitors": len(g["people"]),
                          "landings": sum(1 for r in views if r["path"] == k and r["landing"]),
                          "median_seconds": med(r["seconds"] for r in views if r["path"] == k)}
                         for k, g in pages.items()), key=lambda x: -x["views"])[:40],
        "daily": [{"day": k, "visitors": len(g["people"]), "views": g["views"]}
                  for k, g in sorted(by_day.items())],
        "events": [{"name": k, **v} for k, v in sorted(events.items())],
        "notes": [
            "A visitor is counted once a week. Over a longer span the same person is "
            "counted once for each week they came.",
            "Returning means seen on two or more days of the same week.",
            "Direct is every visit with no referring site and no tag. Most taps from "
            "inside a phone app arrive that way.",
            "Browsers sending Global Privacy Control or Do Not Track are not counted.",
        ],
    }


@router.get("/visits/summary")
def summary(days: int = Query(28, ge=1, le=400),
            x_visits_token: str | None = Header(default=None),
            x_admin_token: str | None = Header(default=None)) -> dict:
    require_reader(x_visits_token, x_admin_token)
    since = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=days - 1)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM site_visits WHERE day < :d"),
                         {"d": since - dt.timedelta(days=max(KEEP_DAYS - days, 0))})
            rows = [dict(r._mapping) for r in conn.execute(text(
                "SELECT id, day, week, visitor, session, path, landing, source, campaign, "
                "seconds, narrow, event FROM site_visits WHERE day >= :d"),
                {"d": since - dt.timedelta(days=days)})]
    except SQLAlchemyError as err:
        raise HTTPException(status_code=503, detail=f"visits table not readable: "
                            f"{type(err).__name__}") from None
    # The same number of days before these, to say whether a figure went up or down.
    before = summarise([r for r in rows if r["day"] < since], days)
    out = summarise([r for r in rows if r["day"] >= since], days)
    out["previous"] = {k: before[k] for k in ("visitors", "views", "returning", "sessions")}
    return out
