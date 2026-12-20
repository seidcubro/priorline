"""A day's posts, in Drive by noon the day before.

    python scripts/marketing_daybefore.py                 tomorrow and the day after
    python scripts/marketing_daybefore.py --day 2026-12-14
    python scripts/marketing_daybefore.py --dry           say what it would make

The rule (13 December 2026): the posts for a day are in Drive by noon the day
before, every day, named for the day and the player. So this runs every hour
on the server (deploy/run_posts.sh) and makes what is missing, for tomorrow
first and then the day after. The day after is made early on purpose: a
morning that fails then costs nothing, because that day is already there.

A day gets, off the board as it stands:

  - a card of up to five picks, when that day has games: slides and a caption
    for Instagram, a picture, a post and a thread for X
  - two story videos of picks from that day's games, or from the next games
    when the day has none, never a player who had one this week
  - a video of a pick that came in, one when there are picks and two when
    there are not, so a day with no games is still a day with posts

It never makes a video of a pick that lost. The site holds the whole record;
a post is there to bring someone to it.

In Drive:  PriorLine Outbox / December 14 / December 14, Matthew Stafford (video)
with the video, an Instagram folder and an X folder in each, and POST THESE.txt
for the day. Nothing is posted: that is mine. What it did is in
marketing/.cache/daybefore.log.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import build_posts as bp
import marketing_intel as intel
import post_outbox

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
LOG = intel.CACHE / "daybefore.log"
SEEN = intel.CACHE / "board"      # each morning's board, to find the picks that came in
VIDEOS = 2                        # story videos of picks, a day
WEEK = 6                          # days a player is left alone after a video of him


def say(text):
    line = f"[{dt.datetime.now().isoformat(timespec='seconds')}] {text}"
    print(line)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def run(args):
    say("  " + " ".join(str(a) for a in args[1:]))
    # The old outbox layout is not wanted for these: this file lays them out.
    got = subprocess.run([sys.executable] + [str(a) for a in args], cwd=str(ROOT), capture_output=True,
                         text=True, timeout=2400, env={**os.environ, "PRIORLINE_NO_OUTBOX": "1"})
    if got.returncode:
        tail = (got.stderr or got.stdout or "").strip().splitlines()
        say("    failed: " + (tail[-1] if tail else "it said nothing"))
    return got.returncode == 0


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def made(day, kind):
    """The folders of one kind already holding a finished video for that day."""
    return [f for f in intel.POSTS.glob(f"{day}-{kind}-*") if list(f.glob("*.mp4"))]


def used(day, name):
    """Whether he had a video in the week before that day, of any kind."""
    for f in intel.POSTS.glob(f"*{slug(name)}*"):
        try:
            when = dt.date.fromisoformat(f.name[:10])
        except ValueError:
            continue
        if abs((day - when).days) <= WEEK and list(f.glob("*.mp4")):
            return True
    return False


def remember(rows):
    """Keep today's top picks by game day, so a pick that comes in can be
    shown later even if no post was made of it."""
    SEEN.mkdir(parents=True, exist_ok=True)
    days = {}
    for e in rows:
        days.setdefault(bp.kick(e).date().isoformat(), []).append(
            {"player_name": e["player_name"], "player_id": e["player_id"], "market_code": e["market_code"],
             "line": e["line"], "side": e["recommended_side"], "kickoff": e["commence_time"],
             "star": bp.fame(e) or 0})
    for d, picks in days.items():
        (SEEN / f"{d}.json").write_text(json.dumps({"picks": picks}), encoding="utf-8")


def on_record(p):
    """Whether the graded record holds this same call and has it as right. The
    line and even the side can change before kickoff, and the record is what
    the site shows, so only a call the record has as right is a receipt."""
    day = dt.date.fromisoformat(p["kickoff"][:10])
    for h in bp.get(bp.API, f"players/{p['player_id']}/edge_history", limit=40)["history"]:
        if (h["market_code"] == p["market_code"] and h.get("hit") is not None
                and abs((dt.date.fromisoformat(str(h["game_date"])[:10]) - day).days) <= 1):
            # The record's own day for the game. A night game's kickoff is the next
            # day in UTC, and looking the pick up again by that date found nothing.
            return str(h["game_date"])[:10] if h["hit"] and h["recommended_side"] == p["side"] else ""
    return ""


def came_in(day, want):
    """Up to `want` picks from the last week's boards that came in, best known
    first, each a player with no video this week."""
    seen = {}
    for f in list(SEEN.glob("*.json")) + list(intel.POSTS.glob("*/posted.json")):
        try:
            picks = json.loads(f.read_text(encoding="utf-8")).get("picks") or []
        except (OSError, ValueError):
            continue
        for p in picks:
            when = dt.datetime.fromisoformat(p["kickoff"]).astimezone(bp.ET).date()
            if 0 < (day - when).days <= WEEK + 1:
                seen.setdefault((p["player_name"], p["market_code"]), p)
    out = []
    for p in sorted(seen.values(), key=lambda q: -(q.get("star") or 0)):
        if len(out) == want:
            break
        # A half-point line that came in ("over half a catch, he had one") is no advertisement.
        if p["line"] < 1 or used(day, p["player_name"]) or any(o["player_name"] == p["player_name"] for o in out):
            continue
        try:
            p = bp.grade(bp.API, dict(p))
            if p.get("hit") and on_record(p):
                out.append({**p, "game_date": on_record(p)})
        except Exception as err:   # noqa: BLE001
            say(f"    could not grade {p['player_name']}: {err}")
    return out


def stories(rows, day, want):
    """The picks worth a video, best known first. A touchdown-pass pick tells
    its own story against the matchup. Any other needs his last ten games to
    back it six times or more: a count that argues the other way is not an
    advertisement."""
    out = []
    rows = [e for e in sorted(rows, key=lambda e: -(bp.fame(e) or 0)) if not used(day, e["player_name"])]
    for p in bp.hydrate(bp.API, rows[:10], 10):
        on = sum(1 for v in p["form"] if bp.on_side(p, v))
        if p["market_code"] == "pass_td" or (len(p["form"]) >= 6 and on * 10 >= 6 * len(p["form"])):
            out.append(p)
    return out[:want]


def build(day, edges, dry):
    """Make whatever that day is still missing."""
    say(f"posts for {day:%A} {day}")
    ahead = sorted({bp.kick(e).date() for e in edges if bp.kick(e).date() >= day})
    game = ahead[0] if ahead else None
    rows = [e for e in edges if bp.kick(e).date() == game]
    card = intel.POSTS / f"{day}-slate"
    if game == day and not (card / "posted.json").exists():
        if dry:
            say("  card of picks")
        elif run([HERE / "build_posts.py", "slate", "--date", day, "--to-hour", 24, "--max", 5,
                  "--name", card.name]):
            (card / "title.txt").write_text("Top Picks (slides)", encoding="utf-8")
    need = VIDEOS - len(made(day, "reel")) if rows else 0
    for p in stories(rows, day, need) if need > 0 else []:
        say(f"  video: {p['player_name']} {p['side']} {p['line']:g} {p['market_code']}")
        if dry:
            continue
        out = intel.POSTS / f"{day}-reel-{slug(p['player_name'])}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "posted.json").write_text(json.dumps({"picks": [p]}), encoding="utf-8")
        (out / "title.txt").write_text(f"{p['player_name']} (video)", encoding="utf-8")
        run([HERE / "build_reel.py", out, "--player", p["player_name"]])
    need = (1 if rows else 2) - len(made(day, "called"))
    for p in came_in(day, need) if need > 0 else []:
        say(f"  came in: {p['player_name']} {p['side']} {p['line']:g}, finished with {p['actual']:g}")
        if dry:
            continue
        out = intel.POSTS / f"{day}-called-{slug(p['player_name'])}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "title.txt").write_text(f"{p['player_name']} Called It (video)", encoding="utf-8")
        run([HERE / "build_reel.py", out, "--player", p["player_name"], "--called",
             f"{p['market_code']}:{p['player_id']}", "--since", p.get("game_date") or p["kickoff"][:10]])


# What goes where in a post's Drive folder: (file name ends with, folder, name there).
PLACES = [("-x-caption.txt", "X", "post.txt"), ("x-caption.txt", "X", "post.txt"),
          ("x-thread.txt", "X", "thread.txt"), ("x-card.png", "X", "picture.png"),
          ("instagram-caption.txt", "Instagram", "caption.txt"), ("-caption.txt", "Instagram", "caption.txt")]


def deliver(day, box):
    """Copy that day's finished posts into Drive, laid out for posting. Returns
    how many posts the day's folder holds."""
    label = f"{day:%B} {day.day}"
    home = box / label
    posts = []
    for f in sorted(intel.POSTS.glob(f"{day}-*")):
        title = f / "title.txt"
        videos = [v for v in f.glob("*.mp4") if not v.stem.endswith("-draft") and not post_outbox.unfit(v)]
        if not title.exists() or not (videos or list(f.glob("ig-*.png"))):
            continue          # not one of these, or its video was not made
        out = home / f"{label}, {title.read_text(encoding='utf-8').strip()}"
        for g in sorted(f.iterdir()):
            if g.suffix == ".mp4" and g in videos:
                places = [("", "video.mp4")]      # one copy: it is the same video in both places
            elif g.name.startswith("ig-") and g.suffix == ".png":
                places = [("Instagram", g.name[3:])]
            else:
                places = [(where, name) for end, where, name in PLACES if g.name.endswith(end)][:1]
            for where, name in places:
                (out / where).mkdir(parents=True, exist_ok=True)
                to = out / where / name
                if not to.exists() or to.stat().st_size != g.stat().st_size:
                    shutil.copy2(g, to)
        posts.append(out.name)
    if posts:
        (home / "POST THESE.txt").write_text(
            f"{label}. {len(posts)} post(s), each with an Instagram folder and an X folder.\n\n"
            + "\n".join(f"  {i}. {p}" for i, p in enumerate(posts, 1))
            + "\n\nA video: post video.mp4 with Instagram/caption.txt, and again with X/post.txt. Slides: post them in\n"
              "order with caption.txt.\n"
              "On X, thread.txt is the card as a run of posts: the first goes with picture.png, each of the\n"
              "rest is a reply to the one before.\n", encoding="utf-8")
    return len(posts)


