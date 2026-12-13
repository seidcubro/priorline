"""What the marketing has made and how each post did.

Posting stays by hand. This is the record around the post: every video and what
went into it, every post Instagram reports on the account whether or not I can
tie it to a video yet, and its numbers at fixed ages so two posts are compared
at the same age.

It keeps its own small database beside the videos (marketing/.cache/marketing.db)
because the videos are made on my machine, not on the server, and none of this
may ever reach the prediction models. A copy goes to Drive once a day.

    python scripts/marketing_intel.py collect           read Instagram (run hourly)
    python scripts/marketing_intel.py health            token, permissions, last read
    python scripts/marketing_intel.py renew             a new long-lived token
    python scripts/marketing_intel.py unmatched         posts not tied to a video
    python scripts/marketing_intel.py link ASSET URL    tie a posted reel to its video
    python scripts/marketing_intel.py list              what is on file
    python scripts/marketing_intel.py backfill          record videos already made
    python scripts/marketing_intel.py captions          write every caption again
    python scripts/marketing_intel.py import FILE.csv   numbers typed in by hand
    python scripts/marketing_intel.py backup            copy the record to Drive
    python scripts/marketing_intel.py schedule          the hourly task, for Windows
    python scripts/marketing_intel.py selftest

What is learned from the record, the experiments, the report and the dashboard
are in marketing_strategy.py.

Instagram: marketing/.cache/instagram.json, on my machine only:

    {"token": "...", "ig_user_id": "...", "app_id": "...", "app_secret": "..."}

app_id and app_secret are optional. With them the token's expiry can be read
and the token renewed without me; without them a token made through a Facebook
Page cannot be checked and I am told when it stops working. A token made with
Instagram Login (it starts IG) renews itself and needs neither.

A post is tied to a video once and for good by Instagram's own id for it, so a
caption can be edited afterwards. When more than one video could be the post,
nothing is tied and `unmatched` lists the candidates.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# On the server the record lives in a folder of its own, mounted into the API
# container, and PRIORLINE_MARKETING names it. On my machine it is marketing/.
HOME = Path(os.environ.get("PRIORLINE_MARKETING") or ROOT / "marketing")
ON_SERVER = bool(os.environ.get("PRIORLINE_MARKETING"))
CACHE = HOME / ".cache"
POSTS = HOME / "social" / "posts"
REPORTS = HOME / "reports"
DB = [CACHE / "marketing.db"]
TOKEN = [CACHE / "instagram.json"]
GRAPH = "https://graph.facebook.com/v21.0"
INSTA = "https://graph.instagram.com/v21.0"
LEGAL = "21+. Projections, not betting advice. Gambling problem? Call 1-800-GAMBLER."
WAIT = [2.0]                      # seconds before the first retry
OUTBOX = [True]                   # off in the tests, which must not write to Drive
OFFLINE = [False]                 # on in the tests: nothing may reach the network or spend
BUSY = 80                         # percent of the hourly allowance, then stop
# Hours after posting at which a post's numbers are kept, so that two posts are
# only ever compared at the same age.
BUCKETS = (1, 6, 24, 72, 168, 720)
# Asked for one at a time, because which of these exist depends on the API
# version and the kind of post, and one refusal must not lose the rest.
METRICS = {"views": "views", "reach": "reach", "likes": "likes", "comments": "comments",
           "shares": "shares", "saved": "saves", "total_interactions": "interactions",
           "ig_reels_avg_watch_time": "avg_watch_seconds",
           "ig_reels_video_view_total_time": "total_watch_seconds",
           "profile_visits": "profile_visits", "follows": "follows"}
FIELDS = ["views", "reach", "likes", "comments", "shares", "saves", "interactions",
          "avg_watch_seconds", "total_watch_seconds", "profile_visits", "link_clicks",
          "follows"]
# All this reads. Anything more on the token is more than it should hold.
NEEDED = {"instagram_basic", "instagram_manage_insights", "pages_show_list",
          "pages_read_engagement", "public_profile", "instagram_business_basic",
          "instagram_business_manage_insights", "business_management"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY, made_at TEXT, path TEXT, format TEXT, objective TEXT,
    player TEXT, team TEXT, game TEXT, market TEXT, side TEXT, tier TEXT,
    hook TEXT, script TEXT, seconds REAL, scenes TEXT, evidence TEXT,
    against INTEGER, voice TEXT, music INTEGER, caption TEXT, words INTEGER,
    voice_chars INTEGER, variants TEXT, result TEXT,
    reel_url TEXT, reel_id TEXT, posted_at TEXT);
CREATE TABLE IF NOT EXISTS snapshots (
    asset_id TEXT, taken_at TEXT, hours_live REAL, source TEXT, views REAL, reach REAL,
    likes REAL, comments REAL, shares REAL, saves REAL, interactions REAL,
    avg_watch_seconds REAL, total_watch_seconds REAL, profile_visits REAL, link_clicks REAL);
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, opened TEXT, variable TEXT, arms TEXT,
    hypothesis TEXT, measure TEXT, status TEXT DEFAULT 'open', closed TEXT, verdict TEXT);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, noted TEXT, kind TEXT, statement TEXT,
    evidence TEXT, confidence TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS media (
    media_id TEXT PRIMARY KEY, permalink TEXT, kind TEXT, posted_at TEXT, caption TEXT,
    asset_id TEXT, matched_by TEXT, candidates TEXT, first_seen TEXT);
CREATE TABLE IF NOT EXISTS captions (
    asset_id TEXT, style TEXT, opening TEXT, body TEXT, written TEXT,
    PRIMARY KEY (asset_id, opening));
CREATE TABLE IF NOT EXISTS findings_history (
    finding_id INTEGER, changed TEXT, field TEXT, old TEXT, new TEXT, why TEXT);
CREATE TABLE IF NOT EXISTS health (key TEXT PRIMARY KEY, value TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS account (taken_at TEXT, followers REAL, posts REAL);
CREATE TABLE IF NOT EXISTS defaults (variable TEXT PRIMARY KEY, arm TEXT, since TEXT);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, variable TEXT, old TEXT, new TEXT,
    reason TEXT, evidence TEXT, undone TEXT);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, started TEXT, ended TEXT, ok INTEGER,
    note TEXT);
"""
# Columns added since the first version. An old database gains them in place.
# What the machine is allowed to do without asking. Kept in config.json beside
# the record, on the server, and changed with `config set`. Anything not in
# the file takes the value here.
DEFAULT_CONFIG = {
    # Ends everything that spends or makes: research, the queue, rendering.
    "stop": False,
    # Let a finished experiment change how videos are made. Off, it only says
    # what it would have done.
    "auto_decide": True,
    "production": {
        "on": True,
        "max_videos_per_day": 4,
        "max_spend_per_day": 1.00,
        "max_spend_per_month": 15.00,
        # An estimate of what the voice costs, used only to keep the ledger.
        "voice_dollars_per_1000_chars": 0.30,
        "voice_providers": ["eleven"],
        # Hours of my machine's own clock between which it may render.
        "render_hours": [8, 23],
        "min_score": 0.55,
        # No "miss": a video that only announces a miss is not made (9 December 2026).
        # Every miss stays on the site, and in the receipt and the weekly recap.
        "formats": ["pick", "called", "best", "receipt", "stat", "lesson", "product",
                    "versus", "compare", "weekly", "model"],
        # The share of a day's videos that may try a version that is not today's way.
        "experiment_share": 0.5,
    },
    "research": {
        "on": True,
        "daily_model": "claude-haiku-5-5",
        "weekly_model": "claude-haiku-5-5",
        "weekly_sources": 10,
        "max_spend_per_day": 1.00,
        "max_spend_per_month": 8.00,
    },
}


def config():
    """The settings in force: the defaults, with whatever the file changes."""
    out = json.loads(json.dumps(DEFAULT_CONFIG))
    f = HOME / "config.json"
    if f.exists():
        try:
            for k, v in json.loads(f.read_text(encoding="utf-8-sig")).items():
                if isinstance(v, dict) and isinstance(out.get(k), dict):
                    out[k].update({kk: vv for kk, vv in v.items() if kk in out[k]})
                elif k in out:
                    out[k] = v
        except ValueError:
            pass                     # a broken file must not stop the hour; defaults stand
    return out


FORMATS = ("pick", "called", "miss", "best", "receipt", "stat", "lesson", "product", "versus",
           "compare", "weekly", "model", "update")
