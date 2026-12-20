"""One pick told as a thirty second story. A proof of concept, beside build_video.py.

build_video.py reads a report aloud: the line, his number, his team, the
defence, the pick. This tells a story with the same facts: the obvious case
first, then the turn, then what the price asks. One structure so far ("bait"):
it needs a pick whose matchup argues against it, because that is the bait.

    python scripts/build_reel.py marketing/social/posts/<folder> --player "Sam Darnold" --draft
    python scripts/build_reel.py marketing/social/posts/<folder> --player "Sam Darnold"

--draft is silent and free: the words are timed as if spoken at 190 a minute.
Without it the voice is ElevenLabs, said in one take so it flows, and the
cost goes in the spend ledger before the call is made.

Every figure is the post's own (posted.json). Nothing is typed, and no chart
draws a number the post does not hold: the league rank is a place on a
ladder, not 31 invented bars. The price and what it needs are on screen.

What it decided (structure, pace, scene count, voice settings, renderer
version) is written to the asset's `variants`, so the record can later say
which of those choices moved anything.
"""

from __future__ import annotations

import argparse
import hashlib
import datetime as dt
import json
import math
import random
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

import build_brand as bb
import build_posts as bp
import build_video as bv
import marketing_intel as intel
import post_art as art
import post_sound as snd

RENDERER = "reel-1"
W, H = 1080, 1920
OVER = 1.22                       # the ground is drawn this much bigger than the frame, to move in
RATE = snd.RATE
GOLD, PAPER, NIGHT = bb.rgb(bb.GOLD), (244, 240, 230), (7, 9, 11)
HEAVY, WIDE, SERIF = "Archivo-62-700", "Archivo-78-800", "Besley-900"
# Liam: young, energetic, made for this. The other videos use Chris, who is
# middle-aged and calm, and read this script like a list.
VOICE_ID = "TX3LPaxmHKxFdv7VOQHJ"
# The expressive model, at its loosest setting. The older model read every
# sentence at one height however far its style was turned up.
VOICE_MODEL = "eleven_v3"
VOICE = {"stability": 0.0}
# How a beat is to be said. The model acts on these and does not say them.
DIRECT = {"hook": "[excited]", "matchup": "[excited]", "turn": "[skeptical]", "why": "[matter-of-fact]",
          "call": "[excited]", "catch": "[serious]", "lesson": "[confident]", "end": "[confident]",
          "result": "[excited]", "honest": "[serious]"}
NOTICE = "21+. Projections, not betting advice. Gambling problem? Call 1-800-GAMBLER."
ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen").split()
TENS = "x x twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINAL = ("x first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
           "thirteenth fourteenth fifteenth sixteenth").split()
TIMES = {0: "never", 1: "once", 2: "twice"}


# ------------------------------------------------------------------ words

