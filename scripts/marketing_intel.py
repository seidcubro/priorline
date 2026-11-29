"""What the marketing has made, how it did, and what that says to try next.

Posting stays by hand. This is everything around the post: a record of every
video and what went into it, the numbers Instagram reports for each one after I
post it, a register of experiments, and a weekly report that says what it can
and cannot conclude yet.

It keeps its own small database beside the videos (marketing/.cache/marketing.db)
because the videos are made on my machine, not on the server, and none of this
may ever reach the prediction models.

    python scripts/marketing_intel.py backfill          record videos already made
    python scripts/marketing_intel.py captions          write every caption again
    python scripts/marketing_intel.py list              what is on file
    python scripts/marketing_intel.py link ASSET URL    tie a posted reel to its video
    python scripts/marketing_intel.py pull              read Instagram's numbers
    python scripts/marketing_intel.py import FILE.csv   or type them in by hand
    python scripts/marketing_intel.py experiment ...    add / list / close
    python scripts/marketing_intel.py report            the weekly read
    python scripts/marketing_intel.py selftest

Instagram: `pull` needs a professional account, a Meta developer app, and a
long-lived token that can read insights (instagram_business_basic and
instagram_business_manage_insights with Instagram Login, or instagram_basic and
instagram_manage_insights through a Facebook Page). Save them
on my machine only, in marketing/.cache/instagram.json:

    {"token": "...", "ig_user_id": "..."}

Until then `import` takes the same numbers typed from the Insights screen. A
CSV with a header row: asset (id, file name or reel URL), then any of views,
reach, likes, comments, shares, saves, avg_watch_seconds, total_watch_seconds,
profile_visits, link_clicks.

A reel is matched to its video by the first words of the caption this writes
beside each video, so post with that caption, or use `link`.

The report never calls a difference real on fewer than MIN_ARM posts an arm,
and says so where it is short. Six reels cannot tell me what works.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import re
import sqlite3
import statistics
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "marketing" / ".cache"
POSTS = ROOT / "marketing" / "social" / "posts"
REPORTS = ROOT / "marketing" / "reports"
DB = [CACHE / "marketing.db"]
GRAPH = "https://graph.facebook.com/v21.0"
MIN_ARM = 8
LEGAL = "21+. Projections, not betting advice. Gambling problem? Call 1-800-GAMBLER."
# Asked for one at a time, because which of these exist depends on the API
# version and the kind of post, and one refusal must not lose the rest.
METRICS = {"views": "views", "reach": "reach", "likes": "likes", "comments": "comments",
           "shares": "shares", "saved": "saves", "total_interactions": "interactions",
           "ig_reels_avg_watch_time": "avg_watch_seconds",
           "ig_reels_video_view_total_time": "total_watch_seconds"}
FIELDS = ["views", "reach", "likes", "comments", "shares", "saves", "interactions",
          "avg_watch_seconds", "total_watch_seconds", "profile_visits", "link_clicks"]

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
"""
# Where the first ideas came from is written down, so an idea is never
# mistaken for a result. Every one of these is untested on my own account.
SEED = [
    ("hook", ["result first", "question first"], "A reel that opens on the result or the "
     "most striking number keeps more viewers past three seconds than one that opens on "
     "a question.", "avg_watch_seconds / seconds"),
    ("length", ["full", "short"], "A cut of about 30 seconds is watched through more "
     "often than one of about 55, and sends at least as many people to the profile.",
     "avg_watch_seconds / seconds, profile_visits"),
    ("format", ["pick", "called", "receipt", "best"], "Receipts and called-it reels are "
     "shared more than pick reels; pick reels get more profile visits.",
     "shares / reach, profile_visits / reach"),
]


def db():
    DB[0].parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB[0])
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if not con.execute("SELECT 1 FROM experiments LIMIT 1").fetchone():
        now = dt.datetime.now().isoformat(timespec="seconds")
        for variable, arms, hyp, measure in SEED:
            con.execute("INSERT INTO experiments (opened, variable, arms, hypothesis, measure) "
                        "VALUES (?, ?, ?, ?, ?)", (now, variable, json.dumps(arms), hyp, measure))
        con.execute("INSERT INTO findings (noted, kind, statement, evidence, confidence, source) "
                    "VALUES (?, 'rule', ?, ?, 'held by choice, not by data', 'me')",
                    (now, "A video says the numbers that matter most to the pick, whichever "
                     "way they point. A number against the pick is said as the case against.",
                     "A company selling statistical honesty cannot hide the contrary stat."))
        con.commit()
    return con