ALLOWED = {"production.formats": FORMATS,
           "production.voice_providers": ("eleven", "kokoro", "edge"),
           "research.daily_model": ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"),
           "research.weekly_model": ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")}
RANGES = {"production.max_videos_per_day": (0, 20), "production.experiment_share": (0, 1),
          "production.min_score": (0, 1), "research.weekly_sources": (0, 40),
          "production.max_spend_per_day": (0, 100), "production.max_spend_per_month": (0, 1000),
          "research.max_spend_per_day": (0, 100), "research.max_spend_per_month": (0, 1000),
          "production.voice_dollars_per_1000_chars": (0, 10)}


def checked(key, was, value):
    """A value in the kind and the range the setting needs, or a refusal that
    says why. It has to be refused here: the job that reads a bad setting has
    no screen to complain on, and would simply stop every hour."""
    def no(why):
        raise SystemExit(f"{key} was not changed: {why}")
    if isinstance(was, bool):
        if not isinstance(value, bool):
            if str(value).lower() not in ("1", "0", "true", "false", "on", "off", "yes", "no"):
                no("it is a switch, so true or false")
            value = str(value).lower() in ("1", "true", "on", "yes")
    elif isinstance(was, (int, float)):
        try:
            value = type(was)(float(value))
        except (TypeError, ValueError):
            no("it needs a number")
        lo, hi = RANGES.get(key, (0, float("inf")))
        if not lo <= value <= hi:
            no(f"it has to be between {lo} and {hi}")
    elif isinstance(was, list):
        if not isinstance(value, list):
            value = [x.strip() for x in str(value).split(",") if x.strip()]
        if key == "production.render_hours":
            try:
                value = [int(x) for x in value]
            except (TypeError, ValueError):
                no("it needs two whole hours, like 8,23")
            if len(value) != 2 or not 0 <= value[0] < value[1] <= 24:
                no("it needs a start hour and a later end hour, both from 0 to 24")
        else:
            bad = [x for x in value if x not in ALLOWED.get(key, value)]
            if bad or not value:
                no(f"{', '.join(map(str, bad)) or 'nothing'} is not one of "
                   f"{', '.join(ALLOWED.get(key, []))}")
    elif key in ALLOWED and value not in ALLOWED[key]:
        no(f"{value} is not one of {', '.join(ALLOWED[key])}")
    return value


def configure(key, value):
    """Change one setting, e.g. production.max_videos_per_day. A key that does
    not exist, or a value of the wrong kind or out of range, is refused, so a
    typo cannot quietly turn a limit off or stop a job."""
    parts = key.split(".")
    spot = DEFAULT_CONFIG
    for p in parts[:-1]:
        spot = spot.get(p) if isinstance(spot, dict) else None
    if not isinstance(spot, dict) or parts[-1] not in spot or isinstance(spot[parts[-1]], dict):
        raise SystemExit(f"there is no setting called {key}")
    was = spot[parts[-1]]
    value = checked(key, was, value)
    f = HOME / "config.json"
    try:
        cur = json.loads(f.read_text(encoding="utf-8-sig")) if f.exists() else {}
    except ValueError:
        cur = {}
    spot = cur
    for p in parts[:-1]:
        spot = spot.setdefault(p, {})
    spot[parts[-1]] = value
    HOME.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cur, indent=1), encoding="utf-8")
    # Written beside the scheduled work, so the dashboard shows who changed
    # what and when. Not a strategy decision: it does not move the version.
    con = db()
    con.execute("PRAGMA busy_timeout=2000")
    try:
        con.execute("INSERT INTO jobs (name, started, ended, ok, note) VALUES ('setting', ?, ?, 1, ?)",
                    (stamp(), stamp(), f"{key}: {json.dumps(was)} to {json.dumps(value)}"))
        con.commit()
    except sqlite3.OperationalError:
        pass                         # the setting is saved; only the note is lost
    con.close()
    return value


RATE = re.compile(r"percent of the time", re.I)


def unfit(script):
    """Why a video's words may not be posted, or None.

    The rule: nobody is told how often something has been right without being
    told, in the same breath, what its prices needed. A hit rate alone reads
    as an edge, and at these prices it usually is not one. So every sentence
    that gives a rate has to carry the word needed, itself or in the sentence
    after it. That covers the elite tier and every other rate the same way.
    """
    said = re.split(r"(?<=[.!?])\s+(?=[A-Z])", (script or "").replace("\n", " "))
    for i, s in enumerate(said):
        if RATE.search(s) and "needed" not in s and "needed" not in " ".join(said[i + 1:i + 2]):
            return ("it gives a hit rate without what the prices needed: \""
                    + s.strip()[:90] + "\"")
    return None


def decision_uid(variable, old, new, reason):
    """What a decision is, apart from when it was written down. The same
    decision recorded on two machines has the same one."""
    return hashlib.sha1(f"{variable}|{old}|{new}|{reason}".encode()).hexdigest()[:12]


ADDED = {"decisions": {"uid": "TEXT"},
         "assets": {"parts": "TEXT", "facts": "TEXT", "arms": "TEXT", "strategy": "INTEGER"},
         "snapshots": {"media_id": "TEXT", "bucket": "INTEGER", "follows": "REAL"},
         "findings": {"category": "TEXT", "area": "TEXT", "url": "TEXT", "collected": "TEXT",
                      "limitations": "TEXT", "relevance": "TEXT", "hypothesis": "TEXT",
                      "updated": "TEXT", "applies": "TEXT"},
         "experiments": {"metric": "TEXT", "formats": "TEXT"}}


