"""What to make a video about today, and why.

Until now I chose every subject by hand. This reads what there is to work
with and ranks it: the picks on the board, the picks that have just been
graded, who people are looking up and picking up this week, the numbers on the
board that sit at one end of the league, what has already been made, and what
the format mix is short of.

    python scripts/marketing_content.py trends      who is being talked about
    python scripts/marketing_content.py board       remember today's board, grade old ones
    python scripts/marketing_content.py plan        today's ranked list
    python scripts/marketing_content.py selftest

It chooses subjects. It never touches a pick: the side, the line and the tier
come from the board as published, and a subject with no pick behind it is made
as a statistic or a lesson, never dressed up as a prediction.

Where the outside numbers come from, all public and none of them scraped:
Sleeper's trending-players list (who fantasy players are adding), Wikipedia's
page-view counts (who people are looking up), and ESPN's public headline feed.
They say who is being talked about. They do not say what anyone watched.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import sys
import urllib.parse
import urllib.request

import marketing_intel as intel
import marketing_strategy as strategy

API = strategy.API
AGENT = {"User-Agent": "priorline-marketing"}
TOP = 8                       # how long the day's list is
# What a week of posts should be made of. A starting point to be tested, not a
# finding: nothing here has been measured yet.
# From 9 December 2026: four in ten are picks before a game, three in ten are
# picks that came in, the rest is numbers, the product, and something new.
MIX = {"pick": 0.32, "best": 0.08, "called": 0.20, "receipt": 0.10, "stat": 0.07, "versus": 0.04,
       "compare": 0.04, "product": 0.05, "lesson": 0.05, "weekly": 0.03, "model": 0.02, "miss": 0.0}
# The formats build_video.py can make today. The rest are ranked and shown as
# waiting, so the list is honest about what the mix is short of.
CAN_MAKE = {"pick", "called", "miss", "receipt", "best", "stat", "lesson", "product",
            "versus", "compare", "weekly", "model"}
WEIGHTS = {"relevance": 0.25, "timeliness": 0.20, "credibility": 0.20, "freshness": 0.15,
           "need": 0.15, "cost": 0.05}
# How far what is known may move a format up or down the list, by how well it
# is known. An outside source nudges. Only our own measured result pushes.
TRUST = {"validated": 0.10, "preliminary": 0.05, "external": 0.02, "hypothesis": 0.0}
STAT = {"recs": ("receptions", "catches"), "rec_yds": ("receiving_yards", "receiving yards"),
        "rush_yds": ("rushing_yards", "rushing yards"), "rush_att": ("carries", "carries"),
        "pass_yds": ("passing_yards", "passing yards"), "pass_att": ("pass_attempts", "throws"),
        "pass_completions": ("completions", "completions"),
        "pass_td": ("passing_tds", "touchdown passes")}
MODEL = [
    ("How the tiers are cut", "Every prop gets our own number before we look at the line. "
     "Then each one is ranked by how far that number sits from the line, as a share of the "
     "line. The widest fifth on each board are the elite picks."),
    ("Why the record is replayed", "The rule that sorts picks into tiers has changed during "
     "the season. So the record you see is every pick this season sorted by the rule we use "
     "today, each week decided only from what was known before it."),
    ("What the model does not know", "It does not know who is going to get hurt in the first "
     "quarter, and it does not know the weather better than you do. It knows what every "
     "player has done on every play this season."),
]
# Rough voice cost of each format, in characters, for the cost term.
CHARS = {"pick": 700, "called": 750, "miss": 600, "receipt": 800, "best": 900, "stat": 350,
         "lesson": 450, "product": 450, "versus": 420, "compare": 420, "weekly": 480,
         "model": 520}
LESSONS = [
    ("What the price needs", "A pick at minus 150 has to win 60 percent of the time just to "
     "break even. That is why every hit rate on PriorLine sits beside what its prices needed."),
    ("Why the middle game, not the average", "One 60 yard run drags a rushing average up for "
     "weeks. The line is set near the average. The usual game lands under it."),
    ("What a tier is", "Every prop on the board is ranked by how far our number sits from the "
     "line, as a share of the line. The widest fifth are the elite picks."),
    ("Why we show the losses", "A record with only wins in it is an advert. Every pick here is "
     "graded at the line we posted, and the misses stay up."),
    ("What a prior is", "Before a line is posted we already have a number for the player. The "
     "pick is the gap between our prior and their line."),
]
PRODUCT = [
    ("The board", "Every prop for the week on one page, ranked, with the numbers under each "
     "pick and the price it needs."),
    ("The track record", "Every pick this season, graded, by tier and by market, with the hit "
     "rate beside what the prices needed."),
    ("A player page", "One player: his last ten games against the line, our number, and every "
     "pick we have made on him."),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS trends (
    day TEXT, source TEXT, subject TEXT, value REAL, note TEXT,
    PRIMARY KEY (day, source, subject));
CREATE TABLE IF NOT EXISTS board (
    player_id INTEGER, player TEXT, market TEXT, side TEXT, line REAL, tier TEXT,
    kickoff TEXT, game TEXT, star REAL, chance REAL, seen TEXT, actual REAL, hit INTEGER,
    number REAL,
    PRIMARY KEY (player_id, market, kickoff));
CREATE TABLE IF NOT EXISTS content_plan (
    day TEXT, rank INTEGER, format TEXT, subject TEXT, score REAL, body TEXT,
    PRIMARY KEY (day, rank));
"""