def norm(text):
    return re.sub(r"[^a-z0-9 ]", "", str(text or "").lower())[:60].strip()


# What the voice says to carry a viewer from one scene to the next. None of
# it belongs in a caption someone reads.
LEADS = ("First up. ", "Now, why. ", "Now check this out. ", "And here's the big one. ",
         "And the big one. ", "Start here. ", "And get this. ", "So here's the play. ")
FILLER = (" Let's break it down.", " Over, or under?", " Here's both sides.",
          " Here's the receipt, and here's why.", " Here's why.", " Here they are.")
MINE = [(r"\b[Ww]e're\b", "I'm"), (r"\b[Ww]e've\b", "I've"), (r"\b[Ww]e are\b", "I am"),
        (r"\b[Ww]e were\b", "I was"), (r"\b[Ww]e\b", "I"), (r"\bOur\b", "My"),
        (r"\bour\b", "my")]


def written(say):
    """A spoken line as it should read: no lead-in, no shouting, and in my own
    voice, which is how every other caption on the account is written."""
    say = re.sub(r"\s*Every pick, graded in public.*$", "", say.strip(), flags=re.S)
    for lead in LEADS:
        if say.startswith(lead):
            say = say[len(lead):]
    for words in FILLER:
        say = say.replace(words, "")
    say = say.replace("!", ".").replace(" percent", "%")
    for old, new in MINE:
        say = re.sub(old, new, say)
    say = say.strip()
    return say[:1].upper() + say[1:]


def caption(meta):
    """The caption to post with that video: the call, then every number the
    video gives for and against it, in the order it gives them.

    It is also how the reel is found again, so the first line has to belong
    to this video and no other.
    """
    parts = [p.strip() for p in (meta.get("parts") or [meta["script"]]) if p and p.strip()]
    body = [written(p) for p in parts]
    if meta["format"] == "pick" and len(parts) > 2:
        call = re.search(r"We're going (.+?)[!.]$", parts[-2] if "graded in public" in parts[-1]
                         else parts[-1])
        if call:
            # "Josh Allen under 1.5 touchdown passes." and then the reasons.
            body[0] = f"{parts[0].split(',')[0]} {call.group(1)}."
            at = len(parts) - (2 if "graded in public" in parts[-1] else 1)
            body[at] = re.sub(r"\s*I'm going .+$", "", body[at])
    body = [b for b in body if b]
    teams = [re.sub(r"\W", "", t) for t in str(meta.get("game") or "").split(" at ")]
    tags = " ".join(["#" + t for t in teams if t and len(teams) == 2]
                    + ["#NFLProps", "#PlayerProps"])
    return "\n\n".join(body + [
        "Every pick is graded in public, win or lose. Full board and the whole record "
        "at priorline.io (link in bio).", LEGAL, tags])


def recaption():
    """Write the caption again for every video on file, from the script kept
    beside it. Nothing is rendered and no numbers are touched."""
    con, n = db(), 0
    for a in con.execute("SELECT * FROM assets").fetchall():
        mp4 = Path(a["path"])
        txt = mp4.with_suffix(".txt")
        if not txt.exists():
            continue
        parts = re.split(r"\n\s*\n", txt.read_text(encoding="utf-8").strip())
        cap = caption({**dict(a), "parts": parts})
        con.execute("UPDATE assets SET caption = ? WHERE id = ?", (cap, a["id"]))
        mp4.with_name(mp4.stem + "-caption.txt").write_text(cap + "\n", encoding="utf-8")
        n += 1
    con.commit()
    con.close()
    print(f"{n} caption(s) written")