def now():
    """UTC, without the zone, which is how every time here is kept."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def stamp(when=None):
    return (when or now()).isoformat(timespec="seconds")


def db():
    DB[0].parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB[0], timeout=30)
    con.row_factory = sqlite3.Row
    # Opening the record must never need the write lock when there is nothing
    # to write: the hourly collector may be holding it, and `health` or the
    # dashboard run beside it would wait and then fail. So everything below
    # looks first and writes only what is missing. WAL lets a reader read
    # while the collector writes.
    if con.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
        try:
            con.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass                      # someone is writing; the next open sets it
    tables = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"assets", "snapshots", "experiments", "findings", "media", "captions",
            "findings_history", "health", "account", "defaults", "decisions",
            "jobs"} <= tables:
        con.executescript(SCHEMA)
    for table, cols in ADDED.items():
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, kind in cols.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    if con.execute("SELECT 1 FROM decisions WHERE uid IS NULL LIMIT 1").fetchone():
        for d in con.execute("SELECT * FROM decisions WHERE uid IS NULL").fetchall():
            con.execute("UPDATE decisions SET uid = ? WHERE id = ?",
                        (decision_uid(d["variable"], d["old"], d["new"], d["reason"]), d["id"]))
        same_decisions(con)
    if not ON_SERVER and con.execute("SELECT 1 FROM assets WHERE made_at IS NOT NULL AND "
                                     "made_at NOT LIKE '%+%' LIMIT 1").fetchone():
        # Old videos were stamped in my machine's own time. Said in UTC here,
        # where that time is known; the next push carries it to the server.
        for a in con.execute("SELECT id, made_at FROM assets WHERE made_at NOT LIKE '%+%'").fetchall():
            fixed = as_utc(a["made_at"]).replace(tzinfo=dt.timezone.utc).isoformat(timespec="seconds")
            con.execute("UPDATE assets SET made_at = ? WHERE id = ?", (fixed, a["id"]))
    if con.execute("SELECT 1 FROM snapshots s JOIN assets a ON a.id = s.asset_id WHERE "
                   "s.media_id IS NULL AND a.reel_id IS NOT NULL LIMIT 1").fetchone():
        con.execute("UPDATE snapshots SET media_id = (SELECT reel_id FROM assets WHERE id = "
                    "asset_id) WHERE media_id IS NULL AND asset_id IS NOT NULL")
    con.commit()
    import marketing_strategy as strategy
    strategy.seed(con)
    return con


def norm(text):
    return re.sub(r"[^a-z0-9 ]", "", str(text or "").lower())[:60].strip()


def leaf(path):
    """A video's file name, whichever machine wrote the path. The videos are
    made on Windows and the record is read on Linux."""
    return re.split(r"[\\/]", str(path))[-1]


def folder(path):
    bits = re.split(r"[\\/]", str(path))
    return bits[-2] if len(bits) > 1 else ""


def stem(path):
    return leaf(path).rsplit(".", 1)[0]


# ------------------------------------------------------------- the server
#
# The record's home is the server, so that numbers are read every hour whether
# or not my machine is on. My machine still makes the videos, so it tells the
# server about each one and asks it which version to make next. With no
# server.json everything below is skipped and the record stays local.

def server():
    if ON_SERVER or not OUTBOX[0]:
        return None
    f = CACHE / "server.json"
    if not f.exists():
        return None
    try:
        cfg = json.loads(f.read_text(encoding="utf-8-sig"))
        return cfg if cfg.get("api") and cfg.get("key") else None
    except ValueError:
        return None


def remote(method, path, body=None, raw=False, timeout=60):
    """One call to the server's marketing routes. Raises on any failure: the
    caller decides whether that matters."""
    cfg = server()
    req = urllib.request.Request(
        f"{cfg['api'].rstrip('/')}/marketing/{path}", method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"User-Agent": "priorline-marketing", "X-Marketing-Token": cfg["key"],
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    return data if raw else json.loads(data)


ASSET_COLS = ["id", "made_at", "path", "format", "objective", "player", "team", "game",
              "market", "side", "tier", "hook", "script", "seconds", "scenes", "evidence",
              "against", "voice", "music", "caption", "words", "voice_chars", "variants",
              "result", "parts", "facts", "arms", "strategy"]


def same_decisions(con):
    """One decision written down twice, within two days, is one decision. The
    later copy is kept and marked as a copy, so the history loses nothing and
    the strategy version counts it once."""
    seen = {}
    for d in con.execute("SELECT * FROM decisions WHERE undone IS NULL ORDER BY at, id").fetchall():
        first = seen.get(d["uid"])
        if first and abs((dt.datetime.fromisoformat(d["at"])
                          - dt.datetime.fromisoformat(first["at"])).total_seconds()) < 2 * 86400:
            con.execute("UPDATE decisions SET undone = ? WHERE id = ?",
                        (f"the same decision as number {first['id']}, recorded twice", d["id"]))
        else:
            seen[d["uid"]] = d


def store(rows):
    """Take videos made elsewhere into this record. Sent again, a video is
    updated and never doubled, and its tie to a reel is left alone."""
    con = db()
    for r in rows:
        vals = [r.get(c) for c in ASSET_COLS]
        # The record here is the one that counts. A video sent again changes
        # it only when it has been rendered again since.
        con.execute(f"INSERT INTO assets ({', '.join(ASSET_COLS)}) VALUES "
                    f"({', '.join('?' * len(ASSET_COLS))}) ON CONFLICT(id) DO UPDATE SET "
                    + ", ".join(f"{c} = excluded.{c}" for c in ASSET_COLS[1:])
                    + " WHERE excluded.made_at > assets.made_at", vals)
        if r.get("caption"):
            keep_caption(con, r["id"], json.loads(r.get("arms") or "{}").get("caption")
                         or "short", r["caption"])
    con.commit()
    con.close()
    return len(rows)


HISTORY = {"media": ("media_id",), "snapshots": ("media_id", "taken_at"),
           "account": ("taken_at",), "decisions": ("uid",)}


def counts(con=None):
    """How many of everything is on file. Compared before and after a move."""
    own = con is None
    con = con or db()
    out = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
           for t in ("assets", "media", "snapshots", "findings", "experiments", "decisions",
                     "account", "captions")}
    out["tied"] = con.execute("SELECT COUNT(*) FROM media WHERE asset_id IS NOT NULL").fetchone()[0]
    if own:
        con.close()
    return out


def absorb(tables):
    """Take another copy's history into this record: every post, every
    reading, the follower counts, the decisions. A row this record already has
    is left exactly as it is, so nothing here can be overwritten by an older
    copy, and sending the same history twice adds nothing."""
    con = db()
    added = {}
    for name, keys in HISTORY.items():
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({name})")}
        n = 0
        for row in tables.get(name) or []:
            row = {k: v for k, v in row.items() if k in have and k != "id"}
            if name == "decisions":
                row["uid"] = decision_uid(row.get("variable"), row.get("old"), row.get("new"),
                                          row.get("reason"))
            where = " AND ".join(f"{k} IS ?" for k in keys)
            if con.execute(f"SELECT 1 FROM {name} WHERE {where}",
                           [row.get(k) for k in keys]).fetchone():
                if name == "media" and row.get("asset_id"):
                    # A tie made on my machine fills a gap here, never replaces one.
                    con.execute("UPDATE media SET asset_id = ?, matched_by = ? WHERE media_id = ? "
                                "AND asset_id IS NULL", (row["asset_id"], row.get("matched_by"),
                                                         row["media_id"]))
                continue
            cols = list(row)
            con.execute(f"INSERT INTO {name} ({', '.join(cols)}) VALUES "
                        f"({', '.join('?' * len(cols))})", [row[c] for c in cols])
            n += 1
        added[name] = n
    con.commit()
    out = {"added": added, "now": counts(con)}
    con.close()
    return out


BATCH = 200


def push(quiet=False, everything=False):
    """Send the server what it does not have yet: videos made or made again
    since the last send, and the history taken here since then. `everything`
    sends the lot, for the first time or to put the two back in step. Either
    way a row the server already holds is left as it is, so this is safe to
    run as often as I like, and to run again after it fails half way."""
    if not server():
        if not quiet:
            print("no server saved (marketing/.cache/server.json), so the record is local")
        return 0
    con = db()
    last = None if everything else noted(con, "pushed_at")
    started = stamp()
    rows = [{c: a[c] for c in ASSET_COLS} for a in con.execute("SELECT * FROM assets")
            if not last or as_utc(a["made_at"], local=False) >= dt.datetime.fromisoformat(last)
            - dt.timedelta(hours=1)]
    tied = [(a["id"], a["reel_url"]) for a in con.execute(
        "SELECT id, reel_url FROM assets WHERE reel_url IS NOT NULL")] if not last else []
    keys = ("statement", "category", "area", "evidence", "confidence", "source", "url",
            "collected", "limitations", "relevance", "hypothesis")
    known = [{k: r[k] for k in keys if r[k] is not None}
             for r in con.execute("SELECT * FROM findings WHERE ? IS NULL OR updated >= ?",
                                  (last, last))]
    mine = counts(con)
    tables = {"media": [dict(r) for r in con.execute("SELECT * FROM media")],
              "account": [dict(r) for r in con.execute(
                  "SELECT * FROM account WHERE ? IS NULL OR taken_at >= ?", (last, last))],
              "decisions": [dict(r) for r in con.execute("SELECT * FROM decisions")],
              "snapshots": [dict(r) for r in con.execute(
                  "SELECT * FROM snapshots WHERE ? IS NULL OR taken_at >= ?", (last, last))]}
    con.close()
    stored = 0
    for i in range(0, len(rows), BATCH):
        stored += remote("POST", "assets", {"assets": rows[i:i + BATCH]})["stored"]
    if known:
        remote("POST", "findings", {"findings": known})
    moved = None
    snaps = tables.pop("snapshots")
    for i in range(0, max(len(snaps), 1), BATCH * 5):
        moved = remote("POST", "history", {"tables": {**tables, "snapshots": snaps[i:i + BATCH * 5]}})
        tables = {}                      # the small tables go once, with the first batch
    # After the posts are there, so that a tie has something to be made to.
    for aid, url in tied:
        remote("POST", "link", {"asset": aid, "url": url})
    con = db()
    note(con, "pushed_at", started)
    con.commit()
    con.close()
    if not quiet:
        print(f"{stored} video(s), {len(known)} finding(s) and {len(tied)} reel tie(s) sent")
        print(f"{'':<12}{'here':>8}{'server':>8}")
        for k in ("assets", "media", "snapshots", "findings", "account", "tied"):
            flag = "" if moved["now"][k] >= mine[k] else "   <- the server has fewer"
            print(f"{k:<12}{mine[k]:>8}{moved['now'][k]:>8}{flag}")
    return stored


def job(name):
    """Run one piece of scheduled work and write down how it went."""
    def wrap(fn):
        def run(*a, **k):
            con = db()
            cur = con.execute("INSERT INTO jobs (name, started) VALUES (?, ?)", (name, stamp()))
            con.commit()
            jid, ok, said = cur.lastrowid, 1, ""
            con.close()
            try:
                got = fn(*a, **k)
                said = str(got)[:300] if got is not None else ""
                return got
            except Exception as err:   # noqa: BLE001
                ok, said = 0, f"{type(err).__name__}: {err}"[:300]
                return None
            finally:
                con = db()
                con.execute("UPDATE jobs SET ended = ?, ok = ?, note = ? WHERE id = ?",
                            (stamp(), ok, said, jid))
                con.execute("DELETE FROM jobs WHERE id < ?", (jid - 2000,))
                con.commit()
                con.close()
        return run
    return wrap


def note(con, key, value):
    con.execute("INSERT OR REPLACE INTO health (key, value, at) VALUES (?, ?, ?)",
                (key, None if value is None else str(value), stamp()))


def noted(con, key):
    row = con.execute("SELECT value FROM health WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


# ---------------------------------------------------------------- the videos

def made_now():
    """When a video is made, in UTC and saying so. It used to be written in my
    machine's own time with no zone, and the server read it as UTC: every
    video looked five hours older than it was, which is long enough for a
    reel to be tied to a video that did not exist yet."""
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def as_utc(made_at, local=True):
    """A made_at as a plain UTC time. One with a zone is exact. An old one
    without is my machine's own time: read as such here, and as UTC on the
    server, where nothing better is known until the next push corrects it."""
    t = dt.datetime.fromisoformat(str(made_at))
    if t.tzinfo is None:
        if ON_SERVER or not local:
            return t
        t = t.astimezone()
    return t.astimezone(dt.timezone.utc).replace(tzinfo=None)


def register(path, meta):
    """Called by the video builder for every video it writes. Never raises: a
    failure here must not cost a rendered video."""
    try:
        import marketing_strategy as strategy
        path = Path(path)
        script = meta["script"]
        parts = meta.get("parts") or [script]
        arms = meta.get("arms") or {}
        m = {"format": meta.get("format", "pick"), "objective": meta.get("objective", ""),
             "player": meta.get("player"), "team": meta.get("team"), "game": meta.get("game"),
             "market": meta.get("market"), "side": meta.get("side"), "tier": meta.get("tier"),
             "script": script, "seconds": meta.get("seconds"),
             "scenes": json.dumps(meta.get("scenes", [])),
             "evidence": json.dumps(meta.get("evidence", [])),
             "against": int(meta.get("against", 0)), "voice": meta.get("voice"),
             "music": int(bool(meta.get("music"))), "variants": json.dumps(meta.get("variants", {})),
             "result": meta.get("result"), "parts": json.dumps(parts),
             "facts": json.dumps(meta.get("facts") or {}), "arms": json.dumps(arms)}
        m["hook"] = re.split(r"(?<=[.!?])\s", script.strip())[0]
        m["words"] = len(script.split())
        m["voice_chars"] = len(script) if meta.get("voice") else 0
        con = db()
        m["strategy"] = strategy.version(con)
        # A builder that writes its own caption says so; that is the one that gets posted.
        m["caption"] = meta.get("caption") or strategy.caption(
            {**m, "parts": parts, "facts": meta.get("facts") or {}}, arms.get("caption"), arms.get("cta"))
        aid = hashlib.sha1(f"{path.name}|{script}".encode()).hexdigest()[:10]
        cols = ["id", "made_at", "path"] + list(m)
        # Rendering the same video again must not untie it from its reel.
        con.execute(f"INSERT INTO assets ({', '.join(cols)}) VALUES "
                    f"({', '.join('?' * len(cols))}) ON CONFLICT(id) DO UPDATE SET "
                    + ", ".join(f"{c} = excluded.{c}" for c in cols[1:]),
                    [aid, made_now(), str(path)] + list(m.values()))
        keep_caption(con, aid, arms.get("caption") or "detail", m["caption"])
        con.commit()
        con.close()
        path.with_name(path.stem + "-caption.txt").write_text(m["caption"] + "\n", encoding="utf-8")
        if server():
            try:
                push(quiet=True)
            except Exception as err:   # noqa: BLE001
                print(f"  kept here; the server could not be told yet ({err}). "
                      "`python scripts/marketing_intel.py push` sends it later.")
        return aid
    except Exception as err:   # noqa: BLE001
        print(f"  not recorded for the marketing report: {err}")
        return None


def keep_caption(con, asset_id, style, text):
    """Every caption ever written for a video is kept, so a post made with an
    older one is still found."""
    con.execute("INSERT OR REPLACE INTO captions (asset_id, style, opening, body, written) "
                "VALUES (?, ?, ?, ?, ?)", (asset_id, style, norm(text), text, stamp()))


def seconds_of(mp4):
    try:
        import imageio_ffmpeg
        out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-i", str(mp4)],
                             capture_output=True, text=True).stderr
        h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out).groups()
        return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:   # noqa: BLE001
        return None


def backfill():
    """Videos made before this existed, read back from the script beside each."""
    n = 0
    for txt in sorted(POSTS.glob("*/video-*.txt")):
        if txt.stem.endswith("-caption"):
            continue
        mp4 = txt.with_suffix(".mp4")
        if not mp4.exists():
            continue
        script = txt.read_text(encoding="utf-8").strip()
        name = mp4.stem
        fmt = ("called" if "called" in name else "receipt" if "receipt" in name
               else "best" if "best" in name else "pick")
        who = re.sub(r"^video-(called-|\d+-)?", "", name).replace("-", " ").title()
        register(mp4, {"format": fmt, "script": script.replace("\n\n", " "),
                       "parts": script.split("\n\n"),
                       "player": who if fmt in ("pick", "called") else None,
                       "seconds": seconds_of(mp4), "voice": "unknown", "music": True,
                       "against": script.count("case against") + script.count("thing against")})
        n += 1
    print(f"{n} video(s) on file")


def recaption():
    """Write the caption again for every video on file. Nothing is rendered,
    no numbers are touched, and the old caption is kept for matching."""
    import marketing_strategy as strategy
    con, n = db(), 0
    for a in con.execute("SELECT * FROM assets").fetchall():
        mp4 = Path(a["path"])
        txt = mp4.with_suffix(".txt")
        parts = json.loads(a["parts"] or "null")
        if not parts and txt.exists():
            parts = re.split(r"\n\s*\n", txt.read_text(encoding="utf-8").strip())
        if not parts:
            continue
        arms = json.loads(a["arms"] or "{}")
        if a["format"] == "pick" and not arms.get("hook"):
            # Made before there were versions: these are what today's way is.
            arms.update(hook="player first", reveal="pick last", length="full")
        if not arms.get("caption") and not a["reel_id"]:
            # A video already made takes its caption arms now, in turn.
            arms.update(strategy.assign(con, a["format"], only=("caption", "cta"), asset=a["id"]))
        cap = strategy.caption({**dict(a), "parts": parts, "facts": json.loads(a["facts"] or "{}")},
                               arms.get("caption"), arms.get("cta"))
        con.execute("UPDATE assets SET caption = ?, parts = ?, arms = ? WHERE id = ?",
                    (cap, json.dumps(parts), json.dumps(arms), a["id"]))
        keep_caption(con, a["id"], arms.get("caption") or "detail", cap)
        if mp4.parent.exists():
            mp4.with_name(mp4.stem + "-caption.txt").write_text(cap + "\n", encoding="utf-8")
        n += 1
    con.commit()
    con.close()
    print(f"{n} caption(s) written")


def find(con, key):
    key = str(key).strip()
    return con.execute("SELECT * FROM assets WHERE id = ? OR reel_url = ? OR path LIKE ? "
                       "ORDER BY made_at DESC", (key, key, f"%{key}%")).fetchone()


def short_link(url):
    """instagram.com/reel/ABC and instagram.com/p/ABC are the same post."""
    m = re.search(r"instagram\.com/(?:reel|reels|p|tv)/([^/?#]+)", str(url or ""))
    return m.group(1) if m else str(url or "").rstrip("/")


def link(key, url):
    """Tie a posted reel to its video. Returns what it did, in words."""
    con = db()
    row = find(con, key)
    if not row:
        con.close()
        raise SystemExit(f"nothing on file matches {key}")
    con.execute("UPDATE assets SET reel_url = ? WHERE id = ?", (url, row["id"]))
    for m in con.execute("SELECT * FROM media").fetchall():
        if short_link(m["permalink"]) == short_link(url):
            tie(con, m["media_id"], row["id"], "by hand")
    con.commit()
    con.close()
    return f"{row['id']} ({leaf(row['path'])}) is {url}"


def tie(con, media_id, asset_id, how):
    """The permanent association. Nothing after this depends on the caption."""
    m = con.execute("SELECT * FROM media WHERE media_id = ?", (media_id,)).fetchone()
    con.execute("UPDATE media SET asset_id = ?, matched_by = ?, candidates = NULL "
                "WHERE media_id = ?", (asset_id, how, media_id))
    con.execute("UPDATE assets SET reel_id = ?, reel_url = ?, posted_at = ? WHERE id = ?",
                (media_id, m["permalink"], m["posted_at"], asset_id))
    con.execute("UPDATE snapshots SET asset_id = ? WHERE media_id = ?", (asset_id, media_id))
    # Posted under words of my own, not a caption written here: then it is not
    # a reading of any caption arm, and must not be counted as one.
    ours = {r["opening"] for r in con.execute("SELECT opening FROM captions WHERE asset_id = ?",
                                              (asset_id,))}
    if norm(m["caption"]) not in ours:
        a = con.execute("SELECT arms FROM assets WHERE id = ?", (asset_id,)).fetchone()
        arms = json.loads(a["arms"] or "{}")
        arms.update(caption="own words", cta="own words")
        con.execute("UPDATE assets SET arms = ? WHERE id = ?", (json.dumps(arms), asset_id))


# ------------------------------------------------------------- the numbers

def bucket_for(hours):
    """The age a snapshot stands for: the last mark the post has passed."""
    passed = [b for b in BUCKETS if hours >= b]
    return passed[-1] if passed else 0


def snapshot(con, media_id, asset_id, posted_at, values, source, taken=None):
    taken = taken or now()
    live = None
    if posted_at:
        live = (taken - dt.datetime.fromisoformat(posted_at[:19])).total_seconds() / 3600
    con.execute(f"INSERT INTO snapshots (asset_id, media_id, taken_at, hours_live, bucket, source, "
                f"{', '.join(FIELDS)}) VALUES (?, ?, ?, ?, ?, ?, {', '.join('?' * len(FIELDS))})",
                [asset_id, media_id, stamp(taken), live,
                 None if live is None else bucket_for(live), source]
                + [values.get(f) for f in FIELDS])


def read_csv(path):
    con = db()
    done = 0
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            asset = find(con, row.get("asset", ""))
            if not asset:
                print(f"  no video on file for {row.get('asset')!r}, row left out")
                continue
            vals = {}
            for f in FIELDS:
                try:
                    vals[f] = float(row[f]) if row.get(f) not in (None, "") else None
                except ValueError:
                    vals[f] = None
            snapshot(con, asset["reel_id"], asset["id"], asset["posted_at"], vals, "typed in")
            done += 1
    con.commit()
    con.close()
    print(f"{done} row(s) read")


# --------------------------------------------------------------- Instagram

class Refused(Exception):
    def __init__(self, code, message, status=0):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class Busy(Exception):
    """Close to the hourly allowance. The run stops and the next one carries on."""


USED = [0.0]


def allowance(headers):
    """How much of the hourly allowance is gone, as Meta reports it."""
    worst = 0.0
    for name in ("x-business-use-case-usage", "x-app-usage"):
        try:
            data = json.loads(headers.get(name) or "{}")
        except ValueError:
            continue
        rows = [r for v in data.values() if isinstance(v, list) for r in v] or [data]
        for r in rows:
            for k in ("call_count", "total_time", "total_cputime"):
                if isinstance(r.get(k), (int, float)):
                    worst = max(worst, float(r[k]))
    return worst


def graph(path, token, tries=3, base=None, **q):
    """One read, retried when the failure is the kind that passes."""
    if USED[0] >= BUSY:
        raise Busy(f"{USED[0]:.0f}% of the hourly allowance used")
    q["access_token"] = token
    # A token made with Instagram Login starts IG and is read from Instagram's
    # own host; one made through a Facebook Page starts EAA and uses Facebook's.
    host = base or (INSTA if token.startswith("IG") else GRAPH)
    req = urllib.request.Request(f"{host}/{path}?{urllib.parse.urlencode(q)}",
                                 headers={"User-Agent": "priorline-marketing"})
    for n in range(tries):
        last = n == tries - 1
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                USED[0] = max(USED[0], allowance(r.headers))
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                err = json.load(e).get("error", {})
            except ValueError:
                err = {}
            code = err.get("code")
            # Server faults and the rate-limit codes pass; a refusal does not.
            if (e.code >= 500 or code in (1, 2, 4, 17, 32, 613)) and not last:
                time.sleep(WAIT[0] * 4 ** n)
                continue
            raise Refused(code, err.get("message") or str(e), e.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if not last:
                time.sleep(WAIT[0] * 4 ** n)
                continue
            raise Refused(None, f"could not reach Instagram: {e}") from None


def credentials():
    f = TOKEN[0]
    if not f.exists():
        return None
    cfg = json.loads(f.read_text(encoding="utf-8-sig"))
    cfg["token"] = str(cfg.get("token", "")).strip()
    return cfg if cfg["token"] and cfg.get("ig_user_id") else None


def folder_day(path):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", folder(path))
    return dt.date.fromisoformat(m.group(1)) if m else None


def existed(asset):
    """When the video file came to exist, in UTC. A reel cannot be a video
    that was made after it was posted."""
    made = as_utc(asset["made_at"])
    if asset["voice"] == "unknown":
        # Read back from disk long after it was made: the file knows better.
        try:
            made = min(made, dt.datetime.fromtimestamp(
                Path(asset["path"]).stat().st_mtime, dt.timezone.utc).replace(tzinfo=None))
        except OSError:
            pass
    return made


def candidates(con, m):
    """Videos this post could be, when nothing ties it for certain."""
    posted = dt.datetime.fromisoformat(m["posted_at"])
    text = norm_all(m["caption"])
    taken = {r["asset_id"] for r in con.execute(
        "SELECT asset_id FROM media WHERE asset_id IS NOT NULL")}
    out = {}
    for a in con.execute("SELECT * FROM assets ORDER BY made_at").fetchall():
        if a["id"] in taken or existed(a) > posted + dt.timedelta(minutes=10):
            continue
        day = folder_day(a["path"])
        if day is None or not -4 <= (posted.date() - day).days <= 6:
            continue
        if a["format"] in ("pick", "called"):
            said = a["player"] and norm_all(a["player"]) in text
        elif a["format"] == "receipt":
            said = "receipt" in text and (not a["result"] or norm_all(a["result"]) in text)
        else:
            said = False
        if said:
            out[f"{folder(a['path'])}/{leaf(a['path'])}"] = a   # latest render of one file
    return list(out.values())


def norm_all(text):
    return re.sub(r"[^a-z0-9 ]", "", str(text or "").lower())


def match(con, m):
    """Tie a post to its video, or say why it cannot be done. Never a guess."""
    if m["asset_id"]:
        return m["asset_id"]
    code = short_link(m["permalink"])
    for a in con.execute("SELECT * FROM assets WHERE reel_id = ? OR reel_url IS NOT NULL",
                         (m["media_id"],)).fetchall():
        if a["reel_id"] == m["media_id"] or short_link(a["reel_url"]) == code:
            tie(con, m["media_id"], a["id"], "by hand")
            return a["id"]
    opening = norm(m["caption"])
    rows = con.execute("SELECT DISTINCT asset_id FROM captions WHERE opening = ?",
                       (opening,)).fetchall() if opening else []
    if len(rows) == 1:
        tie(con, m["media_id"], rows[0]["asset_id"], "its caption")
        return rows[0]["asset_id"]
    if m["kind"] != "REELS":
        return None
    could = candidates(con, m)
    if len(could) == 1:
        tie(con, m["media_id"], could[0]["id"], "player and date")
        return could[0]["id"]
    con.execute("UPDATE media SET candidates = ? WHERE media_id = ?",
                (json.dumps([a["id"] for a in could]), m["media_id"]))
    return None


def due(con, media_id, hours):
    """Whether this post needs its numbers read now: once at each age."""
    b = bucket_for(hours)
    last = con.execute("SELECT taken_at FROM snapshots WHERE media_id = ? AND bucket = ? "
                       "ORDER BY taken_at DESC", (media_id, b)).fetchone()
    if not last:
        return True
    # Past the last mark a post is still read, once a week.
    return b == BUCKETS[-1] and (now() - dt.datetime.fromisoformat(last["taken_at"])).days >= 7


def insights(cfg, m):
    vals, refused = {}, []
    for metric, name in METRICS.items():
        try:
            d = graph(f"{m['media_id']}/insights", cfg["token"], metric=metric)["data"]
            v = d[0].get("values", [{}])[0].get("value") if d else None
            if v is None and d:
                v = d[0].get("total_value", {}).get("value")
            # Watch times come back in milliseconds.
            vals[name] = v / 1000 if v is not None and "watch" in name else v
        except Refused as r:
            refused.append(metric)
            if r.code in (10, 190, 200):
                break                    # no permission: the rest will say the same
        except (KeyError, IndexError):
            refused.append(metric)
    return vals, refused


def collect(quiet=False):
    """One read of the account. Safe to run every hour: it keeps a post's
    numbers once at each age and does nothing when nothing is due."""
    say = (lambda *a: None) if quiet else print
    con = db()
    cfg = credentials()
    if not cfg:
        note(con, "api", "no token saved")
        con.commit()
        say(f"no Instagram token yet. Save {{\"token\", \"ig_user_id\"}} in {TOKEN[0]}, "
            "or use `import` with numbers typed from the Insights screen.")
        return alerts(con, say)
    try:
        me = graph(str(cfg["ig_user_id"]), cfg["token"],
                   fields="followers_count,media_count,username")
        con.execute("INSERT INTO account (taken_at, followers, posts) VALUES (?, ?, ?)",
                    (stamp(), me.get("followers_count"), me.get("media_count")))
        con.commit()
        posts = graph(f"{cfg['ig_user_id']}/media", cfg["token"], limit=50,
                      fields="id,caption,media_product_type,permalink,timestamp,"
                             "like_count,comments_count").get("data", [])
    except Busy as b:
        note(con, "api", f"paused: {b}")
        con.commit()
        return alerts(con, say)
    except Refused as r:
        dead = r.code == 190
        note(con, "api", ("token no longer works: " if dead else "refused: ") + r.message)
        if dead:
            note(con, "token_dead", stamp())
        con.commit()
        say(f"Instagram would not answer: {r.message}")
        return alerts(con, say)
    if noted(con, "token_dead"):
        note(con, "token_dead", None)
        con.commit()
    token_state(con, cfg)
    con.commit()
    read = held = 0
    for p in posts:
        posted = p["timestamp"][:19]
        con.execute("INSERT INTO media (media_id, permalink, kind, posted_at, caption, first_seen) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(media_id) DO UPDATE SET "
                    "caption = excluded.caption, permalink = excluded.permalink",
                    (p["id"], p.get("permalink"), p.get("media_product_type"), posted,
                     p.get("caption"), stamp()))
        m = con.execute("SELECT * FROM media WHERE media_id = ?", (p["id"],)).fetchone()
        asset_id = match(con, m)
        # Let go of the record before waiting on Instagram again.
        con.commit()
        hours = (now() - dt.datetime.fromisoformat(posted)).total_seconds() / 3600
        if not due(con, p["id"], hours):
            continue
        try:
            vals, refused = insights(cfg, m)
        except Busy:
            held += 1
            continue
        source = "instagram"
        if vals.get("likes") is None and p.get("like_count") is not None:
            # No insights for this one: what the post itself shows is still kept.
            vals.update(likes=p.get("like_count"), comments=p.get("comments_count"))
            source = "instagram, likes and comments only"
        snapshot(con, p["id"], asset_id, posted, vals, source)
        con.commit()
        read += 1
    note(con, "api", "ok")
    note(con, "last_read", stamp())
    note(con, "allowance_used", f"{USED[0]:.0f}")
    con.commit()
    loose = con.execute("SELECT COUNT(*) c FROM media WHERE asset_id IS NULL AND kind = 'REELS'"
                        ).fetchone()["c"]
    say(f"{len(posts)} posts on the account, {read} read at a new age"
        + (f", {held} held for the next run" if held else "")
        + (f", {loose} reel(s) not tied to a video (see `unmatched`)" if loose else ""))
    try:
        backup(quiet=True)
    except OSError as err:
        note(con, "backup", f"failed: {err}")
        con.commit()
    return alerts(con, say)


def token_state(con, cfg):
    """What the token may do and, where it can be known, when it ends."""
    tok = cfg["token"]
    mark = hashlib.sha1(tok.encode()).hexdigest()[:12]
    if noted(con, "token_mark") != mark:
        note(con, "token_mark", mark)
        note(con, "token_since", stamp())
        note(con, "token_expires", None)
    note(con, "token_kind", "Instagram Login" if tok.startswith("IG") else "Facebook Login")
    con.commit()
    if tok.startswith("IG"):
        return
    try:
        granted = {p["permission"] for p in graph("me/permissions", tok).get("data", [])
                   if p.get("status") == "granted"}
        note(con, "scopes", ", ".join(sorted(granted)))
        note(con, "scopes_extra", ", ".join(sorted(granted - NEEDED)))
    except (Refused, Busy):
        pass
    if cfg.get("app_id") and cfg.get("app_secret"):
        try:
            d = graph("debug_token", f"{cfg['app_id']}|{cfg['app_secret']}",
                      input_token=tok).get("data", {})
            if d.get("expires_at"):
                note(con, "token_expires", stamp(dt.datetime.fromtimestamp(
                    d["expires_at"], dt.timezone.utc).replace(tzinfo=None)))
            elif d.get("is_valid"):
                note(con, "token_expires", "never")
        except (Refused, Busy):
            pass


def renew():
    """A new long-lived token by the supported route for the kind in use."""
    cfg = credentials()
    if not cfg:
        raise SystemExit("no token saved")
    con = db()
    tok = cfg["token"]
    try:
        if tok.startswith("IG"):
            got = graph("refresh_access_token", tok, base="https://graph.instagram.com",
                        grant_type="ig_refresh_token")
        elif cfg.get("app_id") and cfg.get("app_secret"):
            q = urllib.parse.urlencode({"grant_type": "fb_exchange_token",
                                        "client_id": cfg["app_id"],
                                        "client_secret": cfg["app_secret"],
                                        "fb_exchange_token": tok})
            with urllib.request.urlopen(f"{GRAPH}/oauth/access_token?{q}", timeout=60) as r:
                got = json.load(r)
        else:
            print("This token was made through a Facebook Page, and renewing one of those "
                  "needs the app's id and secret.\nAdd \"app_id\" and \"app_secret\" to "
                  f"{TOKEN[0]} (App settings, Basic, in the Meta dashboard) and run this again.")
            return False
    except (Refused, urllib.error.HTTPError) as err:
        print(f"not renewed: {getattr(err, 'message', err)}")
        return False
    raw = json.loads(TOKEN[0].read_text(encoding="utf-8-sig"))
    raw["token"] = got["access_token"]
    TOKEN[0].write_text(json.dumps(raw, indent=1), encoding="utf-8")
    note(con, "token_mark", hashlib.sha1(got["access_token"].encode()).hexdigest()[:12])
    note(con, "token_since", stamp())
    if got.get("expires_in"):
        note(con, "token_expires", stamp(now() + dt.timedelta(seconds=int(got["expires_in"]))))
    con.commit()
    print("token renewed" + (f", good for {int(got['expires_in']) // 86400} days"
                             if got.get("expires_in") else ""))
    return True


def days_left(con):
    ends = noted(con, "token_expires")
    if not ends or ends == "never":
        return None
    return (dt.datetime.fromisoformat(ends) - now()).total_seconds() / 86400


def alerts(con, say=print):
    """Anything I have to do something about, written where I will see it: a
    file at the top of the Drive outbox, gone again when the problem is."""
    lines = []
    api = noted(con, "api") or "never run"
    if api != "ok":
        lines.append(f"Instagram numbers are not being read: {api}.")
    left = days_left(con)
    if left is not None and left < 10:
        lines.append(f"The Instagram token ends in {max(left, 0):.0f} day(s). Run "
                     "`python scripts/marketing_intel.py renew`.")
    elif left is None and noted(con, "token_expires") != "never" and api == "ok":
        since = noted(con, "token_since")
        age = (now() - dt.datetime.fromisoformat(since)).days if since else 0
        if noted(con, "token_kind") == "Facebook Login" and age >= 45:
            lines.append(f"The Instagram token is {age} days old and its end date cannot be "
                         "read. Long-lived ones last about 60. Make a new one, or add app_id "
                         "and app_secret so it renews itself.")
    extra = noted(con, "scopes_extra")
    if extra:
        lines.append(f"The token can do more than read numbers ({extra}). Make the next one "
                     "without those.")
    loose = con.execute("SELECT COUNT(*) c FROM media WHERE asset_id IS NULL AND kind = 'REELS' "
                        "AND candidates IS NOT NULL AND candidates != '[]'").fetchone()["c"]
    if loose:
        lines.append(f"{loose} reel(s) could be more than one video. Run "
                     "`python scripts/marketing_intel.py unmatched` and `link` them.")
    try:
        note(con, "alerts", json.dumps(lines))
        con.commit()
    except sqlite3.OperationalError:
        con.rollback()                # the collector is writing; it keeps its own
    try:
        import post_outbox
        box = post_outbox.where() if OUTBOX[0] else None
        if box and box.exists():
            f = box / "MARKETING NEEDS YOU.txt"
            if lines:
                f.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
            elif f.exists():
                f.unlink()
    except Exception:   # noqa: BLE001
        pass
    for line in lines:
        say("  ! " + line)
    return lines


def auto_renew(quiet=False):
    """Renew without being asked when the end is near and it can be done."""
    con, cfg = db(), credentials()
    if not cfg:
        return
    left = days_left(con)
    since = noted(con, "token_since")
    age = (now() - dt.datetime.fromisoformat(since)).days if since else 0
    can = cfg["token"].startswith("IG") or (cfg.get("app_id") and cfg.get("app_secret"))
    # An Instagram Login token says its end only when renewed, and may be
    # renewed once it is a day old.
    if can and ((left is not None and left < 10) or (left is None and age >= 1
                                                     and noted(con, "token_expires") != "never")):
        con.close()
        renew()


def backup(quiet=False):
    """A dated copy of the record on Drive, and the last fourteen kept."""
    if ON_SERVER:
        out = HOME / "backups"
    else:
        import post_outbox
        box = post_outbox.where()
        if box is None:
            raise OSError("no Drive folder found")
        out = box.parent / "PriorLine Marketing Record"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"marketing-{dt.date.today().isoformat()}.db"
    src = sqlite3.connect(DB[0])
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    for old in sorted(out.glob("marketing-*.db"))[:-14]:
        old.unlink()
    know = HOME / "knowledge.md"
    if know.exists():
        shutil.copy2(know, out / know.name)
    con = db()
    note(con, "backup", f"{stamp()} to {target}")
    con.commit()
    con.close()
    if not quiet:
        print(f"record copied to {target}")
    return target


def unmatched_text():
    con = db()
    rows = con.execute("SELECT * FROM media WHERE asset_id IS NULL ORDER BY posted_at DESC").fetchall()
    out = [] if rows else ["every post on the account is tied to a video, or is not a reel"]
    for m in rows:
        out.append(f"{m['posted_at'][:16]}  {m['kind'] or '?':<5} {m['permalink']}")
        out.append(f"    {(m['caption'] or '').splitlines()[0][:90] if m['caption'] else ''}")
        for aid in json.loads(m["candidates"] or "[]"):
            a = con.execute("SELECT * FROM assets WHERE id = ?", (aid,)).fetchone()
            if a:
                out.append(f"    could be {aid}  {folder(a['path'])}/{leaf(a['path'])}")
    con.close()
    return "\n".join(out)


def unmatched():
    print(unmatched_text())


def health_text():
    """The state of the Instagram reading, as text. It returns the text and
    prints nothing, so the server can serve it without touching its own output."""
    con = db()
    out = []
    for key, label in (("api", "Instagram"), ("last_read", "last read (UTC)"),
                       ("token_kind", "token"), ("token_since", "token saved (UTC)"),
                       ("token_expires", "token ends (UTC)"), ("scopes", "may do"),
                       ("allowance_used", "hourly allowance used, %"), ("backup", "last backup")):
        out.append(f"{label:<28} {noted(con, key) or 'not known'}")
    row = con.execute("SELECT * FROM account ORDER BY taken_at DESC").fetchone()
    if row:
        out.append(f"{'followers':<28} {row['followers']:.0f}")
    # Looking must not queue behind the collector.
    con.execute("PRAGMA busy_timeout=300")
    alerts(con, out.append)
    con.close()
    return "\n".join(out)


def health():
    print(health_text())


def sync(quiet=False):
    """My machine's side of the arrangement, run by the hourly task when it is
    on: videos up to the server, and the record, the dashboard, the report and
    the day's plan down to Drive, which is the copy that is off the server."""
    say = (lambda *a: None) if quiet else print
    try:
        say(f"{push(quiet=True)} video(s) on the server's record")
        import post_outbox
        box = post_outbox.where() if OUTBOX[0] else None
        if box is not None:
            keep = box.parent / "PriorLine Marketing Record"
            keep.mkdir(parents=True, exist_ok=True)
            (keep / f"marketing-{dt.date.today().isoformat()}.db").write_bytes(
                remote("GET", "backup", raw=True, timeout=180))
            for old in sorted(keep.glob("marketing-*.db"))[:-14]:
                old.unlink()
            for name, file in (("dashboard", "dashboard.html"), ("report", "report.md"),
                               ("content", "plan.md")):
                (keep / file).write_bytes(remote("GET", name, raw=True))
            notes = remote("GET", "state")["alerts"]
            f = box / "MARKETING NEEDS YOU.txt"
            if notes:
                f.write_text("\n\n".join(notes) + "\n", encoding="utf-8")
            elif f.exists():
                f.unlink()
            say(f"record, dashboard, report and plan copied to {keep}")
    except Exception as err:   # noqa: BLE001
        say(f"could not reach the server: {err}")
        return
    # Rendering spends voice credits, so it is only ever started by the
    # scheduled task (which runs this quietly) or by asking for it by name
    # with `marketing_produce.py work`. Running `collect` by hand to look at
    # numbers must never cost anything.
    if not quiet:
        return
    # The queue renders a day's videos on that day, which is too late to post
    # them (13 December 2026). marketing_daybefore.py makes them the day
    # before; QUEUE_RENDERS turns this back on.
    if not os.environ.get("QUEUE_RENDERS"):
        return
    try:
        import marketing_produce
        marketing_produce.work(say=lambda *a: None)
    except Exception as err:   # noqa: BLE001
        try:
            (CACHE / "render-error.txt").write_text(f"{stamp()} {err}\n", encoding="utf-8")
        except OSError:
            pass