def db():
    con = intel.db()
    have = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"trends", "board", "content_plan"} <= have:
        con.executescript(SCHEMA)
    if "number" not in {r["name"] for r in con.execute("PRAGMA table_info(board)")}:
        con.execute("ALTER TABLE board ADD COLUMN number REAL")
        con.commit()
    return con


def get(url, **q):
    if intel.OFFLINE[0]:
        raise OSError("offline: the tests do not reach the network")
    if q:
        url += "?" + urllib.parse.urlencode(q)
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=40) as r:
        return json.load(r)


def today():
    return intel.now().date().isoformat()


def game_day(kickoff):
    """The day a game is played on, as people say it. Kick-off is kept in UTC,
    where a Monday night game is already Tuesday."""
    return (dt.datetime.fromisoformat(kickoff[:19]) - dt.timedelta(hours=5)).date().isoformat()


# -------------------------------------------------------------------- board

def remember(con, edges=None):
    """Keep the elite and strong picks of today's board, so that tomorrow
    there is something to grade and to make a receipt from."""
    edges = edges if edges is not None else get(f"{API}/edges", limit=500)["edges"]
    n = 0
    for e in edges:
        if e["edge_tier"] not in ("elite", "strong"):
            continue
        game = f"{e['away_team'].split()[-1]} at {e['home_team'].split()[-1]}"
        con.execute(
            "INSERT INTO board (player_id, player, market, side, line, tier, kickoff, game, star, "
            "chance, seen, number) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(player_id, market, kickoff) DO UPDATE SET side = excluded.side, "
            "line = excluded.line, tier = excluded.tier, chance = excluded.chance, "
            "number = excluded.number",
            (e["player_id"], e["player_name"], e["market_code"], e["recommended_side"],
             float(e["line"]), e["edge_tier"], e["commence_time"][:19], game,
             e.get("star_score") or 0, e.get("win_prob"), today(),
             e.get("projection_median") or e.get("projection")))
        n += 1
    con.commit()
    return n


def grade(con, history=None):
    """Fill in how remembered picks finished, from the public graded record."""
    cut = intel.stamp(intel.now() - dt.timedelta(hours=5))
    rows = con.execute("SELECT * FROM board WHERE hit IS NULL AND kickoff < ? AND kickoff > ?",
                       (cut, intel.stamp(intel.now() - dt.timedelta(days=9)))).fetchall()
    done = 0
    for pid in {r["player_id"] for r in rows}:
        try:
            past = history(pid) if history else get(f"{API}/players/{pid}/edge_history",
                                                    limit=12)["history"]
        except Exception:   # noqa: BLE001
            continue
        for r in rows:
            if r["player_id"] != pid:
                continue
            day = dt.datetime.fromisoformat(r["kickoff"])
            for h in past:
                # Kick-off is kept in UTC, so a night game's date is a day on.
                gap = (day.date() - dt.date.fromisoformat(str(h["game_date"])[:10])).days
                if h["market_code"] == r["market"] and gap in (0, 1) and h.get("hit") is not None:
                    con.execute("UPDATE board SET actual = ?, hit = ?, tier = ? WHERE player_id = ? "
                                "AND market = ? AND kickoff = ?",
                                (h["actual"], int(bool(h["hit"])), h["edge_tier"], pid,
                                 r["market"], r["kickoff"]))
                    done += 1
                    break
    con.commit()
    return done


# ------------------------------------------------------------------- trends