def register(path, meta):
    """Called by the video builder for every video it writes. Never raises: a
    failure here must not cost a rendered video."""
    try:
        path = Path(path)
        script = meta["script"]
        m = {"format": meta.get("format", "pick"), "objective": meta.get("objective", ""),
             "player": meta.get("player"), "team": meta.get("team"), "game": meta.get("game"),
             "market": meta.get("market"), "side": meta.get("side"), "tier": meta.get("tier"),
             "script": script, "seconds": meta.get("seconds"),
             "scenes": json.dumps(meta.get("scenes", [])),
             "evidence": json.dumps(meta.get("evidence", [])),
             "against": int(meta.get("against", 0)), "voice": meta.get("voice"),
             "music": int(bool(meta.get("music"))), "variants": json.dumps(meta.get("variants", {})),
             "result": meta.get("result")}
        m["hook"] = re.split(r"(?<=[.!?])\s", script.strip())[0]
        m["words"] = len(script.split())
        m["voice_chars"] = len(script) if meta.get("voice") else 0
        m["caption"] = caption({**m, "parts": meta.get("parts")})
        aid = hashlib.sha1(f"{path.name}|{script}".encode()).hexdigest()[:10]
        con = db()
        cols = ["id", "made_at", "path"] + list(m)
        con.execute(f"INSERT OR REPLACE INTO assets ({', '.join(cols)}) VALUES "
                    f"({', '.join('?' * len(cols))})",
                    [aid, dt.datetime.now().isoformat(timespec="seconds"), str(path)] + list(m.values()))
        con.commit()
        con.close()
        path.with_name(path.stem + "-caption.txt").write_text(m["caption"] + "\n", encoding="utf-8")
        return aid
    except Exception as err:   # noqa: BLE001
        print(f"  not recorded for the marketing report: {err}")
        return None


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


def find(con, key):
    key = str(key).strip()
    row = con.execute("SELECT * FROM assets WHERE id = ? OR reel_url = ? OR path LIKE ?",
                      (key, key, f"%{key}%")).fetchone()
    return row


def link(key, url):
    con = db()
    row = find(con, key)
    if not row:
        raise SystemExit(f"nothing on file matches {key}")
    con.execute("UPDATE assets SET reel_url = ?, posted_at = COALESCE(posted_at, ?) WHERE id = ?",
                (url, dt.datetime.now().isoformat(timespec="seconds"), row["id"]))
    con.commit()
    con.close()
    print(f"{row['id']} ({Path(row['path']).name}) is {url}")