def claims():
    """Videos already made whose words quote the elite hit rate without how
    many picks it is on or what the prices needed. Those must not be posted
    as they are: the caption beside each is right, the voice is not."""
    con = db()
    bad = [a for a in con.execute("SELECT * FROM assets ORDER BY made_at") if unfit(a["script"])]
    for a in bad:
        print(f"{'POSTED ' if a['reel_id'] else 'not posted'}  {folder(a['path'])}/{leaf(a['path'])}")
    print(f"{len(bad)} video(s) give a hit rate without what the prices needed. Render "
          "those again before posting them.")
    con.close()
    return bad


def schedule():
    """The hourly task on this machine. Printed, not run, so I can see it.
    No inner quotes: PowerShell mangles them, and neither path has a space."""
    exe = Path(sys.executable).with_name("pythonw.exe")
    exe = exe if exe.exists() else Path(sys.executable)
    cmd = f"{exe} {Path(__file__).resolve()} collect --quiet"
    if " " in cmd.replace(" collect --quiet", "").replace(f"{exe} ", "", 1) or " " in str(exe):
        print("one of these paths has a space in it, so the task needs making by hand "
              "in Task Scheduler:")
    print('schtasks /Create /F /SC HOURLY /TN "PriorLine marketing collect" /TR "' + cmd + '"')