def sleeper_names():
    """Sleeper's id for a player, to his name. Large, so kept for a week."""
    f = intel.CACHE / "sleeper_players.json"
    if f.exists() and (intel.now().timestamp() - f.stat().st_mtime) < 7 * 86400:
        return json.loads(f.read_text(encoding="utf-8"))
    raw = get("https://api.sleeper.app/v1/players/nfl")
    names = {k: v.get("full_name") for k, v in raw.items() if v.get("full_name")}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(names), encoding="utf-8")
    return names


def football_page(name):
    """The Wikipedia page that is this player and not somebody who shares his
    name. The page under the bare name is taken only if it says football;
    failing that, the one marked as the American football player; failing
    that, none."""
    for title in (name, f"{name} (American football)"):
        try:
            got = get("https://en.wikipedia.org/api/rest_v1/page/summary/"
                      + urllib.parse.quote(title.replace(" ", "_"), safe=""))
        except Exception:   # noqa: BLE001
            continue
        about = f"{got.get('description', '')} {got.get('extract', '')}".lower()
        if got.get("type") == "standard" and "football" in about:
            return got.get("title") or title
    return None


def trends(con, quiet=False):
    """Who is being talked about today. Each source fails on its own."""
    day, got = today(), {}

    def keep(source, subject, value, note=""):
        con.execute("INSERT OR REPLACE INTO trends (day, source, subject, value, note) "
                    "VALUES (?, ?, ?, ?, ?)", (day, source, subject, value, note))
        got[source] = got.get(source, 0) + 1
    try:
        names = sleeper_names()
        for kind in ("add", "drop"):
            for row in get(f"https://api.sleeper.app/v1/players/nfl/trending/{kind}",
                           lookback_hours=24, limit=40):
                if names.get(row["player_id"]):
                    keep(f"sleeper {kind}s", names[row["player_id"]], row["count"],
                         f"{row['count']:,} fantasy teams {kind}ed him in a day")
    except Exception as err:   # noqa: BLE001
        intel.note(con, "trend_sleeper", f"failed: {err}")
    try:
        heads = get("https://site.api.espn.com/apis/site/v2/sports/football/nfl/news",
                    limit=50)["articles"]
        for a in heads:
            keep("headline", a["headline"][:160], 1, (a.get("published") or "")[:10])
    except Exception as err:   # noqa: BLE001
        intel.note(con, "trend_espn", f"failed: {err}")
    # Page views only for players there is something to say about.
    who = {r["player"] for r in con.execute(
        "SELECT DISTINCT player FROM board WHERE kickoff > ?",
        (intel.stamp(intel.now() - dt.timedelta(days=5)),))}
    end = intel.now().date() - dt.timedelta(days=1)
    start = end - dt.timedelta(days=9)
    for name in sorted(who)[:60]:
        try:
            title = football_page(name)
            if not title:
                continue        # no page that is plainly him: nothing is better than a namesake
            page = urllib.parse.quote(title.replace(" ", "_"), safe="")
            items = get("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
                        f"en.wikipedia/all-access/user/{page}/daily/"
                        f"{start:%Y%m%d}/{end:%Y%m%d}")["items"]
            views = [i["views"] for i in items]
            if len(views) >= 4:
                base = statistics.median(views[:-1]) or 1
                keep("looked up", name, views[-1] / base,
                     f"{views[-1]:,} page views yesterday, {views[-1] / base:.1f} times his usual")
        except Exception:   # noqa: BLE001
            continue        # no page under that exact name; nothing to learn
    intel.note(con, "trends", f"{day}: " + ", ".join(f"{n} {s}" for s, n in got.items()))
    con.commit()
    if not quiet:
        print(intel.noted(con, "trends"))
    return got


def heat(con, name):
    """How much a player is being talked about today, 0 to 1, and why."""
    # A headline counts for a player only when it has his whole name in it.
    # On the surname alone, a Geno Smith story lifted DeVonta Smith's pick and
    # was printed as the reason.
    rows = con.execute("SELECT * FROM trends WHERE day >= ? AND (subject = ? OR "
                       "(source = 'headline' AND subject LIKE ?))",
                       (intel.stamp(intel.now() - dt.timedelta(days=2))[:10], name,
                        f"%{name}%")).fetchall()
    score, why = 0.0, []
    for r in rows:
        if r["source"].startswith("sleeper"):
            score += 0.4
            why.append(r["note"])
        elif r["source"] == "looked up" and r["value"] >= 1.5:
            score += min(0.5, 0.2 * r["value"])
            why.append(r["note"])
        elif r["source"] == "headline" and name in r["subject"]:
            score += 0.3
            why.append(f"in the news: {r['subject'][:80]}")
        elif r["source"] == "angle":
            score += 0.35
            why.append(f"this morning's read: {r['note']}")
    return min(score, 1.0), list(dict.fromkeys(why))[:2]