def two(n):
    n = int(n)
    if n >= 100:
        return (("a" if n < 200 else ONES[n // 100]) + " hundred" + (" " + two(n % 100) if n % 100 else ""))
    return ONES[n] if n < 20 else TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")


def tally(n):
    """A win or loss count the way a record is said: three oh five, one seventy-nine."""
    n = int(n)
    if n < 100:
        return two(n)
    rest = n % 100
    return ONES[n // 100] + (" hundred" if not rest else " oh " + ONES[rest] if rest < 10 else " " + two(rest))


def spoken(x):
    """A number the way a person says it: 2.5 is two and a half."""
    whole, part = int(x), round(x - int(x), 2)
    if part == 0:
        return two(whole)
    if part == 0.5:
        return (two(whole) + " and a half") if whole else "a half"
    if x < 10:                                 # 2.7 is said as it is shown
        t = round(x * 10)
        return f"{two(t // 10)} point {ONES[t % 10]}" if t % 10 else two(t // 10)
    return f"about {two(round(x))}"


def price_said(p):
    """-220 is minus two twenty."""
    n = abs(int(p))
    rest = n % 100
    return ("minus " if p < 0 else "plus ") + two(n // 100) + (" " + two(rest) if rest else " hundred")


def needed(price):
    return 100 / (price + 100) if price > 0 else -price / (-price + 100)


BANNED = ("yo", "okay", "ok", "so", "let's", "alright", "hey", "listen")


def hooks(p, f):
    """Every way this story could open. Each is one idea of why a viewer
    would stay: `kind` names the idea, `plate`, `tease` and `cue` are the
    first picture (the tease lands on the cue word), `rated` is a judgment of
    how it reads, out of ten, made before anybody has watched it. It is a
    guess and is recorded as one. What a reel actually held is in the
    marketing record under the same `kind`, and that is what should move
    these numbers once there is enough of it."""
    name, last, day = p["player_name"], p["player_name"].split()[-1], f["day"]
    them, ask, nth = f["them"], two(f["ask"]), ORDINAL[f["rank"]]
    often = TIMES.get(f["did"], f"{two(f['did'])} times")
    made = [
        ("does not add up", 9.5, f["rank"] <= 5,
         f"{name} has one of the most favorable passing touchdown matchups in football this week, "
         f"but there's something about it that doesn't add up.",
         f"{f['rank']}{'TH' if f['rank'] > 3 else ('ST', 'ND', 'RD')[f['rank'] - 1]} BEST TD MATCHUP",
         "SOMETHING DOESN'T ADD UP", "doesn't"),
        ("see these first", 9.0, True,
         f"If you're expecting {name} to have a big {day} night, you might want to see these "
         f"numbers first.",
         f"BIG {day.upper()} NIGHT?", "SEE THESE FIRST", "see"),
        ("on paper", 9.0, f["rank"] <= 8,
         f"{name} against a defense that gives up the {nth} most touchdown passes in football "
         f"sounds great on paper. Until you look a little deeper.",
         "GREAT ON PAPER", "LOOK DEEPER", "until"),
        ("model disagrees", 8.5, f["rank"] <= 8,
         f"The {them} give up a lot of touchdown passes, but there's a reason our model isn't "
         f"expecting {ask} from {name}.",
         f"THE {them.upper()} GIVE THEM UP", f"SO WHY NOT {f['ask']}?", "reason"),
        ("matchup alone", 8.0, True,
         f"{name}'s {day} night is exactly why looking at the matchup alone doesn't tell you "
         f"the whole story.",
         "THE MATCHUP", "ISN'T THE WHOLE STORY", "whole"),
        ("the count first", 7.5, f["did"] <= 3,
         f"{often.title()}. That's how many times {name} has thrown {ask} touchdowns in his last "
         f"{two(f['games'])} games, and {day} night he gets the matchup everybody wants.",
         f"{f['did']} OF {f['games']}", "AND THE MATCHUP EVERYBODY WANTS", "matchup"),
        ("right, wrong price", 7.5, bool(p.get("say_price")) and p["chance"] < f["need"],   # only when asked for
         f"There's a difference between being right about a player and getting a fair price on "
         f"him, and {name} on {day} night is a good example.",
         "RIGHT ABOUT THE PLAYER", "WRONG PRICE?", "price"),
    ]
    out = []
    for kind, rated, true, text, plate, tease, cue in made:
        first = re.sub(r"\W", "", text.split()[0]).lower()
        seconds = len(text.split()) / 3.0
        why = ("the numbers do not support it" if not true else "opens on filler" if first in BANNED
               else "over nine seconds" if seconds > 9 else None)
        out.append({"kind": kind, "text": text, "plate": plate, "tease": tease, "cue": cue,
                    "rated": rated, "seconds": round(seconds, 1), "dropped": why})
    return out


def pick_hook(cands, recent=(), want=None):
    """The best-rated one that the numbers support, marked down a point and a
    half for each of the last three videos that opened the same way, so two
    videos running do not start alike."""
    for c in cands:
        c["score"] = None if c["dropped"] else c["rated"] - 1.5 * list(recent).count(c["kind"])
    live = [c for c in cands if not c["dropped"]]
    if want:
        live = [c for c in live if c["kind"] == want]
    if not live:
        raise SystemExit("no hook the numbers support" + (f" called {want!r}" if want else ""))
    return max(live, key=lambda c: c["score"])


GROUPS = {"RBS": "running backs", "WRS": "wide receivers", "TES": "tight ends", "QBS": "quarterbacks"}


def nth(n):
    return f"{n}{'TH' if n % 10 > 3 or n % 10 == 0 or 10 < n < 14 else ('ST', 'ND', 'RD')[n % 10 - 1]}"


def times(n):
    return TIMES.get(n, f"{two(n)} times")


def pct(x):
    return two(round(100 * x))


def base(p):
    """What every story knows about a pick."""
    noun = bv.SAY_UNIT[p["market_code"]]
    under = p["side"] == "under"
    f = {"need": needed(p["price"]), "games": len(p["form"]), "noun": noun,
         "day": dt.datetime.fromisoformat(p["kickoff"]).strftime("%A"),
         # A game that went against the pick, and the word for doing it.
         "beat": [(v > p["line"]) if under else (v < p["line"]) for v in p["form"]],
         "did_it": "cleared" if under else "missed", "way": "over" if under else "under"}
    f["did"] = sum(f["beat"])
    return f


def matchup(p, f):
    """The third tile, if it ranks the defence: who, how many, where they stand."""
    t = (p.get("tiles") or [None, None, None])[2]
    m = t and re.search(r"(?:TO (\w+)\. )?(\d+)(?:ST|ND|RD|TH) (MOST|FEWEST)", t[2])
    who = t and re.search(r"^(.*?) THE (\w+) ALLOW", t[1])
    if not m or not who or int(m.group(2)) > 10:   # the middle of the league argues nothing
        return None
    most = m.group(3) == "MOST"
    group = GROUPS.get(m.group(1) or "")
    things = who.group(1).lower().replace("td passes", "touchdown passes")
    f.update(rank=int(m.group(2)), them=who.group(2).title(), allow=float(t[0]), most=most,
             allow_label=f"{who.group(1)} A GAME" + (f" TO {m.group(1)}" if group else ""),
             allow_cue=things.split()[-1])
    f["matchup_agrees"] = most == (p["side"] == "over")
    f["matchup_said"] = (f"the {f['them']} give up the {ORDINAL[f['rank']]} {'most' if most else 'fewest'} "
                         f"{things}{' to ' + group if group else ''} in football")
    return f


def price_beats(p, f):
    """What the price asks, said beside what we make it, and what that teaches."""
    short = p["chance"] < f["need"]
    f["catch_cue"] = "chance"
    out = [("catch", (f"The catch? We give the {p['side']} a {pct(p['chance'])} percent chance, and at "
                      f"{price_said(p['price'])} the price needs {pct(f['need'])}." if short else
                      f"At {price_said(p['price'])} the price needs {pct(f['need'])} percent, and we give "
                      f"the {p['side']} a {pct(p['chance'])} percent chance."), f)]
    if short:
        out.append(("lesson", "That's the difference between a prediction and value.", f))
    return out


def story_count(p):
    """Any market, before the game. The opening is whichever of these the
    numbers hold, strongest first: his last games running against the pick,
    the matchup running against it, or simply how seldom he has done it."""
    f = base(p)
    name, line, noun, side = p["player_name"], spoken(p["line"]), f["noun"], p["side"]
    run = next((i for i, b in enumerate(f["beat"]) if not b), len(f["beat"]))   # newest first
    has = matchup(p, f)
    if 2 <= run < f["games"]:
        rest = f["beat"][run:]
        f.update(story="his last games against the pick", turn_cue=f["did_it"],
                 turn_label=f"{sum(rest)} OF {len(rest)}", turn_land=times(sum(rest)).split()[-1])
        f["hook"] = {"kind": "recent run against", "cue": "why",
                     "text": f"{name} has gone {f['way']} {line} {noun} in {two(run)} straight games. "
                             f"So why are we on the {side} {f['day']} night?",
                     "plate": f"{run} STRAIGHT {f['way'].upper()}S", "tease": f"SO WHY THE {side.upper()}?"}
        turn = (f"Because before that, he'd {f['did_it']} that number just {times(sum(rest))} in "
                f"{two(len(rest))} games.")
    else:
        f.update(turn_cue=f["did_it"], turn_label=f"{f['did']} OF {f['games']}",
                 turn_land=times(f["did"]).split()[-1])
        turn = (f"He's {f['did_it']} {line} {noun} just {times(f['did'])} in his last "
                f"{two(f['games'])} games.")
        if has and not f["matchup_agrees"]:
            f["story"] = "the matchup against the count"
            f["hook"] = {"kind": "sounds like", "cue": "look",
                         "text": f"{name} against the {f['them']} sounds like a big night, right? Well, look at this.",
                         "plate": f"{nth(f['rank'])} {'MOST' if f['most'] else 'FEWEST'} ALLOWED",
                         "tease": "LOOK AT THIS"}
        else:
            f["story"] = "how seldom he has done it"
            f["hook"] = {"kind": "the count first", "cue": "games",
                         "text": f"{times(f['did']).capitalize()} in his last {two(f['games'])} games. That's how "
                                 f"often {name} has {f['did_it']} {line} {noun}.",
                         "plate": f"{f['did']} OF {f['games']}", "tease": f"{f['way'].upper()} {p['line']:g}"}
            # The opening already said the count, so the next line says what he averaged.
            # His average is said only when it is on the pick's side of the line.
            mean = round(sum(p["form"]) / len(p["form"]), 1) if p.get("form") else None
            if mean is not None and (mean < p["line"]) == (side == "under"):
                f["turn_cue"] = "averaged"
                turn = f"Over those {two(f['games'])} games he's averaged {spoken(mean)} {noun}."
            else:
                f["turn_cue"] = "other"
                turn = (f"The other {two(f['games'] - f['did'])}, he "
                        f"{'stayed under' if side == 'under' else 'went over'}.")
    parts = [("hook", f["hook"]["text"], f), ("turn", turn, f)]
    if has:
        parts.append(("matchup", ("And " if f["matchup_agrees"] else "That's even though ")
                      + f["matchup_said"] + ".", f))
    parts.append(("call", f"So our model projects {spoken(p['prior'])} against a line of {line}, which "
                          f"puts us on the {side}.", f))
    # The price moves between the video and the game, so it is only said when asked for.
    return parts + (price_beats(p, f) if p.get("say_price") else []) + [("end", "PriorLine. Our prior, their line.", f)]


def story_called(p):
    """A pick that has been graded, told with what it was up against and how
    the same call on him had gone before. The hit is not dressed up."""
    f = base(p)
    name, line, noun, side = p["player_name"], spoken(p["line"]), f["noun"], p["side"]
    f["story"] = "a call that came in" if p["hit"] else "a call that missed"
    if f["did"] * 2 > f["games"]:
        hook = {"kind": "against his run", "cue": side,
                "text": f"{name} had gone {f['way']} this number in {two(f['did'])} of his last "
                        f"{two(f['games'])} games. We took the {side} anyway.",
                "plate": f"{f['way'].upper()} {p['line']:g} IN {f['did']} OF {f['games']}",
                "tease": f"WE TOOK THE {side.upper()}"}
    else:
        hook = {"kind": "here is how it went", "cue": "went",
                "text": f"We had {name} {side} {line} {noun} on {f['day']}. Here's how it went.",
                "plate": f"{side.upper()} {p['line']:g}", "tease": "HOW IT WENT"}
    f["hook"] = hook
    f["num_cue"] = "model"
    f["result_cue"] = spoken(p["actual"]).split()[-1]
    parts = [("hook", hook["text"], f),
             ("call", f"The line was {line} {noun}. Our model said {spoken(p['prior'])}, so we went {side}.", f),
             ("result", f"He finished with {spoken(p['actual'])}."
              + "".join(f" {spoken(o['actual']).capitalize()} {bv.SAY_UNIT[o['market_code']]}, against a line of "
                        f"{spoken(o['line'])}, and we had that {o['side']} too." for o in p.get("also", [])[:1]), f)]
    b = p.get("before")                       # (came in, made): the same call on him earlier this season
    # Off unless asked for: a recap is an advertisement, and the full record is on the site.
    if p.get("honest") and b and b[1] >= 3:
        low = "that was our lowest confidence tier, and " if p.get("tier") == "small" else ""
        if b[0] * 2 < b[1]:
            parts.append(("honest", f"Full honesty, though: {low}before {f['day']}, that same call on him was "
                                    f"{two(b[0])} for {two(b[1])} this season.", f))
        else:
            parts.append(("honest", f"That same call on him is now {two(b[0] + p['hit'])} for "
                                    f"{two(b[1] + 1)} this season.", f))
    return parts + [("end", "The next ones are up now, at PriorLine.", f)]


def elite_record(api=None, today=None):
    """How the elite picks have gone, as wins and losses, or None.

    Always the picks as they were published under the elite label, never a
    later re-ranking of them. Last week when it was a clearly winning week of
    twenty picks or more; else the season, when it has more wins than losses.
    Otherwise nothing is said: the site shows all of it.
    Returns (wins, losses, 'last week' or 'this season')."""
    api = api or bp.API
    today = today or dt.datetime.now(bp.ET).date()
    tue = today - dt.timedelta(days=(today.weekday() - 1) % 7)      # the last Tuesday: a week ends on Monday
    tries = [("last week", "record/by_tier", {"source": "live", "since": tue - dt.timedelta(days=6),
                                              "until": tue - dt.timedelta(days=1)}, "edge_tier", "hit_rate"),
             ("this season", "record/by_tier", {"source": "live",
                                                "season": today.year - (today.month < 8)}, "edge_tier", "hit_rate")]
    for when, path, q, tier, rate in tries:
        try:
            got = bp.get(api, path, **q)
        except Exception:   # noqa: BLE001
            continue
        if "since" in q and "since" not in got:   # an API that does not know the dates would answer for every season
            continue
        for r in got.get("tiers", []):
            if r.get(tier) == "elite" and r.get("picks") and r.get(rate) is not None:
                won = round(r[rate] * r["picks"])
                if r["picks"] >= 20 and won >= (0.55 if "since" in q else 0.52) * r["picks"]:
                    return won, r["picks"] - won, when
    return None


# Four ways to sign off, so the record is one ending among several and which of
# them brings people to the site can be compared. Each video's is written to its
# json as "ending".
ENDINGS = {"product": "Every player. Every game. Free at PriorLine.",
           "curiosity": "See what our model says about the rest of the slate. PriorLine.",
           "brand": "PriorLine. Our prior. Their line."}


def sign_off(seed):
    """(kind, words, record or None). The same pick always gets the same
    ending, so a re-render never changes it. When the record is not one to
    say, the brand line stands in."""
    kind = ("record", *ENDINGS)[int(hashlib.sha1(seed.encode()).hexdigest(), 16) % 4]
    rec = elite_record() if kind == "record" else None
    if rec:
        return kind, (f"Our elite picks {'went' if rec[2] == 'last week' else 'are'} {tally(rec[0])} and "
                      f"{tally(rec[1])} {rec[2]}. PriorLine."), rec
    return ("brand" if kind == "record" else kind), ENDINGS.get(kind, ENDINGS["brand"]), None


def story(p, recent=(), want=None):
    """Which story a pick holds. A graded pick is told as what happened. A
    touchdown-pass pick whose matchup argues against it keeps the story
    written for it. Anything else is told from its own count."""
    if p.get("actual") is not None:
        return story_called(p)
    try:
        if p["market_code"] == "pass_td":
            return [b for b in story_matchup(p, recent, want)
                    if p.get("say_price") or b[0] not in ("catch", "lesson")]
    except SystemExit:
        pass
    return story_count(p)


def story_matchup(p, recent=(), want=None):
    """The beats: what is said, and the facts each picture needs.

    The matchup says one thing, loudly, and the hook only says that something
    is off. Then the matchup, then how often he has actually done it, then
    our number, then what the price asks, and what that teaches.
    """
    m = re.search(r"(\d+)(?:ST|ND|RD|TH) (MOST|FEWEST)", p["tiles"][2][2])
    who = re.search(r"THE (\w+) ALLOW", p["tiles"][2][1])
    over_matchup = m and m.group(2) == "MOST"
    if p["market_code"] != "pass_td" or not m or not who or over_matchup != (p["side"] == "under"):
        raise SystemExit("this story needs a touchdown-pass pick whose matchup argues against it")
    rank, them = int(m.group(1)), who.group(1).title()
    allow, avg, zone = float(p["tiles"][2][0]), float(p["tiles"][0][0]), float(p["tiles"][1][0])
    ask = math.floor(p["line"]) + 1
    did = sum(1 for v in p["form"] if v > p["line"])
    often = TIMES.get(did, f"{two(did)} times")
    f = {"rank": rank, "them": them, "allow": allow, "avg": avg, "zone": zone, "ask": ask,
         "did": did, "need": needed(p["price"]), "games": len(p["form"]),
         "day": dt.datetime.fromisoformat(p["kickoff"]).strftime("%A"), "story": "matchup against the count"}
    f["hooks"] = hooks(p, f)
    f["hook"] = pick_hook(f["hooks"], recent, want)
    last = p["player_name"].split()[-1]
    # 3.8 is "fewer than four"; 4.0 or 4.2 is "about four".
    few = (f"fewer than {two(math.ceil(zone))}" if 0 < math.ceil(zone) - zone <= 0.5
           else f"about {two(round(zone))}")
    unit = "touchdown" if round(p["prior"], 1) == 1 else "touchdowns"
    short = "doesn't justify" if p["chance"] < f["need"] else "only just covers"
    return [
        ("hook", f["hook"]["text"], f),
        ("matchup", f"The {them} give up {spoken(allow)} passing touchdowns a game, which is "
                    f"{ORDINAL[rank]} most in the entire league.", f),
        ("turn", f"But here's where it gets interesting. {last} has thrown {two(ask)} or more "
                 f"touchdowns just {often} in his last {two(len(p['form']))} games,", f),
        ("why", f"and he's averaging {few} passing attempts inside the twenty.", f),
        ("call", f"So despite that favorable matchup, our model projects {spoken(p['prior'])} {unit} "
                 f"against a line of {spoken(p['line'])}, which puts us on the {p['side']}.", f),
        ("catch", f"The catch? At {price_said(p['price'])}, even our projected probability "
                  f"{short} the price.", f),
        ("lesson", "That's the difference between a prediction and value.", f),
        ("end", "PriorLine. Our prior. Their line.", f),
    ]


# ----------------------------------------------------------------- motion

def clamp(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, v))


def out_cubic(k):
    k = clamp(k)
    return 1 - (1 - k) ** 3


def back(k, c=2.2):
    k = clamp(k)
    return 1 + (c + 1) * (k - 1) ** 3 + c * (k - 1) ** 2


def font(name, size):
    return bb.font(name, max(1, round(size)))


def mixc(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ------------------------------------------------------------- the ground

def stadium(tint, seed=1):
    """A night ground from nothing: sky, three tiers of crowd, two banks of
    lights with their beams, and a field running away from the camera.
    Bigger than the frame, so the camera has room to move in it."""
    w, h = int(W * OVER), int(H * OVER)
    rng = np.random.default_rng(seed)
    y = np.linspace(0, 1, h)[:, None]
    base = np.array(mixc(tint, NIGHT, 0.35), dtype=float)
    sky = base[None, None, :] * (1.05 - 0.75 * y)[..., None] * np.ones((1, w, 1))
    img = np.clip(sky, 0, 255)
    # The stands: bands of small lights, denser and dimmer the further up.
    top, bottom = int(h * 0.22), int(h * 0.50)
    crowd = (rng.random((bottom - top, w)) > 0.93) * rng.random((bottom - top, w))
    tiers = (np.sin(np.linspace(0, 9 * math.pi, bottom - top)) > -0.55)[:, None]
    crowd = crowd * tiers * np.linspace(0.45, 1.0, bottom - top)[:, None]
    lit = np.array(mixc(tint, PAPER, 0.7), dtype=float)
    img[top:bottom] += crowd[..., None] * lit * 0.9
    im = Image.fromarray(img.astype(np.uint8))
    # The field: stripes of turf closing toward a point, then the lines.
    turf = Image.new("RGB", (w, h), (0, 0, 0))
    d = ImageDraw.Draw(turf)
    vx, vy, n = w // 2, int(h * 0.50), 16
    for i in range(n):
        y0 = vy + (h - vy) * (i / n) ** 2.0
        y1 = vy + (h - vy) * ((i + 1) / n) ** 2.0
        shade = mixc(mixc(tint, (20, 70, 40), 0.55), NIGHT, 0.55 if i % 2 else 0.42)
        d.rectangle([0, y0, w, y1], fill=shade)
        d.line([(0, y0), (w, y0)], fill=mixc(tint, PAPER, 0.42), width=max(2, int(1 + i * 0.45)))
    for k in (-0.62, -0.2, 0.2, 0.62):                      # hash marks and sidelines, to the point
        d.line([(vx + k * 150, vy), (vx + k * w * 1.9, h)], fill=mixc(tint, PAPER, 0.36),
               width=4 if abs(k) > 0.5 else 2)
    fade = Image.linear_gradient("L").resize((w, h - vy)).point(lambda v: min(255, int(v * 2.4)))
    mask = Image.new("L", (w, h), 0)
    mask.paste(fade, (0, vy))
    im.paste(turf, (0, 0), mask)
    # The lights: two banks, their bloom, and beams falling to the field.
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    g = ImageDraw.Draw(glow)
    beams = Image.new("RGB", (w, h), (0, 0, 0))
    for cx in (int(w * 0.14), int(w * 0.86)):
        ImageDraw.Draw(beams).polygon(
            [(cx - 70, int(h * 0.11)), (cx + 70, int(h * 0.11)),
             (vx + 380, int(h * 0.70)), (vx - 380, int(h * 0.70))], fill=(46, 50, 56))
    im = ImageChops.add(im, beams.filter(ImageFilter.GaussianBlur(70)))
    for cx in (int(w * 0.14), int(w * 0.86)):
        for r in range(4):
            for c in range(6):
                x, yy = cx + (c - 2.5) * 40, int(h * 0.085) + r * 38
                g.ellipse([x - 13, yy - 13, x + 13, yy + 13], fill=(255, 255, 255))
    bloom = glow.filter(ImageFilter.GaussianBlur(46))
    im = ImageChops.add(im, ImageEnhance.Brightness(bloom).enhance(1.5))
    im = ImageChops.add(im, glow.filter(ImageFilter.GaussianBlur(3)).point(lambda v: v if v > 150 else 0))
    haze = Image.new("L", (w, h), 0)                        # mist where the stands meet the grass
    ImageDraw.Draw(haze).ellipse([-200, vy - 190, w + 200, vy + 230], fill=120)
    im.paste(Image.new("RGB", (w, h), mixc(tint, PAPER, 0.45)), (0, 0),
             haze.filter(ImageFilter.GaussianBlur(120)))
    floor = Image.linear_gradient("L").resize((w, int(h * 0.36))).point(lambda v: int(v * 0.86))
    low = Image.new("L", (w, h), 0)
    low.paste(floor, (0, h - floor.height))
    im.paste(Image.new("RGB", (w, h), NIGHT), (0, 0), low)
    edge = Image.new("L", (w, h), 0)                        # dark at the corners
    ImageDraw.Draw(edge).ellipse([-w * 0.25, -h * 0.12, w * 1.25, h * 1.12], fill=255)
    return Image.composite(im, Image.new("RGB", (w, h), NIGHT), edge.filter(ImageFilter.GaussianBlur(170)))


def camera(ground, k, zoom=(1.06, 1.16), drift=(0.0, 0.0), punch=0.0):
    """The frame, cut out of the ground. It pushes in for the whole scene and
    lands with a small jolt on the cut."""
    z = zoom[0] + (zoom[1] - zoom[0]) * k + punch
    cw, ch = W * OVER / z / 1.02, H * OVER / z / 1.02
    cx = ground.width / 2 + drift[0] * (k - 0.5) * 2
    cy = ground.height / 2 + drift[1] * (k - 0.5) * 2
    cx = min(max(cx, cw / 2), ground.width - cw / 2)
    cy = min(max(cy, ch / 2), ground.height - ch / 2)
    box = (cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)
    return ground.resize((W, H), Image.BILINEAR, box=box)


# ---------------------------------------------------------------- sprites

_MADE = {}


def label(words, size, fill=PAPER, ink=NIGHT, tilt=-3.5, face=HEAVY):
    """Words on a slanted plate with a hard shadow, like a broadcast strap."""
    key = ("l", words, size, fill, ink, tilt, face)
    if key not in _MADE:
        ft = font(face, size)
        tw, pad_x, pad_y = int(ft.getlength(words)), int(size * 0.34), int(size * 0.14)
        w, h, lean = tw + pad_x * 2, int(size * 1.04) + pad_y * 2, int(size * 0.26)
        plate = Image.new("RGBA", (w + lean + 16, h + 16), (0, 0, 0, 0))
        d = ImageDraw.Draw(plate)
        d.polygon([(lean + 12, 14), (w + lean + 12, 14), (w + 12, h + 14), (12, h + 14)], fill=(0, 0, 0, 170))
        d.polygon([(lean, 0), (w + lean, 0), (w, h), (0, h)], fill=fill + (255,))
        d.text((lean / 2 + pad_x, h / 2 + size * 0.03), words, font=ft, fill=ink, anchor="lm")
        _MADE[key] = plate.rotate(tilt, expand=True, resample=Image.BICUBIC)
    return _MADE[key]


def glyph(words, size, fill=PAPER, face=SERIF, glow=None):
    """Type big enough to be the picture, lit from behind in its own colour."""
    key = ("g", words, size, fill, face, glow)
    if key not in _MADE:
        ft = font(face, size)
        box = ft.getbbox(words, anchor="ls")
        m = int(size * 0.28)
        w, h = box[2] - box[0] + m * 2, box[3] - box[1] + m * 2
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        at = (m - box[0], m - box[1])
        if glow:
            halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(halo).text(at, words, font=ft, fill=glow + (230,), anchor="ls")
            im = halo.filter(ImageFilter.GaussianBlur(size * 0.07))
        d = ImageDraw.Draw(im)
        d.text((at[0] + size * 0.022, at[1] + size * 0.03), words, font=ft, fill=(0, 0, 0, 220), anchor="ls")
        d.text(at, words, font=ft, fill=fill + (255,), anchor="ls")
        _MADE[key] = im
    return _MADE[key]


def fitted(words, size, room=W - 70, **kw):
    """A plate no wider than the frame: a long name is set smaller, not cut off."""
    while size > 56 and label(words, size, **kw).width > room:
        size -= 6
    return label(words, size, **kw)


def put(frame, sprite, cx, cy, scale=1.0, alpha=1.0):
    if alpha <= 0.01 or scale <= 0.01:
        return
    if abs(scale - 1) > 0.004:
        sprite = sprite.resize((max(1, int(sprite.width * scale)), max(1, int(sprite.height * scale))),
                               Image.BILINEAR)
    if alpha < 0.995:
        sprite = sprite.copy()
        sprite.putalpha(sprite.getchannel("A").point(lambda v: int(v * alpha)))
    frame.paste(sprite, (int(cx - sprite.width / 2), int(cy - sprite.height / 2)), sprite)


def slam(frame, sprite, cx, cy, u, start, length=0.22):
    """Arrives too big and lands hard."""
    if u < start:
        return False
    k = (u - start) / length
    put(frame, sprite, cx, cy, 1 + 1.1 * (1 - out_cubic(k)) if k < 1 else 1.0, clamp(k * 3))
    return True


def rise(frame, sprite, cx, cy, u, start, length=0.26, lift=70):
    if u < start:
        return False
    k = clamp((u - start) / length)
    put(frame, sprite, cx, cy + lift * (1 - back(k)), 1.0, clamp(k * 2.5))
    return True


def counter(d, cx, cy, value, u, start, size, fill, places=1, length=0.5, face=SERIF, prefix=""):
    """A number that runs up to where it is going and stops dead."""
    if u < start:
        return
    k = out_cubic((u - start) / length)
    s = f"{prefix}{value * k:.{places}f}" if places else f"{prefix}{round(value * k)}"
    ft = font(face, size * (1 + 0.08 * (1 - k)))
    d.text((cx + size * 0.022, cy + size * 0.03), s, font=ft, fill=(0, 0, 0, 220), anchor="mm")
    d.text((cx, cy), s, font=ft, fill=fill + (255,), anchor="mm")


_FLECKS = [(random.Random(n).uniform(0, 6.283), random.Random(n + 99).uniform(500, 1500),
            random.Random(n + 7).uniform(8, 20)) for n in range(70)]


def burst(d, cx, cy, k, fill, length=1.1):
    """Flecks thrown out from a point, falling as they go. k is seconds since it went."""
    if not 0 <= k < length:
        return
    for ang, speed, size in _FLECKS:
        x = cx + math.cos(ang) * speed * k
        y = cy + math.sin(ang) * speed * k * 0.7 + 1500 * k * k
        a = int(255 * (1 - k / length))
        s = size * (1 - 0.5 * k / length)
        d.polygon([(x, y - s), (x + s * 0.6, y), (x, y + s), (x - s * 0.6, y)], fill=fill + (a,))


def sweep(fr, k, length=0.4):
    """A bar of light crossing the frame on a cut."""
    if not 0 <= k < length:
        return fr
    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    x = -500 + (W + 1000) * k / length
    ImageDraw.Draw(over).polygon([(x, 0), (x + 190, 0), (x - 310, H), (x - 500, H)],
                                 fill=(255, 255, 255, int(70 * (1 - k / length))))
    return Image.alpha_composite(fr.convert("RGBA"), over).convert("RGB")


_CHIPS = {}


def chip(words):
    if words not in _CHIPS:
        _CHIPS[words] = label(words, 44, fill=NIGHT, ink=PAPER, tilt=0)
    return _CHIPS[words]


def portrait(shot, height, tint):
    """The player, lit along his edge in the team's colour."""
    if shot is None:
        return None
    k = height / shot.height
    s = shot.resize((int(shot.width * k), height), Image.LANCZOS)
    m = 40
    out = Image.new("RGBA", (s.width + m * 2, s.height + m), (0, 0, 0, 0))
    rim = Image.new("RGBA", out.size, tint + (0,))
    a = Image.new("L", out.size, 0)
    a.paste(s.getchannel("A"), (m, m))
    rim.putalpha(a.filter(ImageFilter.GaussianBlur(20)).point(lambda v: min(255, int(v * 1.5))))
    out = Image.alpha_composite(out, rim)
    out.paste(s, (m, m), s)
    foot = Image.linear_gradient("L").rotate(180).resize((out.width, int(out.height * 0.22)))
    veil = Image.new("L", out.size, 255)
    veil.paste(foot, (0, out.height - foot.height))
    out.putalpha(ImageChops.multiply(out.getchannel("A"), veil))
    return out


# ----------------------------------------------------------------- scenes
#
# Each draws one beat. `u` is seconds into the beat and `on(word)` is when
# the voice gets to that word, so the picture lands on the word and not
# near it. Everything sits between y 210 and 1340: above is the app's own
# header, below are the captions and then its buttons.

def scene_hook(fr, d, u, p, f, on, c):
    h = f["hook"]
    if c["big"] is not None:
        k = back(clamp(u / 0.22), 1.4)
        put(fr, c["big"], W / 2, 880 + 5 * math.sin(u * 2.6), 0.3 + 0.7 * k * (1 + 0.012 * c["beat"]), clamp(u * 9))
    slam(fr, fitted(p["player_name"].upper(), 138), W / 2, 300, u, 0.0, 0.16)
    slam(fr, fitted(h["plate"], 92, fill=c["accent"], tilt=2.5), W / 2, 470, u, 0.3)
    t0 = on(h["cue"])
    slam(fr, fitted(h["tease"], 88, fill=GOLD, tilt=-2.5), W / 2, 1180, u, t0)
    if u >= t0 + 0.15:
        slam(fr, glyph("?", 330, fill=GOLD, face=HEAVY, glow=GOLD), 880, 960, u, t0 + 0.15)


def scene_matchup(fr, d, u, p, f, on, c):
    rise(fr, label(f"THE {f['them'].upper()}", 132), W / 2, 330, u, 0.0)
    counter(d, W / 2, 640, f["allow"], u, on("give"), 400, c["accent"])
    rise(fr, label(f.get("allow_label", "TD PASSES A GAME"), 84 if len(f.get("allow_label", "")) < 20 else 64,
               fill=NIGHT, ink=PAPER, tilt=2.5), W / 2, 890, u, on(f.get("allow_cue", "touchdowns")))
    # A ladder of all 32, most to fewest, and where they stand on it.
    t0 = on(ORDINAL[f["rank"]])
    for i in range(32):
        k = clamp((u - (t0 - 0.35) - i * 0.012) / 0.12)
        if k <= 0:
            continue
        x = 86 + i * 28.6
        mine = i == (f["rank"] - 1 if f.get("most", True) else 32 - f["rank"])
        tall = (150 if mine else 62) * out_cubic(k)
        d.rounded_rectangle([x, 1190 - tall, x + 20, 1190], 6,
                            fill=(c["accent"] if mine and u >= t0 else (150, 160, 172)) + (255 if mine else 120,))
    if u >= t0 - 0.35:
        d.text((86, 1232), "MOST", font=font(WIDE, 30), fill=PAPER + (220,), anchor="lm")
        d.text((W - 86, 1232), "FEWEST", font=font(WIDE, 30), fill=PAPER + (220,), anchor="rm")
    slam(fr, label(f"{nth(f['rank'])} {'MOST' if f.get('most', True) else 'FEWEST'} IN FOOTBALL",
                   96, fill=c["accent"]), W / 2, 1010, u, t0)


def scene_lesson(fr, d, u, p, f, on, c):
    slam(fr, label("A PREDICTION", 120), W / 2, 420, u, 0.04)
    rise(fr, label(f"WE MAKE IT {p['chance']:.0%}", 70, fill=NIGHT, ink=PAPER, tilt=2.5), W / 2, 580, u,
         0.3)
    rise(fr, glyph("is not", 110, fill=PAPER), W / 2, 790, u, on("prediction") - 0.1)
    slam(fr, label("VALUE", 200, fill=GOLD, tilt=2.5), W / 2, 1030, u, on("value") - 0.05)
    rise(fr, label(f"THE PRICE NEEDS {f['need']:.1%}", 70, fill=NIGHT, ink=PAPER), W / 2, 1230, u, on("value") + 0.15)


def scene_turn(fr, d, u, p, f, on, c):
    slam(fr, glyph(f.get("turn_head", "LOOK CLOSER."), 150, face=HEAVY, glow=c["accent"]), W / 2, 330, u, 0.0)
    form, line = p["form"][::-1], p["line"]       # oldest on the left, his last game on the right
    top = max(max(form), line) + 0.6
    x0, wide, base, tall = 110, 860, 1120, 520
    step = wide / len(form)
    t0 = on(f.get("turn_cue", "thrown")) - 0.25
    for i, v in enumerate(form):
        k = out_cubic((u - t0 - i * 0.07) / 0.2)
        if k <= 0:
            continue
        over = v > line
        hgt = max(16, tall * v / top) * k
        d.rounded_rectangle([x0 + i * step + 10, base - hgt, x0 + (i + 1) * step - 10, base], 12,
                            fill=(PAPER if over else mixc(c["accent"], NIGHT, 0.25)) + (255,))
        if k > 0.9:
            d.text((x0 + (i + 0.5) * step, base - hgt - 34), f"{v:g}", font=font(WIDE, 44),
                   fill=PAPER + (255,), anchor="mm")
    ly = base - tall * line / top
    reach = clamp((u - t0) / 0.5)
    for x in range(int(x0), int(x0 + wide * reach), 36):
        d.line([(x, ly), (x + 20, ly)], fill=GOLD + (255,), width=7)
    if reach > 0.95:
        d.text((x0 + wide + 12, ly), f"{line:g}", font=font(WIDE, 46), fill=GOLD + (255,), anchor="lm")
    d.text((W / 2, base + 44), "HIS LAST TEN GAMES", font=font(WIDE, 34), fill=PAPER + (230,), anchor="mm") \
        if u > t0 else None
    slam(fr, label(f.get("turn_label", f"{f['did']} OF {len(form)}"), 170, fill=GOLD, tilt=-3.5), W / 2, 1270, u,
         on(f.get("turn_land", TIMES.get(f["did"], "times")), last=True))


def scene_why(fr, d, u, p, f, on, c):
    counter(d, W / 2, 420, f["avg"], u, 0.1, 430, c["accent"])
    rise(fr, label("TD PASSES A GAME", 92), W / 2, 690, u, 0.3)
    # The last twenty yards of the field, and how seldom he throws in them.
    t0 = on("inside") - 0.2
    if u >= t0:
        k = out_cubic((u - t0) / 0.3)
        x0, x1, y0, y1 = 110, 110 + 860 * k, 870, 1110
        d.rounded_rectangle([x0, y0, x1, y1], 14, fill=mixc(c["accent"], NIGHT, 0.6) + (235,),
                            outline=PAPER + (255,), width=5)
        for i in range(1, 4):
            x = x0 + 860 * i / 4
            if x < x1:
                d.line([(x, y0), (x, y1)], fill=PAPER + (150,), width=3)
        if k > 0.9:
            d.text((x0 + 26, y0 + 40), "INSIDE THE 20", font=font(WIDE, 38), fill=PAPER + (255,), anchor="lm")
    counter(d, 800, 1000, f["zone"], u, on("twenty"), 170, PAPER)
    rise(fr, label("THROWS A NIGHT", 84, fill=NIGHT, ink=PAPER, tilt=2.5), W / 2, 1250, u, on("twenty") + 0.25)


def scene_call(fr, d, u, p, f, on, c):
    a, b = on(f.get("num_cue", "projects")), on("line")
    t0 = on(p["side"])
    if c["big"] is not None:
        put(fr, c["big"], W / 2, 860 + 5 * math.sin(u * 2.6), 0.66, clamp(u * 4) * 0.95)
    rise(fr, label("OUR NUMBER", 70, fill=GOLD), 285, 262, u, a - 0.15)
    big = 236 if max(p["prior"], p["line"]) < 10 else 176 if max(p["prior"], p["line"]) < 100 else 132
    counter(d, 285, 430, p["prior"], u, a, big, GOLD)
    rise(fr, label("THEIR LINE", 70, fill=NIGHT, ink=PAPER), 795, 262, u, b - 0.15)
    counter(d, 795, 430, p["line"], u, b, big, PAPER)
    slam(fr, label(f"{p['side'].upper()} {p['line']:g}", 236, fill=c["accent"]), W / 2, 1110, u, t0, 0.2)
    rise(fr, label(bv.SAY_UNIT[p["market_code"]].upper(), 84, tilt=2.5), W / 2, 1300, u, t0 + 0.25)


def scene_catch(fr, d, u, p, f, on, c):
    slam(fr, glyph(f"{p['price']:+d}", 380, fill=GOLD, glow=GOLD), W / 2, 420, u, on("minus" if p["price"] < 0 else "plus") - 0.05)
    rise(fr, label("THE PRICE", 84), W / 2, 700, u, 0.0)
    # What the price asks for, and what we give it. Both, side by side.
    t0 = on(f.get("catch_cue", "probability")) - 0.4
    if u >= t0:
        k = out_cubic((u - t0) / 0.5)
        x0, wide, y = 110, 860, 960
        d.rounded_rectangle([x0, y, x0 + wide, y + 70], 35, fill=(255, 255, 255, 46))
        d.rounded_rectangle([x0, y, x0 + wide * f["need"] * k, y + 70], 35, fill=GOLD + (255,))
        ours = x0 + wide * p["chance"]
        if k > 0.8:
            d.line([(ours, y - 34), (ours, y + 104)], fill=PAPER + (255,), width=8)
            d.text((ours, y - 62), f"WE MAKE IT {p['chance']:.0%}", font=font(WIDE, 40),
                   fill=PAPER + (255,), anchor="mm")
    slam(fr, label(f"HAS TO HIT {f['need']:.1%} TO PAY", 82, fill=NIGHT, ink=PAPER, tilt=-2.5),
         W / 2, 1180, u, on("price"))


def scene_end(fr, d, u, p, f, on, c):
    rec = f.get("record")
    if not rec:
        slam(fr, glyph("PriorLine", 150, fill=GOLD, glow=GOLD), W / 2, 640, u, 0.0)
        rise(fr, glyph("priorline.io", 120, fill=PAPER), W / 2, 980, u, 0.2)
        rise(fr, label("FREE. NO CARD.", 70, fill=GOLD), W / 2, 1150, u, 0.35)
        return
    won, lost, when = rec
    rise(fr, label(f"ELITE PICKS, {when.upper()}", 84), W / 2, 330, u, 0.0)
    # Sized to the digits, so 31-17 fills the frame and 305-179 still fits it.
    n1, n2 = len(str(won)), len(str(lost))
    size = min(380, 980 / (0.62 * (n1 + n2) + 0.5))
    counter(d, W / 2 - size * (0.25 + 0.31 * n1), 640, won, u, 0.1, size, GOLD, places=0, length=0.7)
    if u > 0.1:
        d.text((W / 2, 640 - size * 0.03), "-", font=font(SERIF, size * 0.8), fill=PAPER + (255,), anchor="mm")
    counter(d, W / 2 + size * (0.25 + 0.31 * n2), 640, lost, u, 0.25, size, PAPER, places=0, length=0.7)
    burst(d, W / 2, 640, u - 0.95, GOLD)
    slam(fr, glyph("PriorLine", 130, fill=GOLD, glow=GOLD), W / 2, 1010, u, 1.0)
    rise(fr, glyph("priorline.io", 110, fill=PAPER), W / 2, 1200, u, 1.15)
    rise(fr, label("FREE. NO CARD.", 66, fill=GOLD), W / 2, 1350, u, 1.3)


def scene_result(fr, d, u, p, f, on, c):
    t0 = on(f["result_cue"])
    rise(fr, label("HE FINISHED WITH", 92), W / 2, 300, u, 0.0)
    counter(d, W / 2, 600, p["actual"], u, t0 - 0.3, 470, GOLD, places=0, length=0.4)
    rise(fr, label(f"{f['noun'].upper()}. THE LINE WAS {p['line']:g}", 62, fill=NIGHT, ink=PAPER, tilt=2.5),
         W / 2, 880, u, t0 + 0.1)
    slam(fr, label(f"{p['side'].upper()} {p['line']:g}  {'HIT' if p['hit'] else 'MISSED'}", 120,
                   fill=c["accent"] if p["hit"] else PAPER, tilt=-3.5), W / 2, 1040, u, t0 + 0.35)
    for o in p.get("also", [])[:1]:
        noun = bv.SAY_UNIT[o["market_code"]]
        slam(fr, label(f"{o['actual']:g} {noun.upper()}. {o['side'].upper()} {o['line']:g} "
                       f"{'HIT' if o['hit'] else 'MISSED'}", 70, fill=GOLD, tilt=2.5), W / 2, 1250, u,
             on(noun.split()[-1]))


def scene_honest(fr, d, u, p, f, on, c):
    made, of = p["before"]
    rise(fr, label("THE SAME CALL ON HIM", 80), W / 2, 300, u, 0.0)
    rise(fr, label(f"THIS SEASON, BEFORE {f['day'].upper()}", 62, fill=NIGHT, ink=PAPER, tilt=2.5), W / 2, 420, u, 0.15)
    slam(fr, glyph(f"{made} FOR {of}", 300, fill=GOLD, face=HEAVY, glow=GOLD), W / 2, 760, u, on("was") - 0.05)
    if p.get("tier") == "small":
        rise(fr, label("OUR LOWEST CONFIDENCE TIER", 70, fill=c["accent"]), W / 2, 1100, u, on("lowest"))
    rise(fr, label("WE POST THOSE TOO", 84, fill=PAPER, tilt=-2.5), W / 2, 1260, u, on("was") + 0.6)


SCENES = {"result": scene_result, "honest": scene_honest, "hook": scene_hook, "matchup": scene_matchup, "turn": scene_turn, "why": scene_why,
          "call": scene_call, "catch": scene_catch, "lesson": scene_lesson, "end": scene_end}


def captions(d, t, lines, accent):
    """The words as they are said, two or three at a time, the live one lit."""
    for n, ws in enumerate(lines):
        start = ws[0][0] - 0.03
        end = lines[n + 1][0][0] - 0.03 if n + 1 < len(lines) else ws[-1][0] + ws[-1][1] + 0.25
        if not start <= t < end:
            continue
        size = 128
        words = [w.upper().strip(":") for _, _, w in ws]
        ft = font(HEAVY, size)
        gap = ft.getlength(" ") * 2.2
        wide = sum(ft.getlength(w) for w in words) + gap * (len(words) - 1)
        if wide > W - 120:
            size *= (W - 120) / wide
            ft = font(HEAVY, size)
            gap = ft.getlength(" ") * 2.2
            wide = sum(ft.getlength(w) for w in words) + gap * (len(words) - 1)
        x = W / 2 - wide / 2
        for (w0, wd, _), word in zip(ws, words):
            ww = ft.getlength(word)
            if t >= w0 - 0.03:
                live = t < w0 + wd + 0.05
                fs = size * (1 + 0.16 * max(0.0, 1 - (t - w0 + 0.03) / 0.14))
                d.text((x + ww / 2, 1500), word, font=font(HEAVY, fs), anchor="ms",
                       fill=(accent if live else PAPER) + (255,),
                       stroke_width=max(5, int(fs * 0.09)), stroke_fill=(0, 0, 0, 255))
            x += ww + gap
        return


# ------------------------------------------------------------------ voice

def draft_marks(text, pace=190):
    """Word times for a silent draft, as if said at `pace` words a minute."""
    words = text.split()
    weight = [len(re.sub(r"\W", "", w)) + 2 + (4 if w[-1] in ".?!" else 1.5 if w[-1] in ",:" else 0)
              for w in words]
    total = len(words) * 60 / pace
    marks, t = [], 0.05
    for w, k in zip(words, weight):
        dur = total * k / sum(weight)
        marks.append((t, dur * 0.85, w.strip(".,!?:")))
        t += dur
    return np.zeros(int(RATE * (t + 0.2))), marks


def say(text, tmp, draft, voiced=None):
    """The whole script in one take, so it runs on like speech and is not
    seven separate readings. The money is set aside in the ledger first."""
    if draft:
        return draft_marks(text), 0.0
    import marketing_research as research
    con, cfg = research.db(), intel.config()["production"]
    voiced = voiced or text
    cost = len(voiced) / 1000 * cfg["voice_dollars_per_1000_chars"]
    # A take is kept, so drawing the same words again costs nothing.
    key = hashlib.sha1(json.dumps([voiced, VOICE, VOICE_ID, VOICE_MODEL]).encode()).hexdigest()[:16]
    kept = bv.MODEL / "takes" / f"{key}.npz"
    if kept.exists():
        got = np.load(kept, allow_pickle=False)
        return tighten(got["sound"].astype(float) / 32000, json.loads(str(got["marks"]))), 0.0
    # Only a new take is weighed against the limit; a kept one was paid for already.
    no = research.room(con, "voice", cost, cfg)
    if no:
        raise SystemExit(f"not voiced: {no}")
    bv.ELEVEN_SETTINGS, bv.ELEVEN_MODEL = VOICE, VOICE_MODEL
    sound, marks = bv.eleven(voiced, VOICE_ID, tmp, 0)
    marks = [m for m in marks if not m[2].startswith("[")]
    research.charge(con, "voice", f"reel {RENDERER}", cost, f"{len(voiced)} characters")
    con.commit()
    kept.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(kept, sound=(np.clip(sound, -1, 1) * 32000).astype(np.int16),
                        marks=json.dumps(marks))
    return tighten(sound, marks), cost


def tighten(sound, marks, most=0.45):
    """Take the dead air out. The voice leaves a second and a half after a
    line like "Hold on." and a viewer is gone in less. Every gap between two
    words longer than `most` is cut down to it, from the middle, and the word
    times move up with it."""
    out, moved, at, lost = [], [], 0, 0.0
    for i, (t, dur, word) in enumerate(marks):
        if i:
            gap = t - (marks[i - 1][0] + marks[i - 1][1])
            if gap > most:
                a = int((marks[i - 1][0] + marks[i - 1][1] + most / 2) * RATE)
                b = int((t - most / 2) * RATE)
                out.append(sound[at:a])
                at, lost = b, lost + (b - a) / RATE
        moved.append((t - lost, dur, word))
    out.append(sound[at:])
    return np.concatenate(out), moved


def cut_beats(parts, marks):
    """Hand each beat the words that are its own, by counting them."""
    out, i = [], 0
    for kind, text, facts in parts:
        n = len(text.split())
        out.append((kind, facts, marks[i:i + n]))
        i += n
    return out


def check_sound(x, total):
    """What the finished sound is like: dead air, clipping, range."""
    step = RATE // 10
    rms = np.array([np.sqrt((x[i:i + step] ** 2).mean()) for i in range(0, len(x) - step, step)])
    db = 20 * np.log10(rms + 1e-9)
    quiet, run, worst = db < -38, 0, 0
    for q in quiet:
        run = run + 1 if q else 0
        worst = max(worst, run)
    return {"seconds": round(total, 2), "peak": round(float(np.abs(x).max()), 3),
            "clipped_samples": int((np.abs(x) >= 0.999).sum()),
            "longest_quiet_seconds": round(worst / 10, 1),
            "loudness_db_median": round(float(np.median(db)), 1),
            "range_db_10_to_90": round(float(np.percentile(db, 90) - np.percentile(db, 10)), 1)}


# ----------------------------------------------------------------- render

def my_track(given=None):
    """The beat this machine is set to use (marketing/.cache/produce.json),
    and the picture set to move in its time."""
    kept = bv.MODEL / "produce.json"
    cfg = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
    name = given or cfg.get("music")
    if not name:
        return None
    if not Path(name).exists():
        # It used to fall back to the made beat without a word, and five videos went out with it.
        raise SystemExit(f"the beat is set to {name} and that file is not there")
    # "music_start" is where the drop is, in seconds: the intro and the
    # producer's tag before it are never played.
    own = bv.decode(name)[int(RATE * (0 if given else cfg.get("music_start", 0))):]
    bpm, first = snd.tempo(own)
    snd.BEAT, snd.OFFSET = 60.0 / bpm, first
    return own


def recent_hooks(path):
    """How the last three reels opened, this one left out."""
    try:
        rows = intel.db().execute("SELECT arms FROM assets WHERE variants LIKE '%\"renderer\": \"reel-%' "
                                  "AND path != ? ORDER BY made_at DESC LIMIT 3", (str(path),)).fetchall()
        return [json.loads(r[0] or "{}").get("hook") for r in rows]
    except Exception:
        return []


def render(path, p, draft=False, fps=60, own=None, want=None):
    parts = story(p, recent_hooks(path), want)
    ending = None
    if parts[-1][0] == "end":
        ending, said, rec = sign_off(f"{p['player_name']} {p.get('market_code')} {p.get('line')}")
        parts[-1][2]["record"] = rec
        parts[-1] = ("end", said, parts[-1][2])
    text = " ".join(s for _, s, _ in parts)
    with tempfile.TemporaryDirectory() as tmp:
        (sound, marks), cost = say(text, tmp, draft,
                                   " ".join(f"{DIRECT.get(k, '[excited]')} {s}" for k, s, _ in parts))
        if len(marks) != len(text.split()):
            raise SystemExit(f"the voice gave {len(marks)} word times for {len(text.split())} words")
        beats = cut_beats(parts, marks)
        # A beat begins a breath before its first word. The last one is held
        # just long enough to read.
        starts = [0.0] + [b[2][0][0] - 0.10 for b in beats[1:]]
        total = marks[-1][0] + marks[-1][1] + 0.7
        ends = starts[1:] + [total]
        home, away = bb.rgb(art.colours(p["team"])[0]), bb.rgb(art.colours(p["opponent"])[0])
        accent = bb.rgb(art.colours(p["team"])[1])
        cloth = bb.rgb(bb.CLOTH)
        tints = {"hook": home, "matchup": away, "turn": home, "why": home, "call": home,
                 "catch": mixc(cloth, (20, 72, 59), 0.6), "end": cloth}
        tints.update(lesson=tints["catch"], honest=tints["catch"], result=home)
        # Each colour of ground is its own stadium, so a cut changes the place and not only the tint.
        grounds = {t: stadium(t, seed=3 + n) for n, t in enumerate(sorted(set(tints.values())))}
        bright = {t: ImageEnhance.Brightness(g).enhance(1.35) for t, g in grounds.items()}
        shot = art.headshot(p.get("headshot"))
        look = {"accent": accent, "big": portrait(shot, 900, mixc(accent, PAPER, 0.35)),
                "small": portrait(shot, 300, mixc(accent, PAPER, 0.35)), "beat": 0.0}
        bug = glyph("PriorLine", 46, fill=GOLD)
        rnd = random.Random(5)
        dust = [(rnd.random(), rnd.random(), rnd.uniform(2, 5), rnd.uniform(0.02, 0.07)) for _ in range(46)]
        lines = bv.chunks(marks, limit=13)
        fx = []
        for i, (kind, _, ws) in enumerate(beats):
            if i:
                fx.append((snd.whoosh(0.28), starts[i] - 0.10, 0.5))
                fx.append((snd.pop(), starts[i] + 0.12, 0.35))      # the first thing on screen arrives with a pop
        for m in marks:                                             # a key under every word, kept low
            fx.append((snd.tick(), m[0], 0.16))
        # Where the answer is. Until then the frame says how long is left to it.
        pay = next((j for j, b in enumerate(beats) if b[0] in ("call", "result")), None)
        pay_word = "THE RESULT" if p.get("actual") is not None else "THE CALL"
        silent_mp4 = Path(tmp) / "v.mp4"
        out = imageio_ffmpeg.write_frames(
            str(silent_mp4), (W, H), fps=fps, codec="libx264", quality=8, pix_fmt_in="rgb24",
            pix_fmt_out="yuv420p", macro_block_size=8, ffmpeg_log_level="error")
        out.send(None)
        hits = set()                              # sounds are found by the scenes as they land things
        try:
            for n in range(int(total * fps)):
                t = n / fps
                i = max(j for j, s in enumerate(starts) if t >= s)
                kind, facts, ws = beats[i]
                u, span = t - starts[i], ends[i] - starts[i]
                look["beat"] = beat = snd.pulse(t)

                def on(word, last=False, _ws=ws, _s=starts[i]):
                    got = [m[0] - _s for m in _ws if m[2].lower().strip(".,!?:") == str(word).lower()]
                    return (got[-1] if last else got[0]) if got else 0.4

                tint = tints[kind]
                punch = 0.05 * (1 - out_cubic(u / 0.25))
                side = (-1) ** i
                a = camera(grounds[tint], u / span, drift=(26 * side, -18), punch=punch)
                b = camera(bright[tint], u / span, drift=(26 * side, -18), punch=punch)
                fr = Image.blend(a, b, 0.5 * beat)
                d = ImageDraw.Draw(fr, "RGBA")
                for x, y, r, v in dust:           # motes drifting up through the light
                    yy = ((y - t * v) % 1) * H
                    xx = x * W + 30 * math.sin(t * 0.7 + x * 9)
                    d.ellipse([xx - r, yy - r, xx + r, yy + r], fill=(255, 255, 255, 46))
                SCENES[kind](fr, d, u, p, facts, on, look)
                d = ImageDraw.Draw(fr, "RGBA")
                if kind != "end":
                    captions(d, t, lines, accent)
                    put(fr, bug, W / 2, 150)
                d.text((W / 2, 1650), NOTICE, font=font("Archivo-100-500", 23), fill=(210, 210, 210, 200),
                       anchor="mm")
                d.rectangle([0, 0, W * t / total, 8], fill=GOLD + (255,))
                if pay is not None and 0 < i < pay:
                    left = max(1, math.ceil(starts[pay] + 0.5 - t))
                    put(fr, chip(f"{pay_word} IN {left}"), W / 2, 228)
                if kind in ("call", "result"):    # the answer lands and throws gold
                    d = ImageDraw.Draw(fr, "RGBA")
                    burst(d, W / 2, 700, u - on(p["side"] if kind == "call" else facts["result_cue"]), GOLD)
                if i:
                    fr = sweep(fr, u)
                if u < 0.14:                      # the cut: a flash that is gone in four frames
                    fr = Image.blend(fr, Image.new("RGB", (W, H), PAPER), 0.5 * (1 - u / 0.14))
                if kind == "call" and p.get("actual") is None:
                    k = u - on(p["side"])
                    if 0 <= k < 0.3:              # the call lands and the frame takes the hit
                        fr = ImageChops.offset(fr, int(20 * math.sin(k * 130) * (1 - k / 0.3)),
                                               int(13 * math.cos(k * 110) * (1 - k / 0.3)))
                    if ("call", i) not in hits and k >= -0.9:
                        hits.add(("call", i))
                        fx.append((snd.riser(), starts[i] + on(p["side"]) - 0.9, 0.45))
                        fx.append((snd.impact(), starts[i] + on(p["side"]), 1.0))
                        fx.append((snd.chips(), starts[i] + on(p["side"]) + 0.12, 0.6))
                out.send(fr.tobytes())
        finally:
            out.close()
        # The other sounds, on the words they belong to.
        for i, (kind, _, ws) in enumerate(beats):
            s = starts[i]
            word = {m[2].lower().strip(".,!?:"): m[0] for m in reversed(ws)}
            if kind == "hook":
                fx.append((snd.impact(), 0.02, 0.9))
                fx.append((snd.impact(), word.get(parts[0][2]["hook"]["cue"], s + 2.5), 0.7))
            elif kind == "matchup":
                fx.append((snd.ding(), word.get(ORDINAL[parts[0][2]["rank"]], s + 2.5), 0.4))
            elif kind == "turn":
                fx.append((snd.impact(), s + 0.02, 0.9))
                for k in range(len(p["form"])):
                    fx.append((snd.hat(), word.get(parts[0][2].get("turn_cue", "thrown"), s + 0.8) - 0.25 + k * 0.07, 0.5))
                fx.append((snd.ding(1318.5), ws[-1][0], 0.45))
            elif kind == "why":
                fx.append((snd.ding(1568.0), word.get("twenty", s + 1.5), 0.3))
            elif kind == "catch":
                fx.append((snd.impact(), word.get("minus", word.get("plus", s + 1.2)), 0.85))
            elif kind == "result":
                fx.append((snd.riser(), word.get(parts[0][2]["result_cue"], s + 1.0) - 0.9, 0.45))
                fx.append((snd.impact(), word.get(parts[0][2]["result_cue"], s + 1.0), 1.0))
                fx.append((snd.chips(), word.get(parts[0][2]["result_cue"], s + 1.0) + 0.12, 0.6))
            elif kind == "honest":
                fx.append((snd.impact(), word.get("was", s + 2.0), 0.8))
            elif kind == "end":
                fx.append((snd.impact(), s + 0.02, 0.8))
                if parts[-1][2].get("record"):
                    for k in range(12):           # the count running up, then set down
                        fx.append((snd.tick(), s + 0.12 + k * 0.055, 0.5))
                    fx.append((snd.chips(9), s + 0.95, 0.7))
        mixed = snd.mix(sound, total, fx, own)
        mixed = mixed / max(1.0, float(np.abs(mixed).max()) / 0.97)
        wav = Path(tmp) / "a.wav"
        with wave.open(str(wav), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(RATE)
            fh.writeframes((np.clip(mixed, -1, 1) * 32000).astype(np.int16).tobytes())
        subprocess.run([bv.FFMPEG, "-y", "-loglevel", "error", "-i", str(silent_mp4), "-i", str(wav),
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(path)], check=True)
    words = len(text.split())
    spoke = marks[-1][0] + marks[-1][1] - marks[0][0]
    hook = parts[0][2]["hook"]
    made = {"renderer": RENDERER, "structure": parts[0][2]["story"], "hook": hook["kind"],
            "hook_said": hook["text"], "ending": ending, "hook_picture": [hook["plate"], hook["tease"]],
            "hook_seconds": round(beats[1][2][0][0], 1),
            "hook_candidates": [{k: c[k] for k in ("kind", "text", "rated", "score", "dropped")}
                                for c in parts[0][2].get("hooks", [])],
            "hook_scores_are": "a judgment made before posting, not a measure of how it did",
            "words": words, "words_per_minute": round(words / spoke * 60), "seconds": round(total, 1),
            "scenes": len(parts), "seconds_per_scene": round(total / len(parts), 1), "fps": fps,
            "captions": "word by word, 2-3 words, live word in team colour",
            "transitions": "flash and camera jolt on every cut, shake on the call",
            "camera": "push in 10% a scene with drift", "voice_settings": None if draft else VOICE,
            "voice": None if draft else VOICE_ID, "music": "own track" if own is not None else "made beat",
            "register": "a friend, in sentences",
            "outro_seconds": round(total - starts[-1], 1), "sound": check_sound(mixed, total),
            "voice_dollars": round(cost, 3)}
    path.with_suffix(".txt").write_text("\n\n".join(s for _, s, _ in parts) + "\n", encoding="utf-8")
    path.with_suffix(".json").write_text(json.dumps(made, indent=2) + "\n", encoding="utf-8")
    ig, x = captions_for(p, parts[0][2])
    path.with_name(path.stem + "-caption.txt").write_text(ig, encoding="utf-8")
    path.with_name(path.stem + "-x-caption.txt").write_text(x, encoding="utf-8")
    if not draft:
        intel.register(path, {
            "caption": ig,
            "format": "pick" if p.get("actual") is None else ("called" if p["hit"] else "miss"),
            "objective": "explain a pick before the game, as a story" if p.get("actual") is None
            else "show how a pick came in, with how the same call had gone before",
            "result": None if p.get("actual") is None else ("hit" if p["hit"] else "miss"),
            "player": p["player_name"], "team": p.get("team"), "game": p.get("game"),
            "market": p["market_code"], "side": p["side"], "tier": p.get("tier"), "script": text,
            "parts": [s for _, s, _ in parts], "seconds": total, "scenes": [k for k, _, _ in parts],
            "evidence": [k for k, _, _ in parts[1:-1]],
            "against": 2, "voice": VOICE_ID, "music": own is not None, "variants": made,
            "arms": {"hook": hook["kind"]},
            # Never said in the video, always kept: what the pick was priced at and when that was read.
            "facts": {"line": p.get("line"), "prior": p.get("prior"), "chance": p.get("chance"),
                      "price": p.get("price"), "book": p.get("book"), "tier": p.get("tier"),
                      "read_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}})
    return made


def graded(name, market, pid, since=None):
    """A graded pick from the public record, with his other picks of that game
    and how the same call on him had gone earlier in the season."""
    import pandas as pd
    hist = pd.DataFrame(bp.get(bp.API, f"players/{pid}/edge_history", limit=60)["history"])
    hist["player"], hist["player_id"] = name, int(pid)
    hist["game_date"] = pd.to_datetime(hist["game_date"])
    hist = hist[hist["hit"].notna()]
    last = hist[hist["market_code"] == market]["game_date"].max()
    p = bv.past_pick(bp.API, hist, name, market, pd.Timestamp(since) if since else last)
    day = pd.Timestamp(p["kickoff"][:10])
    p["also"] = [{"market_code": o.market_code, "side": o.recommended_side, "line": float(o.line),
                  "actual": float(o.actual), "hit": bool(o.hit)}
                 for o in hist[(hist["game_date"] == day) & (hist["market_code"] != market)
                               & (hist["hit"].astype(bool) == p["hit"])].itertuples()]
    start = pd.Timestamp(year=day.year if day.month > 8 else day.year - 1, month=9, day=1)
    same = hist[(hist["market_code"] == market) & (hist["recommended_side"] == p["side"])
                & (hist["game_date"] < day) & (hist["game_date"] >= start)]
    p["before"] = (int(same["hit"].astype(bool).sum()), len(same))
    return p


# Tagged, so a visit from X is counted as one. Instagram captions cannot carry a link.
SITE_X = "priorline.io/?utm_source=x"
NIGHT_TAG = {"Thursday": "#TNF", "Monday": "#MNF", "Sunday": "#NFLSunday", "Saturday": "#NFLSaturday"}


def captions_for(p, f):
    """The words to post under it, for Instagram and for X. Each video gets
    its own. They say what the video says and no more: the pick, the case,
    the numbers, where to find the rest, the notice, and the tags."""
    import marketing_strategy as strategy
    name, side, noun, line = p["player_name"], p["side"], f["noun"], f"{p['line']:g}"
    num = lambda v: f"{v:.1f}" if v < 10 else f"{v:.0f}"   # noqa: E731
    tags = (strategy.tags({"player": name, "format": "pick", "game": p.get("game")}).split()
            + ["#NFL", NIGHT_TAG.get(f["day"], "#NFLPicks")])
    count = f"{f['did']} of his last {f['games']} games"
    if p.get("actual") is not None:
        lead = f"{name} had gone {f['way']} {line} {noun} in {count}. PriorLine had the {side}."
        body = [f"Our model said {num(p['prior'])}. He finished with {p['actual']:g}."]
        body += [f"He had {o['actual']:g} {bv.SAY_UNIT[o['market_code']]} against a line of {o['line']:g}. "
                 f"We had that {o['side']} too." for o in p.get("also", [])[:1]]
        more = "This week's picks are up now. Free at priorline.io. No card."
        short = f"{lead} Our model said {num(p['prior'])}. He finished with {p['actual']:g}."
    else:
        lead = f"{name}, {f['day']} night: {side} {line} {noun}."
        body = [f"He has {f['did_it']} that number in just {count}."]
        if f.get("allow") is not None and f.get("matchup_agrees", True):
            body.append(f"{f['matchup_said'][0].upper()}{f['matchup_said'][1:]}.")
        body.append(f"Our model projects {num(p['prior'])}. The line is {line}. PriorLine has the {side}.")
        more = "The full board is free at priorline.io. No card."
        short = f"{lead} He has {f['did_it']} it in just {count}. Our model projects {num(p['prior'])}."
    ig = "\n\n".join([lead] + body + [more, NOTICE, " ".join(tags)]) + "\n"
    # X allows 280. The notice always goes; tags are dropped from the end until it fits.
    keep = list(tags)
    while True:
        x = f"{short} {SITE_X}\n\n{NOTICE}" + ("\n\n" + " ".join(keep) if keep else "")
        if len(x) <= 280 or not keep:
            break
        keep.pop()
    if len(x) > 280:
        x = f"{lead} {SITE_X}\n\n{NOTICE}"
    return ig, x + "\n"


def _selftest_record():
    kinds = {sign_off(str(n))[0] for n in range(40)} if elite_record() else set(ENDINGS) | {"record"}
    assert kinds == {"record", "product", "curiosity", "brand"}, kinds
    assert sign_off("x") == sign_off("x")
    assert [tally(n) for n in (31, 305, 179, 200)] == ["thirty-one", "three oh five", "one seventy-nine", "two hundred"]
    week = {"tiers": [{"edge_tier": "elite", "picks": 48, "hit_rate": 31 / 48}], "since": "2026-12-08"}
    season = {"tiers": [{"edge_tier": "elite", "picks": 484, "hit_rate": 0.63}]}
    real = bp.get
    try:
        bp.get = lambda api, path, **q: week if "since" in q else season
        assert elite_record() == (31, 17, "last week")
        week["tiers"][0]["hit_rate"] = 0.5                      # a losing or even week is not said
        assert elite_record() == (305, 179, "this season")
        del week["since"]                                       # an API without the dates is not believed
        week["tiers"][0]["hit_rate"] = 0.9
        assert elite_record() == (305, 179, "this season")
        season["tiers"][0]["hit_rate"] = 0.5
        assert elite_record() is None
    finally:
        bp.get = real


def selftest():
    _selftest_record()
    assert spoken(2.5) == "two and a half" and spoken(2.0) == "two" and spoken(3.8) == "three point eight" and spoken(91.47) == "about ninety-one"
    assert price_said(-220) == "minus two twenty" and price_said(150) == "plus one fifty"
    assert abs(needed(-220) - 0.6875) < 1e-9 and abs(needed(150) - 0.4) < 1e-9
    # A second and a half of nothing between two words comes down to a third of one.
    sound = np.ones(RATE * 3)
    got, marks = tighten(sound, [(0.0, 0.5, "hold"), (2.0, 0.5, "on")], most=0.34)
    assert abs(len(got) / RATE - (3 - 1.5 + 0.34)) < 0.01 and abs(marks[1][0] - 0.84) < 0.01
    beats = cut_beats([("a", "one two", {}), ("b", "three", {})], [(0, 1, "one"), (1, 1, "two"), (2, 1, "three")])
    assert [len(b[2]) for b in beats] == [2, 1]
    c = [{"kind": "a", "rated": 9.0, "dropped": None}, {"kind": "b", "rated": 8.0, "dropped": None},
         {"kind": "c", "rated": 9.9, "dropped": "the numbers do not support it"}]
    assert two(112) == "a hundred twelve" and spoken(112.5) == "a hundred twelve and a half" and nth(22) == "22ND"
    q = {"player_name": "A B", "market_code": "recs", "side": "under", "line": 3.5, "price": -155, "prior": 2.7,
         "chance": 0.57, "kickoff": "2026-12-10T20:15:00-05:00", "form": [4, 4, 1, 3, 3, 5, 0, 3, 3, 3],
         "tiles": [0, 0, ["3.7", "CATCHES THE VIKINGS ALLOW", "TO RBS. 4TH FEWEST"]]}
    got = story(q)
    assert [k for k, _, _ in got] == ["hook", "turn", "matchup", "call", "end"], got
    assert [k for k, _, _ in story({**q, "say_price": True})][-3:] == ["catch", "lesson", "end"]
    assert got[0][2]["hook"]["kind"] == "recent run against" and "once in eight games" in got[1][1]
    assert "fourth fewest catches to running backs" in got[2][1] and got[0][2]["matchup_agrees"]
    q.update(actual=1.0, hit=True, tier="small", before=(0, 5), also=[])
    assert [k for k, _, _ in story(q)] == ["hook", "call", "result", "end"]
    q["honest"] = True
    got = story(q)
    assert [k for k, _, _ in got] == ["hook", "call", "result", "honest", "end"] and "zero for five" in got[3][1]
    q.update(game="Vikings at Patriots", also=[{"market_code": "recs", "side": "under", "line": 7.5, "actual": 2.0}])
    ig, x = captions_for(q, got[0][2])
    assert NOTICE in ig and NOTICE in x and len(x) <= 281 and "#TNF" in ig and "#AB" in ig, (ig, x)
    assert "-155" not in ig + x and "!" not in ig + x and "for five" not in ig + x
    assert pick_hook(c)["kind"] == "a" and pick_hook(c, ["a"])["kind"] == "b" and pick_hook(c, want="b")["kind"] == "b"
    print("selftest passed")


def main():
    if "--selftest" in __import__("sys").argv:
        return selftest()
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--player", required=True)
    ap.add_argument("--called", metavar="MARKET:ID", help="after the game: tell how this player's pick in "
                    "this market came in, e.g. rec_yds:1325. Read from the public record")
    ap.add_argument("--honest", action="store_true", help="--called only: also say how the same call "
                    "on him had gone before")
    ap.add_argument("--price", action="store_true", help="also say the price and what it needs")
    ap.add_argument("--since", default=None, help="--called only: the first day to look for the pick")
    ap.add_argument("--draft", action="store_true", help="silent and free")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--hook", help="open this way, by its kind, whatever the ranking says")
    ap.add_argument("--music", help="a track of my own; the machine's usual one if not given")
    a = ap.parse_args()
    folder = Path(a.folder)
    if a.called:
        p = graded(a.player, *a.called.split(":"), since=a.since)
        if not p["hit"]:
            # The record is what counts. A pick posted early can come in while the one the
            # record holds, at its last line and side, does not: that is not a receipt.
            raise SystemExit(f"the record has {p['player_name']} {p['side']} {p['line']:g} and it did not come in")
        p["honest"] = a.honest
    elif (folder / "posted.json").exists():
        picks = json.loads((folder / "posted.json").read_text(encoding="utf-8"))["picks"]
        p = next((x for x in picks if x["player_name"].lower() == a.player.lower()), None)
    else:                                         # straight off the board as it stands
        rows = [e for e in bp.get(bp.API, "edges", limit=500)["edges"]
                if e["player_name"].lower() == a.player.lower()]
        p = (bp.hydrate(bp.API, rows, 1) or [None])[0]
    if p is not None:
        p["say_price"] = a.price
    folder.mkdir(parents=True, exist_ok=True)
    if p is None:
        raise SystemExit(f"no pick on {a.player} in {folder}")
    name = re.sub(r"[^a-z]+", "-", p["player_name"].lower()).strip("-")
    # Named like every other video, so the checks and the outbox treat it as one.
    path = folder / f"video-reel-{name}{'-draft' if a.draft else ''}.mp4"
    made = render(path, p, draft=a.draft, fps=a.fps, own=my_track(a.music), want=a.hook)
    print(json.dumps(made, indent=2))
    print(f"written to {path}")
    if not a.draft and intel.OUTBOX[0]:
        import post_outbox
        post_outbox.send(folder)


if __name__ == "__main__":
    main()
