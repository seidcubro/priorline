"""Tomorrow's posts, made tonight, so they are in Drive by midnight.

    python scripts/marketing_nightly.py                 for tomorrow
    python scripts/marketing_nightly.py --day 2026-12-10
    python scripts/marketing_nightly.py --dry           say what it would make

For the day it is given, off the board as it stands:

  1. a card of up to five picks from that day's games: slides for Instagram,
     x-card.png, and a caption for Instagram, for X, and an X thread
  2. a story video for each of the two best-known picks on that card
  3. a story video of one pick that came in since the last run, if there is one

Each lands in the Drive outbox under that day, with its captions, and the
day's DAILY-BRIEF.md is written again. The voice is held to the day's limit by
build_reel.py, so a night that cannot afford a video gets the card alone.
A day with no games gets only the third. Nothing is posted: that is mine.

It runs from a scheduled task on my machine at nine at night. What it did is
in marketing/.cache/nightly.log.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

import build_posts as bp
import marketing_intel as intel

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
LOG = intel.CACHE / "nightly.log"
VIDEOS = 2               # story videos of picks, a night
LOOK_BACK = 6            # days of posted picks searched for one that came in


def say(text):
    line = f"[{dt.datetime.now().isoformat(timespec='seconds')}] {text}"
    print(line)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def run(args, dry):
    say("  " + " ".join(str(a) for a in args[1:]))
    if dry:
        return True
    got = subprocess.run([sys.executable] + [str(a) for a in args], cwd=str(ROOT),
                         capture_output=True, text=True, timeout=2400)
    if got.returncode:
        tail = (got.stderr or got.stdout or "").strip().splitlines()
        say("    failed: " + (tail[-1] if tail else "it said nothing"))
    return got.returncode == 0


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def came_in(day):
    """The best-known posted pick of the last few days that came in and has
    no video of it yet."""
    best = None
    for f in sorted(intel.POSTS.glob("*/posted.json")):
        try:
            made = dt.date.fromisoformat(f.parent.name[:10])
        except ValueError:
            continue
        if not 0 <= (day - made).days <= LOOK_BACK:
            continue
        for p in json.loads(f.read_text(encoding="utf-8")).get("picks") or []:
            kick = dt.datetime.fromisoformat(p["kickoff"])
            if kick.date() >= day or list(intel.POSTS.glob(f"*called*{slug(p['player_name'])}*/*.mp4")):
                continue
            p = bp.grade(bp.API, dict(p))
            if p.get("hit") and on_record(p) and (best is None or (p.get("star") or 0) > (best.get("star") or 0)):
                best = p
    return best


def on_record(p):
    """Whether the graded record holds this same call and has it as right. A
    pick posted early is not always the one the record ends with: the line
    and even the side can change before kickoff, and the record is what the
    site shows."""
    day = dt.date.fromisoformat(p["kickoff"][:10])
    for h in bp.get(bp.API, f"players/{p['player_id']}/edge_history", limit=40)["history"]:
        if (h["market_code"] == p["market_code"] and h.get("hit") is not None
                and abs((dt.date.fromisoformat(str(h["game_date"])[:10]) - day).days) <= 1):
            return bool(h["hit"]) and h["recommended_side"] == p["side"]
    return False


def stories(day):
    """The picks worth a video: that day's top two tiers, best known first,
    and only where his last ten games back the pick six times or more. A
    story told from a count that argues the other way is not an advertisement."""
    rows = bp.board(bp.API, lambda e: bp.kick(e).date() == day, tiers=("elite", "strong"))
    rows = sorted(rows, key=lambda e: -(bp.fame(e) or 0))[:8]
    out = []
    for p in bp.hydrate(bp.API, rows, len(rows)):
        on = sum(1 for v in p["form"] if bp.on_side(p, v))
        if len(p["form"]) >= 6 and on * 10 >= 6 * len(p["form"]):
            out.append(p)
    return out[:VIDEOS]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", help="YYYY-MM-DD, Eastern. Tomorrow if not given")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.day) if a.day else dt.datetime.now(bp.ET).date() + dt.timedelta(days=1)
    say(f"posts for {day:%A} {day}")
    card = intel.POSTS / f"{day}-slate"
    run([HERE / "build_posts.py", "slate", "--date", day, "--to-hour", 24, "--max", 5,
         "--name", card.name], a.dry)
    picks = []
    if (card / "posted.json").exists():
        picks = json.loads((card / "posted.json").read_text(encoding="utf-8"))["picks"]
        (card / "why.txt").write_text(f"the card for {day:%A}: the {len(picks)} highest-ranked picks of "
                                      f"that day's games\n", encoding="utf-8")
    else:
        say("  no card: the board has no top-tier picks for that day")
    for p in stories(day):
        out = intel.POSTS / f"{day}-reel-{slug(p['player_name'])}"
        say(f"  video: {p['player_name']} {p['side']} {p['line']:g} {p['market_code']}")
        if a.dry:
            continue
        out.mkdir(parents=True, exist_ok=True)
        (out / "posted.json").write_text(json.dumps({"picks": [p]}), encoding="utf-8")
        (out / "why.txt").write_text(f"the best-known pick of {day:%A} whose last ten games back it\n",
                                     encoding="utf-8")
        run([HERE / "build_reel.py", out, "--player", p["player_name"]], a.dry)
    try:
        won = came_in(day)
    except Exception as err:   # noqa: BLE001
        won, _ = None, say(f"  could not look for a pick that came in: {err}")
    if won and a.dry:
        say(f"  receipt: {won['player_name']} {won['side']} {won['line']:g}, finished with {won['actual']:g}")
    elif won:
        out = intel.POSTS / f"{day}-called-{slug(won['player_name'])}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "why.txt").write_text(f"a posted pick that came in: {won['player_name']} {won['side']} "
                                     f"{won['line']:g}, finished with {won['actual']:g}\n", encoding="utf-8")
        run([HERE / "build_reel.py", out, "--player", won["player_name"], "--called",
             f"{won['market_code']}:{won['player_id']}", "--since", won["kickoff"][:10]], a.dry)
    else:
        say("  no posted pick came in since the last video of one")
    if not a.dry:
        import post_outbox
        for f in sorted(intel.POSTS.glob(f"{day}-*")):
            if list(f.glob("*.mp4")) or list(f.glob("*.png")):   # a folder whose video was not made is not a post
                post_outbox.send(f)
    say("done")


if __name__ == "__main__":
    main()