def selftest():
    import tempfile
    real = intel.POSTS
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        intel.POSTS = tmp / "posts"
        try:
            day = dt.date(2026, 12, 14)
            a = intel.POSTS / f"{day}-reel-test-player"
            a.mkdir(parents=True)
            for name in ("video-reel-test-player.mp4", "video-reel-test-player-caption.txt",
                         "video-reel-test-player-x-caption.txt", "video-reel-test-player.txt", "posted.json"):
                (a / name).write_text("x", encoding="utf-8")
            (a / "title.txt").write_text("Test Player (video)", encoding="utf-8")
            b = intel.POSTS / f"{day}-called-no-video"       # its video failed: not a post
            b.mkdir()
            (b / "title.txt").write_text("No Video Called It (video)", encoding="utf-8")
            c = intel.POSTS / f"{day}-auto-q1-lesson"        # the old queue's: not these
            c.mkdir()
            (c / "video.mp4").write_text("x", encoding="utf-8")
            assert deliver(day, tmp / "box") == 1
            out = tmp / "box" / "December 14" / "December 14, Test Player (video)"
            got = sorted(str(f.relative_to(out)).replace("\\", "/") for f in out.rglob("*") if f.is_file())
            assert got == ["Instagram/caption.txt", "X/post.txt", "video.mp4"], got
            assert (tmp / "box" / "December 14" / "POST THESE.txt").exists()
            assert used(day, "Test Player") and not used(day, "Someone Else")
            assert len(made(day, "reel")) == 1 and not made(day, "called")
        finally:
            intel.POSTS = real
    print("selftest passed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", help="YYYY-MM-DD, Eastern. Tomorrow and the day after if not given")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    today = dt.datetime.now(bp.ET).date()
    days = [dt.date.fromisoformat(a.day)] if a.day else [today + dt.timedelta(days=n) for n in (1, 2)]
    edges = [e for e in bp.get(bp.API, "edges", limit=500)["edges"] if e["edge_tier"] in ("elite", "strong")]
    if not a.dry:
        remember(edges)
    box = post_outbox.where()
    for day in days:
        try:
            build(day, edges, a.dry)
        except Exception as err:   # noqa: BLE001  one day failing must not cost the next
            say(f"  stopped: {err}")
        if not a.dry and box:
            n = deliver(day, box)
            say(f"  {n} post(s) in Drive for {day:%B} {day.day}" + ("" if n else ": NOTHING FOR THIS DAY YET"))
    say("done")


if __name__ == "__main__":
    main()