# ------------------------------------------------------------ opportunities

def inventory(con):
    """What has been made in the last two weeks, and of whom."""
    since = (intel.now() - dt.timedelta(days=14)).isoformat()
    rows = con.execute("SELECT format, player, market, made_at FROM assets WHERE made_at >= ?",
                       (since,)).fetchall()
    share = {f: sum(1 for r in rows if r["format"] == f) / max(len(rows), 1) for f in MIX}
    return rows, share


def recent(player_id, market):
    """His last ten in one market, newest first, from the public game log."""
    try:
        games = get(f"{API}/players/{player_id}/games", limit=10)["games"]
        return [float(g[STAT[market][0]]) for g in games if g.get(STAT[market][0]) is not None]
    except Exception:   # noqa: BLE001
        return None


def candidates(con, why=None, now=None, form=recent):
    now = now or intel.now()
    out = []
    # Picks still to be played.
    for r in con.execute("SELECT * FROM board WHERE kickoff > ? AND kickoff < ? AND hit IS NULL",
                         (intel.stamp(now), intel.stamp(now + dt.timedelta(days=4)))):
        hours = (dt.datetime.fromisoformat(r["kickoff"]) - now).total_seconds() / 3600
        out.append({"format": "pick", "subject": f"{r['player']} {r['side']} {r['line']:g} "
                    f"{r['market']}", "player": r["player"], "market": r["market"],
                    "tier": r["tier"], "star": r["star"] or 0, "game": r["game"],
                    "kickoff": r["kickoff"], "player_id": r["player_id"],
                    "timeliness": 1.0 if hours <= 30 else max(0.3, 1 - (hours - 30) / 96),
                    "credibility": 1.0 if r["tier"] == "elite" else 0.6,
                    "objective": "explain a pick before the game"})
    # Picks just graded, right and wrong.
    for r in con.execute("SELECT * FROM board WHERE hit IS NOT NULL AND kickoff > ?",
                         (intel.stamp(now - dt.timedelta(days=4)),)):
        if r["tier"] != "elite":
            continue
        days = (now - dt.datetime.fromisoformat(r["kickoff"])).total_seconds() / 86400
        out.append({"format": "called" if r["hit"] else "miss",
                    "subject": f"{r['player']} {r['side']} {r['line']:g} {r['market']}: "
                               f"finished with {r['actual']:g}",
                    "player": r["player"], "market": r["market"], "tier": r["tier"],
                    "star": r["star"] or 0, "game": r["game"], "kickoff": r["kickoff"],
                    "player_id": r["player_id"],
                    "timeliness": max(0.2, 1 - days / 4), "credibility": 1.0,
                    "objective": "show a pick that came in" if r["hit"]
                    else "show a pick that lost, and why"})
    # A day with enough graded picks is a receipt.
    days = {}
    for r in con.execute("SELECT * FROM board WHERE hit IS NOT NULL AND kickoff > ?",
                         (intel.stamp(now - dt.timedelta(days=4)),)):
        days.setdefault(game_day(r["kickoff"]), []).append(r)
    for day, rows in days.items():
        if len(rows) >= 3:
            won = sum(r["hit"] for r in rows)
            age = (now.date() - dt.date.fromisoformat(day)).days
            out.append({"format": "receipt", "subject": f"{day}: {won} of {len(rows)} elite and "
                        "strong picks came in", "player": None, "market": None, "tier": None,
                        "star": max(r["star"] or 0 for r in rows), "game": None, "kickoff": day,
                        "timeliness": max(0.2, 1 - age / 4), "credibility": 1.0,
                        "objective": "show a whole card, wins and losses"})
    # A day with several elite picks ahead is a highlights reel.
    ahead = {}
    for r in con.execute("SELECT * FROM board WHERE kickoff > ? AND tier = 'elite' AND "
                         "hit IS NULL", (intel.stamp(now),)):
        ahead.setdefault(game_day(r["kickoff"]), []).append(r)
    for day, rows in ahead.items():
        if len(rows) >= 4:
            out.append({"format": "best", "subject": f"{day}: the {len(rows)} elite picks",
                        "player": None, "market": None, "tier": "elite",
                        "star": max(r["star"] or 0 for r in rows), "game": None, "kickoff": day,
                        "timeliness": 0.8, "credibility": 1.0,
                        "objective": "send people to the board"})
    # Numbers on the board at one end of the league.
    seen = set()
    for key, v in (why or {}).items():
        for s in v.get("says", []):
            m = re.search(r"\b(the|2nd|3rd) (fewest|most|lowest|highest) in the league", s)
            if m and s not in seen:
                seen.add(s)
                out.append({"format": "stat", "subject": s, "player": None, "market": None,
                            "tier": None, "star": 0, "game": None, "kickoff": None,
                            "timeliness": 0.6, "credibility": 0.9 if m.group(1) == "the" else 0.7,
                            "objective": "be known for numbers, not only picks",
                            "from": key})
    # Two elite picks in the same market on the same day, side by side.
    pairs = {}
    for r in con.execute("SELECT * FROM board WHERE kickoff > ? AND tier = 'elite' AND "
                         "hit IS NULL AND number IS NOT NULL", (intel.stamp(now),)):
        pairs.setdefault((game_day(r["kickoff"]), r["market"]), []).append(r)
    for (day, market), rows in pairs.items():
        rows.sort(key=lambda r: -(r["star"] or 0))
        if len(rows) >= 2 and market in STAT:
            a, b = rows[0], rows[1]
            unit = STAT[market][1]
            out.append({"format": "compare", "subject": f"{a['player']} and {b['player']}, {unit}",
                        "title": f"{a['player'].split()[-1]} or {b['player'].split()[-1]}",
                        "text": (f"Two {unit} lines on the same day. {a['player']}: the line is "
                                 f"{a['line']:g} and our number is {a['number']:.1f}. "
                                 f"{b['player']}: the line is {b['line']:g} and our number is "
                                 f"{b['number']:.1f}. We have the {a['side']} on the first and "
                                 f"the {b['side']} on the second."),
                        "player": None, "market": market, "tier": "elite",
                        "star": max(a["star"] or 0, b["star"] or 0), "game": None, "kickoff": day,
                        "timeliness": 0.8, "credibility": 1.0,
                        "objective": "show two of our numbers against each other"})
    # Where his recent games say one thing and our number says the other.
    for r in con.execute("SELECT * FROM board WHERE kickoff > ? AND tier = 'elite' AND "
                         "hit IS NULL AND number IS NOT NULL ORDER BY star DESC LIMIT 6",
                         (intel.stamp(now),)):
        got = form(r["player_id"], r["market"]) if form else None
        if not got or len(got) < 8:
            continue
        over = sum(1 for v in got if v > r["line"])
        against = over if r["side"] == "under" else len(got) - over
        if against / len(got) >= 0.6:
            unit = STAT[r["market"]][1]
            way = "over" if r["side"] == "under" else "under"
            out.append({"format": "versus", "subject": f"{r['player']}: his last {len(got)} "
                        f"against our number, {unit}",
                        "title": f"{r['player'].split()[-1]}: the run or the number",
                        "text": (f"{r['player']} has gone {way} {r['line']:g} {unit} in {against} "
                                 f"of his last {len(got)} games. Our model's number is "
                                 f"{r['number']:.1f}, and we have the {r['side']}. The run says "
                                 f"one thing and the number says the other. It gets graded in "
                                 "public either way."),
                        "player": r["player"], "market": r["market"], "tier": "elite",
                        "star": r["star"] or 0, "game": r["game"], "kickoff": r["kickoff"],
                        "timeliness": 0.9, "credibility": 0.9,
                        "objective": "show where our number disagrees with the obvious read"})
    # The week, once there is a week of graded picks to report.
    week = con.execute("SELECT * FROM board WHERE hit IS NOT NULL AND tier = 'elite' AND "
                       "kickoff > ?", (intel.stamp(now - dt.timedelta(days=7)),)).fetchall()
    rate = strategy.record() if week else None
    if len(week) >= 8 and rate and now.weekday() in (1, 2):
        won = sum(r["hit"] for r in week)
        out.append({"format": "weekly", "subject": f"The week: {won} of {len(week)} elite picks",
                    "title": "The week, graded",
                    "text": (f"This week {won} of our {len(week)} elite picks came in. On the "
                             f"season our elite picks have been right {100 * rate['hit']:.1f} "
                             f"percent of the time, on {rate['picks']} picks, and their prices "
                             f"needed {100 * rate['needed']:.1f}. Every one of them is on the "
                             "site, the misses too."),
                    "player": None, "market": None, "tier": None, "star": 0, "game": None,
                    "kickoff": None, "timeliness": 1.0, "credibility": 1.0,
                    "objective": "report the week as it was"})
    for title, text in MODEL:
        out.append({"format": "model", "subject": title, "title": title, "text": text,
                    "player": None, "market": None, "tier": None, "star": 0, "game": None,
                    "kickoff": None, "timeliness": 0.4, "credibility": 0.8,
                    "objective": "say how the model works, plainly"})
    # The evergreen ones, so the mix is never only picks.
    for title, text in LESSONS:
        out.append({"format": "lesson", "subject": title, "text": text, "player": None,
                    "market": None, "tier": None, "star": 0, "game": None, "kickoff": None,
                    "timeliness": 0.4, "credibility": 0.8,
                    "objective": "teach one idea the record depends on"})
    for title, text in PRODUCT:
        out.append({"format": "product", "subject": title, "text": text, "player": None,
                    "market": None, "tier": None, "star": 0, "game": None, "kickoff": None,
                    "timeliness": 0.4, "credibility": 0.8,
                    "objective": "show what is on the site"})
    return out