def selftest():
    import tempfile
    import marketing_strategy as strategy
    global REPORTS
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        global HOME
        OFFLINE[0] = True
        DB[0] = tmp / "t.db"
        TOKEN[0] = tmp / "none.json"
        HOME = tmp
        day = dt.date.today().isoformat()
        OUTBOX[0] = False
        (tmp / f"{day}-test").mkdir()
        mp4 = tmp / f"{day}-test" / "video-01-test-player.mp4"
        mp4.write_bytes(b"")
        parts = ["Test Player, on Sunday! The book says 3.5 catches. Over, or under? Let's break it down.",
                 "First up. Player gets 20 percent of the targets.",
                 "The case against. The defence allows the fewest catches. We still like the over.",
                 "So here's the play. Our number is 4.4, the line is 3.5. We're going over 3.5 catches!",
                 "Every pick, graded in public, win or lose, at prior line dot I O."]
        aid = register(mp4, {"format": "pick", "script": " ".join(parts), "parts": parts,
                             "player": "Test Player", "seconds": 50, "voice": "x", "against": 1,
                             "game": "Bears at Lions", "arms": {"caption": "short", "cta": "record"}})
        cap = mp4.with_name("video-01-test-player-caption.txt").read_text(encoding="utf-8")
        assert aid and cap.startswith("Test Player over 3.5 catches."), cap
        assert " I " not in cap and "!" not in cap and LEGAL in cap and "fewest catches" in cap
        con = db()
        # A post with an edited caption, found by player and date and then kept.
        con.execute("INSERT INTO media (media_id, permalink, kind, posted_at, caption, first_seen) "
                    "VALUES ('m1', 'https://www.instagram.com/reel/abc/', 'REELS', ?, "
                    "'Test Player goes over. My own words.', ?)",
                    (stamp(now() + dt.timedelta(hours=1)), stamp()))
        m = con.execute("SELECT * FROM media WHERE media_id = 'm1'").fetchone()
        assert match(con, m) == aid
        con.execute("UPDATE media SET caption = 'changed again' WHERE media_id = 'm1'")
        m = con.execute("SELECT * FROM media WHERE media_id = 'm1'").fetchone()
        assert match(con, m) == aid and m["matched_by"] == "player and date"
        con.commit()
        # Two videos that could both be the post: neither is taken.
        for n in (2, 3):
            f = tmp / f"{day}-test{n}"
            f.mkdir()
            (f / "video-01-other-player.mp4").write_bytes(b"")
            register(f / "video-01-other-player.mp4",
                     {"format": "pick", "script": f"Other Player {n}", "player": "Other Player",
                      "seconds": 40, "voice": "x"})
        con.execute("INSERT INTO media (media_id, permalink, kind, posted_at, caption, first_seen) "
                    "VALUES ('m2', 'https://www.instagram.com/reel/def/', 'REELS', ?, "
                    "'Other Player under', ?)", (stamp(now() + dt.timedelta(hours=1)), stamp()))
        m = con.execute("SELECT * FROM media WHERE media_id = 'm2'").fetchone()
        assert match(con, m) is None
        assert len(json.loads(con.execute("SELECT candidates FROM media WHERE media_id = 'm2'"
                                          ).fetchone()[0])) == 2
        # Numbers once at each age.
        posted = stamp(now() - dt.timedelta(hours=30))
        assert bucket_for(0.5) == 0 and bucket_for(30) == 24 and bucket_for(9999) == 720
        assert due(con, "m1", 30)
        snapshot(con, "m1", aid, posted, {"views": 1000, "reach": 800, "avg_watch_seconds": 25}, "t")
        assert not due(con, "m1", 30) and due(con, "m1", 80)
        con.commit()
        # A failure that passes is retried; a refusal is not.
        calls = []

        def fake(req, timeout=0):
            calls.append(1)
            if len(calls) < 3:
                raise urllib.error.URLError("down")
            raise urllib.error.HTTPError(req.full_url, 400, "no", {}, __import__("io").BytesIO(
                b'{"error": {"code": 10, "message": "no permission"}}'))
        real, urllib.request.urlopen, WAIT[0] = urllib.request.urlopen, fake, 0.0
        try:
            graph("x", "EAAtest")
            raise AssertionError("should have been refused")
        except Refused as r:
            assert r.code == 10 and len(calls) == 3
        finally:
            urllib.request.urlopen = real
        assert allowance({"x-business-use-case-usage":
                          '{"1": [{"call_count": 12, "total_time": 85}]}'}) == 85
        assert collect(quiet=True) and noted(db(), "api") == "no token saved"
        con.close()
        REPORTS = tmp
        strategy.REPORTS = tmp
        strategy.selftest(tmp)
        import marketing_content
        marketing_content.selftest(tmp)
        import marketing_research
        marketing_research.selftest(tmp)
        import marketing_produce
        marketing_produce.selftest(tmp)
        # Looking never renders. Only the scheduled, quiet run does.
        import marketing_produce
        started = []
        real = (marketing_produce.work, globals()["server"], globals()["remote"], globals()["push"])
        marketing_produce.work = lambda **k: started.append(1)
        os.environ["QUEUE_RENDERS"] = "1"
        globals()["server"] = lambda: {"api": "x", "key": "y"}
        globals()["remote"] = lambda *a, **k: {"alerts": []}
        globals()["push"] = lambda **k: 0
        try:
            sync(quiet=False)
            assert started == [], "a manual collect started a render"
            sync(quiet=True)
            assert started == [1]
        finally:
            marketing_produce.work, globals()["server"], globals()["remote"], globals()["push"] = real
        import marketing_run
        marketing_run.selftest()
        import post_outbox
        (tmp / "ob").mkdir()
        post_outbox.selftest(tmp / "ob")
        # Settings: a real key changes, a wrong one is refused, a broken file is survived.
        assert configure("production.max_videos_per_day", "3") == 3
        assert config()["production"]["max_videos_per_day"] == 3
        assert configure("production.render_hours", "9,22") == [9, 22]
        for key, value in (("production.max_vidoes", 9), ("production.render_hours", "8"),
                           ("production.render_hours", "22,8"), ("production.formats", "pick,nope"),
                           ("production.max_videos_per_day", -1), ("production.max_videos_per_day", "x"),
                           ("production.experiment_share", 1.5), ("research.weekly_model", "gpt"),
                           ("production.voice_providers", ""), ("stop", "maybe"),
                           ("production", "x")):
            try:
                configure(key, value)
                raise AssertionError(f"{key} = {value!r} was accepted")
            except SystemExit:
                pass
        assert config()["production"]["render_hours"] == [9, 22]
        # A video is stamped in UTC and says so; an old stamp without a zone
        # is read as this machine's own time and comes out the same instant.
        assert made_now().endswith("+00:00")
        local = dt.datetime(2026, 11, 29, 20, 0, 0)
        assert as_utc(local.isoformat()) == local.astimezone(dt.timezone.utc).replace(tzinfo=None)
        assert as_utc("2026-11-30T01:00:00+00:00") == dt.datetime(2026, 11, 30, 1, 0, 0)
        con = db()
        assert not con.execute("SELECT 1 FROM assets WHERE made_at NOT LIKE '%+%'").fetchone()
        # The same decision written down on two machines is one decision.
        import marketing_strategy as strategy
        v = strategy.version(con)
        for at in ("2026-11-29T10:00:00", "2026-11-29T15:00:00"):
            con.execute("INSERT INTO decisions (at, variable, old, new, reason, uid) VALUES "
                        "(?, 'caption', 'detail', 'short', 'by instruction', ?)",
                        (at, decision_uid("caption", "detail", "short", "by instruction")))
        same_decisions(con)
        con.commit()
        assert strategy.version(con) == v + 1
        assert con.execute("SELECT COUNT(*) FROM decisions WHERE reason = 'by instruction'"
                           ).fetchone()[0] == 2       # both kept, one marked as the copy
        con.close()
        (HOME / "config.json").write_text("{not json", encoding="utf-8")
        assert config()["production"]["max_videos_per_day"] == 4
        (HOME / "config.json").unlink()
        # History from another copy is added once and never overwrites.
        con = db()
        was = counts(con)
        hist = {name: [dict(r) for r in con.execute(f"SELECT * FROM {name}")] for name in HISTORY}
        con.close()
        hist["snapshots"].append({"media_id": "m1", "taken_at": "2020-01-01T00:00:00",
                                  "views": 5.0, "bucket": 1, "hours_live": 1.2})
        hist["media"][0] = dict(hist["media"][0], caption="an older copy's words")
        got = absorb(hist)
        assert got["added"]["snapshots"] == 1 and got["added"]["media"] == 0
        assert got["now"]["snapshots"] == was["snapshots"] + 1
        assert absorb(hist)["added"]["snapshots"] == 0
        con = db()
        assert con.execute("SELECT caption FROM media WHERE media_id = ?",
                           (hist["media"][0]["media_id"],)).fetchone()[0] != "an older copy's words"
        # A backup opens again and holds what the record held.
        full = counts(con)
        con.close()
        src, copy = sqlite3.connect(DB[0]), sqlite3.connect(tmp / "copy.db")
        src.backup(copy)
        src.close()
        copy.close()
        live, DB[0] = DB[0], tmp / "copy.db"
        assert counts() == full
        DB[0] = live
        # Videos made on one machine are taken into another's record once.
        con = db()
        rows = [{c: a[c] for c in ASSET_COLS} for a in con.execute("SELECT * FROM assets")]
        n = con.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        con.close()
        assert store(rows) == n and store(rows) == n
        con = db()
        assert con.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == n
        assert con.execute("SELECT reel_id FROM assets WHERE id = ?", (aid,)).fetchone()[0] == "m1"
        con.close()
        assert leaf("C:\\a\\2026-11-26-x\\video-01.mp4") == "video-01.mp4"
        assert folder("C:\\a\\2026-11-26-x\\video-01.mp4") == "2026-11-26-x"
        assert folder_day("/m/2026-11-26-x/video-01.mp4") == dt.date(2026, 11, 26)
    print("\nselftest passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("backfill", "captions", "list", "pull", "selftest", "health", "renew",
                 "unmatched", "backup", "schedule", "claims"):
        sub.add_parser(name)
    p = sub.add_parser("push")
    p.add_argument("--all", action="store_true", help="send everything, not only what is new")
    p = sub.add_parser("config")
    p.add_argument("action", nargs="?", choices=["show", "set"], default="show")
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p = sub.add_parser("collect")
    p.add_argument("--quiet", action="store_true")
    p = sub.add_parser("link")
    p.add_argument("asset")
    p.add_argument("url")
    p = sub.add_parser("import")
    p.add_argument("file")
    a = ap.parse_args()
    if a.cmd == "backfill":
        backfill()
    elif a.cmd == "captions":
        recaption()
    elif a.cmd == "list":
        for r in db().execute("SELECT * FROM assets ORDER BY made_at"):
            print(f"{r['id']}  {r['format']:<8} {(r['seconds'] or 0):>3.0f}s  "
                  f"{folder(r['path'])}/{leaf(r['path'])}"
                  + (f"  -> {r['reel_url']}" if r["reel_url"] else ""))
    elif a.cmd == "link":
        if server():
            print(remote("POST", "link", {"asset": a.asset, "url": a.url})["said"])
        else:
            print(link(a.asset, a.url))
    elif a.cmd == "push":
        push(everything=getattr(a, "all", False))
    elif a.cmd == "config":
        if a.action == "set":
            if server():
                print(remote("POST", "config", {"key": a.key, "value": a.value})["said"])
            else:
                print(f"{a.key} is now {configure(a.key, a.value)}")
        else:
            print(json.dumps(remote("GET", "config") if server() else config(), indent=1))
    elif a.cmd == "claims":
        claims()
    elif a.cmd == "import":
        read_csv(a.file)
    elif a.cmd in ("collect", "pull") and server():
        # The server reads Instagram now. From here this only keeps the two
        # ends in step: videos up, a copy of the record and the dashboard down.
        sync(getattr(a, "quiet", False))
    elif a.cmd in ("collect", "pull"):
        quiet = getattr(a, "quiet", False)
        try:
            auto_renew(quiet)
            collect(quiet)
        except Exception as err:   # noqa: BLE001
            # The hourly task has no screen. What went wrong is kept where the
            # dashboard and the outbox note will show it.
            con = db()
            note(con, "api", f"the collector failed: {err}")
            con.commit()
            alerts(con, (lambda *x: None) if quiet else print)
            if not quiet:
                raise
    elif a.cmd == "health":
        if server():
            print(remote("GET", "state")["text"])
        else:
            health()
    elif a.cmd == "renew":
        renew()
    elif a.cmd == "unmatched":
        if server():
            print(remote("GET", "state")["unmatched"])
        else:
            unmatched()
    elif a.cmd == "backup":
        backup()
    elif a.cmd == "schedule":
        schedule()
    elif a.cmd == "selftest":
        selftest()


if __name__ == "__main__":
    # marketing_strategy imports this file by name. Run as a script it must be
    # the same module, not a second copy with its own settings.
    sys.modules["marketing_intel"] = sys.modules["__main__"]
    main()