def snapshot(con, asset, values, source, taken=None):
    taken = taken or dt.datetime.now()
    live = None
    if asset["posted_at"]:
        live = (taken - dt.datetime.fromisoformat(asset["posted_at"][:19])).total_seconds() / 3600
    con.execute(f"INSERT INTO snapshots (asset_id, taken_at, hours_live, source, "
                f"{', '.join(FIELDS)}) VALUES (?, ?, ?, ?, {', '.join('?' * len(FIELDS))})",
                [asset["id"], taken.isoformat(timespec="seconds"), live, source]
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
            snapshot(con, asset, vals, "typed in")
            done += 1
    con.commit()
    con.close()
    print(f"{done} row(s) read")


def graph(path, token, **q):
    q["access_token"] = token
    # A token made with Instagram Login starts IG and is read from Instagram's
    # own host; one made through a Facebook Page starts EAA and uses Facebook's.
    host = "https://graph.instagram.com/v21.0" if token.startswith("IG") else GRAPH
    req = urllib.request.Request(f"{host}/{path}?{urllib.parse.urlencode(q)}",
                                 headers={"User-Agent": "priorline-marketing"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def pull():
    f = CACHE / "instagram.json"
    if not f.exists():
        raise SystemExit(f"no Instagram token yet. Save {{\"token\", \"ig_user_id\"}} in {f}, "
                         "or use `import` with numbers typed from the Insights screen.")
    cfg = json.loads(f.read_text(encoding="utf-8-sig"))
    con = db()
    media = graph(f"{cfg['ig_user_id']}/media", cfg["token"], limit=50,
                  fields="id,caption,media_product_type,permalink,timestamp").get("data", [])
    by_caption = {norm(a["caption"]): a for a in con.execute("SELECT * FROM assets")}
    read = 0
    for m in media:
        asset = con.execute("SELECT * FROM assets WHERE reel_id = ? OR reel_url = ?",
                            (m["id"], m.get("permalink"))).fetchone() \
            or by_caption.get(norm(m.get("caption")))
        if not asset:
            continue
        con.execute("UPDATE assets SET reel_id = ?, reel_url = ?, posted_at = ? WHERE id = ?",
                    (m["id"], m.get("permalink"), m["timestamp"][:19], asset["id"]))
        asset = con.execute("SELECT * FROM assets WHERE id = ?", (asset["id"],)).fetchone()
        vals, missing = {}, []
        for metric, name in METRICS.items():
            try:
                d = graph(f"{m['id']}/insights", cfg["token"], metric=metric)["data"]
                v = d[0].get("values", [{}])[0].get("value") if d else None
                if v is None and d:
                    v = d[0].get("total_value", {}).get("value")
                # Watch times come back in milliseconds.
                vals[name] = v / 1000 if v is not None and "watch" in name else v
            except (urllib.error.HTTPError, KeyError, IndexError):
                missing.append(metric)
        snapshot(con, asset, vals, "instagram")
        read += 1
        if missing:
            print(f"  {Path(asset['path']).name}: Instagram would not give {', '.join(missing)}")
    con.commit()
    print(f"{read} of {len(media)} recent posts matched a video and were read")


def latest(con):
    """Each posted video with its most recent numbers."""
    return con.execute("""
        SELECT a.*, s.* FROM assets a JOIN snapshots s ON s.asset_id = a.id
        WHERE s.taken_at = (SELECT MAX(taken_at) FROM snapshots WHERE asset_id = a.id)
    """).fetchall()


def rate(rows, top, bottom):
    vals = [r[top] / r[bottom] for r in rows if r[top] is not None and r[bottom]]
    return (statistics.median(vals), len(vals)) if vals else (None, 0)


def report():
    con = db()
    made = con.execute("SELECT * FROM assets ORDER BY made_at").fetchall()
    rows = latest(con)
    out = [f"# Marketing read, {dt.date.today().isoformat()}", ""]
    out.append(f"{len(made)} videos made, {sum(1 for a in made if a['reel_url'])} tied to a "
               f"posted reel, {len(rows)} with numbers.")
    chars = sum(a["voice_chars"] or 0 for a in made)
    out.append(f"Voice used: about {chars:,} characters.")
    out += ["", "## What was made", "", "| Format | Videos | Median seconds | With a case against |",
            "|---|---|---|---|"]
    for fmt in sorted({a["format"] for a in made}):
        g = [a for a in made if a["format"] == fmt]
        secs = [a["seconds"] for a in g if a["seconds"]]
        out.append(f"| {fmt} | {len(g)} | {statistics.median(secs):.0f} | "
                   f"{sum(1 for a in g if a['against'])} |" if secs else f"| {fmt} | {len(g)} | - | - |")
    out += ["", "## How it did", ""]
    if not rows:
        out.append("Nothing posted has numbers yet. Run `pull` once the Instagram token is "
                   "saved, or `import` a CSV typed from the Insights screen.")
    else:
        out += ["| Cut by | Arm | Posts | Watched through | Shares per 1,000 reached | "
                "Profile visits per 1,000 reached |", "|---|---|---|---|---|---|"]
        cuts = {"format": lambda r: r["format"],
                "length": lambda r: "short" if (r["seconds"] or 99) < 40 else "full",
                "case against": lambda r: "said" if r["against"] else "none"}
        for name, key in cuts.items():
            for arm in sorted({key(r) for r in rows}):
                g = [r for r in rows if key(r) == arm]
                w, _ = rate(g, "avg_watch_seconds", "seconds")
                s, _ = rate(g, "shares", "reach")
                v, _ = rate(g, "profile_visits", "reach")
                few = " (too few to read)" if len(g) < MIN_ARM else ""
                out.append(f"| {name} | {arm}{few} | {len(g)} | "
                           f"{'-' if w is None else f'{w:.0%}'} | "
                           f"{'-' if s is None else f'{1000 * s:.1f}'} | "
                           f"{'-' if v is None else f'{1000 * v:.1f}'} |")
        out += ["", f"An arm with fewer than {MIN_ARM} posts is shown and not compared. Medians, "
                "because one reel that travels would otherwise be the whole average. Views are "
                "not on this table on purpose: a pick on a famous player is seen more whatever "
                "the video does."]
    out += ["", "## Experiments", ""]
    for e in con.execute("SELECT * FROM experiments ORDER BY id"):
        out.append(f"- **{e['variable']}** ({e['status']}): {e['hypothesis']} "
                   f"Arms: {', '.join(json.loads(e['arms']))}. Read on: {e['measure']}."
                   + (f" Verdict: {e['verdict']}" if e["verdict"] else ""))
    out += ["", "## What is held to be true", ""]
    for f in con.execute("SELECT * FROM findings ORDER BY id"):
        out.append(f"- {f['statement']} ({f['confidence']}; {f['source']})")
    con.close()
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"{dt.date.today().isoformat()}.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out))
    print(f"\nwritten to {path}")


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        DB[0] = Path(tmp) / "t.db"
        mp4 = Path(tmp) / "video-01-test-player.mp4"
        mp4.write_bytes(b"")
        aid = register(mp4, {"format": "pick", "script": "Test Player, on Sunday! Over, or under?",
                             "player": "Test Player", "seconds": 50, "voice": "x", "against": 1})
        assert aid and mp4.with_name("video-01-test-player-caption.txt").exists()
        link(aid, "https://instagram.com/reel/abc")
        f = Path(tmp) / "n.csv"
        f.write_text("asset,views,reach,shares,avg_watch_seconds,profile_visits\n"
                     f"{aid},1000,800,8,25,12\nnobody,1,1,1,1,1\n", encoding="utf-8")
        read_csv(f)
        con = db()
        rows = latest(con)
        assert len(rows) == 1 and rows[0]["views"] == 1000
        assert rate(rows, "avg_watch_seconds", "seconds") == (0.5, 1)
        assert norm("Didn't think Saquon!") == "didnt think saquon"
        con.close()
        global REPORTS
        REPORTS = Path(tmp)
        report()
    print("\nselftest passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("backfill", "captions", "list", "pull", "report", "selftest"):
        sub.add_parser(name)
    p = sub.add_parser("link")
    p.add_argument("asset")
    p.add_argument("url")
    p = sub.add_parser("import")
    p.add_argument("file")
    p = sub.add_parser("experiment")
    p.add_argument("action", choices=["add", "list", "close"])
    p.add_argument("--variable")
    p.add_argument("--arms", help="comma separated")
    p.add_argument("--hypothesis")
    p.add_argument("--measure", default="")
    p.add_argument("--id", type=int)
    p.add_argument("--verdict")
    a = ap.parse_args()
    if a.cmd == "backfill":
        backfill()
    elif a.cmd == "captions":
        recaption()
    elif a.cmd == "list":
        for r in db().execute("SELECT * FROM assets ORDER BY made_at"):
            print(f"{r['id']}  {r['format']:<8} {(r['seconds'] or 0):>3.0f}s  "
                  f"{Path(r['path']).parent.name}/{Path(r['path']).name}"
                  + (f"  -> {r['reel_url']}" if r["reel_url"] else ""))
    elif a.cmd == "link":
        link(a.asset, a.url)
    elif a.cmd == "import":
        read_csv(a.file)
    elif a.cmd == "pull":
        pull()
    elif a.cmd == "report":
        report()
    elif a.cmd == "selftest":
        selftest()
    elif a.cmd == "experiment":
        con = db()
        now = dt.datetime.now().isoformat(timespec="seconds")
        if a.action == "add":
            con.execute("INSERT INTO experiments (opened, variable, arms, hypothesis, measure) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (now, a.variable, json.dumps([x.strip() for x in a.arms.split(",")]),
                         a.hypothesis, a.measure))
        elif a.action == "close":
            con.execute("UPDATE experiments SET status = 'closed', closed = ?, verdict = ? "
                        "WHERE id = ?", (now, a.verdict, a.id))
        con.commit()
        for e in con.execute("SELECT * FROM experiments ORDER BY id"):
            print(f"{e['id']}  {e['status']:<6} {e['variable']}: {e['hypothesis']}")


if __name__ == "__main__":
    sys.exit(main())