def score(con, items):
    made, share = inventory(con)
    top_star = max([c["star"] for c in items] + [1])
    learned = []
    for f in con.execute("SELECT id, category, applies, statement FROM findings WHERE "
                         "applies IS NOT NULL AND category NOT IN ('rejected', 'retired')"):
        try:
            learned.append({**dict(f), "applies": json.loads(f["applies"])})
        except ValueError:
            continue
    for c in items:
        hot, why = heat(con, c["player"]) if c["player"] else (0.0, [])
        c["relevance"] = min(1.0, 0.7 * (c["star"] / top_star) + 0.5 * hot) if c["player"] \
            else 0.45
        dup = [m for m in made if m["format"] == c["format"]
               and ((c["player"] and m["player"] == c["player"])
                    or (not c["player"] and c["format"] in ("lesson", "product", "stat")))]
        same_subject = con.execute("SELECT 1 FROM assets WHERE objective = ? AND hook LIKE ?",
                                   (c["objective"], f"%{c['subject'][:24]}%")).fetchone()
        c["freshness"] = 0.0 if same_subject else (0.35 if dup and c["player"] else
                                                   max(0.2, 1 - 0.25 * len(dup)))
        c["need"] = max(0.0, min(1.0, 0.5 + 3 * (MIX.get(c["format"], 0) - share.get(c["format"], 0))))
        c["cost"] = 1 - CHARS.get(c["format"], 700) / 1000
        # What is known about this format, each finding weighed by how well
        # it is known, and the whole of it capped so reading can never
        # outvote the board.
        c["evidence"], known = 0.0, []
        for f in learned:
            a = f["applies"]
            if a.get("format") == c["format"] and a.get("direction"):
                c["evidence"] += TRUST.get(f["category"], 0) * a["direction"]
                known.append(f)
        c["evidence"] = max(-0.10, min(0.10, c["evidence"]))
        c["findings"] = [f["id"] for f in known]
        c["score"] = sum(WEIGHTS[k] * c[k] for k in WEIGHTS) + c["evidence"]
        c["can_make"] = c["format"] in CAN_MAKE
        bits = []
        if c["tier"]:
            bits.append(f"{c['tier']} pick")
        bits += why
        if c["need"] > 0.6:
            bits.append(f"the last two weeks are short of this format "
                        f"({share.get(c['format'], 0):.0%} against {MIX.get(c['format'], 0):.0%})")
        if c["freshness"] < 0.5:
            bits.append("already covered recently")
        for f in known[:2]:
            src = "our own result" if f["category"] in ("validated", "preliminary") \
                else "an outside source"
            bits.append(f"{src} says {'more' if f['applies']['direction'] > 0 else 'fewer'} of "
                        f"these (finding {f['id']})")
        c["rationale"] = "; ".join(bits) or "keeps the mix from being only picks"
    return sorted(items, key=lambda c: -c["score"])


def choose(ranked, top=TOP):
    """The day's list: best first, but no more than two of a format and one of
    a player, so that the list is a week's variety and not eight pick videos."""
    out, formats, players = [], {}, set()
    for c in ranked:
        if formats.get(c["format"], 0) >= 2 or (c["player"] and c["player"] in players):
            continue
        formats[c["format"]] = formats.get(c["format"], 0) + 1
        if c["player"]:
            players.add(c["player"])
        out.append(c)
        if len(out) == top:
            break
    return out


def command(c, day):
    """What I would type to make it. Rendering costs voice credits, so it
    stays something I start."""
    music = '--engine eleven --music "<the beat>"'
    if c["format"] == "pick":
        return (f"python scripts/build_posts.py game --players \"{c['player']}:{c['market']}\" "
                f"--name {day}-plan ; python scripts/build_video.py "
                f"marketing/social/posts/{day}-plan --player \"{c['player']}\" {music}")
    if c["format"] in ("versus", "compare", "weekly", "model"):
        return (f"python scripts/build_video.py marketing/social/posts/{day}-{c['format']} "
                f"--card {c['format']} --say \"{c['text']}\" --title \"{c['title']}\" {music}")
    if c["format"] in ("called", "miss"):
        flag = "--called" if c["format"] == "called" else "--missed"
        return (f"python scripts/build_video.py marketing/social/posts/{day}-{c['format']} "
                f"{flag} \"{c['player']}:{c['market']}\" --since {c['kickoff'][:10]} {music}")
    if c["format"] in ("stat", "lesson", "product"):
        return (f"python scripts/build_video.py marketing/social/posts/{day}-{c['format']} "
                f"--card {c['format']} --say \"{c.get('text') or c['subject']}\" "
                f"--title \"{c['subject'][:40]}\" {music}")
    if c["format"] == "receipt":
        return f"python scripts/build_video.py marketing/social/posts/<the posted folder> --receipt {music}"
    return f"python scripts/build_video.py marketing/social/posts/<the day's folder> --best {music}"


def plan(con=None, quiet=False, why=None, form=recent):
    """Rank everything there is and keep the day's list."""
    con = con or db()
    try:
        why = why if why is not None else get(f"{API}/edges/why")["why"]
    except Exception:   # noqa: BLE001
        why = {}
    ranked = score(con, candidates(con, why, form=form))
    picked = choose(ranked)
    day = today()
    con.execute("DELETE FROM content_plan WHERE day = ?", (day,))
    lines = [f"# Content plan, {day}", "",
             f"{len(ranked)} things could be made today. These {len(picked)} rank highest, "
             "with no more than two of a format and one of a player.", ""]
    for i, c in enumerate(picked, 1):
        arms = strategy.assign(con, c["format"])
        c["arms"], c["command"] = arms, command(c, day)
        con.execute("INSERT INTO content_plan (day, rank, format, subject, score, body) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (day, i, c["format"], c["subject"], c["score"], json.dumps(c)))
        lines += [f"## {i}. {c['format']}: {c['subject']}", "",
                  f"- Why: {c['rationale']}", f"- For: {c['objective']}",
                  f"- Score {c['score']:.2f} (" + ", ".join(f"{k} {c[k]:.2f}" for k in WEIGHTS)
                  + ")",
                  "- Version: " + (", ".join(f"{k} = {v}" for k, v in arms.items()) or "none"),
                  f"- Make it: `{c['command']}`", ""]
    lines += ["The mix this is steering toward is a starting point, not a finding: "
              + ", ".join(f"{f} {s:.0%}" for f, s in MIX.items()) + "."]
    intel.note(con, "plan", f"{day}: {len(ranked)} found, {len(picked)} chosen")
    con.commit()
    intel.REPORTS.mkdir(parents=True, exist_ok=True)
    path = intel.REPORTS / f"plan-{day}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not quiet:
        print("\n".join(lines))
    return picked


def latest(con):
    day = con.execute("SELECT MAX(day) d FROM content_plan").fetchone()["d"]
    return day, [json.loads(r["body"]) for r in con.execute(
        "SELECT body FROM content_plan WHERE day = ? ORDER BY rank", (day,))] if day else []


def selftest(tmp):
    con = db()
    now = intel.now()
    kick = intel.stamp(now + dt.timedelta(hours=20))
    old = intel.stamp(now - dt.timedelta(days=1))
    edges = [{"edge_tier": t, "player_id": i, "player_name": n, "market_code": "recs",
              "recommended_side": "under", "line": 4.5, "commence_time": kick + "+00:00",
              "away_team": "Chicago Bears", "home_team": "Detroit Lions", "star_score": s,
              "win_prob": 0.6}
             for i, (n, t, s) in enumerate([("Big Star", "elite", 300), ("Small Name", "elite", 20),
                                            ("Third Man", "strong", 150), ("Left Out", "small", 400)])]
    assert remember(con, edges) == 3 and remember(con, edges) == 3
    assert con.execute("SELECT COUNT(*) FROM board").fetchone()[0] == 3
    # A pick from yesterday, graded from the record.
    con.execute("INSERT INTO board (player_id, player, market, side, line, tier, kickoff, game, "
                "star, seen) VALUES (9, 'Old Pick', 'recs', 'over', 1.5, 'elite', ?, 'A at B', "
                "200, ?)", (old, old[:10]))
    hist = lambda pid: [{"market_code": "recs", "game_date": old[:10], "hit": False,   # noqa: E731
                         "actual": 0.0, "edge_tier": "elite"}]
    assert grade(con, hist) == 1
    con.execute("INSERT OR REPLACE INTO trends VALUES (?, 'sleeper adds', 'Small Name', 9000, "
                "'9,000 fantasy teams added him in a day')", (today(),))
    con.commit()
    why = {"x|recs": {"says": ["The Lions allow 7.2 catches a game, the most in the league.",
                               "He draws 20% of his team's targets."]}}
    con.execute("UPDATE board SET number = 3.1")
    # A headline about another man with the same surname is not about him.
    con.execute("INSERT OR REPLACE INTO trends VALUES (?, 'headline', "
                "'Geno Star throws four touchdowns in comeback win', 1, '')", (today(),))
    con.commit()
    assert not any("in the news" in w for w in heat(con, "Big Star")[1])
    con.execute("INSERT OR REPLACE INTO trends VALUES (?, 'headline', "
                "'Big Star questionable for Sunday with a hamstring', 1, '')", (today(),))
    con.commit()
    assert any("in the news" in w for w in heat(con, "Big Star")[1])
    # Page views are only taken from a page that is plainly the player.
    real_get = globals()["get"]
    pages = {"Josh_Allen": {"type": "disambiguation", "description": "name"},
             "Josh_Allen_(American_football)": {"type": "standard", "title": "Josh Allen (x)",
                                                "description": "American football quarterback"},
             "Some_Poet": {"type": "standard", "description": "English poet", "extract": "verse"}}
    globals()["get"] = lambda url, **q: pages[url.rsplit("/", 1)[-1].replace("%28", "(").replace(
        "%29", ")")]
    try:
        assert football_page("Josh Allen") == "Josh Allen (x)"
        assert football_page("Some Poet") is None
    finally:
        globals()["get"] = real_get
    lately = lambda pid, market: [6, 7, 5, 8, 6, 2, 9, 7, 6, 5]     # noqa: E731
    ranked = score(con, candidates(con, why, form=lately))
    kinds = {c["format"] for c in ranked}
    assert {"pick", "miss", "stat", "lesson", "product", "versus", "compare", "model"} <= kinds, kinds
    v = next(c for c in ranked if c["format"] == "versus")
    assert "has gone over 4.5 catches in 9 of his last 10" in v["text"] and "3.1" in v["text"], v["text"]
    assert not any(c["player"] == "Left Out" for c in ranked)
    small = next(c for c in ranked if c["player"] == "Small Name")
    assert "fantasy teams" in small["rationale"] and small["relevance"] > 0.2
    picked = choose(ranked)
    assert len({c["player"] for c in picked if c["player"]}) == sum(1 for c in picked if c["player"])
    assert max(sum(1 for c in picked if c["format"] == f) for f in kinds) <= 2
    got = plan(con, quiet=True, why=why, form=lately)
    assert got and latest(con)[1][0]["subject"] == got[0]["subject"]
    # Made once already: the same subject drops down the list.
    first = got[0]
    con.execute("INSERT INTO assets (id, format, player, market, made_at, path, objective, hook) "
                "VALUES ('z1', ?, ?, ?, ?, 'x/y/video.mp4', ?, ?)",
                (first["format"], first["player"], first["market"],
                 dt.datetime.now().isoformat(), first["objective"], first["subject"]))
    con.commit()
    again = score(con, candidates(con, why, form=lately))
    same = next(c for c in again if c["subject"] == first["subject"])
    assert same["score"] < first["score"], (same["score"], first["score"])
    con.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["trends", "board", "plan", "selftest"])
    a = ap.parse_args()
    con = db()
    if a.cmd == "trends":
        trends(con)
    elif a.cmd == "board":
        print(f"{remember(con)} picks remembered, {grade(con)} graded")
    elif a.cmd == "plan":
        plan(con)
    elif a.cmd == "selftest":
        intel.selftest()


if __name__ == "__main__":
    sys.modules.setdefault("marketing_content", sys.modules["__main__"])
    main()
